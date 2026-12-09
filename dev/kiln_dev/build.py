"""kiln-dev build: a Kiln OS image for one printer from the user's checkout.

The steps are tools/autobuild.sh's build_all and test_all, without what
belongs to the release builder (fetching a branch from the project's server,
upstream bumps, tags, uploads):

  1. the checkout (read-only at /kiln) is copied into /work/kiln-src with
     rsync, uncommitted changes included (a warning names them). The user's
     tree is never reset, cleaned or written to; Buildroot's source,
     downloads and output live in /work
  2. Buildroot at buildroot/PINS (BUILDROOT_VERSION, commit checked), the
     Ingenic SDK at INGENIC_SDK_COMMIT (as tools/builder/job.sh does)
  3. configure as autobuild.sh: the defconfig, ccache, per-package folders
  4. the 5.10 tree for chainload.ko (kernel-ingenic66/chainload/setup.sh,
     when the checkout has it), with the toolchain built first
  5. the recovery OS (PRINTER_recovery_defconfig, when there), then the
     main image carrying it (AD5X_RECOVERY_IMAGE), vendor-free
     (AD5X_VENDOR_FREE=1, tools/check_vendor_free.sh)
  6. the update file: tools/make_swu.sh --both (.swu and .zip), no kernel
  7. the tests (tests.py), unless --no-tests
  8. the output folder: images, update files, SHA256SUMS, summary, logs

dev/tests/test_autobuild_steps.py checks these steps against the checkout's
autobuild.sh, so a change there shows up.
"""

import concurrent.futures
import datetime
import hashlib
import os
import shlex
import shutil
import subprocess
import sys
import time

from . import printers as printers_mod
from . import tests as tests_mod
from .kiln_repo import KilnRepo

WORK = os.environ.get("KILN_DEV_WORK", "/work")
SRC = os.path.join(WORK, "kiln-src")
DL = os.path.join(WORK, "dl")
# Not copied from the user's checkout: Buildroot's tree, downloads, outputs,
# and the git-ignored stock files (unless --with-stock-files)
EXCLUDES = ["/buildroot/src", "/buildroot/dl", "/buildroot/output",
            "/buildroot/output-*", "/buildroot/output.pass", "/dist",
            "__pycache__"]
STOCK_EXCLUDES = ["!/firmware/.gitkeep", "/firmware/*",
                  "!/klipper/stock-reference/.gitkeep", "/klipper/stock-reference/*"]

# The configure lines autobuild.sh adds to every .config (its configure())
CONFIG_EXTRA = ('BR2_CCACHE=y\nBR2_CCACHE_INITIAL_SETUP="--max-size=40G"\n'
                'BR2_PER_PACKAGE_DIRECTORIES=y\n')

# The build steps, by the marker each one has in autobuild.sh (in this
# order); checked by dev/tests/test_autobuild_steps.py
AUTOBUILD_MARKERS = [
    ("configure main", "configure buildroot/output ad5x_defconfig"),
    ("toolchain", "toolchain > \"$LOGD/build-$tag-toolchain.log\""),
    ("chainload tree", "kernel-ingenic66/chainload/setup.sh"),
    ("configure recovery", "configure buildroot/output-recovery ad5x_recovery_defconfig"),
    ("build recovery", "O=\"$REPO/buildroot/output-recovery\""),
    ("build main", "AD5X_RECOVERY_IMAGE=$REPO/buildroot/output-recovery/images/rootfs.squashfs"),
    ("vendor-free", "tools/check_vendor_free.sh buildroot/output/images/rootfs.squashfs"),
]
SWU_ARGS = ["-r", "buildroot/output/images/rootfs.squashfs", "-K", "--both"]


class BuildError(Exception):
    pass


class Run:
    def __init__(self, printer, logd):
        self.printer = printer
        self.logd = logd
        self.summary = os.path.join(logd, "summary.txt")
        os.makedirs(logd, exist_ok=True)

    def say(self, msg):
        line = "%s %s" % (time.strftime("%F %T"), msg)
        print(line, flush=True)
        with open(self.summary, "a") as f:
            f.write(line + "\n")

    def sh(self, cmd, log, cwd=SRC, env=None, check=True):
        """Run a shell line, output to LOG (in the run's log folder)"""
        path = os.path.join(self.logd, log)
        e = dict(os.environ)
        e.update(env or {})
        with open(path, "ab") as f:
            r = subprocess.run(["bash", "-c", cmd], cwd=cwd, env=e,
                               stdout=f, stderr=subprocess.STDOUT)
        if check and r.returncode != 0:
            raise BuildError("step failed (exit %d), log %s" % (r.returncode, path))
        return r.returncode


def jobs():
    return int(os.environ.get("KILN_JOBS") or os.cpu_count() or 4)


def sync_checkout(repo, run, with_stock=False):
    """Copy the checkout into /work/kiln-src (rsync; Buildroot's folders
    there are kept between runs)"""
    st = repo.git_state()
    if st["dirty"]:
        run.say("warning: the checkout has uncommitted changes; they are built too:")
        for p in st["dirty"][:20]:
            run.say("  modified: " + p)
        if len(st["dirty"]) > 20:
            run.say("  ... and %d more" % (len(st["dirty"]) - 20))
    if not os.path.isdir(repo.p(".git")):
        run.say("warning: %s/.git is not a folder (a git worktree?): the image's "
                "commit id comes out as 'unknown'" % repo.path)
    ex = list(EXCLUDES)
    if not with_stock:
        ex = STOCK_EXCLUDES + ex
    args = ["rsync", "-a", "--delete"]
    for e in ex:
        args += ["--filter", ("+ " + e[1:]) if e.startswith("!") else ("- " + e)]
    os.makedirs(SRC, exist_ok=True)
    r = subprocess.run(args + [repo.path + "/", SRC + "/"], capture_output=True, text=True)
    if r.returncode != 0:
        raise BuildError("rsync of the checkout failed: " + r.stderr.strip())
    return st


def ensure_buildroot(src_repo, run):
    pins = src_repo.pins()
    ver, commit = pins.get("BUILDROOT_VERSION"), pins.get("BUILDROOT_COMMIT")
    if not ver:
        raise BuildError("buildroot/PINS has no BUILDROOT_VERSION")
    tree = os.path.join(WORK, "buildroot", ver)
    if not os.path.isdir(os.path.join(tree, ".git")):
        run.say("cloning Buildroot %s" % ver)
        shutil.rmtree(tree, ignore_errors=True)
        run.sh("git clone -q --depth 1 --branch %s https://github.com/buildroot/buildroot.git %s"
               % (shlex.quote(ver), shlex.quote(tree)), "setup.log", cwd=WORK)
    head = subprocess.run(["git", "-C", tree, "rev-parse", "HEAD"],
                          capture_output=True, text=True).stdout.strip()
    if commit and head != commit:
        raise BuildError("Buildroot %s is at %s, buildroot/PINS says %s" % (ver, head, commit))
    link = os.path.join(SRC, "buildroot", "src")
    if os.path.islink(link) or os.path.exists(link):
        if os.path.realpath(link) != os.path.realpath(tree):
            if os.path.islink(link):
                os.unlink(link)
            else:
                shutil.rmtree(link)
    if not os.path.exists(link):
        os.symlink(tree, link)
    return tree


def ensure_sdk(src_repo, run):
    pins = src_repo.pins()
    url, rev = pins.get("INGENIC_SDK_URL"), pins.get("INGENIC_SDK_COMMIT")
    if not url or not rev:
        run.say("no INGENIC_SDK_* in buildroot/PINS: no SDK fetched")
        return
    sdk = os.path.join(WORK, "workspace", "ingenic-sdk-6.6")
    if not os.path.isdir(os.path.join(sdk, ".git")):
        run.say("cloning the Ingenic SDK (large, once)")
        os.makedirs(os.path.dirname(sdk), exist_ok=True)
        run.sh("git clone -q --filter=blob:none %s %s" % (shlex.quote(url), shlex.quote(sdk)),
               "setup.log", cwd=WORK)
    run.sh("git -C %s checkout -q -f %s" % (shlex.quote(sdk), shlex.quote(rev)), "setup.log", cwd=WORK)


def br_make(target, outdir, log, run, env=None, j=True):
    cmd = "make %s -C buildroot/src O=%s BR2_EXTERNAL=%s %s" % (
        "-j%d" % jobs() if j else "", shlex.quote(os.path.join(SRC, outdir)),
        shlex.quote(os.path.join(SRC, "buildroot")), target)
    return run.sh(cmd, log, env=env)


def configure(outdir, defconfig, run):
    """autobuild.sh's configure(): defconfig, ccache, per-package folders"""
    br_make(defconfig, outdir, "configure-%s.log" % defconfig, run, j=False)
    with open(os.path.join(SRC, outdir, ".config"), "a") as f:
        f.write(CONFIG_EXTRA)
    br_make("olddefconfig", outdir, "configure-%s.log" % defconfig, run, j=False)


def build_images(printer, version, run, clean=True):
    env = {"AD5X_VENDOR_FREE": "1", "AD5X_VERSION": version, "BR2_DL_DIR": DL,
           "HOME": WORK}
    os.environ.update(env)
    main_out = "buildroot/output"
    rec_out = "buildroot/output-recovery"
    if clean:
        shutil.rmtree(os.path.join(SRC, main_out), ignore_errors=True)
    t = time.time()
    configure(main_out, printer["defconfig"], run)
    setup = os.path.join(SRC, "kernel-ingenic66", "chainload", "setup.sh")
    stamp = os.path.join(WORK, "workspace", "chainload-build", "linux-5.10.186",
                         "include", "config", "kernel.release")
    if os.path.isfile(setup) and not os.path.isfile(stamp):
        run.say("toolchain and the 5.10 tree for chainload.ko")
        br_make("toolchain", main_out, "build-toolchain.log", run)
        toolbin = os.path.join(SRC, main_out, "per-package", "toolchain", "host", "bin")
        if not os.path.isdir(toolbin):
            toolbin = os.path.join(SRC, main_out, "host", "bin")
        run.sh("TOOLBIN=%s kernel-ingenic66/chainload/setup.sh" % shlex.quote(toolbin),
               "build-toolchain.log")
    rec_image = None
    if printer["recovery"]:
        run.say("recovery OS (%s)" % printer["recovery"])
        if clean:
            shutil.rmtree(os.path.join(SRC, rec_out), ignore_errors=True)
        configure(rec_out, printer["recovery"], run)
        br_make("", rec_out, "build-recovery.log", run)
        rec_image = os.path.join(SRC, rec_out, "images", "rootfs.squashfs")
    run.say("main image (%s)" % printer["defconfig"])
    menv = {"AD5X_RECOVERY_IMAGE": rec_image} if rec_image else {}
    br_make("", main_out, "build-main.log", run, env=menv)
    run.say("images built in %s" % since(t))
    targets = [os.path.join(main_out, "images", "rootfs.squashfs")]
    if rec_image:
        targets.append(os.path.join(rec_out, "images", "rootfs.squashfs"))
    vf = os.path.join(SRC, "tools", "check_vendor_free.sh")
    if os.path.isfile(vf):
        run.sh("tools/check_vendor_free.sh " + " ".join(targets), "vendor-free.log")
        run.say("vendor-free check: clean")
    return rec_image


def make_update(version, run):
    out = os.path.join(run.logd, "swu")
    os.makedirs(out, exist_ok=True)
    args = SWU_ARGS[:2] + ["-K", "-V", version, "--both", "-o", os.path.join(out, "test.swu")]
    run.sh("tools/make_swu.sh " + " ".join(shlex.quote(a) for a in args), "make_swu.log")
    return [os.path.join(out, f) for f in ("test.swu", "test.zip") if os.path.isfile(os.path.join(out, f))]


def host_klippy(run):
    """autobuild.sh's hostklippy: the built Klipper without the MIPS helper"""
    import glob
    k = os.path.join(run.logd, "hostklippy")
    src = sorted(glob.glob(os.path.join(SRC, "buildroot", "output", "build", "klipper-*", "klippy")))
    if not src:
        raise BuildError("no buildroot/output/build/klipper-*/klippy (the build didn't get to Klipper)")
    shutil.rmtree(k, ignore_errors=True)
    shutil.copytree(src[0], k, symlinks=True)
    try:
        os.unlink(os.path.join(k, "chelper", "c_helper.so"))
    except OSError:
        pass
    # the C helper once, before steps run at the same time (autobuild.sh)
    subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); "
                    "import chelper; chelper.get_ffi()", k],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return k


def binfmt(run):
    """qemu-mipsel for the MIPS tests, as autobuild's binfmt_check: Kiln's
    tools/builder/binfmt.sh registers it when missing (needs --privileged)"""
    r = subprocess.run(["bash", os.path.join(SRC, "tools", "builder", "binfmt.sh")],
                       capture_output=True, text=True)
    msg = (r.stdout + r.stderr).strip()
    if r.returncode == 3:
        run.say("qemu-mipsel: no writable binfmt_misc here (not --privileged?); the host's "
                "own entry is used, the MIPS tests fail without one")
    elif r.returncode != 0:
        run.say("qemu-mipsel: %s" % (msg or "binfmt check failed"))
    elif msg:
        run.say("qemu-mipsel: %s" % msg)


def run_tests(printer, run, only=None, test_jobs=None):
    """tools/test_printer.sh PRINTER when present, else tests.STEPS"""
    tp = os.path.join(SRC, "tools", "test_printer.sh")
    if os.path.isfile(tp):
        run.say("tests: tools/test_printer.sh %s" % printer["name"])
        rc = run.sh("tools/test_printer.sh %s" % shlex.quote(printer["name"]),
                    "test-printer.log", check=False)
        run.say("tests %s" % ("passed" if rc == 0 else "FAILED (log test-printer.log)"))
        return {"passed": [] if rc else ["test_printer.sh"], "failed": ["test_printer.sh"] if rc else [],
                "skipped": []}
    binfmt(run)
    k = host_klippy(run)
    env = {"k": k, "LOGD": run.logd}
    res = {"passed": [], "failed": [], "skipped": []}
    steps = []
    for name, cmd in tests_mod.STEPS:
        if cmd is None or (only and name not in only):
            continue
        need = tests_mod.STOCK_FILES.get(name)
        if need and not all(os.path.exists(os.path.join(SRC, p)) for p in need):
            res["skipped"].append((name, "needs the stock files " + ", ".join(need)))
            continue
        steps.append((name, cmd))
    n = test_jobs or max(1, min(6, jobs() // 2))
    run.say("tests: %d steps, %d at once (helixscreen alone at the end)" % (len(steps), n))

    def one(item):
        name, cmd = item
        t = time.time()
        rc = run.sh(cmd, "test-%s.log" % name, env=env, check=False)
        return name, rc, time.time() - t
    normal = [s for s in steps if s[0] != "helixscreen"]
    excl = [s for s in steps if s[0] == "helixscreen"]
    with concurrent.futures.ThreadPoolExecutor(max_workers=n) as ex:
        for name, rc, dt in ex.map(one, normal):
            (res["passed"] if rc == 0 else res["failed"]).append(name)
            run.say("  %s %s (%ds)" % ("ok  " if rc == 0 else "FAIL", name, dt))
    for item in excl:
        name, rc, dt = one(item)
        (res["passed"] if rc == 0 else res["failed"]).append(name)
        run.say("  %s %s (%ds)" % ("ok  " if rc == 0 else "FAIL", name, dt))
    for name, why in res["skipped"]:
        run.say("  skip %s (%s)" % (name, why))
    for name, part in tests_mod.STOCK_PARTS.items():
        if name in res["passed"] and not os.path.isdir(os.path.join(SRC, "firmware", "ff-repo")):
            run.say("  note %s: without the stock files it skips %s" % (name, part))
    shutil.rmtree(k, ignore_errors=True)
    return res


def collect(printer, version, rec_image, updates, run):
    """The output folder: images, update files, SHA256SUMS"""
    out = os.path.join(run.logd, "output")
    os.makedirs(out, exist_ok=True)
    files = []
    main = os.path.join(SRC, "buildroot", "output", "images", "rootfs.squashfs")
    pairs = [(main, "%s-%s-rootfs.squashfs" % (printer["name"], version))]
    if rec_image:
        pairs.append((rec_image, "%s-%s-recovery-rootfs.squashfs" % (printer["name"], version)))
    for u in updates:
        ext = os.path.splitext(u)[1]
        pairs.append((u, "%s-%s-update%s" % (printer["name"], version, ext)))
    for src, name in pairs:
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(out, name))
            files.append(name)
    with open(os.path.join(out, "SHA256SUMS"), "w") as f:
        for name in files:
            f.write("%s  %s\n" % (sha256(os.path.join(out, name)), name))
    return out, files


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def since(t):
    s = int(time.time() - t)
    return "%dm%02ds" % (s // 60, s % 60)


def main(args):
    repo = KilnRepo(os.environ.get("KILN_DEV_KILN", "/kiln"))
    plist = printers_mod.printers(repo)
    if args.list or not args.printer:
        print("printers in %s (buildroot/configs):" % os.environ.get("KILN_DEV_HOST_KILN", repo.path))
        for p in plist:
            print("  %-12s %s%s" % (p["name"], p["defconfig"],
                                     ", recovery " + p["recovery"] if p["recovery"] else ""))
        if not args.printer:
            print("usage: kiln-dev build PRINTER")
        return 0
    try:
        printer = printers_mod.find(repo, args.printer)
    except KeyError as e:
        print("kiln-dev build: %s" % e.args[0], file=sys.stderr)
        return 2
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    run = Run(printer, os.path.join(WORK, "runs", "%s-%s" % (printer["name"], stamp)))
    t0 = time.time()
    run.say("kiln-dev build %s from %s" % (printer["name"],
                                           os.environ.get("KILN_DEV_HOST_KILN", repo.path)))
    try:
        st = sync_checkout(repo, run, with_stock=args.with_stock_files)
        src_repo = KilnRepo(SRC)
        version = args.version or repo.kiln_version()
        run.say("checkout %s (%s), version %s%s" % (
            st["commit"][:12], st["branch"] or "detached", version,
            ", %d uncommitted change(s)" % len(st["dirty"]) if st["dirty"] else ""))
        if not args.tests_only:
            ensure_buildroot(src_repo, run)
            ensure_sdk(src_repo, run)
            os.makedirs(DL, exist_ok=True)
            rec = build_images(printer, version, run, clean=not args.keep_output)
            updates = make_update(version, run) if os.path.isfile(
                os.path.join(SRC, "tools", "make_swu.sh")) else []
            if updates:
                run.say("update files: " + ", ".join(os.path.basename(u) for u in updates))
        else:
            ensure_buildroot(src_repo, run)
            rec = os.path.join(SRC, "buildroot", "output-recovery", "images", "rootfs.squashfs")
            rec = rec if os.path.isfile(rec) else None
            updates = make_update(version, run)
        res = None
        if not args.no_tests:
            os.environ.update({"BR2_DL_DIR": DL, "HOME": WORK})
            res = run_tests(printer, run, only=set(args.only) if args.only else None,
                            test_jobs=args.test_jobs)
        out, files = collect(printer, version, rec, updates, run)
    except BuildError as e:
        run.say("FAILED: %s" % e)
        run.say("logs in %s" % run.logd)
        return 1
    run.say("output in %s:" % out)
    for name in files:
        run.say("  %s (%.1f MB)" % (name, os.path.getsize(os.path.join(out, name)) / 1e6))
    run.say("  SHA256SUMS")
    if res is not None:
        run.say("tests: %d passed, %d failed%s, %d skipped%s" % (
            len(res["passed"]), len(res["failed"]),
            " (" + ", ".join(res["failed"]) + ")" if res["failed"] else "",
            len(res["skipped"]),
            " (" + ", ".join(n for n, _ in res["skipped"]) + ")" if res["skipped"] else ""))
    run.say("total %s; logs in %s" % (since(t0), run.logd))
    run.say("copy the output to the host: kiln-dev export %s DIR" % os.path.basename(run.logd))
    return 1 if res and res["failed"] else 0

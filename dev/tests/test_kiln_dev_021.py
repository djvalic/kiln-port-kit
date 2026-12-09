"""Unit tests for kiln-dev 0.2.1's fixes, no container or engine needed:

1. setup with a checkout that has no tools/builder/ (the public export):
   the kit's pinned dev/builder/Dockerfile; binfmt's fallback copy
2. a printer whose make_swu.sh refuses: no update file, the build goes on;
   --tests-only with tools/test_printer.sh never runs make_swu.sh
3. --work DIR: the host folder as /work, kept by setup
4. run from a container: host paths from KILN_DEV_HOST_PATHS, an early
   error for a path outside the mounts
5. the tests as a build user (uid from the launcher), test_printer.sh's
   summary line
6. the image's extra packages, the pinned Arm toolchain (sha256 checked)
7. the version without tags: tags fetched from a remote, else
   v0.0.0+dev.gSHA with a warning
8. --mcu: build_mcu.sh's files collected with SHA256SUMS

The launcher tests use a stand-in engine (a script that logs its
arguments). Run from the repo root:  python3 -m unittest discover -s dev/tests
"""

import contextlib
import io
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(HERE))

from kiln_dev import build, printers, tests  # noqa: E402
from kiln_dev.kiln_repo import KilnRepo  # noqa: E402

LAUNCHER = os.path.join(KIT, "kiln-dev")

# The stand-in engine: logs each call, knows the images it "built",
# "volume inspect" says there, "run" prints nothing
ENGINE = """#!/bin/sh
printf '%s\\n' "$*" >> "$ENGINE_LOG"
case "$1 $2" in
"image inspect") grep -qxF "$3" "$ENGINE_LOG.images" 2>/dev/null; exit ;;
"build -t") echo "$3" >> "$ENGINE_LOG.images" ;;
esac
exit 0
"""


def git(cwd, *args, env=None):
    e = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@localhost",
             GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@localhost")
    e.update(env or {})
    return subprocess.run(["git", "-C", cwd] + list(args), env=e, check=True,
                          capture_output=True, text=True).stdout.strip()


def fake_checkout(root, builder=False, printers_=("ad5x",)):
    os.makedirs(os.path.join(root, "buildroot", "configs"))
    with open(os.path.join(root, "buildroot", "PINS"), "w") as f:
        f.write("BUILDROOT_VERSION=2026.02.3\n")
    for p in printers_:
        open(os.path.join(root, "buildroot", "configs", p + "_defconfig"), "w").close()
    os.makedirs(os.path.join(root, "tools"))
    if builder:
        os.makedirs(os.path.join(root, "tools", "builder"))
        with open(os.path.join(root, "tools", "builder", "Dockerfile"), "w") as f:
            f.write("FROM scratch\n")
    return root


class Launcher(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.log = os.path.join(self.t, "engine.log")
        self.engine = os.path.join(self.t, "engine")
        with open(self.engine, "w") as f:
            f.write(ENGINE)
        os.chmod(self.engine, 0o755)
        self.env = dict(os.environ, KILN_DEV_ENGINE=self.engine, ENGINE_LOG=self.log,
                        KILN_DEV_CONFIG=os.path.join(self.t, "config"),
                        KILN_DEV_NOT_IN_CONTAINER="1")
        for k in ("KILN_DEV_HOST_PATHS", "KILN_DEV_WORK_DIR", "KILN_DEV_VOLUME"):
            self.env.pop(k, None)

    def tearDown(self):
        shutil.rmtree(self.t)

    def kd(self, *args, env=None, check=True):
        e = dict(self.env)
        e.update(env or {})
        r = subprocess.run([LAUNCHER] + list(args), env=e, capture_output=True, text=True)
        if check and r.returncode != 0:
            self.fail("kiln-dev %s: %s" % (" ".join(args), r.stderr))
        return r

    def calls(self):
        with open(self.log) as f:
            return f.read().splitlines()

    def test_setup_public_checkout_uses_kit_builder(self):
        kiln = fake_checkout(os.path.join(self.t, "kiln"))
        r = self.kd("setup", "--kiln", kiln, "--no-sim")
        self.assertIn("pinned copy", r.stderr)
        builds = [c for c in self.calls() if c.startswith("build ")]
        self.assertIn("-f %s/dev/builder/Dockerfile %s/dev/builder" % (KIT, KIT), builds[0])
        with open(os.path.join(self.t, "config")) as f:
            self.assertIn("BUILDER=kit", f.read())

    def test_setup_private_checkout_uses_its_builder(self):
        kiln = fake_checkout(os.path.join(self.t, "kiln"), builder=True)
        self.kd("setup", "--kiln", kiln, "--no-sim")
        builds = [c for c in self.calls() if c.startswith("build ")]
        self.assertIn("-f %s/tools/builder/Dockerfile" % kiln, builds[0])

    def test_setup_refuses_non_checkout(self):
        r = self.kd("setup", "--kiln", self.t, check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("buildroot/PINS", r.stderr)

    def test_work_dir(self):
        kiln = fake_checkout(os.path.join(self.t, "kiln"))
        work = os.path.join(self.t, "work")
        self.kd("setup", "--kiln", kiln, "--no-sim", "--work", work)
        self.assertTrue(os.path.isdir(work))
        self.assertFalse([c for c in self.calls() if c.startswith("volume create")])
        open(self.log, "w").close()
        self.kd("printers")
        run = [c for c in self.calls() if c.startswith("run ")][0]
        self.assertIn("-v %s:/work " % work, run)
        self.assertIn("-e KILN_DEV_UID=%d" % os.getuid(), run)
        # --work after the command, for one command
        other = os.path.join(self.t, "other")
        open(self.log, "w").close()
        self.kd("printers", "--work=" + other)
        run = [c for c in self.calls() if c.startswith("run ")][0]
        self.assertIn("-v %s:/work " % other, run)

    def test_volume_by_default(self):
        kiln = fake_checkout(os.path.join(self.t, "kiln"))
        self.kd("setup", "--kiln", kiln, "--no-sim")
        open(self.log, "w").close()
        self.kd("printers")
        run = [c for c in self.calls() if c.startswith("run ")][0]
        self.assertIn("-v kiln-dev-work:/work ", run)

    def test_host_paths_in_container(self):
        kiln = fake_checkout(os.path.join(self.t, "kiln"))
        maps = "%s=/host/t;%s=/host/kit" % (self.t, KIT)
        env = {"KILN_DEV_HOST_PATHS": maps}
        self.kd("setup", "--kiln", kiln, "--no-sim", "--work", os.path.join(self.t, "w"), env=env)
        open(self.log, "w").close()
        self.kd("printers", env=env)
        run = [c for c in self.calls() if c.startswith("run ")][0]
        self.assertIn("-v /host/t/w:/work ", run)
        self.assertIn("-v /host/t/kiln:/kiln:ro ", run)
        self.assertIn("-v /host/kit:/opt/kiln-dev:ro ", run)
        # longest prefix wins
        r = self.kd("host-path", "/a/b/c", env={"KILN_DEV_HOST_PATHS": "/a=/x;/a/b=/y"})
        self.assertEqual(r.stdout.strip(), "/y/c")
        # outside every mount: stops early, says why
        r = self.kd("host-path", "/elsewhere/x", env={"KILN_DEV_HOST_PATHS": "/a=/x"}, check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not in a folder mounted", r.stderr)

    def test_host_paths_from_engine(self):
        # the engine's inspect output for this container
        with open(self.engine, "w") as f:
            f.write(ENGINE.replace('case "$1 $2" in', 'case "$1 $2" in\n"inspect --format") '
                                   'echo "/data=/srv/data"; exit 0 ;;'))
        r = self.kd("host-path", "/data/k", env={"KILN_DEV_NOT_IN_CONTAINER": "",
                                                  "KILN_DEV_CONTAINER": "me"},
                    check=False)
        if not (os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv")):
            self.assertEqual(r.stdout.strip(), "/data/k")      # not in a container: as is
        else:
            self.assertEqual(r.stdout.strip(), "/srv/data/k")

    def test_kit_builder_files(self):
        with open(os.path.join(KIT, "dev", "builder", "Dockerfile")) as f:
            text = f.read()
        self.assertIn("FROM docker.io/library/debian:trixie-slim@sha256:", text)
        self.assertIn("GPL-3.0-or-later", text)
        with open(os.path.join(KIT, "dev", "Dockerfile")) as f:
            text = f.read()
        for pkg in ("bsdextrautils", "libstdc++-arm-none-eabi-newlib", "gcc-arm-none-eabi",
                    "libnewlib-arm-none-eabi"):
            self.assertIn(pkg, text)


class Binfmt(unittest.TestCase):
    def run_binfmt(self, proc, env=None):
        e = dict(os.environ, KILN_BINFMT_PROC=proc)
        e.update(env or {})
        return subprocess.run(["bash", build.KIT_BINFMT], env=e, capture_output=True, text=True)

    def test_register_and_keep(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "register"), "w").close()
            r = self.run_binfmt(d)
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(os.path.join(d, "register")) as f:
                self.assertIn(":/usr/bin/qemu-mipsel-static:F", f.read())
            # an entry with the same magic, mask and flag F, another
            # interpreter (another builder's): left alone
            rest = subprocess.run(["bash", "-c", "source <(sed -n '/^MAGIC=/p;/^MASK=/p' %s); "
                                   "h() { printf '%%b' \"$1\" | od -An -v -tx1 | tr -d ' \\n'; }; "
                                   "echo \"magic $(h \"$MAGIC\")\"; echo \"mask $(h \"$MASK\")\""
                                   % build.KIT_BINFMT], capture_output=True, text=True).stdout
            with open(os.path.join(d, "qemu-mipsel"), "w") as f:
                f.write("enabled\ninterpreter /srv/qemu/qemu-mipsel-static\nflags: F\noffset 0\n" + rest)
            open(os.path.join(d, "register"), "w").close()
            r = self.run_binfmt(d)
            self.assertEqual((r.returncode, r.stdout), (0, ""))
            with open(os.path.join(d, "register")) as f:
                self.assertEqual(f.read(), "")

    def test_not_writable(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.run_binfmt(d).returncode, 3)


class FakeRun(build.Run):
    def __init__(self, logd):
        super().__init__({"name": "creator5"}, logd)

    def lines(self):
        with open(self.summary) as f:
            return f.read()


class Steps(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.src = os.path.join(self.t, "src")
        os.makedirs(os.path.join(self.src, "tools"))
        self.patches = [mock.patch.object(build, "SRC", self.src),
                        mock.patch.object(build, "WORK", self.t),
                        mock.patch.object(build, "TOOLCHAINS", os.path.join(self.t, "toolchains"))]
        for p in self.patches:
            p.start()
        self.run_ = FakeRun(os.path.join(self.t, "run"))

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.t)

    def script(self, name, body):
        p = os.path.join(self.src, "tools", name)
        with open(p, "w") as f:
            f.write("#!/bin/sh\n" + body)
        os.chmod(p, 0o755)
        return p

    # 2. make_swu.sh refusing a printer
    def test_update_refused(self):
        self.script("make_swu.sh", "echo 'make_swu: a Creator5 root, not an AD5X' >&2; exit 1\n")
        self.assertEqual(build.make_update("v1", self.run_), [])
        text = self.run_.lines()
        self.assertIn("no update file for this printer", text)
        self.assertIn("a Creator5 root", text)

    def test_update_missing_script(self):
        self.assertEqual(build.make_update("v1", self.run_), [])
        self.assertIn("no tools/make_swu.sh", self.run_.lines())

    def test_update_made(self):
        self.script("make_swu.sh", 'while [ $# -gt 1 ]; do [ "$1" = -o ] && o=$2; shift; done\n'
                    'touch "$o" "${o%.swu}.zip"\n')
        got = build.make_update("v1", self.run_)
        self.assertEqual([os.path.basename(u) for u in got], ["test.swu", "test.zip"])

    def test_tests_only_skips_make_swu(self):
        kiln = fake_checkout(os.path.join(self.t, "kiln"), printers_=("creator5",))
        with open(os.path.join(kiln, "tools", "test_printer.sh"), "w") as f:
            f.write("#!/bin/sh\n")
        marker = os.path.join(self.t, "swu-ran")
        with open(os.path.join(kiln, "tools", "make_swu.sh"), "w") as f:
            f.write("#!/bin/sh\ntouch %s\nexit 1\n" % marker)
        args = types.SimpleNamespace(
            printer="creator5", list=False, mcu=False, mcu_args=None, arm_toolchain=None,
            tests_as_root=True, with_stock_files=False, version="v9", tests_only=True,
            no_tests=False, only=None, test_jobs=None, keep_output=False)
        with mock.patch.dict(os.environ, {"KILN_DEV_KILN": kiln}), \
                mock.patch.object(build, "ensure_buildroot"), \
                mock.patch.object(build, "run_tests",
                                  return_value={"passed": ["x"], "failed": [], "skipped": []}), \
                contextlib.redirect_stdout(io.StringIO()):
            rc = build.main(args)
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(marker), "--tests-only ran make_swu.sh")

    # 5. the build user
    def test_build_user(self):
        u = build.BuildUser(uid=0, gid=0)
        self.assertEqual((u.uid, u.gid), (1000, 1000))
        u = build.BuildUser(uid=1234, gid=0)
        self.assertEqual((u.uid, u.gid), (1234, 1234))
        u = build.BuildUser(uid=1234, gid=100)
        if os.geteuid() == 0:
            self.assertEqual(u.wrap(["true"])[:4], ["setpriv", "--reuid=1234", "--regid=100",
                                                    "--init-groups"])
        else:
            self.assertEqual(u.wrap(["true"]), ["true"])
        self.assertEqual(u.env()["HOME"], os.path.join(self.t, "home"))
        with mock.patch.dict(os.environ, {"KILN_DEV_UID": "4321", "KILN_DEV_GID": "99"}):
            u = build.BuildUser()
        self.assertEqual((u.uid, u.gid), (4321, 99))

    def test_root_steps_are_steps(self):
        self.assertFalse(tests.ROOT_STEPS - set(tests.step_names()))
        self.assertEqual(tests.files_of("FF_DECRYPT_OUT=$LOGD/x tools/test_ff_decrypt.sh && "
                                        "python3 -I u-boot/tools/test_spl_stack.py $k"),
                         ["tools/test_ff_decrypt.sh", "u-boot/tools/test_spl_stack.py"])

    def test_missing_test_files_skipped(self):
        # a public tree: the fixed list's steps without their scripts are
        # named, not failed, and no klippy copy is needed
        self.script("test_web_trim.py", "")
        with mock.patch.object(build, "binfmt"), \
                mock.patch.object(build, "host_klippy", side_effect=AssertionError("klippy")):
            res = build.run_tests({"name": "ad5x"}, self.run_, only={"web-trim", "ifs"})
        self.assertEqual(res["failed"], [])
        self.assertEqual([n for n, _ in res["skipped"]], ["ifs"])

    def test_parse_test_printer(self):
        log = os.path.join(self.t, "tp.log")
        with open(log, "w") as f:
            f.write("== x.py\n== creator5: 33 run, 1 not in this tree, failed: a.py b.sh\n")
        self.assertEqual(build.parse_test_printer(log), (33, ["a.py", "b.sh"], 1))
        with open(log, "w") as f:
            f.write("== creator5: 33 run, 0 not in this tree\n")
        self.assertEqual(build.parse_test_printer(log), (33, [], 0))

    # 6. the pinned Arm toolchain
    def test_arm_toolchain(self):
        self.assertIsNone(build.arm_toolchain("system", self.run_))
        with self.assertRaises(build.BuildError):
            build.arm_toolchain("9.9-nope", self.run_)
        tc = printers.ARM_TOOLCHAINS["10.3-2021.10"]
        self.assertRegex(tc["sha256"], r"^[0-9a-f]{64}$")
        self.assertTrue(tc["url"].startswith("https://developer.arm.com/"))
        # a stand-in toolchain served from a file: URL
        d = os.path.join(self.t, "tc")
        os.makedirs(os.path.join(d, "fake-tc", "bin"))
        gcc = os.path.join(d, "fake-tc", "bin", "arm-none-eabi-gcc")
        open(gcc, "w").close()
        os.chmod(gcc, 0o755)
        tar = os.path.join(self.t, "fake-tc.tar.bz2")
        with tarfile.open(tar, "w:bz2") as tf:
            tf.add(os.path.join(d, "fake-tc"), "fake-tc")
        good = {"url": "file://" + tar, "sha256": build.sha256(tar), "dir": "fake-tc"}
        with mock.patch.dict(printers.ARM_TOOLCHAINS, {"t1": dict(good, sha256="0" * 64)}):
            with self.assertRaises(build.BuildError) as e:
                build.arm_toolchain("t1", self.run_)
            self.assertIn("sha256", str(e.exception))
        with mock.patch.dict(printers.ARM_TOOLCHAINS, {"t2": good}):
            got = build.arm_toolchain("t2", self.run_)
            self.assertTrue(os.path.isfile(os.path.join(got, "bin", "arm-none-eabi-gcc")))
            self.assertEqual(build.arm_toolchain("t2", self.run_), got)   # once

    # 7. the version
    def test_version_without_tags(self):
        git(self.src, "init", "-q")
        git(self.src, "commit", "-q", "--allow-empty", "-m", "x")
        sha = git(self.src, "rev-parse", "HEAD")
        os.makedirs(os.path.join(self.src, "buildroot"), exist_ok=True)
        open(os.path.join(self.src, "buildroot", "PINS"), "w").close()
        repo = KilnRepo(self.src)
        self.assertEqual(build.kiln_version(repo, self.run_), "v0.0.0+dev.g" + sha[:7])
        self.assertIn("no remote to fetch tags from", self.run_.lines())
        # a remote with the tag: fetched into the copy
        up = os.path.join(self.t, "up.git")
        subprocess.run(["git", "clone", "-q", "--bare", self.src, up], check=True)
        git(up, "tag", "v1.2.3", sha)
        git(self.src, "remote", "add", "origin", up)
        git(self.src, "commit", "-q", "--allow-empty", "-m", "y")
        sha2 = git(self.src, "rev-parse", "HEAD")
        self.assertEqual(build.kiln_version(repo, self.run_), "v1.2.3+1.g" + sha2[:7])
        self.assertIn("tags fetched from origin", self.run_.lines())

    # 8. the boards' firmware
    def test_mcu_build_and_collect(self):
        self.script("build_mcu.sh", 'd=firmware/builds/$2/v0.13.0-1-gabc; mkdir -p "$d"\n'
                    'for f in heaterboard.hex mainboard.bin mainboard.elf mainboard.dict; do '
                    'echo "$f $KILN_ARM_TOOLCHAIN" > "$d/$f"; done\n'
                    'echo x > "$d/SHA256SUMS"; echo "args: $*"\n')
        info = {"args": [], "toolchain": "system"}
        d, env = build.build_mcu({"name": "creator5"}, info, self.run_, None,
                                 extra=["--stage-b"])
        self.assertEqual(os.path.basename(d), "v0.13.0-1-gabc")
        self.assertEqual(env, {})
        with open(os.path.join(self.run_.logd, "build-mcu.log")) as f:
            self.assertIn("args: --printer creator5 --stage-b", f.read())
        img = os.path.join(self.src, "buildroot", "output", "images")
        os.makedirs(img)
        with open(os.path.join(img, "rootfs.squashfs"), "w") as f:
            f.write("root")
        out, files = build.collect({"name": "creator5"}, "v1", None, [], self.run_, mcu_dir=d)
        self.assertIn("mcu/v0.13.0-1-gabc/heaterboard.hex", files)
        self.assertIn("mcu/v0.13.0-1-gabc/mainboard.elf", files)
        self.assertNotIn("mcu/v0.13.0-1-gabc/SHA256SUMS", files)
        r = subprocess.run(["sha256sum", "-c", "--quiet", "SHA256SUMS"], cwd=out,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(os.path.join(out, "SHA256SUMS")) as f:
            self.assertEqual(len(f.read().splitlines()), 5)

    def test_mcu_info(self):
        kiln = fake_checkout(os.path.join(self.t, "kiln"), printers_=("creator5",))
        repo = KilnRepo(kiln)
        self.assertIsNone(printers.mcu_info(repo, "creator5"))      # no build_mcu.sh
        with open(os.path.join(kiln, "tools", "build_mcu.sh"), "w") as f:
            f.write("# usage: tools/build_mcu.sh [mainline|xblax]\n")   # v1.2.1's: no --printer
        self.assertIsNone(printers.mcu_info(repo, "creator5"))
        self.assertFalse(printers.mcu_info(repo, "ad5x")["printer_arg"])
        with open(os.path.join(kiln, "tools", "build_mcu.sh"), "w") as f:
            f.write("# usage: tools/build_mcu.sh [--printer ad5x|creator5]\n")
        self.assertTrue(printers.mcu_info(repo, "creator5")["printer_arg"])
        self.assertEqual(printers.mcu_info(repo, "creator5")["toolchain"], "system")
        self.assertIsNone(printers.mcu_info(repo, "nosuch"))
        with open(os.path.join(kiln, "tools", "arm_toolchain.version"), "w") as f:
            f.write("10.3-2021.10\n")
        self.assertEqual(printers.mcu_info(repo, "creator5")["toolchain"], "10.3-2021.10")


if __name__ == "__main__":
    unittest.main()

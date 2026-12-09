"""Emulator layer 3: HelixScreen, as Kiln patches it, in a browser.

The source: Buildroot's own extract and patch steps for the helixscreen
package (make helixscreen-patch in a separate output, from the same
download as the image, as the checkout's tools/test_helixscreen.sh does),
so the tree is exactly what the image builds, Kiln's patches and flag
files included. The build: upstream's native desktop target (SDL), with
Kiln's AD5X define (-DHELIX_KILN_AD5X, what helixscreen.mk passes; -DHELIX_KILN
too) and the language packs made from the patched translations. The run:
Xvfb at the AD5X's 800x480, x11vnc, noVNC on port 6080; HelixScreen against
layer 2's Moonraker (as S70helixscreen starts it) or its own mock printer.

Not the printer's display path: SDL on X11 instead of fbdev/DRM, no touch
calibration, backlight, sound or memory limits.
"""

import glob
import os
import shlex
import subprocess
import sys
import time


WORK = os.environ.get("KILN_DEV_WORK", "/work")
DISPLAY = ":99"
SIZE = "800x480"


def log(msg):
    print("%s kiln-sim: %s" % (time.strftime("%T"), msg), flush=True)


def buildroot_tree(repo):
    """Buildroot at buildroot/PINS in /work/buildroot/VERSION (shared with
    kiln-dev build)"""
    pins = repo.pins()
    ver, commit = pins["BUILDROOT_VERSION"], pins.get("BUILDROOT_COMMIT")
    tree = os.path.join(WORK, "buildroot", ver)
    if not os.path.isdir(os.path.join(tree, ".git")):
        log("cloning Buildroot %s" % ver)
        subprocess.run(["git", "clone", "-q", "--depth", "1", "--branch", ver,
                        "https://github.com/buildroot/buildroot.git", tree], check=True)
    head = subprocess.run(["git", "-C", tree, "rev-parse", "HEAD"], capture_output=True,
                          text=True).stdout.strip()
    if commit and head != commit:
        raise SystemExit("Buildroot %s is at %s, buildroot/PINS says %s" % (ver, head, commit))
    return tree


def patched_source(repo):
    """make helixscreen-patch in /work/sim/helixscreen/DIGEST: the patched tree"""
    pkg = repo.p("buildroot", "package", "helixscreen")
    extra = [os.path.join(pkg, "helixscreen.mk"), os.path.join(pkg, "helixscreen.hash")]
    extra += sorted(glob.glob(os.path.join(pkg, "flags", "*")))
    out = os.path.join(WORK, "sim", "helixscreen", repo.patches_digest("helixscreen", extra))
    src = glob.glob(os.path.join(out, "build", "helixscreen-*"))
    if src and os.path.isfile(os.path.join(src[0], ".stamp_patched")):
        return src[0]
    br = buildroot_tree(repo)
    os.makedirs(out, exist_ok=True)
    env = dict(os.environ, BR2_DL_DIR=os.path.join(WORK, "dl"))
    base = ["make", "-C", br, "O=" + out, "BR2_EXTERNAL=" + repo.p("buildroot")]
    log("HelixScreen source: Buildroot's extract and Kiln's %d patches (download once)"
        % len(repo.patches("helixscreen")))
    for target, logname in (("ad5x_defconfig", "configure.log"), ("helixscreen-patch", "patch.log")):
        with open(os.path.join(out, logname), "w") as f:
            r = subprocess.run(base + [target], stdout=f, stderr=subprocess.STDOUT, env=env)
        if r.returncode != 0:
            raise SystemExit("make %s failed (%s/%s)" % (target, out, logname))
    src = glob.glob(os.path.join(out, "build", "helixscreen-*"))
    if not src or not os.path.isfile(os.path.join(src[0], ".stamp_patched")):
        raise SystemExit("no patched HelixScreen source in %s/build" % out)
    return src[0]


def build(repo):
    """The desktop (SDL) helix-screen from the patched tree"""
    src = patched_source(repo)
    binary = os.path.join(src, "build", "bin", "helix-screen")
    stamp = os.path.join(src, ".kiln-dev-built")
    if os.path.isfile(binary) and os.path.isfile(stamp):
        return src, binary
    jobs = os.environ.get("KILN_JOBS") or str(os.cpu_count() or 4)
    env = dict(os.environ, CCACHE_DIR=os.path.join(WORK, "cache", "helix-ccache"),
               CCACHE_BASEDIR=src, HELIX_PATCHES_FROM_CLEAN="1")
    os.makedirs(env["CCACHE_DIR"], exist_ok=True)
    cmd = ["make", "-C", src, "-j" + jobs, "ui_xml/translations/translations.xml",
           "build/bin/helix-screen", "DBGLEVEL=0", "SKIP_COMPILE_COMMANDS=1", "NO_COLOR=1",
           "SPDLOG_SYSTEM_HEADER_PATHS=", "TARGET_CFLAGS=-DHELIX_KILN -DHELIX_KILN_AD5X"]
    logf = os.path.join(src, "kiln-dev-build.log")
    log("building HelixScreen (desktop, SDL) in %s; log %s" % (src, logf))
    t = time.time()
    with open(logf, "w") as f:
        r = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, env=env)
    if r.returncode != 0 or not os.path.isfile(binary):
        tail = subprocess.run(["grep", "-a", "-m", "15", "-E", r"error:|Error [0-9]|\*\*\*", logf],
                              capture_output=True, text=True).stdout
        raise SystemExit("HelixScreen build failed (%s):\n%s" % (logf, tail))
    open(stamp, "w").close()
    log("HelixScreen built in %dm%02ds" % divmod(int(time.time() - t), 60))
    return src, binary


def services(repo, helix_mock=False):
    from .stack import Service
    src, binary = build(repo)
    w, h = SIZE.split("x")
    d = "/data/ad5x/helixscreen"
    for sub in ("config", "cache", ".helixscreen"):
        os.makedirs(os.path.join(d, sub), exist_ok=True)
    preset = "/usr/share/ad5x/helixscreen-settings.json"
    if os.path.isfile(preset) and not os.path.isfile(d + "/config/settings.json"):
        with open(preset) as a, open(d + "/config/settings.json", "w") as b:
            b.write(a.read())
    novnc = "/usr/share/novnc"
    out = [
        Service("xvfb", ["Xvfb", DISPLAY, "-screen", "0", "%sx%sx24" % (w, h), "-nolisten", "tcp"]),
        Service("x11vnc", ["sh", "-c", "sleep 2; exec x11vnc -display %s -forever -shared -nopw "
                           "-rfbport 5900 -quiet" % DISPLAY]),
        Service("novnc", ["websockify", "--web", novnc, "6080", "localhost:5900"]),
    ]
    env = {
        "DISPLAY": DISPLAY, "HOME": d, "HELIX_DATA_DIR": src,
        "HELIX_CONFIG_DIR": d + "/config", "HELIX_CACHE_DIR": d + "/cache",
        "HELIX_LOG_DEST": "console", "HELIX_LOG_LEVEL": "info",
        "HELIX_DISABLE_AUTO_UPDATES": "1",
        "HELIX_WIZARD_FLAG_FILE": "/home/klipper/printer_data/comms/run-setup-wizard",
        "HELIX_WIZARD_OFFER_FILE": d + "/offer-setup-wizard",
        "SDL_VIDEODRIVER": "x11",
    }
    args = [binary, "-s", SIZE, "--skip-splash"]
    args += ["--test"] if helix_mock else ["--moonraker", "ws://127.0.0.1:7125"]
    # the process keeps the name kiln-sim-helixscreen (the init shims' pkill)
    out.append(Service("helixscreen", ["bash", "-c", "sleep 3; cd %s && exec -a kiln-sim-helixscreen %s" % (
        shlex.quote(src), " ".join(shlex.quote(a) for a in args))], env=env))
    return out


def shot(path):
    """A PNG of the emulated screen (Xvfb :99)"""
    try:
        from PIL import ImageGrab
        img = ImageGrab.grab(xdisplay=DISPLAY)
    except Exception as e:  # noqa: BLE001 - say why
        print("kiln-dev sim shot: no screenshot: %s" % e, file=sys.stderr)
        return 1
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    img.save(path)
    print("screenshot %dx%d: %s" % (img.size[0], img.size[1], path))
    return 0

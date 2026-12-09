"""The printer's file layout inside the emulator container.

Kiln's config and services use absolute paths (/usr/share/ad5x,
/home/klipper/printer_data, /data/ad5x, /run/ad5x, /etc/kiln-version). The
emulator runs in a throwaway container, so it lays them out at those very
paths, as Buildroot's install steps (klipper.mk, moonraker.mk, post-build.sh)
and the first boot (S05ad5x-data) do on the printer, from the checkout's
files. Never run outside the container: it writes to / (refused there).
"""

import glob
import os
import shutil
import subprocess
import sys

from . import fetch

PD = "/home/klipper/printer_data"
SHARE = "/usr/share/ad5x"
KROOT = "/usr/lib/klipper"


def in_container():
    return os.environ.get("KILN_DEV_IN_CONTAINER") == "1" or os.path.exists("/.dockerenv") \
        or os.path.exists("/run/.containerenv")


def require_container():
    if not in_container():
        sys.exit("kiln-dev sim: runs only inside the kiln-sim container (it writes the "
                 "printer's paths under /); use the kiln-dev launcher")


def install(src, dst, mode=0o644):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copyfile(src, dst)
    os.chmod(dst, mode)


def copytree(src, dst):
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst, symlinks=True)


def klipper(repo):
    """Klipper at the pin with Kiln's patches and extras at /usr/lib/klipper,
    Kiln's config files, plugins and defaults in /usr/share/ad5x (klipper.mk's
    install step). Returns Klipper's describe."""
    tree, desc = fetch.upstream_tree(repo, "klipper")
    # the C helper once in the cache (klippy builds it with gcc at its first
    # start; copies keep its time stamp, so it isn't built again)
    so = os.path.join(tree, "klippy", "chelper", "c_helper.so")
    if not os.path.isfile(so):
        subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); "
                        "import chelper; chelper.get_ffi()", os.path.join(tree, "klippy")],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    k = repo.p("klipper")
    copytree(os.path.join(tree, "klippy"), KROOT + "/klippy")
    with open(KROOT + "/klippy/.version", "w") as f:
        f.write(desc + "-ad5x\n")
    for py in glob.glob(os.path.join(k, "extras", "*.py")):
        install(py, KROOT + "/klippy/extras/" + os.path.basename(py))
    copytree(os.path.join(tree, "config"), KROOT + "/config")
    os.makedirs(KROOT + "/docs", exist_ok=True)
    for md in glob.glob(os.path.join(tree, "docs", "*.md")):
        install(md, KROOT + "/docs/" + os.path.basename(md))
    for cfg in ("ad5x.cfg", "ifs.cfg", "generic-flashforge-ifs.cfg", "setup.cfg"):
        if os.path.isfile(os.path.join(k, cfg)):
            install(os.path.join(k, cfg), SHARE + "/config/" + cfg)
    copytree(os.path.join(k, "plugins"), SHARE + "/plugins")
    if os.path.isdir(os.path.join(k, "sounds")):
        os.makedirs(SHARE + "/sounds", exist_ok=True)
        for mid in glob.glob(os.path.join(k, "sounds", "*.mid")):
            install(mid, SHARE + "/sounds/" + os.path.basename(mid))
    for js in ("plugin-catalog.json", "catalog-key.json"):
        if os.path.isfile(os.path.join(k, js)):
            install(os.path.join(k, js), SHARE + "/" + js)
    for cfg in ("printer.cfg", "unit.cfg", "local.cfg", "plugins.cfg"):
        install(os.path.join(k, cfg), SHARE + "/defaults/" + cfg)
    copytree(os.path.join(k, "macros"), SHARE + "/defaults/macros")
    return desc


def printer_data(repo):
    """The printer's config folder as after the first boot (S05ad5x-data):
    the first-boot copies, macros/ from the templates (the checkout's
    ad5x-config-templates), the plugin list (S61klipper's step)"""
    for d in ("config", "logs", "gcodes", "comms", "database"):
        os.makedirs(os.path.join(PD, d), exist_ok=True)
    for f in glob.glob(SHARE + "/defaults/*"):
        if os.path.isfile(f):
            shutil.copyfile(f, os.path.join(PD, "config", os.path.basename(f)))
    tpl = repo.p("buildroot", "package", "ad5x-system", "bin", "ad5x-config-templates")
    ok = False
    if os.path.isfile(tpl):
        r = subprocess.run(["sh", tpl, SHARE + "/defaults", PD + "/config"],
                           capture_output=True, text=True)
        ok = r.returncode == 0 and os.path.isdir(PD + "/config/macros")
    if not ok:
        copytree(SHARE + "/defaults/macros", PD + "/config/macros")
    for d in ("/data/ad5x", "/run/ad5x", "/data/ad5x/plugins", "/var/run"):
        os.makedirs(d, exist_ok=True)
    plugins_active()


def plugins_active():
    """S61klipper's plugins-active.cfg step"""
    subprocess.run([sys.executable, KROOT + "/klippy/extras/ad5x_plugins.py", "klipper",
                    PD + "/config/plugins.cfg"], capture_output=True, text=True)


def system_files(repo):
    """/etc/kiln-version (post-build.sh's format), /usr/lib/os-release's
    plugin API line, the device file when the checkout has one"""
    st = repo.git_state()
    import datetime
    with open("/etc/kiln-version", "w") as f:
        f.write("VERSION=%s\nCOMMIT=%s\nDATE=%s\n" % (
            repo.kiln_version(), st["commit"], datetime.date.today().isoformat()))
    api = None
    try:
        for line in open(repo.p("klipper", "extras", "ad5x_plugins.py")):
            if line.startswith("PLUGIN_API_VERSION"):
                api = line.split("=", 1)[1].strip().strip("\"'")
                break
    except OSError:
        pass
    osr = "/usr/lib/os-release"
    text = open(osr).read() if os.path.isfile(osr) else ""
    if api and "AD5X_PLUGIN_API" not in text:
        with open(osr, "a") as f:
            f.write("AD5X_PLUGIN_API=\"%s\"\n" % api)
    dj = repo.device_json()
    if dj:
        install(dj, "/etc/kiln/device.json")


def ensure_user(name="klipper"):
    if subprocess.run(["id", name], capture_output=True).returncode != 0:
        subprocess.run(["useradd", "-r", "-M", "-d", "/home/" + name, "-s", "/bin/sh", name],
                       capture_output=True)

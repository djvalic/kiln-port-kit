"""Emulator layers 1-3 running together (kiln-dev sim up).

Layer 1, live: Klipper (klipper.mk's commit, Kiln's patches and extras) on
  the AD5X config laid out as after the first boot, its MCUs in Klipper's
  file output mode (commands go to a file, nothing answers: temperatures
  stay 0, endstops trigger at once, heater waits pass), G-code from a pty
  and from Moonraker over the API socket. Kiln's fake IFS and weighing board
  (tools/fake_ifs.py, tools/pty_logger.py) on ptys at /dev/ttyS4 and
  /dev/ttyS7, the toolhead sensor following the fake IFS (klippy_run.py).
Layer 2: Moonraker at moonraker.mk's commit with Kiln's patches, kiln_os and
  kiln_lanes from the checkout, the image's moonraker.conf and
  moonraker-updates.conf (top file as S62moonraker writes it), run as user
  klipper; Fluidd and Mainsail (pinned zips, checksums, Kiln's web-trim.py)
  set up by the checkout's S61ad5x-web; nginx with Kiln's nginx.conf; the
  checkout's own root agent (S68ad5x-update-agent, a round a second as its
  "once" mode) with shims for what would touch the hardware: boot flag,
  kernel, memory switch, MCU flashing, reboot, power off (they log to
  /work/sim/logs/shims.log and answer like the real ones).
Layer 3: HelixScreen built from the checkout's patched source (l3.py) on
  Xvfb (800x480), seen through x11vnc and noVNC on port 6080.

A small supervisor keeps the services up; the init-script shims the agent
calls (S61klipper, S62moonraker, S63nginx, ...) stop, start and restart them.
"""

import glob
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request

from ..kiln_repo import default_repo
from . import fetch, root

WORK = os.environ.get("KILN_DEV_WORK", "/work")
SIMD = os.path.join(WORK, "sim")
LOGS = os.path.join(SIMD, "logs")
RUN = "/run/kiln-sim"
MROOT = "/usr/lib/moonraker"
SHIM_LOG = os.path.join(LOGS, "shims.log")
HERE = os.path.dirname(os.path.abspath(__file__))


def log(msg):
    print("%s kiln-sim: %s" % (time.strftime("%T"), msg), flush=True)


def sh(cmd, **kw):
    return subprocess.run(cmd, shell=isinstance(cmd, str), **kw)


# --- layer 2 pieces -----------------------------------------------------------
def moonraker(repo):
    """Moonraker's tree at /usr/lib/moonraker (moonraker.mk's install step) and
    a venv with its Python packages"""
    tree, desc = fetch.upstream_tree(repo, "moonraker")
    root.copytree(os.path.join(tree, "moonraker"), MROOT + "/moonraker")
    with open(MROOT + "/moonraker/.version", "w") as f:
        f.write(desc + "-ad5x\n")
    for comp in ("kiln_os.py", "kiln_lanes.py"):
        root.install(repo.p("moonraker", "components", comp), MROOT + "/moonraker/components/" + comp)
    root.install(repo.p("moonraker", "moonraker.conf"), root.SHARE + "/defaults/moonraker.conf")
    root.install(repo.p("moonraker", "moonraker-updates.conf"), root.SHARE + "/moonraker-updates.conf")
    # S05ad5x-data's first-boot copy (root.printer_data ran before this file was there)
    if not os.path.isfile(root.PD + "/config/moonraker.conf"):
        shutil.copyfile(root.SHARE + "/defaults/moonraker.conf", root.PD + "/config/moonraker.conf")
    req = os.path.join(tree, "scripts", "moonraker-requirements.txt")
    venv = os.path.join(fetch.CACHE, "moonraker-venv", fetch.sha256(req)[:12])
    if not os.path.isfile(os.path.join(venv, ".kiln-dev-ok")):
        log("Moonraker's Python packages into %s (once)" % venv)
        shutil.rmtree(venv, ignore_errors=True)
        sh([sys.executable, "-m", "venv", venv], check=True)
        with open(req) as f:
            lines = [ln for ln in f if not ln.startswith("--find-links")]
        with open(os.path.join(venv, "requirements.txt"), "w") as f:
            f.writelines(lines)
        r = sh([venv + "/bin/pip", "install", "-q", "-r", venv + "/requirements.txt"],
               capture_output=True, text=True)
        if r.returncode != 0:
            raise SystemExit("pip install of Moonraker's requirements failed:\n" + r.stderr[-3000:])
        open(os.path.join(venv, ".kiln-dev-ok"), "w").close()
    return venv, desc


def web(repo):
    """Fluidd and Mainsail in /usr/share as the image has them, the
    overlay's files, then the checkout's S61ad5x-web (copies in
    /data/ad5x/web, nginx's root and service-worker map)"""
    trim = repo.p("buildroot", "board", "ad5x", "web-trim.py")
    vers = {}
    for ui in ("fluidd", "mainsail"):
        tree, ver = fetch.web_ui(repo, ui)
        root.copytree(tree, "/usr/share/" + ui)
        if os.path.isfile(trim):
            sh([sys.executable, "-I", trim, "/usr/share/" + ui], capture_output=True)
        vers[ui] = ver
    overlay = repo.p("buildroot", "board", "ad5x", "rootfs-overlay")
    for d in ("usr/share/ad5x", "etc/nginx"):
        src = os.path.join(overlay, d)
        if os.path.isdir(src):
            shutil.copytree(src, "/" + d, dirs_exist_ok=True)
    for d in ("/run/nginx", "/var/log/nginx", "/data/ad5x/nginx", "/data/ad5x/web"):
        os.makedirs(d, exist_ok=True)
    env = dict(os.environ, AD5X_LIB=lib_dir(repo))
    sh(["sh", repo.p("buildroot", "package", "ad5x-system", "init.d", "S61ad5x-web"), "start"],
       env=env, check=True)
    return vers


def lib_dir(repo):
    """/usr/lib/ad5x for the emulator: the checkout's lib/, with slot.sh
    a stand-in (no boot slots here)"""
    d = RUN + "/lib"
    if not os.path.isdir(d):
        shutil.copytree(repo.p("buildroot", "package", "ad5x-system", "lib"), d)
        with open(d + "/slot.sh", "w") as f:
            f.write("# kiln-dev emulator: no boot slots\nSLOT= OTHER=\n"
                    "read_flag() { :; }\nflag_for() { :; }\n")
    return d


SHIMS = {
    # name: what it prints (the real tool's success line), exit status
    "ad5x-update": ("staged for the recovery OS (emulator: nothing written)", 0),
    "ad5x-kernel": ("ok (emulator: no kernel change)", 0),
    "ad5x-boot-recovery": ("boot flag set to the recovery OS (emulator: nothing written)", 0),
    "ad5x-memory": ("ok (emulator: no memory switch)", 0),
    "ad5x-mcu": ("ok (emulator: no board flashed)", 0),
    "ad5x-passwd": ("ok (emulator)", 0),
    "reboot": ("", 0),
    "poweroff": ("", 0),
    "start-stop-daemon": ("", 0),
}


def shims(repo):
    """PATH shims for the agent and the init-script shims"""
    b = RUN + "/bin"
    os.makedirs(b, exist_ok=True)
    os.makedirs(LOGS, exist_ok=True)
    for name, (out, rc) in SHIMS.items():
        with open(os.path.join(b, name), "w") as f:
            f.write("#!/bin/sh\n# kiln-dev emulator shim: logs the call, does nothing real\n"
                    "echo \"$(date '+%%F %%T') %s $*\" >> %s\n%s exit %d\n" % (
                        name, SHIM_LOG, ("echo '%s'\n" % out) if out else "", rc))
        os.chmod(os.path.join(b, name), 0o755)
    # the agent's init scripts: the supervisor's services
    initd = RUN + "/init.d"
    os.makedirs(initd, exist_ok=True)
    for script, svc in (("S61klipper", "klipper"), ("S62moonraker", "moonraker"),
                        ("S63nginx", "nginx"), ("S64ad5x-camera", None),
                        ("S70helixscreen", "helixscreen")):
        with open(os.path.join(initd, script), "w") as f:
            f.write("#!/bin/sh\necho \"$(date '+%%F %%T') %s $*\" >> %s\n" % (script, SHIM_LOG))
            if svc:
                f.write("case $1 in\nstart) rm -f %s/%s.stopped ;;\n"
                        "stop) touch %s/%s.stopped; pkill -f 'kiln-sim-%s' ;;\n"
                        "restart|reload) pkill -f 'kiln-sim-%s' ;;\nesac\n" % (
                            RUN, svc, RUN, svc, svc, svc))
            f.write("exit 0\n")
        os.chmod(os.path.join(initd, script), 0o755)
    return b, initd


# --- the supervisor -----------------------------------------------------------
class Service:
    def __init__(self, name, argv, env=None, user=None, log_file=None, after=None):
        self.name, self.argv, self.env, self.user = name, argv, env, user
        self.log_file = log_file or os.path.join(LOGS, name + ".log")
        self.proc = None
        self.after = after
        self.starts = 0

    def stopped(self):
        return os.path.exists(os.path.join(RUN, self.name + ".stopped"))

    def start(self):
        argv = list(self.argv)
        if self.user:
            argv = ["runuser", "-u", self.user, "--"] + argv
        # the process title carries "kiln-sim-NAME" for the init shims' pkill
        env = dict(os.environ, **(self.env or {}))
        env["KILN_SIM_SERVICE"] = "kiln-sim-" + self.name
        out = open(self.log_file, "a")
        self.proc = subprocess.Popen(["bash", "-c", 'exec -a "kiln-sim-%s" "$@"' % self.name,
                                      "kiln-sim-" + self.name] + argv,
                                     env=env, stdout=out, stderr=subprocess.STDOUT,
                                     start_new_session=True)
        self.starts += 1
        if self.after:
            self.after()

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def stop(self):
        if self.alive():
            os.killpg(self.proc.pid, signal.SIGTERM)
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                os.killpg(self.proc.pid, signal.SIGKILL)


def klipper_service(repo):
    """Layer 1 live: klippy, file-output MCUs, pty G-code input, API socket"""
    from .l1 import head_sensor, start_fake_boards
    os.makedirs(RUN + "/l1", exist_ok=True)
    fakes = start_fake_boards(repo, RUN + "/l1")
    dicts = repo.mcu_dicts()
    argv = [sys.executable, os.path.join(HERE, "klippy_run.py"), root.KROOT + "/klippy",
            root.PD + "/config/printer.cfg", "-I", "/tmp/printer",
            "-a", root.PD + "/comms/klippy.sock", "-l", root.PD + "/logs/klippy.log",
            "-o", RUN + "/l1/out.serial", "-d", dicts["mcu"]]
    for n, p in dicts.items():
        if n != "mcu":
            argv += ["-d", "%s=%s" % (n, p)]
    env = {}
    head = head_sensor(repo)
    if head:
        env = {"KILN_SIM_HEAD_ADC": head, "KILN_SIM_IFS_STATE": RUN + "/l1/ifs-state.json"}

    def before():
        root.plugins_active()
    s = Service("klipper", argv, env=env)
    s.fakes = fakes
    s.before = before
    return s


def up(args):
    root.require_container()
    repo = default_repo()
    layers = {int(x) for x in str(args.layers).split(",") if x.strip()}
    os.makedirs(LOGS, exist_ok=True)
    os.makedirs(RUN, exist_ok=True)
    for f in glob.glob(LOGS + "/*.log"):
        os.unlink(f)
    t0 = time.time()
    log("laying out the printer's files from %s" % os.environ.get("KILN_DEV_HOST_KILN", repo.path))
    root.ensure_user("klipper")
    kdesc = root.klipper(repo)
    root.printer_data(repo)
    root.system_files(repo)
    services = []
    if not args.no_klipper:
        services.append(klipper_service(repo))
    status = {"klipper": None if args.no_klipper else kdesc + "-ad5x"}
    if 2 in layers:
        venv, mdesc = moonraker(repo)
        status["moonraker"] = mdesc + "-ad5x"
        status.update(web(repo))
        bindir, initd = shims(repo)
        libd = lib_dir(repo)
        agent = repo.p("buildroot", "package", "ad5x-system", "init.d", "S68ad5x-update-agent")
        aenv = {"AD5X_LIB": libd, "AD5X_INITD": initd,
                "PATH": "%s:%s:%s" % (bindir, repo.p("buildroot", "package", "ad5x-system", "bin"),
                                      os.environ.get("PATH", "/usr/bin:/bin"))}
        sh(["sh", agent, "start"], env=dict(os.environ, **aenv), capture_output=True)
        # The top config as S62moonraker writes it, the plugins' part included
        PL = root.PD + "/config/moonraker-plugins.conf"
        sh([sys.executable, root.KROOT + "/klippy/extras/ad5x_plugins.py", "moonraker",
            root.PD + "/config/plugins.cfg", PL], capture_output=True)
        os.makedirs("/run/moonraker", exist_ok=True)
        with open("/run/moonraker/moonraker.conf", "w") as f:
            f.write("# kiln-dev emulator, as S62moonraker writes it\n")
            f.write("[include %s/moonraker-updates.conf]\n" % root.SHARE)
            f.write("[include %s/config/moonraker.conf]\n" % root.PD)
            if os.path.isfile(PL):
                f.write("[include %s]\n" % PL)
        sh(["chown", "-R", "klipper:klipper", root.PD, "/data/ad5x/web", "/run/moonraker",
            "/data/ad5x/kiln-update"], capture_output=True)
        mtmp = "/data/ad5x/moonraker-tmp"
        os.makedirs(mtmp, exist_ok=True)
        sh(["chown", "klipper:klipper", mtmp])
        services.append(Service("moonraker", [venv + "/bin/python", MROOT + "/moonraker/moonraker.py",
                                              "-d", root.PD, "-c", "/run/moonraker/moonraker.conf"],
                                env={"HOME": "/home/klipper", "TMPDIR": mtmp,
                                     "DBUS_SYSTEM_BUS_ADDRESS":
                                     "unix:path=/run/ad5x-no-bus-for-moonraker"},
                                user="klipper"))
        services.append(Service("nginx", ["nginx", "-g", "daemon off;"]))
        services.append(Service("agent", ["sh", "-c", "while :; do sh %s once; sleep 1; done" % agent],
                                env=aenv))
    if 3 in layers:
        from . import l3
        services += l3.services(repo, helix_mock=args.helix_mock)
        status["helixscreen"] = repo.mk_var("helixscreen", "HELIXSCREEN_VERSION")
    with open(os.path.join(SIMD, "status.json"), "w") as f:
        json.dump(status, f, indent=1)
    for s in services:
        if hasattr(s, "before"):
            s.before()
        s.start()
    log("up in %ds: %s" % (time.time() - t0, ", ".join(
        "%s %s" % (k, v) for k, v in status.items() if v)))
    log("logs in %s; web UI on port 80, Moonraker 7125, screen (noVNC) 6080" % LOGS)
    stop = []
    signal.signal(signal.SIGTERM, lambda *a: stop.append(1))
    signal.signal(signal.SIGINT, lambda *a: stop.append(1))
    sock = root.PD + "/comms/klippy.sock"
    while not stop:
        # klippy runs as root here (the fake boards' ptys are root's); on the
        # printer it is user klipper, as Moonraker is: let Moonraker in
        try:
            if os.stat(sock).st_mode & 0o777 != 0o777:
                os.chmod(sock, 0o777)
        except OSError:
            pass
        for s in services:
            if not s.alive() and not s.stopped():
                if s.starts:
                    log("%s ended (exit %s); starting it again" % (
                        s.name, s.proc.returncode if s.proc else "?"))
                    time.sleep(1)
                if hasattr(s, "before"):
                    s.before()
                s.start()
        time.sleep(1)
    for s in reversed(services):
        s.stop()
        for p in getattr(s, "fakes", []):
            p.kill()
    return 0


# --- smoke checks ---------------------------------------------------------------
def http(method, path, port=80, timeout=30):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")
    except OSError as e:
        return None, str(e)


def check(args):
    """What should answer in a running emulator, with the evidence"""
    fails = 0

    def res(ok, what, detail=""):
        nonlocal fails
        fails += 0 if ok else 1
        print("  %s %s%s" % ("ok  " if ok else "FAIL", what, (": " + detail) if detail else ""))
    print("layer 2 (web, Moonraker, kiln_os):")
    for _ in range(60):
        code, body = http("GET", "/server/info")
        if code == 200 and '"klippy_state": "ready"' in body.replace('":"', '": "'):
            break
        time.sleep(2)
    code, body = http("GET", "/")
    res(code == 200 and "<title>" in body, "GET / (port 80)", "%s, %s" % (
        code, body.split("<title>")[1].split("</title>")[0] if "<title>" in body else body[:80]))
    code, body = http("GET", "/server/info")
    info = json.loads(body).get("result", {}) if code == 200 else {}
    res(code == 200, "Moonraker /server/info", "klippy_state %s, components %d, failed %s" % (
        info.get("klippy_state"), len(info.get("components", [])),
        info.get("failed_components")))
    res("kiln_os" in info.get("components", []), "kiln_os loaded")
    res("kiln_lanes" in info.get("components", []), "kiln_lanes loaded")
    code, body = http("GET", "/machine/kiln_os/info")
    ki = json.loads(body).get("result", {}) if code == 200 else {}
    res(code == 200, "GET /machine/kiln_os/info", json.dumps(ki)[:300])
    code, body = http("GET", "/machine/update/status")
    us = json.loads(body).get("result", {}).get("version_info", {}) if code == 200 else {}
    res(any(k in us for k in ("Kiln OS", "kiln_os")), "update manager has Kiln OS",
        json.dumps({k: {x: v.get(x) for x in ("version", "remote_version", "channel")
                        if isinstance(v, dict)} for k, v in us.items()})[:400])
    code, body = http("GET", "/printer/objects/query?toolhead&print_stats&ifs")
    res(code == 200, "Klipper objects through Moonraker", body[:200].replace("\n", " "))
    code, body = http("POST", "/printer/gcode/script?script=G28")
    res(code == 200, "G28 through Moonraker", body[:120])
    code, body = http("POST", "/machine/kiln_os/webui?name=mainsail", timeout=60)
    res(code == 200, "switch to Mainsail through the root agent", body[:160])
    time.sleep(2)
    code, page = http("GET", "/")
    res("mainsail" in page.lower(), "port 80 now serves Mainsail")
    code, body = http("POST", "/machine/kiln_os/webui?name=fluidd", timeout=60)
    time.sleep(2)
    code, page = http("GET", "/")
    res("fluidd" in page.lower(), "back to Fluidd", body[:120])
    if os.path.isfile(SHIM_LOG):
        print("  shim calls so far: %d (%s)" % (sum(1 for _ in open(SHIM_LOG)), SHIM_LOG))
    print("layer 3 (HelixScreen):")
    try:
        st = json.load(open(os.path.join(SIMD, "status.json")))
    except (OSError, ValueError):
        st = {}
    if not st.get("helixscreen"):
        print("  (not started: sim up --layers 1,2,3)")
    else:
        alive = sh(["pgrep", "-f", "kiln-sim-helixscreen"], capture_output=True).returncode == 0
        res(alive, "helix-screen running")
        from . import l3
        rc = l3.shot(os.path.join(SIMD, "check-screen.png"))
        res(rc == 0, "screenshot", os.path.join(SIMD, "check-screen.png"))
    print("%d failed" % fails)
    return 1 if fails else 0

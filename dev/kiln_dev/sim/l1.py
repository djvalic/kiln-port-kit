"""Emulator layer 1: a G-code file through Kiln's macros or real Klipper.

macro  Kiln's own macro simulator (tools/test_print_start.py's Sim: jinja2,
       no Klipper): PRINT_START, the start helpers, the prime line, the Z
       paths, zmod-compat's START_PRINT/END_PRINT, ad5x_config.py's
       one-mesh/one-line guard. Fast (a few seconds). Shows the start's
       step texts, heater targets, moves, extrusion, refusals (a macro's
       action_raise_error) and lines it could not run.
batch  Real Klipper (klipper.mk's commit, Kiln's host patches, Kiln's
       extras) on the printer's config laid out as after the first boot
       (printer.cfg -> ad5x.cfg, unit.cfg, local.cfg, macros/, the default
       plugins), in Klipper's batch mode against the MCU data dictionaries
       of the boards' flashed firmware (klipper/mcu-dicts), as
       tools/test_image.sh does with the image. Klipper checks the config,
       runs every command and macro, and writes what it would send to each
       MCU; that stream is decoded (Klipper's parsedump.py) into steps per
       stepper and homing moves. Heater waits pass at once in this mode.
"""

import collections
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

from ..kiln_repo import default_repo
from . import root

KLIPPY = root.KROOT + "/klippy"


# --- macro mode -------------------------------------------------------------
def gcode_lines(path, max_lines=0):
    with open(path, errors="replace") as f:
        for n, raw in enumerate(f, 1):
            if max_lines and n > max_lines:
                break
            line = raw.split(";", 1)[0].strip()
            if line:
                yield n, line


def macro_mode(repo, path, max_lines=0):
    tools = repo.p("tools")
    if not os.path.isfile(os.path.join(tools, "test_print_start.py")):
        return {"mode": "macro", "error": "the checkout has no tools/test_print_start.py"}
    sys.path.insert(0, tools)
    sys.dont_write_bytecode = True
    try:
        import test_print_start as tps
    except Exception as e:  # noqa: BLE001 - the checkout's file, any error
        return {"mode": "macro", "error": "tools/test_print_start.py doesn't load: %r" % e}
    for need in ("Sim", "printer_state", "CALLED", "load_section"):
        if not hasattr(tps, need):
            return {"mode": "macro", "error": "tools/test_print_start.py has no %s "
                    "(another version of Kiln's macro simulator)" % need}
    printer = tps.printer_state(printing=True)
    defs = {}
    # zmod-compat's start and end (the names slicer profiles for zMod call)
    zmod = getattr(tps, "ZMOD", None)
    for name in ("START_PRINT", "END_PRINT"):
        try:
            if zmod and tps.load_section(zmod, "gcode_macro " + name):
                defs[name] = zmod
        except AssertionError:
            pass
    sim = tps.Sim(printer, defs=defs)
    called = collections.Counter()
    orig_call = sim.call

    def call(p, name, params):
        called[name] += 1
        return orig_call(p, name, params)
    sim.call = call
    refusals, errors, n_lines = [], [], 0
    t = time.time()
    for n, line in gcode_lines(path, max_lines):
        n_lines += 1
        try:
            sim.line(line)
        except tps.ActionError as e:
            refusals.append({"line": n, "gcode": line[:80], "message": str(e)})
        except Exception as e:  # noqa: BLE001 - report and go on
            if len(errors) < 50:
                errors.append({"line": n, "gcode": line[:80], "error": "%s: %s" % (
                    type(e).__name__, str(e)[:200])})
    zs = [m[2][2] for m in sim.moves]
    passed = collections.Counter()
    known = set(sim.defs) | {"PRINT_START", "BED_SOAK_WAIT", "SET_GCODE_VARIABLE",
                             "SAVE_VARIABLE", "SET_KINEMATIC_POSITION", "_PRINT_STATUS"}
    for _, line in gcode_lines(path, max_lines):
        w = line.split()[0].upper()
        if not re.match(r"^[GM]\d+$", w) and w not in known:
            passed[w] += 1
    return {
        "mode": "macro",
        "lines": n_lines,
        "seconds": round(time.time() - t, 1),
        "steps": sim.msgs,
        "macros_run": dict(called),
        "heaters": [{"heater": h, "target": v} for _, h, v in sim.temps][:20],
        "moves": len(sim.moves),
        "z_max": max(zs) if zs else None,
        "extruded_mm": round(sim.e_total, 1),
        "meshes": sim.meshes,
        "skipped": [{"command": c, "why": w} for c, w in sim.skipped],
        "refusals": refusals,
        "errors": errors,
        "not_simulated": dict(passed.most_common(15)),
    }


# --- batch mode -------------------------------------------------------------
def parse_dicts(repo, specs):
    """-d [MCU=]FILE (paths relative to the checkout) or the flashed ones"""
    if not specs:
        return repo.mcu_dicts()
    out = {}
    for s in specs:
        name, sep, path = s.partition("=")
        if not sep:
            name, path = "mcu", s
        if not os.path.isabs(path):
            path = repo.p(path)
        out[name] = path
    return out


def norm_pin(pin):
    pin = pin.strip().lstrip("^~!").strip()
    return pin.split(":", 1)[1] if ":" in pin else pin


def merged_config(log_text):
    """{section: {option: value}} of the config Klipper logged"""
    m = re.search(r"===== Config file =====\n(.*?)\n=======================", log_text, re.S)
    if not m:
        return {}
    cfg, sec = {}, None
    for line in m.group(1).splitlines():
        s = re.match(r"^\[(.+)\]\s*$", line)
        if s:
            sec = cfg.setdefault(s.group(1), {})
            continue
        o = re.match(r"^([A-Za-z_][\w]*)\s*[:=]\s*(.*)$", line)
        if o and sec is not None:
            sec[o.group(1)] = o.group(2)
    return cfg


def decode(dict_path, serial):
    """Klipper's parsedump.py: the commands sent to one MCU"""
    r = subprocess.run([sys.executable, KLIPPY + "/parsedump.py", dict_path, serial],
                       capture_output=True, text=True)
    return r.stdout.splitlines()


def stream_summary(lines, cfg, mcu):
    """Steps per stepper, homing, config commands of one MCU's stream"""
    pin_name = {}
    for sec, opts in cfg.items():
        if "step_pin" in opts:
            p = opts["step_pin"]
            on = p.split(":", 1)[0].strip().lstrip("^~!") if ":" in p else "mcu"
            if on == mcu:
                pin_name[norm_pin(p)] = sec
    oid_name, steps, homes = {}, collections.Counter(), 0
    cmds = collections.Counter()
    for line in lines:
        w = line.split()
        if not w:
            continue
        cmds[w[0]] += 1
        kv = dict(x.split("=", 1) for x in w[1:] if "=" in x)
        if w[0] == "config_stepper":
            oid_name[kv.get("oid")] = pin_name.get(kv.get("step_pin"), "oid %s" % kv.get("oid"))
        elif w[0] == "queue_step":
            steps[kv.get("oid")] += int(kv.get("count", 0))
        elif w[0] == "endstop_home":
            homes += 1 if kv.get("sample_count", "0") != "0" else 0
    return {
        "commands": sum(cmds.values()),
        "steps": {oid_name.get(o, "oid %s" % o): n for o, n in steps.items()},
        "homing_moves": homes,
        "kinds": dict(cmds.most_common(8)),
    }


def head_sensor(repo):
    """head_sensor of [ifs] in the checkout's ifs.cfg"""
    try:
        for line in open(repo.p("klipper", "ifs.cfg")):
            m = re.match(r"^head_sensor:\s*(.+?)\s*$", line)
            if m:
                return m.group(1)
    except OSError:
        pass
    return None


def start_fake_boards(repo, work):
    """Kiln's own fake IFS (tools/fake_ifs.py) and weighing board
    (tools/pty_logger.py with the replies tools/test_wizard.sh uses) on
    ptys at the AD5X's ports (/dev/ttyS4, /dev/ttyS7: the container's own
    /dev). The MCUs themselves are Klipper's file output."""
    procs = []
    tools = repo.p("tools")
    spec = []
    if os.path.isfile(os.path.join(tools, "fake_ifs.py")):
        spec.append(("/dev/ttyS4", [os.path.join(tools, "fake_ifs.py"), "--link", "/dev/ttyS4",
                                    "--physics", os.path.join(work, "ifs-state.json")]))
    if os.path.isfile(os.path.join(tools, "pty_logger.py")):
        spec.append(("/dev/ttyS7", [os.path.join(tools, "pty_logger.py"), "--link", "/dev/ttyS7",
                                    "--log", os.path.join(work, "weight.log"),
                                    "--reply", "H1=>command H1 ok. tare done",
                                    "--reply", "H7=>command H7 ok. 8594644 0 g"]))
    for link, cmd in spec:
        try:
            os.unlink(link)
        except OSError:
            pass
        out = open(os.path.join(work, os.path.basename(link) + ".out"), "w")
        procs.append(subprocess.Popen([sys.executable] + cmd, stdout=out, stderr=subprocess.STDOUT))
    for _ in range(50):
        if all(os.path.exists(link) for link, _ in spec):
            break
        time.sleep(.1)
    return procs


def batch_mode(repo, path, cfg_path=None, dict_specs=(), extras=(), max_lines=0,
               keep=None, timeout=1800, fake_boards=True, no_soak=False):
    root.require_container()
    desc = root.klipper(repo)
    for d in extras:
        d = d if os.path.isabs(d) else repo.p(d)
        for py in sorted(os.listdir(d)):
            if py.endswith(".py"):
                shutil.copyfile(os.path.join(d, py), os.path.join(KLIPPY, "extras", py))
    if cfg_path:
        cfg = cfg_path if os.path.isabs(cfg_path) else repo.p(cfg_path)
        layout = "the file as it is"
    else:
        root.printer_data(repo)
        cfg = root.PD + "/config/printer.cfg"
        layout = "the AD5X's printer.cfg after the first boot (defaults, macros/, plugins)"
        if no_soak:
            with open(root.PD + "/config/local.cfg", "a") as f:
                f.write("\n# kiln-dev sim l1 --no-soak\n[gcode_macro PRINT_START]\n"
                        "variable_soak_max: 0\n")
            layout += ", no heat soak (--no-soak)"
    dicts = parse_dicts(repo, dict_specs)
    if "mcu" not in dicts:
        return {"mode": "batch", "error": "no main MCU dictionary (klipper/mcu-dicts/FLASHED or -d)"}
    work = keep or tempfile.mkdtemp(prefix="kiln-l1-", dir="/tmp")
    os.makedirs(work, exist_ok=True)
    inp = os.path.join(work, "in.gcode")
    with open(inp, "w") as f:
        for _, line in gcode_lines(path, max_lines):
            f.write(line + "\n")
        f.write("GET_POSITION\n")
    fakes = start_fake_boards(repo, work) if fake_boards and not cfg_path else []
    args = [sys.executable, os.path.join(os.path.dirname(__file__), "klippy_run.py"), KLIPPY,
            cfg, "-i", inp, "-o",
            os.path.join(work, "out.serial"), "-l", os.path.join(work, "klippy.log"),
            "-d", dicts["mcu"]]
    for name, p in dicts.items():
        if name != "mcu":
            args += ["-d", "%s=%s" % (name, p)]
    env = dict(os.environ)
    head = head_sensor(repo)
    if fakes and head:
        env.update(KILN_SIM_HEAD_ADC=head, KILN_SIM_IFS_STATE=os.path.join(work, "ifs-state.json"))
    t = time.time()
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=env)
        rc, out = r.returncode, r.stdout + r.stderr
    except subprocess.TimeoutExpired as e:
        rc, out = "timeout", (e.stdout or b"").decode(errors="replace") if isinstance(
            e.stdout, bytes) else (e.stdout or "")
    for p in fakes:
        p.kill()
    with open(os.path.join(work, "stdout.txt"), "w") as f:
        f.write(out)
    log = open(os.path.join(work, "klippy.log"), errors="replace").read() \
        if os.path.isfile(os.path.join(work, "klippy.log")) else ""
    rep = {"mode": "batch", "klipper": desc + "-ad5x", "config": layout,
           "config_file": cfg if cfg_path else "printer.cfg", "exit": rc,
           "seconds": round(time.time() - t, 1),
           "dicts": {k: os.path.relpath(v, repo.path) if v.startswith(repo.path) else v
                     for k, v in dicts.items()}}
    rep["mcus"] = list(dict.fromkeys(
        (n, c, v.split(" / ")[0].strip()) for n, c, v in
        re.findall(r"Loaded MCU '([^']+)' (\d+) commands \((.*)\)", log)))
    cerr = re.findall(r"(?m)^(?:Config error|Error loading template|Error in config).*$", log)
    cerr += [line for line in out.splitlines() if "Config error" in line]
    rep["config_ok"] = bool(rep["mcus"]) and not cerr
    rep["config_errors"] = sorted(set(cerr))[:10]
    rep["responses"] = re.findall(r"kiln-dev response: (.*)", log)
    errs = [r for r in rep["responses"] if r.startswith("!!")]
    for line in (log + "\n" + out).splitlines():
        if re.match(r"^(Internal error|Traceback|Unhandled exception)", line.strip()):
            errs.append(line.strip())
    rep["errors"] = list(dict.fromkeys(errs))[:30]
    rep["stopped_by"] = errs[-1] if errs and rep["exit"] != 0 else None
    rep["unknown_commands"] = sorted(set(re.findall(r'Unknown command:"([^"]+)"', log + out)))
    rep["g28"] = sum(1 for _, g in gcode_lines(inp) if g.split()[0].upper() == "G28")
    pos = re.findall(r"toolhead: (X:[^\n]*)", log + out)
    rep["final_position"] = pos[-1].strip() if pos else None
    rep["shutdown"] = re.findall(r"(?m)^(?:Transition to shutdown state|MCU '[^']+' shutdown).*$",
                                 log)[:3]
    done = re.findall(r"(?m)^Exiting \((.*)\)", log)
    rep["exit_reason"] = done[-1] if done else None
    cfgmap = merged_config(log)
    streams = {}
    for name, dpath in dicts.items():
        serial = os.path.join(work, "out.serial" + ("" if name == "mcu" else "-" + name))
        if os.path.isfile(serial) and os.path.getsize(serial):
            lines = decode(dpath, serial)
            with open(serial + ".decoded", "w") as f:
                f.write("\n".join(lines) + "\n")
            streams[name] = stream_summary(lines, cfgmap, name)
    rep["streams"] = streams
    rep["files"] = work if keep else None
    if not keep:
        shutil.rmtree(work, ignore_errors=True)
    return rep


# --- report -----------------------------------------------------------------
def print_macro(r):
    print("== macro mode (Kiln's macro simulator, no Klipper)")
    if r.get("error"):
        print("   not run: " + r["error"])
        return
    print("   %d lines in %ss, %d moves, Z up to %s, %s mm filament" % (
        r["lines"], r["seconds"], r["moves"], r["z_max"], r["extruded_mm"]))
    if r["steps"]:
        print("   start steps (what the screen shows):")
        for s in r["steps"]:
            print("     - " + s)
    if r["macros_run"]:
        print("   macros run: " + ", ".join("%s x%d" % kv if kv[1] > 1 else kv[0]
                                          for kv in r["macros_run"].items()))
    if r["heaters"]:
        print("   heater targets: " + ", ".join("%s %g" % (h["heater"], h["target"])
                                              for h in r["heaters"][:8]))
    print("   bed meshes: %d" % r["meshes"])
    for s in r["skipped"]:
        print("   skipped %s: %s" % (s["command"], s["why"]))
    for x in r["refusals"]:
        print("   REFUSED at line %d (%s): %s" % (x["line"], x["gcode"], x["message"]))
    for x in r["errors"][:10]:
        print("   could not simulate line %d (%s): %s" % (x["line"], x["gcode"], x["error"]))
    if r["not_simulated"]:
        print("   passed over (not Kiln start/end macros; batch mode runs them): " +
              ", ".join("%s x%d" % kv for kv in r["not_simulated"].items()))


def print_batch(r):
    print("== batch mode (Klipper %s, real host code, MCUs as file output)" % r.get("klipper", "?"))
    if r.get("error"):
        print("   not run: " + r["error"])
        return
    print("   config: %s" % r["config"])
    print("   MCUs: " + (", ".join("%s (%s commands, firmware %s)" % m for m in r["mcus"])
                         or "none loaded"))
    print("   config %s" % ("OK" if r["config_ok"] else "FAILED"))
    for e in r["config_errors"]:
        print("     " + e)
    ok = r["exit"] == 0
    print("   klippy %s after %ss (exit %s%s)" % (
        "ran the whole file" if ok else "STOPPED", r["seconds"], r["exit"],
        ", " + r["exit_reason"] if r.get("exit_reason") else ""))
    if r.get("stopped_by"):
        print("   stopped by: " + r["stopped_by"][:200])
    for name, s in r["streams"].items():
        moved = ", ".join("%s %d" % kv for kv in sorted(s["steps"].items())) or "none"
        print("   to %s: %d commands, %d homing moves; steps: %s" % (
            name, s["commands"], s["homing_moves"], moved))
    if r["final_position"]:
        print("   end position: " + r["final_position"])
    if r["unknown_commands"]:
        print("   unknown commands: " + ", ".join(r["unknown_commands"]))
    others = [e for e in r["errors"] if e != r.get("stopped_by") and "Unknown command" not in e]
    if others:
        print("   errors and refusals:")
        for e in others[:15]:
            print("     " + e[:160])
    for s in r["shutdown"]:
        print("   " + s[:160])
    info = [x for x in r["responses"] if x.startswith("//") and x.strip("/ ")]
    if info:
        print("   last messages:")
        for x in info[-6:]:
            print("     " + x[:160])
    if r.get("files"):
        print("   files: %s (klippy.log, out.serial*, *.decoded)" % r["files"])


def main(args):
    repo = default_repo()
    if not os.path.isfile(args.gcode):
        print("kiln-dev sim l1: no file %s" % args.gcode, file=sys.stderr)
        return 2
    reps = []
    print("G-code: %s%s" % (os.path.basename(args.gcode),
                            " (first %d lines)" % args.max_lines if args.max_lines else ""))
    if args.mode in ("macro", "both"):
        r = macro_mode(repo, args.gcode, args.max_lines)
        reps.append(r)
        if not args.json:
            print_macro(r)
    if args.mode in ("batch", "both"):
        keep = args.keep
        if keep and not os.path.isabs(keep):
            keep = os.path.join("/work", keep)
        r = batch_mode(repo, args.gcode, args.config, args.dict, args.extras, args.max_lines, keep,
                       no_soak=args.no_soak)
        reps.append(r)
        if not args.json:
            print_batch(r)
    if args.json:
        print(json.dumps(reps, indent=2, default=str))
    bad = any(r.get("error") for r in reps) or any(
        r["mode"] == "batch" and not r.get("config_ok") for r in reps if not r.get("error"))
    return 1 if bad else 0

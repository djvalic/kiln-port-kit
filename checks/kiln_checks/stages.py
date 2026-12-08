"""The porting stages and their checks.

Each stage function takes a Context and returns a list of Result. A check
is PASS, FAIL or SKIP with a one-line reason. Nothing here writes to the
printer: SSH commands are reads (transport.assert_read_only), Moonraker is
only asked with GET.
"""

import io
import json
import re
import tarfile
from dataclasses import dataclass

from .transport import HttpError, SshError

PASS, FAIL, SKIP = "PASS", "FAIL", "SKIP"
STAGES = ["survey", "kernel", "klipper", "screen", "updates", "plugins"]

DEFAULT_UI_PROCESS = "helix-screen"
DEFAULT_AGENTS = ["S68ad5x-update-agent", "kiln-agent"]
DEFAULT_PLUGIN_OBJECT = "ad5x_plugins"
SURVEY_KEYS = {"soc": dict, "memory_kb": (int, float), "storage": list, "kernel": dict,
               "serial_ports": list, "display": dict, "klipper": dict}


@dataclass
class Result:
    stage: str
    name: str
    status: str
    reason: str

    def as_dict(self):
        return {"stage": self.stage, "name": self.name, "status": self.status,
                "reason": self.reason}


class Context:
    """What the checks share: the transports, the profile, cached answers."""

    def __init__(self, ssh=None, http=None, profile=None, survey_path=None, offline=False):
        self.ssh, self.http = ssh, http
        self.profile = profile or {}
        self.has_profile = bool(profile)
        self.survey_path = survey_path
        self.offline = offline
        self._ssh_cache, self._http_cache = {}, {}
        self.ssh_error = None

    # -- profile helpers
    def p(self, *keys, default=None):
        d = self.profile
        for k in keys:
            if not isinstance(d, dict) or k not in d:
                return default
            d = d[k]
        return d

    # -- SSH
    def sh(self, cmd):
        """stdout of a read-only command, or None when SSH is down or the
        command failed. The first SSH failure is kept in ssh_error."""
        if self.ssh is None:
            self.ssh_error = self.ssh_error or "no SSH host given"
            return None
        if self.ssh_error and cmd not in self._ssh_cache:
            return None
        if cmd not in self._ssh_cache:
            try:
                rc, out = self.ssh.run(cmd)
                self._ssh_cache[cmd] = out if rc == 0 else None
            except SshError as e:
                self.ssh_error = str(e)
                self._ssh_cache[cmd] = None
        return self._ssh_cache[cmd]

    # -- Moonraker
    def get(self, path, params=None):
        """(result, None) or (None, error text)."""
        key = (path, tuple(params or ()))
        if key not in self._http_cache:
            if self.http is None:
                self._http_cache[key] = (None, "no Moonraker host given")
            else:
                try:
                    self._http_cache[key] = (self.http.get(path, params), None)
                except HttpError as e:
                    self._http_cache[key] = (None, str(e))
        return self._http_cache[key]

    def get_url(self, url):
        try:
            return self.http.get_url(url), None
        except HttpError as e:
            return None, str(e)

    # -- shared facts
    def partitions(self):
        """{PARTNAME: /dev/NAME} from sysfs uevents."""
        out = self.sh("grep -H '' /sys/class/block/*/uevent 2>/dev/null")
        if out is None:
            return None
        devs = {}
        for line in out.splitlines():
            path, _, kv = line.partition(":")
            k, _, v = kv.partition("=")
            devs.setdefault(path, {})[k] = v
        return {d["PARTNAME"]: "/dev/" + d.get("DEVNAME", "?") for d in devs.values()
                if d.get("PARTNAME")}

    def cmdline(self):
        out = self.sh("cat /proc/cmdline")
        return out.strip() if out is not None else None

    def processes(self):
        out = self.sh("ps w 2>/dev/null || ps")
        return out if out is not None else None

    def objects(self):
        res, err = self.get("/printer/objects/list")
        if err:
            return None, err
        return res.get("objects", []) if isinstance(res, dict) else [], None


def _profile_parts(ctx):
    return [x for x in ctx.p("storage", "partitions", default=[]) or [] if isinstance(x, dict)]


def _label(part):
    return part.get("label") or part.get("name")


def _no_ssh(ctx):
    return f"no SSH ({ctx.ssh_error})"


def _version_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v))[:3])


# --------------------------------------------------------------- survey

def read_survey(path):
    if tarfile.is_tarfile(path):
        with tarfile.open(path, "r:*") as tf:
            ms = [m for m in tf.getmembers() if m.isfile()
                  and m.name.rsplit("/", 1)[-1] == "survey.json"]
            if not ms:
                raise ValueError("no survey.json in the archive")
            ms.sort(key=lambda m: m.name.count("/"))
            if ms[0].size > 32 << 20:
                raise ValueError("survey.json is too large")
            data = tf.extractfile(ms[0]).read()
    else:
        with open(path, "rb") as f:
            data = f.read(32 << 20)
    return json.load(io.BytesIO(data))


def stage_survey(ctx):
    r = []
    if not ctx.survey_path:
        return [Result("survey", "survey.file", SKIP, "no --survey FILE given")]
    try:
        s = read_survey(ctx.survey_path)
    except FileNotFoundError:
        return [Result("survey", "survey.file", FAIL, f"{ctx.survey_path}: not found")]
    except (OSError, ValueError, tarfile.TarError) as e:
        return [Result("survey", "survey.file", FAIL, f"{ctx.survey_path}: {e}")]
    if not isinstance(s, dict):
        return [Result("survey", "survey.file", FAIL, "survey.json is not a JSON object")]
    r.append(Result("survey", "survey.file", PASS, f"{ctx.survey_path} read"))
    problems = []
    if s.get("schema", 1) != 1:
        problems.append(f"schema {s.get('schema')!r} (expected 1)")
    for k, t in SURVEY_KEYS.items():
        if k not in s:
            problems.append(f"missing {k}")
        elif not isinstance(s[k], t) or isinstance(s[k], bool):
            problems.append(f"{k} has the wrong type")
    r.append(Result("survey", "survey.schema", FAIL if problems else PASS,
                    "; ".join(problems) if problems else "schema 1, all main keys present"))
    if not ctx.has_profile:
        r.append(Result("survey", "survey.profile", SKIP, "no --profile to compare with"))
        return r
    diffs = []
    want_soc = str(ctx.p("soc", "name", default="")).lower()
    soc = s.get("soc") if isinstance(s.get("soc"), dict) else {}
    # The survey's model string is often generic ("xburst2-based"); the
    # device tree compatible list ("ingenic,x2600") names the SoC. Match
    # the profile's SoC name word by word against all of them.
    compat = soc.get("compatible") if isinstance(soc.get("compatible"), list) else []
    got_parts = [str(x) for x in [soc.get("model"), soc.get("cpu_model")] + compat if x]
    got_soc = " ".join(got_parts).lower().replace(",", " ")
    words = [w for w in want_soc.replace(",", " ").split() if w]
    if words and got_soc and not all(w in got_soc for w in words):
        diffs.append(f"SoC {', '.join(got_parts)!r} vs profile {want_soc!r}")
    labels = set()
    for dev in s.get("storage") or []:
        if isinstance(dev, dict):
            for p in dev.get("partitions") or []:
                if isinstance(p, dict) and (p.get("label") or p.get("name")):
                    labels.add(p.get("label") or p.get("name"))
    want = [_label(x) for x in _profile_parts(ctx) if _label(x)]
    missing = [x for x in want if x not in labels]
    if labels and missing:
        diffs.append("partitions not in the survey: " + ", ".join(missing))
    r.append(Result("survey", "survey.profile", FAIL if diffs else PASS,
                    "; ".join(diffs) if diffs else
                    f"SoC and {len(want)} partition labels match the profile"))
    return r


# --------------------------------------------------------------- kernel

def _kernels(ctx):
    ks = []
    main = ctx.p("boot", "kernel", default={}) or {}
    if main:
        ks.append(("default", main))
    for k in ctx.p("boot", "extra_kernels", default=[]) or []:
        if isinstance(k, dict):
            ks.append((k.get("name", "extra"), k))
    return ks


def stage_kernel(ctx):
    S = "kernel"
    r = []
    rel = ctx.sh("uname -r")
    if rel is None:
        r.append(Result(S, "kernel.ssh", FAIL, f"ssh {getattr(ctx.ssh, 'user', 'root')}@HOST: "
                        f"{ctx.ssh_error or 'uname -r failed'}"))
        for n in ("kernel.release", "kernel.cmdline", "kernel.dt_model", "kernel.kiln_version",
                  "kernel.rootfs_slot"):
            r.append(Result(S, n, SKIP, _no_ssh(ctx)))
    else:
        rel = rel.strip()
        r.append(Result(S, "kernel.ssh", PASS, "SSH works"))
        running = None
        if not ctx.has_profile or not _kernels(ctx):
            r.append(Result(S, "kernel.release", PASS, f"{rel} (no profile to compare with)"))
        else:
            for name, k in _kernels(ctx):
                if k.get("release") == rel:
                    running = (name, k)
            vendor = ctx.p("boot", "vendor_kernel", "release")
            if running:
                what = "Kiln's kernel" if running[0] == "default" else \
                    f"Kiln's {running[0]} kernel"
                r.append(Result(S, "kernel.release", PASS, f"{rel} ({what})"))
            elif vendor and rel.rstrip("+") == str(vendor).rstrip("+") \
                    and ctx.p("boot", "kernel_start") != "vendor-kernel":
                r.append(Result(S, "kernel.release", FAIL,
                                f"{rel} is the vendor kernel: Kiln's kernel did not start "
                                "(fallback?)"))
            else:
                want = ", ".join(k.get("release", "?") for _, k in _kernels(ctx))
                r.append(Result(S, "kernel.release", FAIL, f"{rel}, expected {want}"))
        cmd = ctx.cmdline()
        expect = (running[1] if running else (ctx.p("boot", "kernel") or {})).get(
            "cmdline_expect", []) if ctx.has_profile else []
        if cmd is None:
            r.append(Result(S, "kernel.cmdline", FAIL, "can't read /proc/cmdline"))
        elif not ctx.has_profile:
            r.append(Result(S, "kernel.cmdline", SKIP, "no profile to compare with"))
        elif not expect:
            r.append(Result(S, "kernel.cmdline", SKIP, "the profile expects no cmdline words"))
        else:
            words = cmd.split()
            miss = [w for w in expect if w not in words]
            r.append(Result(S, "kernel.cmdline", FAIL if miss else PASS,
                            ("missing " + " ".join(miss)) if miss else
                            "has " + " ".join(expect)))
        model = ctx.sh("cat /proc/device-tree/model 2>/dev/null")
        want = ctx.p("device", "dt_model")
        if model is None:
            r.append(Result(S, "kernel.dt_model", FAIL, "no /proc/device-tree/model"))
        else:
            model = model.replace("\x00", "").strip()
            if not want:
                r.append(Result(S, "kernel.dt_model", PASS,
                                f"{model!r} (no profile to compare with)"))
            else:
                r.append(Result(S, "kernel.dt_model", PASS if model == want else FAIL,
                                f"{model!r}" + ("" if model == want else f", expected {want!r}")))
        kv = ctx.sh("cat /etc/kiln-version 2>/dev/null")
        ver = None
        for line in (kv or "").splitlines():
            if line.startswith("VERSION="):
                ver = line.split("=", 1)[1].strip()
        r.append(Result(S, "kernel.kiln_version", PASS if ver else FAIL,
                        f"Kiln OS {ver}" if ver else "/etc/kiln-version missing or without VERSION"))
        r.append(_rootfs_slot(ctx, cmd))
    r.append(_kernel_fallback(ctx))
    return r


def _running_slot(ctx, cmd):
    """(role, partname, device) of the running root, or an error text."""
    if cmd is None:
        return "can't read /proc/cmdline"
    m = re.search(r"(?:^|\s)root=(\S+)", cmd)
    if not m:
        return "no root= in /proc/cmdline"
    root = m.group(1)
    parts = ctx.partitions() or {}
    if root.startswith("PARTLABEL="):
        name = root.split("=", 1)[1]
        dev = parts.get(name, "?")
    else:
        name = next((k for k, v in parts.items() if v == root), None)
        dev = root
    if name is None:
        return f"root={root} is not a named partition"
    role = None
    for part in _profile_parts(ctx):
        if _label(part) == name:
            role = part.get("role")
    return role, name, dev


def _rootfs_slot(ctx, cmd):
    S = "kernel"
    got = _running_slot(ctx, cmd)
    if isinstance(got, str):
        return Result(S, "kernel.rootfs_slot", FAIL, got)
    role, name, dev = got
    if not ctx.has_profile:
        return Result(S, "kernel.rootfs_slot", PASS, f"root is {name} ({dev})")
    if role is None:
        return Result(S, "kernel.rootfs_slot", FAIL,
                      f"root is {name} ({dev}), not a partition in the profile")
    main = ctx.p("updates", "main_slot")
    if role in ("rootfs_a", "rootfs_b"):
        slot = role[-1]
        rec = ctx.p("updates", "recovery_location")
        if main and slot != main:
            extra = " (the recovery slot)" if rec == f"slot_{slot}" else ""
            return Result(S, "kernel.rootfs_slot", FAIL,
                          f"running from slot {slot.upper()}{extra}, {name} ({dev}); the main "
                          f"OS lives in slot {main.upper()}")
        return Result(S, "kernel.rootfs_slot", PASS, f"slot {slot.upper()}: {name} ({dev})")
    if role == "rootfs":
        return Result(S, "kernel.rootfs_slot", PASS, f"single root {name} ({dev})")
    return Result(S, "kernel.rootfs_slot", FAIL, f"root is {name} ({dev}), role {role!r}")


def _kernel_fallback(ctx):
    S = "kernel"
    res, err = ctx.get("/machine/kiln_os/kernel")
    if err:
        if "HTTP 404" in err:
            return Result(S, "kernel.fallback", SKIP, "no /machine/kiln_os/kernel on this OS")
        return Result(S, "kernel.fallback", SKIP, f"Moonraker: {err}")
    if not isinstance(res, dict):
        return Result(S, "kernel.fallback", FAIL, "unexpected /machine/kiln_os/kernel reply")
    if res.get("ours_failed") or res.get("stock"):
        why = res.get("failed_why") or "no reason recorded"
        return Result(S, "kernel.fallback", FAIL,
                      f"fallback recorded: {res.get('failed') or res.get('running')} ({why})")
    if res.get("mainline_failed"):
        return Result(S, "kernel.fallback", FAIL, "the opt-in mainline kernel is recorded as "
                      f"failed ({res.get('mainline_failed_why') or 'no reason'})")
    return Result(S, "kernel.fallback", PASS,
                  f"no fallback recorded (unfinished starts: {res.get('unfinished', 0)})")


# --------------------------------------------------------------- klipper

def stage_klipper(ctx):
    S = "klipper"
    r = []
    info, err = ctx.get("/server/info")
    if err:
        r.append(Result(S, "klipper.moonraker", FAIL, f"Moonraker not reachable: {err}"))
        for n in ("klipper.klippy_state", "klipper.mcus", "klipper.config_warnings",
                  "klipper.moonraker_warnings"):
            r.append(Result(S, n, SKIP, "no Moonraker"))
        return r
    r.append(Result(S, "klipper.moonraker", PASS,
                    f"Moonraker {info.get('moonraker_version', '?')}, API "
                    f"{info.get('api_version_string', '?')}"))
    pinfo, perr = ctx.get("/printer/info")
    state = info.get("klippy_state")
    host = ""
    if isinstance(pinfo, dict):
        pp = str(pinfo.get("python_path", ""))
        host = ", host kiln-host" if pp.endswith("kiln-host") else ", host klippy"
        want = ctx.p("klipper", "host")
        if want and ("kiln-host" in host) != (want == "kiln-host"):
            host += f" (profile: {want})"
    if state == "ready":
        r.append(Result(S, "klipper.klippy_state", PASS, f"ready{host}"))
    else:
        msg = pinfo.get("state_message", "") if isinstance(pinfo, dict) else (perr or "")
        msg = msg.strip().splitlines()[0] if msg.strip() else ""
        r.append(Result(S, "klipper.klippy_state", FAIL, f"{state or 'unknown'}"
                        + (f": {msg}" if msg else "")))
    objs, oerr = ctx.objects()
    if oerr:
        r.append(Result(S, "klipper.mcus", FAIL, f"can't list printer objects: {oerr}"))
    else:
        mcu_objs = [o for o in objs if o == "mcu" or o.startswith("mcu ")]
        r.extend(_mcu_checks(ctx, mcu_objs))
    q, qerr = ctx.get("/printer/objects/query", [("configfile", "warnings")])
    if qerr:
        r.append(Result(S, "klipper.config_warnings", SKIP, f"can't query configfile: {qerr}"))
    else:
        warns = (q.get("status", {}).get("configfile", {}) or {}).get("warnings", []) or []
        if warns:
            first = warns[0].get("message", str(warns[0])) if isinstance(warns[0], dict) \
                else str(warns[0])
            r.append(Result(S, "klipper.config_warnings", FAIL,
                            f"{len(warns)} warning(s): {first.strip().splitlines()[0][:150]}"))
        else:
            r.append(Result(S, "klipper.config_warnings", PASS, "no Klipper config warnings"))
    mw = [w for w in info.get("warnings", []) or []]
    failed = info.get("failed_components", []) or []
    if failed or mw:
        parts = []
        if failed:
            parts.append("failed components: " + ", ".join(failed))
        if mw:
            parts.append(f"{len(mw)} warning(s): " + str(mw[0]).strip().splitlines()[0][:150])
        r.append(Result(S, "klipper.moonraker_warnings", FAIL, "; ".join(parts)))
    else:
        r.append(Result(S, "klipper.moonraker_warnings", PASS, "no Moonraker warnings"))
    return r


def _mcu_checks(ctx, mcu_objs):
    S = "klipper"
    out = []
    status = {}
    if mcu_objs:
        q, err = ctx.get("/printer/objects/query", [(o, None) for o in mcu_objs])
        if not err and isinstance(q, dict):
            status = q.get("status", {}) or {}
    mcus = [m for m in ctx.p("mcus", default=[]) or [] if isinstance(m, dict)]
    if not ctx.has_profile or not mcus:
        if not mcu_objs:
            return [Result(S, "klipper.mcus", FAIL, "Klipper reports no MCU")]
        return [Result(S, "klipper.mcus", PASS, "connected: " + ", ".join(mcu_objs)
                       + " (no profile to compare with)")]
    for m in mcus:
        kn = m.get("klipper_name")
        name = f"klipper.mcu.{m.get('name')}"
        if not kn:
            out.append(Result(S, name, SKIP, "not a Klipper MCU (profile)"))
            continue
        required = m.get("required", True)
        st = status.get(kn)
        if kn not in mcu_objs or not isinstance(st, dict) or not st.get("mcu_version"):
            if required:
                out.append(Result(S, name, FAIL, f"[{kn}] not connected"))
            else:
                fw = m.get("firmware")
                out.append(Result(S, name, SKIP, f"[{kn}] not configured (optional; "
                                  f"{fw} firmware by default)"))
            continue
        notes = []
        consts = st.get("mcu_constants", {}) or {}
        want_mcu = m.get("klipper_mcu")
        if want_mcu and consts.get("MCU") and consts["MCU"] != want_mcu:
            notes.append(f"MCU {consts['MCU']}, expected {want_mcu}")
        baud = m.get("baud")
        if m.get("connection") == "serial" and baud and consts.get("SERIAL_BAUD") \
                and int(consts["SERIAL_BAUD"]) != int(baud):
            notes.append(f"firmware baud {consts['SERIAL_BAUD']}, profile {baud}")
        ver = st.get("mcu_version")
        if notes:
            out.append(Result(S, name, FAIL, f"[{kn}] {ver}: " + "; ".join(notes)))
        else:
            extra = "" if required else " (optional)"
            out.append(Result(S, name, PASS, f"[{kn}] connected, {ver}{extra}"))
    extra = [o for o in mcu_objs if o not in {m.get("klipper_name") for m in mcus}]
    if extra:
        out.append(Result(S, "klipper.mcu.extra", FAIL,
                          "connected but not in the profile: " + ", ".join(extra)))
    return out


# --------------------------------------------------------------- screen

def _fb_info(ctx, fbname):
    base = f"/sys/class/graphics/{fbname}"
    out = {}
    for f in ("modes", "virtual_size", "bits_per_pixel"):
        v = ctx.sh(f"cat {base}/{f} 2>/dev/null")
        if v is not None and v.strip():
            out[f] = v.strip().splitlines()[0]
    return out


def stage_screen(ctx):
    S = "screen"
    if ctx.has_profile and ctx.p("display", "present") is False:
        return [Result(S, "screen.display", SKIP, "the profile has no display")]
    r = []
    ps = ctx.processes()
    if ps is None:
        return [Result(S, n, SKIP, _no_ssh(ctx)) for n in
                ("screen.ui_process", "screen.framebuffer", "screen.touch")]
    proc = ctx.p("display", "ui_process") or DEFAULT_UI_PROCESS
    if re.search(r"(^|[/\s])" + re.escape(proc) + r"(\s|$)", ps, re.MULTILINE):
        r.append(Result(S, "screen.ui_process", PASS, f"{proc} running"))
    else:
        r.append(Result(S, "screen.ui_process", FAIL, f"no {proc} process"))
    fbdev = ctx.p("display", "fb_device") or "/dev/fb0"
    fbname = fbdev.rsplit("/", 1)[-1]
    fb = _fb_info(ctx, fbname)
    res = None
    m = re.search(r"(\d+)x(\d+)", fb.get("modes", ""))
    if m:
        res = (int(m.group(1)), int(m.group(2)))
    elif "virtual_size" in fb:
        w, _, h = fb["virtual_size"].partition(",")
        if w.isdigit() and h.isdigit():
            res = (int(w), int(h))
    want = ctx.p("display", "resolution")
    if res is None:
        r.append(Result(S, "screen.framebuffer", FAIL, f"no framebuffer {fbname} in sysfs"))
    else:
        got = f"{res[0]}x{res[1]}"
        bpp = fb.get("bits_per_pixel")
        desc = f"{fbname} {got}" + (f", {bpp} bpp" if bpp else "")
        if not want:
            r.append(Result(S, "screen.framebuffer", PASS, desc + " (no profile to compare with)"))
        else:
            ww, _, wh = want.partition("x")
            ok = got == want or (ctx.p("display", "rotation") in (90, 270)
                                 and got == f"{wh}x{ww}")
            wbpp = ctx.p("display", "bpp")
            bad_bpp = wbpp and bpp and str(wbpp) != bpp
            if ok and not bad_bpp:
                r.append(Result(S, "screen.framebuffer", PASS, desc))
            else:
                why = []
                if not ok:
                    why.append(f"expected {want}")
                if bad_bpp:
                    why.append(f"expected {wbpp} bpp")
                r.append(Result(S, "screen.framebuffer", FAIL, desc + ", " + ", ".join(why)))
    devs = ctx.sh("cat /proc/bus/input/devices 2>/dev/null")
    names = re.findall(r'^N: Name="(.*)"', devs or "", re.MULTILINE)
    want_t = ctx.p("display", "touch_name")
    if devs is None:
        r.append(Result(S, "screen.touch", FAIL, "can't read /proc/bus/input/devices"))
    elif want_t:
        hit = [n for n in names if want_t.lower() in n.lower()]
        r.append(Result(S, "screen.touch", PASS if hit else FAIL,
                        f"{hit[0]!r} present" if hit else
                        f"no input device named {want_t!r} (found: {', '.join(names) or 'none'})"))
    else:
        hit = [n for n in names if "touch" in n.lower()]
        r.append(Result(S, "screen.touch", PASS if hit else FAIL,
                        f"{hit[0]!r} present" if hit else
                        "no input device with 'touch' in its name"))
    td = ctx.p("display", "touch_device")
    if td:
        ok = ctx.sh(f"ls {td} 2>/dev/null") is not None
        r.append(Result(S, "screen.touch_device", PASS if ok else FAIL,
                        f"{td} {'present' if ok else 'missing'}"))
    if ctx.p("display", "api") == "drm":
        drm = ctx.p("display", "drm_device") or "/dev/dri/card0"
        ok = ctx.sh(f"ls {drm} 2>/dev/null") is not None
        r.append(Result(S, "screen.drm", PASS if ok else FAIL,
                        f"{drm} {'present' if ok else 'missing'}"))
    return r


# --------------------------------------------------------------- updates

def stage_updates(ctx):
    S = "updates"
    r = []
    info, err = ctx.get("/machine/kiln_os/info")
    if err:
        r.append(Result(S, "updates.kiln_os", FAIL, f"/machine/kiln_os/info: {err}"))
    else:
        feats = info.get("features", []) or []
        ok = "updates" in feats
        r.append(Result(S, "updates.kiln_os", PASS if ok else FAIL,
                        f"Kiln OS {info.get('os_version')}, channel {info.get('update_channel')}"
                        + ("" if ok else "; feature 'updates' missing")))
    ab = ctx.p("updates", "ab_slots") if ctx.has_profile else True
    parts = ctx.partitions()
    if parts is None:
        r.append(Result(S, "updates.slots", SKIP, _no_ssh(ctx)))
    elif ab is False:
        r.append(Result(S, "updates.slots", SKIP, "the profile has no A/B slots"))
    else:
        roles = ("kernel_a", "rootfs_a", "kernel_b", "rootfs_b", "boot_flag")
        want = [(x.get("role"), _label(x)) for x in _profile_parts(ctx) if x.get("role") in roles]
        if not want:
            r.append(Result(S, "updates.slots", SKIP, "no slot partitions in the profile"))
        else:
            miss = [f"{lab} ({role})" for role, lab in want if lab not in parts]
            r.append(Result(S, "updates.slots", FAIL if miss else PASS,
                            ("missing: " + ", ".join(miss)) if miss else
                            "present: " + ", ".join(f"{lab}={parts[lab]}" for _, lab in want)))
    r.append(_boot_flag(ctx, parts))
    ps = ctx.processes()
    agents = ctx.p("updates", "update_agent") or DEFAULT_AGENTS
    if ps is None:
        r.append(Result(S, "updates.agent", SKIP, _no_ssh(ctx)))
    else:
        hit = [a for a in agents if a in ps]
        r.append(Result(S, "updates.agent", PASS if hit else FAIL,
                        f"{hit[0]} running" if hit else
                        "no update agent process (" + ", ".join(agents) + ")"))
    r.append(_recovery(ctx, parts))
    st, err = ctx.get("/machine/update/status")
    if err:
        r.append(Result(S, "updates.update_manager", FAIL, f"/machine/update/status: {err}"))
    else:
        vi = (st or {}).get("version_info", {}) or {}
        k = vi.get("Kiln OS")
        if isinstance(k, dict):
            r.append(Result(S, "updates.update_manager", PASS,
                            f"'Kiln OS' {k.get('version')} (remote {k.get('remote_version')}, "
                            f"channel {k.get('channel')})"))
        else:
            r.append(Result(S, "updates.update_manager", FAIL,
                            "update manager has no 'Kiln OS' entry (has: "
                            + ", ".join(sorted(vi)) + ")"))
    return r


def _boot_flag(ctx, parts):
    S = "updates"
    flagpart = next((x for x in _profile_parts(ctx) if x.get("role") == "boot_flag"), None)
    if ctx.has_profile and flagpart is None:
        return Result(S, "updates.boot_flag", SKIP, "no boot_flag partition in the profile")
    label = _label(flagpart) if flagpart else "ota"
    if parts is None:
        return Result(S, "updates.boot_flag", SKIP, _no_ssh(ctx))
    dev = parts.get(label)
    if not dev:
        return Result(S, "updates.boot_flag", FAIL, f"no partition {label!r}")
    raw = ctx.sh(f"head -c 16 {dev} | tr -d '\\000\\n'")
    if raw is None:
        return Result(S, "updates.boot_flag", FAIL, f"can't read {dev}")
    flag = "".join(c for c in raw if c.isprintable())[:16]
    got = _running_slot(ctx, ctx.cmdline())
    slot = got[0][-1] if isinstance(got, tuple) and got[0] in ("rootfs_a", "rootfs_b") else None
    if flag.startswith("ota:kernel"):
        # AD5X style (docs/boot-slots.md): "ota:kernel2" = slot B, else slot A
        nxt = "b" if flag.startswith("ota:kernel2") else "a"
        if slot and nxt != slot:
            return Result(S, "updates.boot_flag", FAIL,
                          f"{flag!r}: the next boot starts slot {nxt.upper()}, not the running "
                          f"slot {slot.upper()} (start-up unfinished?)")
        return Result(S, "updates.boot_flag", PASS,
                      f"{flag!r}: the next boot starts slot {nxt.upper()}"
                      + (" (the running slot)" if slot else ""))
    return Result(S, "updates.boot_flag", PASS, f"{dev} starts with {flag!r} (not interpreted)")


def _recovery(ctx, parts):
    S = "updates"
    if ctx.has_profile and ctx.p("kiln", "recovery") is False:
        return Result(S, "updates.recovery", SKIP, "the profile has no recovery OS")
    loc = ctx.p("updates", "recovery_location") if ctx.has_profile else "slot_a"
    if loc in (None, "none"):
        return Result(S, "updates.recovery", SKIP, "no recovery location in the profile")
    role = {"slot_a": "rootfs_a", "slot_b": "rootfs_b", "partition": "recovery"}.get(loc)
    part = next((x for x in _profile_parts(ctx) if x.get("role") == role), None)
    label = _label(part) if part else ("rootfs" if not ctx.has_profile else None)
    if not label:
        return Result(S, "updates.recovery", FAIL, f"no partition with role {role!r} in the profile")
    if parts is None:
        return Result(S, "updates.recovery", SKIP, _no_ssh(ctx))
    dev = parts.get(label)
    if not dev:
        return Result(S, "updates.recovery", FAIL, f"recovery partition {label!r} missing")
    magic = ctx.sh(f"head -c 4 {dev}")
    if magic == "hsqs":
        return Result(S, "updates.recovery", PASS, f"{label} ({dev}) holds a squashfs")
    if magic is None:
        return Result(S, "updates.recovery", FAIL, f"can't read {dev}")
    return Result(S, "updates.recovery", FAIL, f"{label} ({dev}) holds no squashfs "
                  "(recovery OS not installed?)")


# --------------------------------------------------------------- plugins

def stage_plugins(ctx):
    S = "plugins"
    if ctx.has_profile and ctx.p("kiln", "plugins") is False:
        return [Result(S, "plugins.object", SKIP, "the profile has no plugin support")]
    r = []
    obj = ctx.p("kiln", "plugin_object") or DEFAULT_PLUGIN_OBJECT
    objs, err = ctx.objects()
    if err:
        r.append(Result(S, "plugins.object", FAIL, f"can't list printer objects: {err}"))
        return r + [Result(S, n, SKIP, "no printer objects") for n in
                    ("plugins.api_version", "plugins.warnings", "plugins.catalog")]
    if obj not in objs:
        r.append(Result(S, "plugins.object", FAIL, f"no printer object {obj!r}"))
        return r + [Result(S, n, SKIP, f"no {obj}") for n in
                    ("plugins.api_version", "plugins.warnings", "plugins.catalog")]
    r.append(Result(S, "plugins.object", PASS, f"{obj} present"))
    q, qerr = ctx.get("/printer/objects/query",
                      [(obj, "api_version,enabled,warnings,catalog_info,catalog")])
    st = (q or {}).get("status", {}).get(obj, {}) if not qerr else {}
    api = st.get("api_version")
    info, _ = ctx.get("/machine/kiln_os/info")
    os_api = info.get("api_version") if isinstance(info, dict) else None
    want = ctx.p("kiln", "plugin_api_min")
    if not api:
        r.append(Result(S, "plugins.api_version", FAIL, f"{obj}.api_version missing"))
    else:
        why = []
        if os_api and os_api != api:
            why.append(f"/machine/kiln_os/info says {os_api}")
        if want and _version_tuple(api) < _version_tuple(want):
            why.append(f"older than the profile's {want}")
        r.append(Result(S, "plugins.api_version", FAIL if why else PASS,
                        f"plugin API {api}" + (": " + "; ".join(why) if why else "")))
    warns = st.get("warnings") or []
    enabled = st.get("enabled") or []
    r.append(Result(S, "plugins.warnings", FAIL if warns else PASS,
                    f"{len(warns)} warning(s): {str(warns[0])[:150]}" if warns else
                    f"{len(enabled)} enabled, no warnings"))
    ci = st.get("catalog_info")
    cat = st.get("catalog")
    if not isinstance(ci, dict) or not ci.get("url"):
        if isinstance(cat, dict) and cat:
            r.append(Result(S, "plugins.catalog", PASS,
                            f"{len(cat)} installable plugins (no catalog URL reported)"))
        else:
            r.append(Result(S, "plugins.catalog", SKIP, "no catalog_info.url on this OS"))
    elif ctx.offline:
        r.append(Result(S, "plugins.catalog", SKIP, f"--offline (list {ci.get('url')})"))
    else:
        data, gerr = ctx.get_url(ci["url"])
        if gerr:
            r.append(Result(S, "plugins.catalog", FAIL, f"plugin list not reachable: {gerr}"))
        elif not isinstance(data, dict):
            r.append(Result(S, "plugins.catalog", FAIL, "plugin list URL gives no JSON object"))
        else:
            n = len(cat) if isinstance(cat, dict) else "?"
            r.append(Result(S, "plugins.catalog", PASS,
                            f"plugin list reachable (source {ci.get('source')}, serial "
                            f"{ci.get('serial')}, {n} installable)"))
    return r


RUNNERS = {
    "survey": stage_survey,
    "kernel": stage_kernel,
    "klipper": stage_klipper,
    "screen": stage_screen,
    "updates": stage_updates,
    "plugins": stage_plugins,
}


def run(ctx, stages):
    out = []
    for s in stages:
        out.extend(RUNNERS[s](ctx))
    return out

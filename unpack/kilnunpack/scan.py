"""Find the things a port needs in the unpacked tree."""

import hashlib
import json
import os
import re
import struct
import zlib

from . import fdt
from .detect import FS_TYPES, detect, elf_info, is_ihex
from .util import read_head

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
LIST_CAP = 300

CFG_SECTION = re.compile(r"^\[(printer|mcu(\s+\w+)?|stepper_[a-z]|extruder\d*|heater_bed|"
                         r"include\s+[^\]]+|tmc\d+\s+\w+)\]", re.M)
SCRIPT_NAME = re.compile(r"(update|upgrade|ota|swupdate|flash|recovery|install|factory)", re.I)
SKIP_DIRS = ("usr/share/", "usr/lib/python", "lib/python", "usr/include/", "usr/lib/perl",
             "usr/share/man/", "usr/lib/node_modules/")
UI_MARKERS = {
    "lvgl": (b"lv_obj_create", b"lv_disp_drv_register", b"lv_display_create"),
    "qt": (b"libQt5Gui", b"libQt6Gui", b"libQtGui", b"libQt5Widgets", b"libQt5Quick"),
    "minigui": (b"libminigui",),
    "directfb": (b"libdirectfb",),
    "sdl": (b"libSDL2", b"libSDL-1"),
    "gtk": (b"libgtk-3", b"libgtk-x11"),
    "efl": (b"libelementary",),
}
SUPPORT_MARKERS = {
    "framebuffer": (b"/dev/fb0",),
    "touch": (b"libts.so", b"libts-", b"/dev/input/event"),
    "drm": (b"libdrm",),
}
UF2_FAMILIES = {
    0xE48BFF56: "RP2040", 0xE48BFF59: "RP2350", 0x5EE21072: "STM32F1", 0x57755A57: "STM32F4",
    0x6D0922FA: "STM32F407", 0x00FF6919: "STM32L4", 0x53B80F00: "STM32F7",
    0x6DB66082: "STM32H7", 0x68ED2B88: "SAMD21", 0x55114460: "SAMD51", 0xADA52840: "nRF52840",
    0x1C5F21B0: "ESP32", 0xBFDD4EEE: "ESP32-S2", 0xC47E5767: "ESP32-S3",
}


def _load_list(name):
    out = set()
    try:
        with open(os.path.join(DATA, name), encoding="utf-8") as f:
            for ln in f:
                ln = ln.strip()
                if ln and not ln.startswith("#"):
                    out.add(ln)
    except OSError:
        pass
    return out


def git_blob_id(data):
    return hashlib.sha1(b"blob %d\x00" % len(data) + data).hexdigest()


def _read_text(path, limit=1 << 20):
    try:
        with open(path, "rb") as f:
            return f.read(limit).decode("utf-8", "replace")
    except OSError:
        return ""


def _parse_os_release(text):
    out = {}
    for ln in text.splitlines():
        m = re.match(r"^([A-Z_][A-Z0-9_]*)=(.*)$", ln.strip())
        if m:
            v = m.group(2).strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            out[m.group(1)] = v
    return out


def _symlink_map(tsv_path):
    m = {}
    if not tsv_path or not os.path.isfile(tsv_path):
        return m
    with open(tsv_path, "rb") as f:
        for ln in f:
            parts = ln.rstrip(b"\n").decode("utf-8", "surrogateescape").split("\t", 1)
            if len(parts) == 2:
                m[parts[0].lstrip("/")] = parts[1]
    return m


def _resolve(root, rel, links, hops=0):
    """Resolve rel inside an extracted fs root using the recorded symlinks."""
    rel = rel.lstrip("/")
    if hops > 16:
        return None
    parts = rel.split("/")
    for i in range(1, len(parts) + 1):
        pre = "/".join(parts[:i])
        if pre in links:
            target = links[pre]
            base = "" if target.startswith("/") else "/".join(parts[:i - 1])
            joined = os.path.normpath(os.path.join("/", base, target, *parts[i:])).lstrip("/")
            return _resolve(root, joined, links, hops + 1)
    p = os.path.join(root, *parts)
    return p if os.path.exists(p) else None


# ---------------------------------------------------------------------------
# MCU firmware helpers
# ---------------------------------------------------------------------------

def ihex_to_bin(text, limit=8 << 20):
    """Return (base_address, bytes, [(start, end)]) from Intel HEX text."""
    upper = 0
    mem = {}
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln.startswith(":") or len(ln) < 11:
            continue
        try:
            rec = bytes.fromhex(ln[1:])
        except ValueError:
            continue
        n, addr, rtype = rec[0], (rec[1] << 8) | rec[2], rec[3]
        data = rec[4:4 + n]
        if rtype == 0:
            a = upper + addr
            for i, b in enumerate(data):
                mem[a + i] = b
            if len(mem) > limit:
                break
        elif rtype == 1:
            break
        elif rtype == 2 and len(data) >= 2:
            upper = ((data[0] << 8) | data[1]) << 4
        elif rtype == 4 and len(data) >= 2:
            upper = ((data[0] << 8) | data[1]) << 16
    if not mem:
        return None, b"", []
    keys = sorted(mem)
    ranges = []
    start = prev = keys[0]
    for k in keys[1:]:
        if k != prev + 1:
            ranges.append((start, prev + 1))
            start = k
        prev = k
    ranges.append((start, prev + 1))
    base = keys[0]
    span = min(keys[-1] - base + 1, limit)
    buf = bytearray(b"\xff" * span)
    for k in keys:
        if k - base < span:
            buf[k - base] = mem[k]
    return base, bytes(buf), ranges


def cortex_vectors(buf, base=None):
    """Describe a Cortex-M vector table at the start of buf, or None."""
    if len(buf) < 64:
        return None
    sp, reset = struct.unpack_from("<II", buf, 0)
    if sp & 3 or not (0x10000000 <= sp <= 0x10100000 or 0x20000000 <= sp <= 0x20300000
                      or 0x1FFE0000 <= sp <= 0x1FFFFFFF):
        return None
    if not reset & 1:
        return None
    r = reset & ~1
    if 0x08000000 <= r < 0x08400000:
        flash = "flash at 0x08000000 (STM32-style: STM32, GD32, N32, AT32, APM32, HC32...)"
    elif 0x10000000 <= r < 0x11000000:
        flash = "XIP flash at 0x10000000 (RP2040/RP2350 style)"
    elif 0x00000000 <= r < 0x00400000:
        flash = "flash at 0x00000000 (SAM, LPC, nRF, Kinetis, LPC-style)"
    elif 0x1A000000 <= r < 0x1B000000:
        flash = "flash at 0x1A000000 (LPC43xx style)"
    else:
        return None
    # a couple of the other vectors should also be odd (Thumb) or zero
    others = struct.unpack_from("<6I", buf, 8)
    if sum(1 for v in others if v and not v & 1) > 1:
        return None
    if base is not None:
        flash += "; image starts at 0x%08x" % base
    return {"sp": "0x%08x" % sp, "reset": "0x%08x" % reset, "where": flash}


def klipper_dict(buf, max_tries=4000):
    """Find Klipper's zlib-compressed data dictionary in an MCU image."""
    tries = 0
    for magic in (b"\x78\xda", b"\x78\x9c", b"\x78\x01", b"\x78\x5e"):
        start = 0
        while tries < max_tries:
            i = buf.find(magic, start)
            if i < 0:
                break
            start = i + 1
            tries += 1
            try:
                d = zlib.decompressobj()
                out = d.decompress(buf[i:i + (1 << 20)], 4 << 20)
            except zlib.error:
                continue
            if out[:1] == b"{" and (b'"build_versions"' in out or b'"commands"' in out):
                try:
                    j = json.loads(out.decode("utf-8", "replace"))
                except ValueError:
                    continue
                cfg = j.get("config", {})
                return {"version": j.get("version"), "build_versions": j.get("build_versions"),
                        "mcu": cfg.get("MCU"), "clock_freq": cfg.get("CLOCK_FREQ")}
    return None


def mcu_guess(path, t, size, head):
    """Return (kind, guess) if the file looks like MCU firmware, else None."""
    name = os.path.basename(path).lower()
    if t == "ihex":
        text = _read_text(path, 16 << 20)
        base, buf, ranges = ihex_to_bin(text)
        if base is None:
            return None
        parts = ["Intel HEX, " + ", ".join("0x%08x-0x%08x" % r for r in ranges[:4])
                 + (" ..." if len(ranges) > 4 else "")]
        kd = klipper_dict(buf)
        if kd:
            parts.insert(0, "Klipper MCU firmware %s (%s)" % (kd.get("version"), kd.get("mcu")))
        cv = cortex_vectors(buf, base)
        if cv:
            parts.append("Cortex-M vectors SP %s reset %s, %s" % (cv["sp"], cv["reset"],
                                                                 cv["where"]))
            if base >= 0x08000000 and base & 0x00FFFFFF:
                parts.append("starts 0x%x above flash start: a bootloader likely sits below"
                             % (base & 0x00FFFFFF))
        elif buf[:4] == b"\x0c\x94" or buf[:2] in (b"\x0c\x94", b"\x0d\x94"):
            parts.append("AVR reset vector (jmp)")
        return "hex", "; ".join(parts)
    if t == "uf2":
        fam = None
        if len(head) >= 32:
            flags = struct.unpack_from("<I", head, 8)[0]
            if flags & 0x2000:
                fid = struct.unpack_from("<I", head, 28)[0]
                fam = UF2_FAMILIES.get(fid, "family 0x%08x" % fid)
        target = struct.unpack_from("<I", head, 12)[0] if len(head) >= 16 else 0
        return "uf2", "UF2, target 0x%08x%s" % (target, (", " + fam) if fam else "")
    if t == "elf":
        info = elf_info(read_head(path, 4096)) or {}
        mach = info.get("machine")
        if info.get("interp") or info.get("dynamic") or info.get("etype") != 2:
            return None
        loads = info.get("load_addrs") or [0]
        entry = info.get("entry") or 0
        mcu_like = False
        if mach == "avr":
            mcu_like = True
        elif mach == "arm" and entry & 1 and (min(loads) < 0x00400000 or
                                              0x08000000 <= min(loads) < 0x08400000 or
                                              0x10000000 <= min(loads) < 0x11000000):
            mcu_like = True
        elif mach in ("riscv", "xtensa") and name.endswith(".elf"):
            mcu_like = True
        if not mcu_like and not (name.endswith(".elf") and mach in ("arm", "riscv", "xtensa",
                                                                      "avr")):
            return None
        if size > 16 << 20:
            return None
        g = "%s ELF, entry 0x%x, load 0x%x" % (mach, entry, min(loads))
        if size <= 8 << 20:
            with open(path, "rb") as f:
                kd = klipper_dict(f.read())
            if kd:
                g = "Klipper MCU firmware %s (%s); %s" % (kd.get("version"), kd.get("mcu"), g)
        return "elf", g
    if t in ("data",) and size <= 4 << 20:
        cv = cortex_vectors(head)
        if cv is None and head[:4] in (b"\x0c\x94\x00\x00",) and name.endswith(".bin"):
            return "bin", "AVR image (jmp reset vector)"
        if cv is None:
            if name.endswith(".bin") and head[:1] == b"\xe9" and len(head) > 24 \
                    and head[1] <= 16:
                return "bin", "ESP32/ESP8266 app image (0xE9 header)"
            return None
        with open(path, "rb") as f:
            buf = f.read()
        g = "Cortex-M image, SP %s reset %s, %s" % (cv["sp"], cv["reset"], cv["where"])
        kd = klipper_dict(buf)
        if kd:
            g = "Klipper MCU firmware %s (%s); %s" % (kd.get("version"), kd.get("mcu"), g)
        return "bin", g
    return None


# ---------------------------------------------------------------------------
# Klipper / Moonraker
# ---------------------------------------------------------------------------

def _git_version(repo):
    gitdir = os.path.join(repo, ".git")
    if os.path.isfile(gitdir):
        return None
    head = _read_text(os.path.join(gitdir, "HEAD"), 4096).strip()
    if not head:
        return None
    sha = head
    ref = None
    if head.startswith("ref:"):
        ref = head[4:].strip()
        sha = _read_text(os.path.join(gitdir, *ref.split("/")), 4096).strip()
        if not sha:
            for ln in _read_text(os.path.join(gitdir, "packed-refs")).splitlines():
                if ln.endswith(" " + ref):
                    sha = ln.split()[0]
    tag = None
    for ln in _read_text(os.path.join(gitdir, "packed-refs")).splitlines():
        p = ln.split()
        if len(p) == 2 and p[0] == sha and p[1].startswith("refs/tags/"):
            tag = p[1][10:]
    if not re.match(r"^[0-9a-f]{7,64}$", sha or ""):
        return None
    return "git %s%s%s" % (sha[:12], " (" + ref + ")" if ref else "", " tag " + tag if tag else "")


def klipper_version(klippy_dir):
    for p in (os.path.join(klippy_dir, ".version"),
              os.path.join(os.path.dirname(klippy_dir), ".version")):
        v = _read_text(p, 4096).strip()
        if v:
            return v.splitlines()[0]
    return _git_version(os.path.dirname(klippy_dir))


def _module_name(rel):
    base = os.path.basename(rel)
    d = os.path.dirname(rel)
    if os.path.basename(d) == "__pycache__":
        d = os.path.dirname(d)
        base = base.split(".")[0] + ".py"
    elif base.endswith(".pyc"):
        base = base[:-1]
    return (d + "/" + base) if d else base


# ---------------------------------------------------------------------------
# main scan
# ---------------------------------------------------------------------------

class Scanner:
    def __init__(self, ctx, engine):
        self.ctx = ctx
        self.engine = engine
        self.upstream_extras = _load_list("upstream_extras.txt")
        self.upstream_blobs = _load_list("upstream_blobs.txt")
        self.upstream_klippy = _load_list("upstream_klippy.txt")
        self.upstream_names = {os.path.basename(p) for p in
                               self.upstream_extras | self.upstream_klippy}
        self.found = {
            "kernels": [], "dtbs": [], "rootfs": [], "mcu_firmware": [],
            "klipper": {"config_files": [], "klippy_dirs": [], "version": None, "extras": [],
                        "non_upstream_extras": [], "modified_upstream": [],
                        "loose_modules": []},
            "moonraker": {"present": False, "version": None, "dirs": []},
            "screen_app": [], "init_scripts": [], "update_scripts": [],
        }
        self.fs_roots = []  # (rel_root, abs_root, links, layer)
        for layer, dest, _syms in engine.fs_layers:
            tsv = layer.get("info", {}).get("symlinks_file")
            links = _symlink_map(os.path.join(ctx.out, tsv) if tsv else None)
            self.fs_roots.append((ctx.rel(dest), dest, links, layer))
        self.fs_roots.sort(key=lambda r: -len(r[0]))

    def _fs_of(self, rel):
        for root_rel, abs_root, links, layer in self.fs_roots:
            if rel.startswith(root_rel + "/"):
                return root_rel, abs_root, links, layer
        return None

    def _add(self, key, item):
        lst = self.found[key]
        if len(lst) >= LIST_CAP:
            self.ctx.note("found.%s capped at %d entries" % (key, LIST_CAP))
            return
        lst.append(item)

    def run(self):
        ctx = self.ctx
        f = self.found
        for k in self.engine.kernel_layers:
            f["kernels"].append({kk: k.get(kk) for kk in ("path", "format", "name", "arch",
                                                         "version", "decompressed", "config")
                                 if k.get(kk) is not None})
        klippy_dirs = set()
        moon_dirs = set()
        files = []
        for dirpath, dirnames, filenames in os.walk(ctx.out, followlinks=False):
            dirnames.sort()
            for fn in sorted(filenames):
                p = os.path.join(dirpath, fn)
                if os.path.islink(p) or not os.path.isfile(p):
                    continue
                files.append(p)
        for p in files:
            if os.path.basename(p) == "klippy.py":
                klippy_dirs.add(os.path.dirname(p))
        for p in files:
            rel = ctx.rel(p)
            if rel == "unpack.json" or rel.endswith(".symlinks.tsv"):
                continue
            name = os.path.basename(p)
            try:
                size = os.path.getsize(p)
                t, info = detect(p)
            except OSError:
                continue
            fsr = self._fs_of(rel)
            inner = rel[len(fsr[0]) + 1:] if fsr else rel
            if rel.endswith("/moonraker/server.py") or rel.endswith("/moonraker/moonraker.py"):
                moon_dirs.add(os.path.dirname(os.path.dirname(p)))
            if t == "dtb":
                self._add("dtbs", {"path": rel, "model": info.get("model"),
                                   "compatible": info.get("compatible", [])})
            elif name.endswith(".dts") and size < (2 << 20):
                s = fdt.dts_summary(_read_text(p, 2 << 20))
                if s["model"] or s["compatible"]:
                    self._add("dtbs", {"path": rel, "model": s["model"],
                                       "compatible": s["compatible"], "source": "dts"})
            head = read_head(p, 4096) if size else b""
            mg = None
            if t in ("ihex", "uf2", "elf", "data") and size:
                try:
                    mg = mcu_guess(p, t, size, head)
                except (OSError, ValueError, struct.error):
                    mg = None
            if mg:
                self._add("mcu_firmware", {"path": rel, "kind": mg[0], "size_bytes": size,
                                           "guess": mg[1]})
            if name.endswith(".cfg") and size < (2 << 20) and t == "text":
                text = _read_text(p, 2 << 20)
                if CFG_SECTION.search(text):
                    lst = f["klipper"]["config_files"]
                    if len(lst) < LIST_CAP:
                        lst.append(rel)
            if t == "elf" and size >= 200 << 10:
                self._screen_check(p, rel, inner, size, head)
            if name == "screen.py" and os.path.isdir(os.path.join(os.path.dirname(p),
                                                                  "ks_includes")):
                self._add("screen_app", {"path": ctx.rel(os.path.dirname(p)),
                                         "kind": "KlipperScreen", "markers": ["python"]})
            if t == "text" or name.endswith((".sh", ".service")):
                self._script_check(p, rel, inner, name, fsr, head)
            if name.endswith(".py") and size < (1 << 20) and not any(
                    rel.startswith(ctx.rel(k) + "/") for k in klippy_dirs):
                self._loose_module(p, rel, name)
        self._klipper(klippy_dirs, files)
        self._moonraker(moon_dirs)
        self._rootfs()
        return f

    # -- pieces ----------------------------------------------------------
    def _screen_check(self, p, rel, inner, size, head):
        info = elf_info(head) or {}
        if not info.get("interp"):
            return
        low = inner.lower()
        if low.startswith(("lib/", "usr/lib/", "lib64/", "usr/lib64/")) and ".so" in low:
            return
        with open(p, "rb") as fh:
            data = fh.read(64 << 20)
        ui = [k for k, ms in UI_MARKERS.items() if any(m in data for m in ms)]
        sup = [k for k, ms in SUPPORT_MARKERS.items() if any(m in data for m in ms)]
        known = None
        n = os.path.basename(p).lower()
        for k in ("klipperscreen", "guppyscreen", "helix-screen", "helixscreen", "grumpyscreen"):
            if k in n:
                known = k
        if ui or known or ("framebuffer" in sup and "touch" in sup):
            self._add("screen_app", {"path": rel, "kind": known or (ui[0] if ui else
                                                                   "framebuffer"),
                                     "markers": ui + sup, "size_bytes": size,
                                     "arch": info.get("machine")})

    def _script_check(self, p, rel, inner, name, fsr, head):
        is_script = head.startswith(b"#!") or name.endswith(".sh")
        if fsr:
            low = inner
            if low.startswith(SKIP_DIRS):
                return
            if (re.match(r"^etc/(init\.d|rc\d?\.d|rcS\.d)/", low) or low in (
                    "etc/inittab", "etc/rc.local", "etc/rc.d/rc.local")
                    or re.match(r"^etc/systemd/system/.*\.service$", low)):
                self._add("init_scripts", rel)
                return
            if re.match(r"^(usr/)?lib/systemd/system/[^/]+\.service$", low) and not \
                    name.startswith("systemd-"):
                text = _read_text(p, 65536).lower()
                if re.search(r"klip|moonraker|screen|print|/opt/|/app", text):
                    self._add("init_scripts", rel)
                return
            if is_script and SCRIPT_NAME.search(name):
                self._add("update_scripts", rel)
            return
        # outside any file system: an update package
        if re.search(r"(^|/)(init\.d|rc\d?\.d)/S\d\d", rel):
            self._add("init_scripts", rel)
        elif is_script or name == "sw-description" or (name.endswith(".in") and
                                                       SCRIPT_NAME.search(rel)):
            self._add("update_scripts", rel)

    def _loose_module(self, p, rel, name):
        text = _read_text(p, 1 << 20)
        if not re.search(r"^def (load_config(_prefix)?|add_printer_objects)\(config\)", text,
                         re.M):
            return
        with open(p, "rb") as fh:
            blob = git_blob_id(fh.read())[:16]
        lst = self.found["klipper"]["loose_modules"]
        if len(lst) < LIST_CAP:
            lst.append({"path": rel, "upstream_name": name in self.upstream_names,
                        "matches_upstream": blob in self.upstream_blobs})

    def _klipper(self, klippy_dirs, files):
        ctx = self.ctx
        k = self.found["klipper"]
        extras_seen = {}
        for d in sorted(klippy_dirs):
            k["klippy_dirs"].append(ctx.rel(d))
            v = klipper_version(d)
            if v and not k["version"]:
                k["version"] = v
            ex = os.path.join(d, "extras")
            for dirpath, dirnames, filenames in os.walk(ex, followlinks=False):
                for fn in filenames:
                    if not fn.endswith((".py", ".pyc", ".so")):
                        continue
                    relx = os.path.relpath(os.path.join(dirpath, fn), ex).replace(os.sep, "/")
                    mod = _module_name(relx)
                    extras_seen.setdefault(mod, os.path.join(dirpath, fn))
            for dirpath, dirnames, filenames in os.walk(d, followlinks=False):
                for fn in filenames:
                    if not fn.endswith(".py"):
                        continue
                    full = os.path.join(dirpath, fn)
                    relk = os.path.relpath(full, d).replace(os.sep, "/")
                    if relk.startswith("extras/"):
                        upstream_name = relk[7:] in self.upstream_extras
                    else:
                        upstream_name = relk in self.upstream_klippy
                    if not upstream_name:
                        continue
                    with open(full, "rb") as fh:
                        blob = git_blob_id(fh.read())[:16]
                    if blob not in self.upstream_blobs:
                        k["modified_upstream"].append(ctx.rel(full))
        k["extras"] = sorted(extras_seen)
        k["non_upstream_extras"] = sorted(m for m in extras_seen
                                          if m not in self.upstream_extras
                                          and not m.endswith("__init__.py"))
        if len(k["modified_upstream"]) > LIST_CAP:
            k["modified_upstream"] = k["modified_upstream"][:LIST_CAP]
            ctx.note("klipper.modified_upstream capped at %d" % LIST_CAP)
        if not self.upstream_extras:
            ctx.note("upstream Klipper extras list missing (data/upstream_extras.txt)")

    def _moonraker(self, moon_dirs):
        m = self.found["moonraker"]
        for d in sorted(moon_dirs):
            m["present"] = True
            m["dirs"].append(self.ctx.rel(d))
            for p in (os.path.join(d, "moonraker", ".version"), os.path.join(d, ".version")):
                v = _read_text(p, 4096).strip()
                if v and not m["version"]:
                    m["version"] = v.splitlines()[0]
            ri = os.path.join(d, "moonraker", "release_info.json")
            if not m["version"] and os.path.isfile(ri):
                try:
                    m["version"] = json.loads(_read_text(ri)).get("git_version")
                except ValueError:
                    pass
            if not m["version"]:
                m["version"] = _git_version(d)

    def _rootfs(self):
        for root_rel, abs_root, links, layer in sorted(self.fs_roots, key=lambda r: r[0]):
            osr = None
            for cand in ("etc/os-release", "usr/lib/os-release"):
                p = _resolve(abs_root, cand, links)
                if p and os.path.isfile(p):
                    osr = _parse_os_release(_read_text(p, 65536))
                    break
            looks_root = any(os.path.isdir(os.path.join(abs_root, d)) or d in links
                             for d in ("etc", "bin", "usr"))
            arch = None
            for cand in ("bin/busybox", "bin/sh", "usr/bin/env", "bin/ls"):
                p = _resolve(abs_root, cand, links)
                if p and os.path.isfile(p):
                    ei = elf_info(read_head(p, 4096))
                    if ei:
                        arch = "%s %d-bit %s-endian" % (ei["machine"], ei["class"], ei["endian"])
                        break
            ent = {"path": root_rel, "fs": layer["type"], "os_release": osr,
                   "looks_like_root": looks_root}
            if arch:
                ent["arch"] = arch
            hn = _resolve(abs_root, "etc/hostname", links)
            if hn and os.path.isfile(hn):
                ent["hostname"] = _read_text(hn, 256).strip() or None
            bv = _resolve(abs_root, "etc/buildroot_version", links) or None
            if bv:
                ent["buildroot_version"] = _read_text(bv, 256).strip()
            self.found["rootfs"].append(ent)


def is_text_hex(path):
    return is_ihex(read_head(path, 4096))


__all__ = ["Scanner", "FS_TYPES"]

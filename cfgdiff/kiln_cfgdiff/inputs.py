"""Finding and reading the two configs: the printer's stock one and Kiln's."""

import json
import os
import posixpath
import re

from .kconfig import DiskSource, MemorySource, Reader, gcode_commands


class InputError(Exception):
    pass


# ---------------------------------------------------------------------------
# Stock config
# ---------------------------------------------------------------------------

def _pick_root(paths, basename_of):
    roots = [p for p in paths if basename_of(p) == "printer.cfg"]
    if not roots:
        return None
    return sorted(roots, key=lambda p: (p.count("/"), len(p), p))[0]


def _read_listed(source, files, label, kind):
    """Read a listed set of config files: printer.cfg (following its
    includes) if there is one, else every file in list order."""
    files = [f for f in files if source.isfile(f)]
    if not files:
        raise InputError("%s lists no readable Klipper config files" % kind)
    root = _pick_root(files, lambda p: p.replace("\\", "/").rsplit("/", 1)[-1])
    reader = Reader(source, label=label)
    if root:
        cfg = reader.read_main(root)
        norm_read = set(cfg.files)
        cfg.unread_files = [source.display(f) for f in files
                            if source.display(f) not in norm_read]
    else:
        for f in files:
            reader.read_more(f)
        cfg = reader.cfg
        cfg.unread_files = []
        cfg.warnings.append("no printer.cfg among the listed files: read "
                            "all %d in list order" % len(files))
    return cfg


def _find_member(names, basename):
    hits = [n for n in names if posixpath.basename(n) == basename]
    if not hits:
        return None
    return sorted(hits, key=lambda n: (n.count("/"), n))[0]


def load_survey_tar(path):
    source = MemorySource.from_tar(path)
    names = source.known_files()
    sj = _find_member(names, "survey.json")
    if sj is None:
        raise InputError("%s: no survey.json in the archive" % path)
    try:
        survey = json.loads(source.read(sj))
    except ValueError as e:
        raise InputError("%s: survey.json is not valid JSON (%s)"
                         % (path, e)) from None
    base = posixpath.dirname(sj)
    listed = ((survey.get("klipper") or {}).get("files")) or []
    files = []
    for f in listed:
        if isinstance(f, dict):
            f = f.get("path") or f.get("file") or ""
        if not f:
            continue
        cand = posixpath.normpath(posixpath.join(base, f.lstrip("/")))
        if not source.isfile(cand) and source.isfile(f):
            cand = f
        files.append(cand)
    if not files:
        files = [n for n in names if n.endswith(".cfg")]
    cfg = _read_listed(source, files, "stock (survey %s)" % os.path.basename(path),
                       "survey.json")
    cfg.input_kind = "kiln-survey archive"
    cfg.slicer_files = [n for n in names if _maybe_slicer_file(n, source)]
    return cfg


def load_survey_dir(path):
    with open(os.path.join(path, "survey.json"), encoding="utf-8") as f:
        survey = json.load(f)
    source = DiskSource(path)
    listed = ((survey.get("klipper") or {}).get("files")) or []
    files = [os.path.join(path, (f.get("path") if isinstance(f, dict) else f)
                          .lstrip("/")) for f in listed]
    cfg = _read_listed(source, files, "stock (survey dir)", "survey.json")
    cfg.input_kind = "kiln-survey directory"
    cfg.slicer_files = _slicer_files_on_disk(path)
    return cfg


def load_unpack_dir(path):
    with open(os.path.join(path, "unpack.json"), encoding="utf-8") as f:
        data = json.load(f)
    listed = (((data.get("found") or {}).get("klipper") or {})
              .get("config_files")) or []
    files = []
    for f in listed:
        if isinstance(f, dict):
            f = f.get("path") or f.get("file") or ""
        if not f:
            continue
        files.append(f if os.path.isabs(f) and os.path.isfile(f)
                     else os.path.join(path, f.lstrip("/")))
    source = DiskSource(path)
    cfg = _read_listed(source, files, "stock (unpack dir)", "unpack.json")
    cfg.input_kind = "kiln-unpack directory"
    cfg.slicer_files = _slicer_files_on_disk(path)
    return cfg


def load_stock(path):
    """Stock config from a printer.cfg, a config dir, a kiln-survey
    .tar.gz (or its extracted dir), or a kiln-unpack output dir."""
    if not os.path.exists(path):
        raise InputError("%s: not found" % path)
    if os.path.isfile(path):
        low = path.lower()
        if low.endswith((".tar.gz", ".tgz", ".tar", ".tar.xz", ".tar.bz2")):
            return load_survey_tar(path)
        base = os.path.dirname(os.path.abspath(path))
        source = DiskSource(base)
        cfg = Reader(source, label="stock").read_main(os.path.abspath(path))
        cfg.input_kind = "config file"
        cfg.unread_files = []
        cfg.slicer_files = _slicer_files_on_disk(base, depth=1)
        return cfg
    if os.path.isfile(os.path.join(path, "unpack.json")):
        return load_unpack_dir(path)
    if os.path.isfile(os.path.join(path, "survey.json")):
        return load_survey_dir(path)
    root = os.path.join(path, "printer.cfg")
    if not os.path.isfile(root):
        found = []
        for dirpath, dirs, files in os.walk(path):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            if dirpath[len(path):].count(os.sep) > 4:
                dirs[:] = []
            if "printer.cfg" in files:
                found.append(os.path.join(dirpath, "printer.cfg"))
        if found:
            root = sorted(found, key=lambda p: (p.count(os.sep), p))[0]
        else:
            cfgs = sorted(os.path.join(path, f) for f in os.listdir(path)
                          if f.endswith(".cfg"))
            if not cfgs:
                raise InputError("%s: no printer.cfg or .cfg files" % path)
            source = DiskSource(path)
            reader = Reader(source, label="stock")
            for c in cfgs:
                reader.read_more(c)
            cfg = reader.cfg
            cfg.warnings.append("no printer.cfg: read all %d .cfg files in "
                                "name order" % len(cfgs))
            cfg.input_kind = "config directory"
            cfg.unread_files = []
            cfg.slicer_files = _slicer_files_on_disk(path)
            return cfg
    source = DiskSource(path)
    cfg = Reader(source, label="stock").read_main(os.path.abspath(root))
    cfg.input_kind = "config directory"
    cfg.unread_files = []
    cfg.slicer_files = _slicer_files_on_disk(path)
    return cfg


# ---------------------------------------------------------------------------
# Slicer start/end G-code
# ---------------------------------------------------------------------------

SLICER_KEY = re.compile(
    r"(start|end|before_layer|layer_change|change_filament|toolchange|"
    r"filament_start|filament_end|pause|template_custom|machine_start|"
    r"machine_end)[a-z_]*gcode", re.I)
SLICER_MAX = 8 * 1024 * 1024


def _maybe_slicer_file(name, source):
    low = name.lower()
    if not low.endswith((".ini", ".json", ".gcode", ".gco", ".g")):
        return False
    if posixpath.basename(low) in ("survey.json", "unpack.json"):
        return False
    if source.size(name) > SLICER_MAX:
        return False
    if low.endswith((".gcode", ".gco", ".g")):
        return True
    try:
        head = source.read(name)
    except (OSError, KeyError):
        return False
    return bool(SLICER_KEY.search(head))


def _slicer_files_on_disk(base, depth=3):
    out = []
    source = DiskSource(base)
    for dirpath, dirs, files in os.walk(base):
        rel = dirpath[len(base):]
        if rel.count(os.sep) >= depth:
            dirs[:] = []
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for f in sorted(files):
            p = os.path.join(dirpath, f)
            if _maybe_slicer_file(p, source):
                out.append(p)
        if len(out) > 50:
            break
    return out


def slicer_commands(text, name=""):
    """Command words from a slicer profile (.ini/.json) or G-code file.
    Returns {command: [where, ...]}."""
    out = {}
    low = name.lower()
    blocks = []
    if low.endswith(".json"):
        try:
            data = json.loads(text)
        except ValueError:
            data = None

        def walk(obj, key=""):
            if isinstance(obj, dict):
                for k, v in obj.items():
                    walk(v, k)
            elif isinstance(obj, list):
                for v in obj:
                    walk(v, key)
            elif isinstance(obj, str) and SLICER_KEY.search(key or ""):
                blocks.append((key, obj))
        if data is not None:
            walk(data)
    elif low.endswith(".ini"):
        for line in text.split("\n"):
            if "=" not in line:
                continue
            k, v = line.split("=", 1)
            if SLICER_KEY.search(k.strip()):
                blocks.append((k.strip(), v.strip().replace("\\n", "\n")))
    else:
        blocks.append(("gcode", text))
    for key, block in blocks:
        for cmd in gcode_commands(block):
            out.setdefault(cmd, [])
            if key not in out[cmd]:
                out[cmd].append(key)
    return out


# ---------------------------------------------------------------------------
# Kiln config
# ---------------------------------------------------------------------------

class KilnTree:
    """A kiln-os checkout (or its klipper/ dir)."""

    def __init__(self, path):
        path = os.path.abspath(os.path.expanduser(path))
        if os.path.isfile(os.path.join(path, "klipper", "printer.cfg")):
            self.root = path
            self.klipper = os.path.join(path, "klipper")
        elif (os.path.isfile(os.path.join(path, "printer.cfg"))
              and os.path.isfile(os.path.join(path, "ad5x.cfg"))):
            self.klipper = path
            self.root = os.path.dirname(path)
        else:
            raise InputError(
                "%s: not a kiln-os checkout (no klipper/printer.cfg)" % path)

    def path_maps(self):
        k = self.klipper
        cfgdir = "/home/klipper/printer_data/config/"
        return [
            ("/usr/share/ad5x/config/", k + "/"),
            ("/usr/share/ad5x/plugins/", k + "/plugins/"),
            ("/usr/share/ad5x/defaults/macros/", k + "/macros/"),
            (cfgdir + "macros/", k + "/macros/"),
            # generated from plugins.cfg before each config read
            (cfgdir + "plugins-activ[e].cfg", k + "/plugins.cfg"),
            (cfgdir + "plugins-active.cfg", k + "/plugins.cfg"),
            (cfgdir, k + "/"),
            ("/data/ad5x/printer_data/config/", k + "/"),
            ("/run/", None),
        ]

    def load(self):
        source = DiskSource(self.klipper)
        reader = Reader(source, self.path_maps(), label="Kiln OS")
        cfg = reader.read_main(os.path.join(self.klipper, "printer.cfg"))
        cfg.input_kind = "kiln-os checkout"
        cfg.unread_files = []
        cfg.slicer_files = []
        return cfg

    def plugins(self):
        """[{name, dir, enabled_by_default, cfg}] for klipper/plugins/*."""
        out = []
        pdir = os.path.join(self.klipper, "plugins")
        if not os.path.isdir(pdir):
            return out
        enabled = set()
        pcfg = os.path.join(self.klipper, "plugins.cfg")
        if os.path.isfile(pcfg):
            with open(pcfg, encoding="utf-8") as f:
                for m in re.finditer(r"plugins/([^/\]]+)/", f.read()):
                    enabled.add(m.group(1))
        for name in sorted(os.listdir(pdir)):
            d = os.path.join(pdir, name)
            pc = os.path.join(d, "plugin.cfg")
            if not os.path.isfile(pc):
                continue
            title = name
            pj = os.path.join(d, "plugin.json")
            if os.path.isfile(pj):
                try:
                    with open(pj, encoding="utf-8") as f:
                        title = json.load(f).get("name") or name
                except (OSError, ValueError):
                    pass
            reader = Reader(DiskSource(d), self.path_maps(), label=name)
            cfg = reader.read_main(pc)
            out.append({"name": name, "title": title,
                        "default_on": name in enabled, "cfg": cfg})
        return out

    def python_dirs(self):
        dirs = [os.path.join(self.klipper, "extras")]
        pdir = os.path.join(self.klipper, "plugins")
        if os.path.isdir(pdir):
            for name in sorted(os.listdir(pdir)):
                d = os.path.join(pdir, name, "extras")
                if os.path.isdir(d):
                    dirs.append(d)
        return [d for d in dirs if os.path.isdir(d)]

    def modules(self):
        """{module_name: owner} for Kiln's Klipper extras ('kiln' or the
        plugin name)."""
        out = {}
        for d in self.python_dirs():
            owner = "kiln"
            if os.sep + "plugins" + os.sep in d:
                owner = "plugin " + os.path.basename(os.path.dirname(d))
            for f in sorted(os.listdir(d)):
                if f.endswith(".py") and not f.startswith("__"):
                    out[f[:-3]] = owner
        return out

    def commands(self):
        """{COMMAND: module} registered by Kiln's Klipper extras."""
        out = {}
        lit = re.compile(
            r"register_(?:mux_)?command\(\s*['\"]([A-Z0-9_]+)['\"]")
        meth = re.compile(r"def cmd_([A-Z][A-Z0-9_]*)\s*\(")
        for d in self.python_dirs():
            for f in sorted(os.listdir(d)):
                if not f.endswith(".py"):
                    continue
                try:
                    with open(os.path.join(d, f), encoding="utf-8",
                              errors="replace") as fh:
                        text = fh.read()
                except OSError:
                    continue
                for rx in (lit, meth):
                    for m in rx.finditer(text):
                        out.setdefault(m.group(1), f[:-3])
        return out


def find_kiln(path_arg):
    path = path_arg or os.environ.get("KILN_OS")
    if not path:
        raise InputError("Kiln's config: give --kiln PATH (a kiln-os "
                         "checkout) or set KILN_OS")
    return KilnTree(path)

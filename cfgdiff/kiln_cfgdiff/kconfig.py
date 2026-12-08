"""Klipper config reader that follows Klipper's own rules.

What Klipper does (klippy/configfile.py), and this module copies:

- Everything after a '#' on a line is a comment (also inside G-code).
- ';' starts a comment at the start of a line, or after whitespace.
- An option value goes on over the following lines that are indented more
  than the option's own line (G-code blocks); blank lines inside stay,
  comment-only lines are dropped, trailing blank lines are cut.
- Option names are case-insensitive (stored lowercase).
- [include path] is read at the point where it appears; the path is
  relative to the including file and may be a glob (matches sorted by
  name; no match is fine for a glob, an error for a plain path).
- A section name seen again (same file or a later one) merges: a later
  option replaces the earlier value, other options stay.
- The SAVE_CONFIG block (#*# lines) of the main file is read last, and
  its options that the regular config already sets are ignored.

Files come from a "file source": a directory on disk or the members of a
tar archive (read in memory, never extracted).
"""

import fnmatch
import glob as _glob
import os
import posixpath
import re
import tarfile

from . import klipper_data

AUTOSAVE_MARK = "SAVE_CONFIG"
SECTCRE = re.compile(r"\[(?P<header>.+)\]")
OPTCRE = re.compile(r"(?P<option>.*?)\s*(?P<vi>[=:])\s*(?P<value>.*)$")
CONFIG_SUFFIXES = (".cfg", ".conf", ".cfg.txt")


def has_magic(spec):
    return any(c in spec for c in "*?[")


# ---------------------------------------------------------------------------
# File sources
# ---------------------------------------------------------------------------

class DiskSource:
    """Files on disk. `base` is searched when an absolute include path
    from another machine (/opt/config/x.cfg) is not found as is."""

    def __init__(self, base=None):
        self.base = os.path.abspath(base) if base else None
        self._known = None
        self.label = self.base or ""

    join = staticmethod(os.path.join)
    dirname = staticmethod(os.path.dirname)
    isabs = staticmethod(os.path.isabs)

    def norm(self, path):
        return os.path.normpath(os.path.abspath(path))

    def isfile(self, path):
        return os.path.isfile(path)

    def read(self, path):
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().replace("\r\n", "\n")

    def size(self, path):
        try:
            return os.path.getsize(path)
        except OSError:
            return 0

    def glob(self, pattern):
        return sorted(p for p in _glob.glob(pattern) if os.path.isfile(p))

    def known_files(self):
        if self._known is None:
            self._known = []
            if self.base and os.path.isdir(self.base):
                count = 0
                for root, dirs, files in os.walk(self.base):
                    dirs[:] = sorted(d for d in dirs
                                     if not d.startswith(".")
                                     and d not in ("node_modules",
                                                   "__pycache__"))
                    for name in sorted(files):
                        self._known.append(os.path.join(root, name))
                        count += 1
                    if count > 20000:
                        break
        return self._known

    def display(self, path):
        if self.base:
            try:
                rel = os.path.relpath(path, self.base)
                if not rel.startswith(".."):
                    return rel
            except ValueError:
                pass
        return path


class MemorySource:
    """Files held in memory (members of a tar archive), posix paths."""

    def __init__(self, files, label=""):
        self.files = {}
        for name, data in files.items():
            self.files[posixpath.normpath(name.lstrip("/"))] = data
        self.label = label

    join = staticmethod(posixpath.join)
    dirname = staticmethod(posixpath.dirname)
    isabs = staticmethod(posixpath.isabs)

    def norm(self, path):
        return posixpath.normpath(path.lstrip("/")) if path else path

    def isfile(self, path):
        return self.norm(path) in self.files

    def read(self, path):
        data = self.files[self.norm(path)]
        if isinstance(data, bytes):
            data = data.decode("utf-8", errors="replace")
        return data.replace("\r\n", "\n")

    def size(self, path):
        return len(self.files.get(self.norm(path), b""))

    def glob(self, pattern):
        pattern = self.norm(pattern)
        pparts = pattern.split("/")
        out = []
        for name in self.files:
            nparts = name.split("/")
            if len(nparts) == len(pparts) and all(
                    fnmatch.fnmatchcase(n, p) for n, p in zip(nparts, pparts)):
                out.append(name)
        return sorted(out)

    def known_files(self):
        return sorted(self.files)

    def display(self, path):
        return path

    @classmethod
    def from_tar(cls, path, max_member=64 * 1024 * 1024):
        files = {}
        with tarfile.open(path, "r:*") as tar:
            for member in tar:
                if not member.isfile() or member.size > max_member:
                    continue
                name = member.name
                parts = posixpath.normpath(name.lstrip("/")).split("/")
                if ".." in parts:
                    continue
                f = tar.extractfile(member)
                if f is None:
                    continue
                files[name] = f.read()
        return cls(files, label=path)


# ---------------------------------------------------------------------------
# Config model
# ---------------------------------------------------------------------------

class Option:
    __slots__ = ("name", "value", "file", "line")

    def __init__(self, name, value, file, line):
        self.name = name
        self.value = value
        self.file = file
        self.line = line


class Section:
    def __init__(self, name):
        self.name = name
        self.type = klipper_data.section_type(name)
        self.options = {}
        self.sources = []  # (file, line) of each header

    def get(self, option, default=None):
        opt = self.options.get(option.lower())
        return opt.value if opt is not None else default

    def __contains__(self, option):
        return option.lower() in self.options

    @property
    def arg(self):
        """Second part of the name: 'stepper_x' for 'tmc2209 stepper_x'."""
        parts = self.name.split(None, 1)
        return parts[1].strip() if len(parts) > 1 else ""

    @property
    def files(self):
        seen = []
        for f, _ in self.sources:
            if f not in seen:
                seen.append(f)
        for opt in self.options.values():
            if opt.file not in seen:
                seen.append(opt.file)
        return seen


class Config:
    def __init__(self, label=""):
        self.label = label
        self.sections = {}  # insertion order = first appearance
        self.files = []  # files read, in order
        self.includes = []  # (from_file, spec, [resolved files])
        self.warnings = []
        self.autosave_sections = []
        self.source = None

    def section(self, name):
        return self.sections.get(name)

    def get(self, section, option, default=None):
        sec = self.sections.get(section)
        return sec.get(option, default) if sec else default

    def of_type(self, *types):
        return [s for s in self.sections.values() if s.type in types]

    def types(self):
        out = {}
        for s in self.sections.values():
            out.setdefault(s.type, []).append(s.name)
        return out

    def macros(self):
        """Upper-case macro name -> Section."""
        out = {}
        for s in self.sections.values():
            if s.type == "gcode_macro" and s.arg:
                out[s.arg.upper()] = s
        return out


def normalize_section_name(name):
    return " ".join(name.split())


# ---------------------------------------------------------------------------
# Reader
# ---------------------------------------------------------------------------

def split_autosave(text):
    """(regular_text, autosave_text) like Klipper's _find_autosave_data,
    but lenient about the exact header."""
    lines = text.split("\n")
    start = None
    for i, line in enumerate(lines):
        if line.startswith("#*#") and AUTOSAVE_MARK in line:
            start = i
            break
    if start is None:
        return text, ""
    regular = "\n".join(lines[:start])
    out = []
    for line in lines[start + 1:]:
        if line.startswith("#*# "):
            out.append(line[4:])
        elif line.startswith("#*#"):
            out.append(line[3:])
        elif line.strip():
            # anything after the block is ignored by Klipper as well
            break
    return regular, "\n".join(out)


def strip_inline_semicolon(line):
    """Cut a ';' comment that starts the line or follows whitespace."""
    idx = -1
    while True:
        idx = line.find(";", idx + 1)
        if idx == -1:
            return line
        if idx == 0 or line[idx - 1].isspace():
            return line[:idx]


class Reader:
    """Reads a config tree into a Config.

    path_maps: list of (prefix, replacement) applied to include specs
    before anything else (used to read Kiln's checkout, whose includes
    name the installed paths /usr/share/ad5x/...). A replacement of None
    drops the include silently.
    """

    def __init__(self, source, path_maps=(), label=""):
        self.source = source
        self.path_maps = list(path_maps)
        self.cfg = Config(label)
        self.cfg.source = source
        self._visiting = set()

    # -- public ------------------------------------------------------------

    def read_main(self, path):
        text = self._read(path)
        if text is None:
            self.cfg.warnings.append("can't read %s" % path)
            return self.cfg
        regular, autosave = split_autosave(text)
        self._parse_file(regular, path)
        if autosave.strip():
            self._apply_autosave(autosave)
        return self.cfg

    def read_more(self, path):
        """Read another top-level file into the same config (no root)."""
        text = self._read(path)
        if text is None:
            self.cfg.warnings.append("can't read %s" % path)
            return self.cfg
        regular, _ = split_autosave(text)
        self._parse_file(regular, path)
        return self.cfg

    # -- internals ---------------------------------------------------------

    def _read(self, path):
        try:
            return self.source.read(path)
        except (OSError, KeyError):
            return None

    def _disp(self, path):
        return self.source.display(path)

    def _parse_file(self, text, path):
        key = self.source.norm(path)
        if key in self._visiting:
            self.cfg.warnings.append("recursive include of %s skipped"
                                     % self._disp(path))
            return
        self._visiting.add(key)
        disp = self._disp(path)
        self.cfg.files.append(disp)
        state = _ParseState()
        for lineno, raw in enumerate(text.split("\n"), start=1):
            pos = raw.find("#")
            line = raw[:pos] if pos >= 0 else raw
            mo = SECTCRE.match(line)
            header = mo.group("header") if mo else None
            if header and header.startswith("include "):
                state.finish(self.cfg)
                state = _ParseState()  # Klipper starts a new chunk here
                self._include(path, header[8:].strip())
                continue
            state.feed(line, lineno, disp, self.cfg)
        state.finish(self.cfg)
        self._visiting.discard(key)

    def _map(self, spec):
        for prefix, repl in self.path_maps:
            if spec == prefix or (prefix.endswith("/")
                                  and spec.startswith(prefix)):
                if repl is None:
                    return None
                return repl + spec[len(prefix):]
        return spec

    def _include(self, from_path, spec):
        mapped = self._map(spec)
        if mapped is None:
            self.cfg.includes.append((self._disp(from_path), spec, []))
            return
        src = self.source
        if src.isabs(mapped) and not isinstance(src, MemorySource):
            pattern = mapped
        else:
            pattern = src.join(src.dirname(from_path), mapped)
        found = src.glob(pattern)
        orig = getattr(self, "_orig", None)
        if orig is None:
            orig = self._orig = {}
        if not found and src.isabs(spec):
            found = self._suffix_match(spec)
            for f in found:
                orig.setdefault(f, spec)
        elif not found and from_path in orig:
            # a relative include inside a file found by its printer path:
            # resolve it against that printer path
            full = posixpath.join(posixpath.dirname(orig[from_path]), spec)
            found = self._suffix_match(full)
            for f in found:
                orig.setdefault(f, full)
        disp_found = [self._disp(f) for f in found]
        self.cfg.includes.append((self._disp(from_path), spec, disp_found))
        if not found:
            if not has_magic(spec):
                self.cfg.warnings.append(
                    "include not found: [include %s] in %s"
                    % (spec, self._disp(from_path)))
            return
        for f in found:
            text = self._read(f)
            if text is None:
                self.cfg.warnings.append("can't read %s" % self._disp(f))
                continue
            self._parse_file(text, f)

    def _suffix_match(self, spec):
        """An absolute path from the printer (/opt/config/a.cfg): look for
        files in the source whose path ends the same way."""
        parts = [p for p in spec.split("/") if p]
        known = self.source.known_files()
        # kiln-survey stores files from outside the config folder as
        # raw/klipper/outside/<path with / turned into _>
        flat = "outside/" + spec.replace("/", "_")
        hits = sorted(k for k in known if fnmatch.fnmatchcase(
            k.replace(os.sep, "/"), "*/" + flat))
        if hits:
            return hits
        for n in range(len(parts), 0, -1):
            tail = parts[-n:]
            hits = []
            for k in known:
                kparts = k.replace(os.sep, "/").split("/")
                if len(kparts) < n:
                    continue
                if all(fnmatch.fnmatchcase(a, b)
                       for a, b in zip(kparts[-n:], tail)):
                    hits.append(k)
            if hits and (n > 1 or len(hits) == 1 or has_magic(tail[-1])):
                return sorted(hits)
            if hits:
                break
        return []

    def _apply_autosave(self, text):
        tmp = Config()
        state = _ParseState()
        for lineno, raw in enumerate(text.split("\n"), start=1):
            pos = raw.find("#")
            line = raw[:pos] if pos >= 0 else raw
            state.feed(line, lineno, "SAVE_CONFIG", tmp)
        state.finish(tmp)
        for name, sec in tmp.sections.items():
            target = self.cfg.sections.get(name)
            added = False
            for oname, opt in sec.options.items():
                if target is not None and oname in target.options:
                    continue  # Klipper comments these out
                if target is None:
                    target = Section(name)
                    self.cfg.sections[name] = target
                    target.sources.append(("SAVE_CONFIG", opt.line))
                target.options[oname] = opt
                added = True
            if target is None:
                target = Section(name)
                target.sources.append(("SAVE_CONFIG", 0))
                self.cfg.sections[name] = target
                added = True
            if added:
                self.cfg.autosave_sections.append(name)


class _ParseState:
    """configparser's line loop for one chunk."""

    def __init__(self):
        self.section = None
        self.opt = None
        self.opt_lines = None
        self.indent = None

    def feed(self, line, lineno, disp, cfg):
        stripped = line.strip()
        comment = False
        if stripped.startswith(";"):
            comment = True
            value = ""
        else:
            value = strip_inline_semicolon(line).strip()
            comment = value != line.strip() and not value
        if not value:
            if (not comment and self.opt is not None
                    and self.opt_lines is not None):
                self.opt_lines.append("")
            return
        cur_indent = len(line) - len(line.lstrip())
        if (self.section is not None and self.opt is not None
                and self.indent is not None and cur_indent > self.indent):
            self.opt_lines.append(value)
            return
        self._close_option()
        self.indent = cur_indent
        mo = SECTCRE.match(value)
        if mo:
            name = normalize_section_name(mo.group("header"))
            sec = cfg.sections.get(name)
            if sec is None:
                sec = Section(name)
                cfg.sections[name] = sec
            sec.sources.append((disp, lineno))
            self.section = sec
            self.opt = None
            return
        if self.section is None:
            cfg.warnings.append("%s:%d: line outside any section: %s"
                                % (disp, lineno, value[:60]))
            return
        mo = OPTCRE.match(value)
        if not mo or not mo.group("option").strip():
            cfg.warnings.append("%s:%d: not an option line: %s"
                                % (disp, lineno, value[:60]))
            return
        name = mo.group("option").rstrip().lower()
        self.opt = Option(name, None, disp, lineno)
        self.opt_lines = [mo.group("value").strip()]

    def _close_option(self):
        if self.opt is not None and self.section is not None:
            self.opt.value = "\n".join(self.opt_lines).rstrip()
            self.section.options[self.opt.name] = self.opt
        self.opt = None
        self.opt_lines = None

    def finish(self, cfg):
        self._close_option()


# ---------------------------------------------------------------------------
# Pins
# ---------------------------------------------------------------------------

def is_pin_option(option):
    return (option == "pin" or option == "pins" or option.endswith("_pin")
            or option.endswith("_pins"))


class Pin:
    __slots__ = ("raw", "mcu", "name", "mods", "resolved")

    def __init__(self, raw, mcu, name, mods):
        self.raw = raw
        self.mcu = mcu
        self.name = name
        self.mods = mods  # sorted string of ! ^ ~
        self.resolved = name

    def key(self):
        return (self.mcu, self.resolved.upper())

    def text(self):
        r = "%s%s" % (self.mods, self.resolved)
        if self.mcu != "mcu":
            r = "%s%s:%s" % (self.mods, self.mcu, self.resolved)
        return r


def parse_pin(value):
    v = value.strip()
    mods = ""
    while v and v[0] in "!^~ ":
        if v[0] != " ":
            mods += v[0]
        v = v[1:]
    mcu = "mcu"
    if ":" in v:
        chip, name = v.split(":", 1)
        mcu, v = chip.strip(), name.strip()
    return Pin(value.strip(), mcu, v.strip(), "".join(sorted(mods)))


def board_aliases(cfg):
    """{mcu: {alias: pin}} from [board_pins] sections."""
    out = {}
    for sec in cfg.of_type("board_pins"):
        mcus = [m.strip() for m in (sec.get("mcu") or "mcu").split(",")
                if m.strip()]
        pairs = {}
        for oname, opt in sec.options.items():
            if not oname.startswith("aliases"):
                continue
            for item in re.split(r"[,\n]", opt.value or ""):
                if "=" in item:
                    a, p = item.split("=", 1)
                    pairs[a.strip()] = p.strip()
        for m in mcus:
            out.setdefault(m, {}).update(pairs)
    return out


def section_pins(sec, aliases):
    """{option: [Pin, ...]} for the pin options of a section."""
    out = {}
    for oname, opt in sec.options.items():
        if not is_pin_option(oname) or not opt.value:
            continue
        values = [opt.value]
        if oname.endswith("_pins") or oname == "pins":
            values = [v for v in re.split(r"[,\n]", opt.value) if v.strip()]
        pins = []
        for v in values:
            p = parse_pin(v)
            table = aliases.get(p.mcu, {})
            if p.name in table:
                p.resolved = table[p.name]
            else:
                low = {k.lower(): val for k, val in table.items()}
                p.resolved = low.get(p.name.lower(), p.name)
            pins.append(p)
        out[oname] = pins
    return out


# ---------------------------------------------------------------------------
# G-code command words
# ---------------------------------------------------------------------------

_JINJA_STMT = re.compile(r"\{%.*?%\}")
_JINJA_CMT = re.compile(r"\{#.*?#\}")
_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_GMT = re.compile(r"^([GMTgmt]\d+)(?:\.\d+)?")


def command_word(line):
    """The command a G-code (or macro) line runs, or None."""
    s = line.strip()
    if not s or s[0] in ";[":
        return None
    s = _JINJA_CMT.sub("", _JINJA_STMT.sub("", s)).strip()
    s = strip_inline_semicolon(s).strip()
    if not s or s[0] in "{'\"[(":
        return None
    if re.match(r"^[Nn]\d+\s", s):
        s = s.split(None, 1)[1] if len(s.split(None, 1)) > 1 else ""
    m = _GMT.match(s)
    if m:
        return m.group(1).upper()
    m = _TOKEN.match(s)
    if not m:
        return None
    word = m.group(0)
    rest = s[m.end():]
    if rest and not (rest[0].isspace() or rest[0] in "{="):
        return None
    if word != word.upper():
        return None  # Jinja text, not a command
    if word.isdigit():
        return None
    return word


def gcode_commands(text):
    """Ordered unique command words in a block of G-code."""
    seen = {}
    for line in text.split("\n"):
        w = command_word(line)
        if w and w not in seen:
            seen[w] = None
    return list(seen)

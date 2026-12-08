"""A small TOML writer for profiles (tomllib only reads).

Handles what profiles use: tables, arrays of tables, strings, integers,
floats, booleans and lists of scalars. Key order is kept. A table is
written as its plain keys, then its sub-tables, then its arrays of tables.
`comments` maps a dotted table path ("storage", "mcus") to a comment line
written above that table's header.
"""

import math
import re

_BARE = re.compile(r"^[A-Za-z0-9_-]+$")


def _key(k):
    return k if _BARE.match(k) else _str(k)


def _str(s):
    out = ['"']
    for ch in s:
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            raise ValueError("TOML can't hold NaN or infinity here")
        return repr(v)
    if isinstance(v, str):
        return _str(v)
    if isinstance(v, (list, tuple)):
        if any(isinstance(x, dict) for x in v):
            raise ValueError("a list of tables must be a top-level array of tables")
        return "[" + ", ".join(value(x) for x in v) + "]"
    raise ValueError(f"can't write {type(v).__name__} as TOML")


def _is_aot(v):
    return isinstance(v, list) and v and all(isinstance(x, dict) for x in v)


def _emit(table, path, lines, comments):
    plain = [(k, v) for k, v in table.items() if not isinstance(v, dict) and not _is_aot(v)]
    subs = [(k, v) for k, v in table.items() if isinstance(v, dict)]
    aots = [(k, v) for k, v in table.items() if _is_aot(v)]
    for k, v in plain:
        lines.append(f"{_key(k)} = {value(v)}")
    for k, v in subs:
        p = path + [k]
        dotted = ".".join(p)
        lines.append("")
        if dotted in comments:
            lines.extend("# " + c if c else "#" for c in comments[dotted].splitlines())
        lines.append("[" + ".".join(_key(x) for x in p) + "]")
        _emit(v, p, lines, comments)
    for k, items in aots:
        p = path + [k]
        dotted = ".".join(p)
        if dotted in comments:
            lines.append("")
            lines.extend("# " + c if c else "#" for c in comments[dotted].splitlines())
        for item in items:
            lines.append("")
            lines.append("[[" + ".".join(_key(x) for x in p) + "]]")
            _emit(item, p, lines, comments)


def dumps(data, header=None, comments=None):
    lines = []
    if header:
        lines.extend("# " + c if c else "#" for c in header.splitlines())
        lines.append("")
    _emit(data, [], lines, comments or {})
    text = "\n".join(lines).strip("\n") + "\n"
    return re.sub(r"\n{3,}", "\n\n", text)

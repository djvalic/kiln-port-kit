"""A tiny read-only flattened device tree (DTB / FIT) parser."""

import re
import struct

MAGIC = 0xD00DFEED
MAGIC_BYTES = b"\xd0\x0d\xfe\xed"

FDT_BEGIN_NODE = 1
FDT_END_NODE = 2
FDT_PROP = 3
FDT_NOP = 4
FDT_END = 9


class FdtError(Exception):
    pass


class Node:
    __slots__ = ("name", "props", "children")

    def __init__(self, name):
        self.name = name
        self.props = {}
        self.children = []

    def child(self, name):
        for c in self.children:
            if c.name == name or c.name.split("@")[0] == name:
                return c
        return None

    def string(self, prop):
        v = self.props.get(prop)
        if v is None:
            return None
        return v.split(b"\x00")[0].decode("utf-8", "replace")

    def strings(self, prop):
        v = self.props.get(prop)
        if not v:
            return []
        return [s.decode("utf-8", "replace") for s in v.rstrip(b"\x00").split(b"\x00") if s]

    def u32(self, prop):
        v = self.props.get(prop)
        if v is None or len(v) < 4:
            return None
        return struct.unpack(">I", v[:4])[0]


def header(buf, off=0):
    """Return (totalsize, off_struct, off_strings, size_strings, size_struct, version) or None."""
    if len(buf) < off + 40 or buf[off:off + 4] != MAGIC_BYTES:
        return None
    (_magic, total, ostruct, ostrings, _rsv, version, _last, _cpu,
     sstrings, sstruct) = struct.unpack_from(">10I", buf, off)
    return total, ostruct, ostrings, sstrings, sstruct, version


def valid_at(buf, off=0):
    """Plausibility check of a DTB header at off (used when carving)."""
    h = header(buf, off)
    if h is None:
        return 0
    total, ostruct, ostrings, sstrings, sstruct, version = h
    if not (16 <= version <= 17) or total < 40 or off + total > len(buf):
        return 0
    if ostruct >= total or ostrings > total or ostrings + sstrings > total:
        return 0
    if version >= 17 and ostruct + sstruct > total:
        return 0
    if total > 64 << 20:
        return 0
    return total


def parse(buf):
    """Parse a DTB from bytes; returns the root Node."""
    h = header(buf)
    if h is None:
        raise FdtError("not a device tree (bad magic)")
    total, ostruct, ostrings, sstrings, _sstruct, _version = h
    if total > len(buf):
        raise FdtError("device tree is cut short")
    strings = buf[ostrings:ostrings + sstrings]
    pos = ostruct
    stack = []
    root = None
    end = total
    while pos + 4 <= end:
        tok = struct.unpack_from(">I", buf, pos)[0]
        pos += 4
        if tok == FDT_BEGIN_NODE:
            z = buf.find(b"\x00", pos, end)
            if z < 0:
                raise FdtError("bad node name")
            name = buf[pos:z].decode("utf-8", "replace")
            pos = (z + 4) & ~3
            node = Node(name)
            if stack:
                stack[-1].children.append(node)
            elif root is None:
                root = node
            else:
                raise FdtError("more than one root node")
            stack.append(node)
            if len(stack) > 64:
                raise FdtError("tree too deep")
        elif tok == FDT_END_NODE:
            if not stack:
                raise FdtError("unbalanced END_NODE")
            stack.pop()
        elif tok == FDT_PROP:
            if pos + 8 > end:
                raise FdtError("bad property")
            ln, nameoff = struct.unpack_from(">II", buf, pos)
            pos += 8
            if pos + ln > end or not stack:
                raise FdtError("bad property length")
            z = strings.find(b"\x00", nameoff)
            pname = strings[nameoff:z if z >= 0 else None].decode("utf-8", "replace")
            stack[-1].props[pname] = bytes(buf[pos:pos + ln])
            pos = (pos + ln + 3) & ~3
        elif tok == FDT_NOP:
            continue
        elif tok == FDT_END:
            break
        else:
            raise FdtError("bad token 0x%x" % tok)
    if root is None:
        raise FdtError("empty device tree")
    return root


def summary(buf):
    """Return {'model', 'compatible', 'is_fit'} for a DTB blob."""
    root = parse(buf)
    return {
        "model": root.string("model"),
        "compatible": root.strings("compatible"),
        "is_fit": root.child("images") is not None,
    }


_DTS_MODEL = re.compile(r'^\s*model\s*=\s*"([^"]*)"\s*;', re.M)
_DTS_COMPAT = re.compile(r'^\s*compatible\s*=\s*((?:"[^"]*"\s*,?\s*)+);', re.M)


def dts_summary(text):
    """model/compatible of the root node of a .dts source (best effort: first match)."""
    m = _DTS_MODEL.search(text)
    c = _DTS_COMPAT.search(text)
    return {
        "model": m.group(1) if m else None,
        "compatible": re.findall(r'"([^"]*)"', c.group(1)) if c else [],
    }

"""Pure-Python read-only cramfs extractor (little-endian, 4 KiB pages)."""

import stat
import struct
import zlib

from .util import FormatError, make_dirs, open_new, safe_path

MAGIC = 0x28CD3D45
PAGE = 4096


def find_super(buf):
    for off in (0, 512):
        if len(buf) >= off + 76 and struct.unpack_from("<I", buf, off)[0] == MAGIC:
            return off
    return None


def _inode(data, off):
    if off + 12 > len(data):
        raise FormatError("cramfs: inode out of range")
    mode, _uid, sg, no = struct.unpack_from("<HHII", data, off)
    size = sg & 0xFFFFFF
    namelen = (no & 0x3F) * 4
    offset = (no >> 6) * 4
    name = data[off + 12:off + 12 + namelen].rstrip(b"\x00")
    return mode, size, offset, name, off + 12 + namelen


def _file_data(data, offset, size):
    nblocks = (size + PAGE - 1) // PAGE
    ptrs = struct.unpack_from("<%dI" % nblocks, data, offset) if nblocks else ()
    start = offset + 4 * nblocks
    for end in ptrs:
        if end < start or end > len(data):
            raise FormatError("cramfs: bad block pointer")
        if end == start:
            yield bytes(min(PAGE, size))
        else:
            yield zlib.decompress(data[start:end])
        size -= PAGE
        start = end


def extract(ctx, image, dest, symlinks):
    with open(image, "rb") as f:
        data = f.read()
    sb = find_super(data)
    if sb is None:
        raise FormatError("not a little-endian cramfs image")
    flags = struct.unpack_from("<I", data, sb + 8)[0]
    if flags & ~0x3:
        ctx.note("cramfs: unusual flags 0x%x; extraction may be incomplete" % flags)
    counts = {"files": 0, "dirs": 0, "symlinks": 0, "skipped_special": 0}
    make_dirs(ctx, dest)
    mode, size, offset, _name, _ = _inode(data, sb + 64)
    if not stat.S_ISDIR(mode):
        raise FormatError("cramfs: root is not a directory")
    stack = [("", offset, size, 0)]
    while stack:
        rel, off, size, depth = stack.pop()
        if depth > 128:
            raise FormatError("cramfs: tree too deep")
        end = off + size
        while off < end:
            mode, csize, coff, name, off = _inode(data, off)
            name = name.decode("utf-8", "surrogateescape")
            child = rel + "/" + name if rel else name
            target = safe_path(dest, child)
            if target is None:
                ctx.note("cramfs: refused unsafe name %r" % child)
                continue
            if stat.S_ISDIR(mode):
                make_dirs(ctx, target)
                counts["dirs"] += 1
                if csize:
                    stack.append((child, coff, csize, depth + 1))
            elif stat.S_ISREG(mode):
                with open_new(ctx, target, 0o755 if mode & 0o111 else 0o644) as out:
                    if csize:
                        for chunk in _file_data(data, coff, csize):
                            ctx.charge(nbytes=len(chunk))
                            out.write(chunk)
                counts["files"] += 1
            elif stat.S_ISLNK(mode):
                t = b"".join(_file_data(data, coff, csize)) if csize else b""
                symlinks.append((child, t.decode("utf-8", "surrogateescape")))
                counts["symlinks"] += 1
            else:
                counts["skipped_special"] += 1
    return counts

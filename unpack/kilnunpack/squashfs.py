"""Pure-Python read-only squashfs 4.0 extractor (fallback when unsquashfs is missing).

Supports gzip, xz, lzma, lzo (pure Python) and zstd (Python 3.14+
compression.zstd). lz4 needs unsquashfs. Files, directories and symlinks
only: device nodes, fifos and sockets are skipped, symlinks are recorded,
never created.
"""

import lzma
import struct
import zlib

from . import lzo
from .util import FormatError, LimitError, make_dirs, open_new, safe_path

COMP_NAMES = {1: "gzip", 2: "lzma", 3: "lzo", 4: "xz", 5: "lz4", 6: "zstd"}
META_SIZE = 8192
NO_FRAG = 0xFFFFFFFF


def _zstd():
    try:
        from compression import zstd  # Python 3.14+
        return zstd
    except ImportError:
        return None


def superblock(buf):
    if len(buf) < 96 or buf[:4] != b"hsqs":
        return None
    f = struct.unpack_from("<IIIIIHHHHHHQQQQQQQQ", buf, 0)
    keys = ("magic", "inodes", "mtime", "block_size", "frags", "compression",
            "block_log", "flags", "id_count", "major", "minor", "root_inode",
            "bytes_used", "id_table", "xattr_table", "inode_table", "dir_table",
            "frag_table", "export_table")
    sb = dict(zip(keys, f))
    sb["compression_name"] = COMP_NAMES.get(sb["compression"], "unknown(%d)" % sb["compression"])
    return sb


class Reader:
    def __init__(self, path):
        self.f = open(path, "rb")
        self.sb = superblock(self.f.read(96))
        if self.sb is None:
            raise FormatError("not a little-endian squashfs image")
        if self.sb["major"] != 4:
            raise FormatError("squashfs %d.%d: only 4.x is supported by the built-in reader"
                              % (self.sb["major"], self.sb["minor"]))
        c = self.sb["compression"]
        if c == 5:
            raise FormatError("squashfs uses lz4: the built-in reader can't, install unsquashfs")
        if c == 6 and _zstd() is None:
            raise FormatError("squashfs uses zstd: needs Python 3.14+ or unsquashfs")
        if c not in COMP_NAMES:
            raise FormatError("squashfs: unknown compressor %d" % c)
        self.block_size = self.sb["block_size"]
        self._meta_cache = {}
        self._frags = None

    def close(self):
        self.f.close()

    # -- low level -----------------------------------------------------
    def _decompress(self, data, expect=None):
        c = self.sb["compression"]
        limit = max(self.block_size, META_SIZE) + 64
        try:
            if c == 1:
                d = zlib.decompressobj()
                out = d.decompress(data, limit)
            elif c == 4:
                out = lzma.LZMADecompressor(lzma.FORMAT_XZ).decompress(data, limit)
            elif c == 2:
                out = lzma.LZMADecompressor(lzma.FORMAT_ALONE).decompress(data, limit)
            elif c == 3:
                out = lzo.decompress(data, max_out=limit)
            elif c == 6:
                out = _zstd().ZstdDecompressor().decompress(data, limit)
            else:
                raise FormatError("unsupported compressor")
        except (zlib.error, lzma.LZMAError, lzo.LzoError, Exception) as e:
            if isinstance(e, FormatError):
                raise
            raise FormatError("squashfs: decompression failed: %s" % e)
        return out

    def _read(self, off, n):
        self.f.seek(off)
        b = self.f.read(n)
        if len(b) != n:
            raise FormatError("squashfs image is cut short")
        return b

    def _meta_block(self, pos):
        """Decompress the metadata block at absolute pos; return (data, next_pos)."""
        hit = self._meta_cache.get(pos)
        if hit is not None:
            return hit
        hdr = struct.unpack("<H", self._read(pos, 2))[0]
        size = hdr & 0x7FFF
        raw = self._read(pos + 2, size)
        data = raw if hdr & 0x8000 else self._decompress(raw)
        res = (data, pos + 2 + size)
        if len(self._meta_cache) > 4096:
            self._meta_cache.clear()
        self._meta_cache[pos] = res
        return res

    def _meta_read(self, pos, offset, n):
        """Read n bytes of metadata starting at block pos + offset; returns (bytes, pos, offset)."""
        out = bytearray()
        while len(out) < n:
            data, nxt = self._meta_block(pos)
            take = data[offset:offset + (n - len(out))]
            out += take
            offset += len(take)
            if offset >= len(data):
                if len(out) < n and not data:
                    raise FormatError("squashfs: empty metadata block")
                pos, offset = nxt, 0
        return bytes(out), pos, offset

    # -- inodes --------------------------------------------------------
    def inode(self, ref):
        pos = self.sb["inode_table"] + (ref >> 16)
        off = ref & 0xFFFF
        hdr, pos, off = self._meta_read(pos, off, 16)
        itype, mode, _uid, _gid, _mtime, ino = struct.unpack("<HHHHII", hdr)
        node = {"type": itype, "mode": mode, "ino": ino}
        if itype == 1:
            b, pos, off = self._meta_read(pos, off, 16)
            blk, _nl, size, boff, _parent = struct.unpack("<IIHHI", b)
            node.update(kind="dir", block=blk, size=size, offset=boff)
        elif itype == 8:
            b, pos, off = self._meta_read(pos, off, 24)
            _nl, size, blk, _parent, _ic, boff, _x = struct.unpack("<IIIIHHI", b)
            node.update(kind="dir", block=blk, size=size, offset=boff)
        elif itype in (2, 9):
            if itype == 2:
                b, pos, off = self._meta_read(pos, off, 16)
                start, frag, foff, size = struct.unpack("<IIII", b)
            else:
                b, pos, off = self._meta_read(pos, off, 40)
                start, size, _sparse, _nl, frag, foff, _x = struct.unpack("<QQQIIII", b)
            bs = self.block_size
            nblocks = size // bs if frag != NO_FRAG else (size + bs - 1) // bs
            if nblocks > (1 << 24):
                raise FormatError("squashfs: implausible file size")
            b, pos, off = self._meta_read(pos, off, 4 * nblocks)
            sizes = struct.unpack("<%dI" % nblocks, b) if nblocks else ()
            node.update(kind="file", start=start, size=size, frag=frag, frag_off=foff,
                        blocks=sizes)
        elif itype in (3, 10):
            b, pos, off = self._meta_read(pos, off, 8)
            _nl, tsize = struct.unpack("<II", b)
            if tsize > 65536:
                raise FormatError("squashfs: implausible symlink")
            target, pos, off = self._meta_read(pos, off, tsize)
            node.update(kind="symlink", target=target.decode("utf-8", "surrogateescape"))
        else:
            node.update(kind="special")
        return node

    def listdir(self, node):
        """Yield (name, inode_ref) for a directory inode."""
        size = node["size"] - 3
        if size <= 0:
            return
        data, _, _ = self._meta_read(self.sb["dir_table"] + node["block"], node["offset"], size)
        p = 0
        while p + 12 <= len(data):
            count, start, _base = struct.unpack_from("<IIi", data, p)
            p += 12
            for _ in range(count + 1):
                if p + 8 > len(data):
                    raise FormatError("squashfs: directory listing cut short")
                eoff, _inc, _etype, nsize = struct.unpack_from("<HhHH", data, p)
                p += 8
                name = data[p:p + nsize + 1]
                p += nsize + 1
                yield name.decode("utf-8", "surrogateescape"), (start << 16) | eoff

    # -- file data -----------------------------------------------------
    def _fragment(self, idx):
        if self._frags is None:
            self._frags = {}
        if idx in self._frags:
            return self._frags[idx]
        ptr_off = self.sb["frag_table"] + 8 * (idx // 512)
        mpos = struct.unpack("<Q", self._read(ptr_off, 8))[0]
        entry, _, _ = self._meta_read(mpos, 16 * (idx % 512), 16)
        start, size, _ = struct.unpack("<QII", entry)
        raw = self._read(start, size & 0xFFFFFF)
        data = raw if size & (1 << 24) else self._decompress(raw)
        if len(self._frags) > 64:
            self._frags.clear()
        self._frags[idx] = data
        return data

    def file_chunks(self, node):
        pos = node["start"]
        left = node["size"]
        bs = self.block_size
        for bsz in node["blocks"]:
            n = min(bs, left)
            real = bsz & 0xFFFFFF
            if real == 0:
                yield bytes(n)
            else:
                raw = self._read(pos, real)
                pos += real
                data = raw if bsz & (1 << 24) else self._decompress(raw)
                yield data[:n]
            left -= n
        if left > 0 and node["frag"] != NO_FRAG:
            frag = self._fragment(node["frag"])
            yield frag[node["frag_off"]:node["frag_off"] + left]


def extract(ctx, image, dest, symlinks):
    """Extract a squashfs image into dest. Returns a dict of counts."""
    r = Reader(image)
    counts = {"files": 0, "dirs": 0, "symlinks": 0, "skipped_special": 0}
    try:
        root = r.inode(r.sb["root_inode"])
        if root.get("kind") != "dir":
            raise FormatError("squashfs: root is not a directory")
        make_dirs(ctx, dest)
        stack = [("", root, 0)]
        seen = set()
        while stack:
            rel, node, depth = stack.pop()
            if depth > 128:
                raise FormatError("squashfs: directory tree too deep")
            key = (node["block"], node["offset"])
            if key in seen:
                continue
            seen.add(key)
            for name, ref in r.listdir(node):
                child_rel = rel + "/" + name if rel else name
                target = safe_path(dest, child_rel)
                if target is None:
                    ctx.note("squashfs: refused unsafe name %r" % child_rel)
                    continue
                child = r.inode(ref)
                kind = child["kind"]
                if kind == "dir":
                    make_dirs(ctx, target)
                    counts["dirs"] += 1
                    stack.append((child_rel, child, depth + 1))
                elif kind == "file":
                    if child["size"] > ctx.limits.max_file_bytes:
                        raise LimitError("single file size limit reached in squashfs")
                    with open_new(ctx, target, 0o755 if child["mode"] & 0o111 else 0o644) as out:
                        for chunk in r.file_chunks(child):
                            ctx.charge(nbytes=len(chunk))
                            out.write(chunk)
                    counts["files"] += 1
                elif kind == "symlink":
                    symlinks.append((child_rel, child["target"]))
                    counts["symlinks"] += 1
                else:
                    counts["skipped_special"] += 1
    finally:
        r.close()
    return counts

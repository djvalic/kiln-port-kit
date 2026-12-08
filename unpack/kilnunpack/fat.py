"""Pure-Python read-only FAT12/16/32 extractor (with long file names)."""

import struct

from .util import FormatError, make_dirs, open_new, safe_path


def bpb(buf):
    """Parse the boot sector; None if it doesn't look like FAT."""
    if len(buf) < 512 or buf[510:512] != b"\x55\xaa":
        return None
    if buf[0] not in (0xEB, 0xE9):
        return None
    bps, spc, rsv, nfats, rootents, tot16, _media, fsz16 = struct.unpack_from("<HBHBHHBH", buf, 11)
    tot32 = struct.unpack_from("<I", buf, 32)[0]
    if bps not in (512, 1024, 2048, 4096) or spc == 0 or spc & (spc - 1) or nfats == 0 or rsv == 0:
        return None
    fsz = fsz16 or struct.unpack_from("<I", buf, 36)[0]
    total = tot16 or tot32
    if fsz == 0 or total == 0:
        return None
    root_secs = (rootents * 32 + bps - 1) // bps
    data_start = rsv + nfats * fsz + root_secs
    if data_start >= total:
        return None
    clusters = (total - data_start) // spc
    kind = 12 if clusters < 4085 else 16 if clusters < 65525 else 32
    return {
        "bps": bps, "spc": spc, "rsv": rsv, "nfats": nfats, "rootents": rootents,
        "fatsz": fsz, "total": total, "data_start": data_start, "clusters": clusters,
        "fat": kind, "root_clus": struct.unpack_from("<I", buf, 44)[0] if kind == 32 else 0,
    }


class Fat:
    def __init__(self, f, b):
        self.f = f
        self.b = b
        f.seek(b["rsv"] * b["bps"])
        self.table = f.read(b["fatsz"] * b["bps"])
        self.csize = b["spc"] * b["bps"]

    def next(self, c):
        k = self.b["fat"]
        if k == 32:
            if 4 * c + 4 > len(self.table):
                return None
            v = struct.unpack_from("<I", self.table, 4 * c)[0] & 0x0FFFFFFF
            return None if v >= 0x0FFFFFF8 or v < 2 else v
        if k == 16:
            if 2 * c + 2 > len(self.table):
                return None
            v = struct.unpack_from("<H", self.table, 2 * c)[0]
            return None if v >= 0xFFF8 or v < 2 else v
        o = c + c // 2
        if o + 2 > len(self.table):
            return None
        v = struct.unpack_from("<H", self.table, o)[0]
        v = v >> 4 if c & 1 else v & 0xFFF
        return None if v >= 0xFF8 or v < 2 else v

    def chain(self, c):
        seen = set()
        while c is not None and 2 <= c < self.b["clusters"] + 2:
            if c in seen:
                raise FormatError("FAT: cluster loop")
            seen.add(c)
            yield c
            c = self.next(c)

    def read_cluster(self, c):
        self.f.seek((self.b["data_start"] + (c - 2) * self.b["spc"]) * self.b["bps"])
        return self.f.read(self.csize)

    def root_bytes(self):
        if self.b["fat"] == 32:
            return b"".join(self.read_cluster(c) for c in self.chain(self.b["root_clus"]))
        b = self.b
        self.f.seek((b["rsv"] + b["nfats"] * b["fatsz"]) * b["bps"])
        return self.f.read(b["rootents"] * 32)


def _entries(data):
    lfn = []
    for p in range(0, len(data) - 31, 32):
        e = data[p:p + 32]
        if e[0] == 0:
            break
        if e[0] == 0xE5:
            lfn = []
            continue
        attr = e[11]
        if attr == 0x0F:
            part = e[1:11] + e[14:26] + e[28:32]
            if e[0] & 0x40:
                lfn = []
            lfn.insert(0, part)
            continue
        if attr & 0x08:
            lfn = []
            continue
        if lfn:
            raw = b"".join(lfn).decode("utf-16-le", "replace")
            name = raw.split("\x00")[0]
        else:
            base = e[0:8].rstrip(b" ").decode("latin-1")
            ext = e[8:11].rstrip(b" ").decode("latin-1")
            if e[12] & 0x08:
                base = base.lower()
            if e[12] & 0x10:
                ext = ext.lower()
            name = base + ("." + ext if ext else "")
        lfn = []
        if name in (".", ".."):
            continue
        clus = (struct.unpack_from("<H", e, 20)[0] << 16) | struct.unpack_from("<H", e, 26)[0]
        size = struct.unpack_from("<I", e, 28)[0]
        yield name, bool(attr & 0x10), clus, size


def extract(ctx, image, dest, symlinks, offset=0):
    with open(image, "rb") as f:
        f.seek(offset)
        b = bpb(f.read(512))
        if b is None:
            raise FormatError("not a FAT file system")
        if offset:
            raise FormatError("FAT at an offset: extract the partition first")
        fs = Fat(f, b)
        counts = {"files": 0, "dirs": 0, "symlinks": 0, "skipped_special": 0, "fat": b["fat"]}
        make_dirs(ctx, dest)
        stack = [("", fs.root_bytes(), 0)]
        while stack:
            rel, data, depth = stack.pop()
            if depth > 64:
                raise FormatError("FAT: tree too deep")
            for name, is_dir, clus, size in _entries(data):
                child = rel + "/" + name if rel else name
                target = safe_path(dest, child)
                if target is None:
                    ctx.note("FAT: refused unsafe name %r" % child)
                    continue
                if is_dir:
                    make_dirs(ctx, target)
                    counts["dirs"] += 1
                    if clus >= 2:
                        sub = b"".join(fs.read_cluster(c) for c in fs.chain(clus))
                        stack.append((child, sub, depth + 1))
                    continue
                with open_new(ctx, target) as out:
                    left = size
                    if clus >= 2 and left:
                        for c in fs.chain(clus):
                            chunk = fs.read_cluster(c)[:left]
                            ctx.charge(nbytes=len(chunk))
                            out.write(chunk)
                            left -= len(chunk)
                            if left <= 0:
                                break
                counts["files"] += 1
    return counts

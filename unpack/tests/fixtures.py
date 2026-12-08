"""Synthetic test fixtures, built at test time. No vendor files are used."""

import gzip
import io
import json
import os
import struct
import tarfile
import zlib


def fdt_build(root):
    """Build a DTB. root = (name, {prop: bytes|str|list[str]|int}, [children])."""
    strings = bytearray()
    offs = {}
    st = bytearray()

    def sidx(name):
        if name not in offs:
            offs[name] = len(strings)
            strings.extend(name.encode() + b"\x00")
        return offs[name]

    def val(v):
        if isinstance(v, bytes):
            return v
        if isinstance(v, int):
            return struct.pack(">I", v)
        if isinstance(v, list):
            return b"".join(s.encode() + b"\x00" for s in v)
        return v.encode() + b"\x00"

    def pad():
        while len(st) % 4:
            st.append(0)

    def node(n):
        name, props, children = n
        st.extend(struct.pack(">I", 1))
        st.extend(name.encode() + b"\x00")
        pad()
        for k, v in props.items():
            b = val(v)
            st.extend(struct.pack(">III", 3, len(b), sidx(k)))
            st.extend(b)
            pad()
        for c in children:
            node(c)
        st.extend(struct.pack(">I", 2))

    node(root)
    st.extend(struct.pack(">I", 9))
    off_rsv = 40
    off_struct = off_rsv + 16
    off_strings = off_struct + len(st)
    total = off_strings + len(strings)
    hdr = struct.pack(">10I", 0xD00DFEED, total, off_struct, off_strings, off_rsv, 17, 16, 0,
                      len(strings), len(st))
    return hdr + bytes(16) + bytes(st) + bytes(strings)


def sample_dtb(model="Test Printer Board", compat=("vendor,test-board", "vendor,soc")):
    return fdt_build(("", {"model": model, "compatible": list(compat), "#address-cells": 1},
                      [("chosen", {"bootargs": "console=ttyS0"}, []),
                       ("memory@0", {"device_type": "memory"}, [])]))


def fake_kernel(version="6.1.0-kilntest (gcc) #1 SMP"):
    """A blob that looks like a decompressed Linux image."""
    return (b"\x00" * 4096 + b"Linux version " + version.encode() + b"\n\x00"
            + os.urandom(300 << 10))


def uimage(payload, itype=2, comp=0, arch=5, name=b"Linux-test"):
    hdr = struct.pack(">IIIIIIIBBBB", 0x27051956, 0, 1700000000, len(payload), 0x80010000,
                      0x80010000, zlib.crc32(payload), 5, arch, itype, comp)
    return hdr + name.ljust(32, b"\x00") + payload


def self_extracting_kernel(inner):
    """Mimic a zboot kernel: some stub bytes, then a gzip stream of the real kernel."""
    return b"\x3c\x1d\x80\x00" * 512 + gzip.compress(inner)


def cpio_newc(entries):
    """entries: list of (name, mode, data)."""
    out = bytearray()
    ino = 1
    for name, mode, data in entries + [("TRAILER!!!", 0, b"")]:
        nb = name.encode() + b"\x00"
        fields = [ino, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(nb), 0]
        out += b"070701" + b"".join(b"%08X" % f for f in fields) + nb
        while len(out) % 4:
            out.append(0)
        out += data
        while len(out) % 4:
            out.append(0)
        ino += 1
    return bytes(out)


def tar_bytes(members):
    """members: list of (name, data|None for dir, kind) with kind in reg/dir/sym/lnk."""
    bio = io.BytesIO()
    with tarfile.open(fileobj=bio, mode="w", format=tarfile.GNU_FORMAT) as tf:
        for name, data, kind in members:
            ti = tarfile.TarInfo(name)
            ti.mtime = 1700000000
            if kind == "dir":
                ti.type = tarfile.DIRTYPE
                ti.mode = 0o755
                tf.addfile(ti)
            elif kind == "sym":
                ti.type = tarfile.SYMTYPE
                ti.linkname = data
                tf.addfile(ti)
            elif kind == "lnk":
                ti.type = tarfile.LNKTYPE
                ti.linkname = data
                tf.addfile(ti)
            else:
                ti.size = len(data)
                ti.mode = 0o755 if name.endswith(".sh") else 0o644
                tf.addfile(ti, io.BytesIO(data))
    return bio.getvalue()


def ihex(data, base):
    lines = []
    upper = None
    for off in range(0, len(data), 16):
        addr = base + off
        if addr >> 16 != upper:
            upper = addr >> 16
            rec = bytes([2, 0, 0, 4]) + struct.pack(">H", upper)
            lines.append(":" + (rec + bytes([(-sum(rec)) & 0xFF])).hex().upper())
        chunk = data[off:off + 16]
        rec = bytes([len(chunk), (addr >> 8) & 0xFF, addr & 0xFF, 0]) + chunk
        lines.append(":" + (rec + bytes([(-sum(rec)) & 0xFF])).hex().upper())
    lines.append(":00000001FF")
    return ("\n".join(lines) + "\n").encode()


def cortex_image(sp=0x20005000, reset=0x08002001, klipper=None, size=8192):
    vec = struct.pack("<II", sp, reset) + struct.pack("<6I", *([reset + 0x10] * 6))
    body = bytearray(vec.ljust(size, b"\xff"))
    if klipper:
        d = json.dumps({"version": klipper, "build_versions": "gcc: test",
                        "config": {"MCU": "stm32f103xe", "CLOCK_FREQ": 72000000},
                        "commands": {}}).encode()
        blob = zlib.compress(d, 9)
        body[1024:1024 + len(blob)] = blob
    return bytes(body)


def uf2_block(target=0x10000000, family=0xE48BFF56):
    payload = b"\x00" * 256
    hdr = struct.pack("<8I", 0x0A324655, 0x9E5D5157, 0x2000, target, 256, 0, 1, family)
    return (hdr + payload).ljust(512 - 4, b"\x00") + struct.pack("<I", 0x0AB16F30)


def fake_screen_elf(size=260 << 10):
    """A dynamically linked-looking ELF header (PT_INTERP) plus UI library strings."""
    eh = bytearray(52)
    eh[0:4] = b"\x7fELF"
    eh[4], eh[5], eh[6] = 1, 1, 1
    struct.pack_into("<HHIIIIIHHHHHH", eh, 16, 2, 8, 1, 0x400000, 52, 0, 0, 52, 32, 1, 0, 0, 0)
    ph = struct.pack("<8I", 3, 0, 0, 0, 0, 0, 4, 1)
    body = bytes(eh) + ph + b"/lib/ld.so.1\x00libQt5Gui.so.5\x00/dev/input/event0\x00"
    return body.ljust(size, b"\x00")


def fat12_image(files):
    """A tiny FAT12 image. files: list of (long_name, data); each data <= 512 bytes."""
    bps, total, rootents = 512, 128, 16
    bs = bytearray(512)
    bs[0:3] = b"\xeb\x3c\x90"
    bs[3:11] = b"KILNTEST"
    struct.pack_into("<HBHBHHBH", bs, 11, bps, 1, 1, 1, rootents, total, 0xF8, 1)
    bs[54:62] = b"FAT12   "
    bs[510:512] = b"\x55\xaa"
    fat = bytearray(512)
    entries = [0xFF8, 0xFFF]
    root = bytearray(rootents * 32)
    data = bytearray()
    ri = 0
    for n, (name, content) in enumerate(files):
        clus = 2 + n
        entries.append(0xFFF)
        short = ("F%07d" % n).encode() + b"TXT"
        csum = 0
        for c in short:
            csum = (((csum & 1) << 7) + (csum >> 1) + c) & 0xFF
        units = name.encode("utf-16-le") + b"\x00\x00"
        chunks = [units[i:i + 26] for i in range(0, len(units), 26)]
        chunks[-1] = chunks[-1].ljust(26, b"\xff")
        for seq in range(len(chunks), 0, -1):
            u = chunks[seq - 1]
            lfn = bytearray(32)
            lfn[0] = seq | (0x40 if seq == len(chunks) else 0)
            lfn[1:11] = u[0:10]
            lfn[11] = 0x0F
            lfn[13] = csum
            lfn[14:26] = u[10:22]
            lfn[28:32] = u[22:26]
            root[ri * 32:(ri + 1) * 32] = lfn
            ri += 1
        ent = bytearray(32)
        ent[0:11] = short
        ent[11] = 0x20
        struct.pack_into("<H", ent, 26, clus)
        struct.pack_into("<I", ent, 28, len(content))
        root[ri * 32:(ri + 1) * 32] = ent
        ri += 1
        data += content.ljust(512, b"\x00")
    for i, e in enumerate(entries):
        o = i + i // 2
        if i & 1:
            fat[o] = (fat[o] & 0x0F) | ((e & 0x0F) << 4)
            fat[o + 1] = (e >> 4) & 0xFF
        else:
            fat[o] = e & 0xFF
            fat[o + 1] = (fat[o + 1] & 0xF0) | ((e >> 8) & 0x0F)
    img = bs + fat + root + data
    return bytes(img.ljust(total * bps, b"\x00"))


def gpt_image(parts, sector=512, total_sectors=None):
    """parts: list of (name, bytes). Each partition starts on a 64-sector boundary."""
    lba = 64
    layout = []
    for name, data in parts:
        n = max(1, (len(data) + sector - 1) // sector)
        layout.append((name, lba, lba + n - 1, data))
        lba += (n + 63) // 64 * 64
    total = total_sectors or lba + 64
    img = bytearray(total * sector)
    # protective MBR
    img[446 + 4] = 0xEE
    struct.pack_into("<II", img, 446 + 8, 1, total - 1)
    img[510:512] = b"\x55\xaa"
    entries = bytearray(128 * 128)
    linux = bytes.fromhex("af3dc60f838472478e793d69d8477de4")
    for i, (name, first, last, data) in enumerate(layout):
        e = bytearray(128)
        e[0:16] = linux
        e[16:32] = os.urandom(16)
        struct.pack_into("<QQ", e, 32, first, last)
        nm = name.encode("utf-16-le")[:72]
        e[56:56 + len(nm)] = nm
        entries[i * 128:(i + 1) * 128] = e
        img[first * sector:first * sector + len(data)] = data
    hdr = bytearray(92)
    hdr[0:8] = b"EFI PART"
    struct.pack_into("<IIIIQQQQ", hdr, 8, 0x10000, 92, 0, 0, 1, total - 1, 34, total - 34)
    struct.pack_into("<QII", hdr, 72, 2, 128, 128)
    img[sector:sector + 92] = hdr
    img[2 * sector:2 * sector + len(entries)] = entries
    return bytes(img)


def mbr_image(parts, sector=512):
    """parts: list of (type_byte, bytes)."""
    lba = 2048
    img = bytearray(lba * sector)
    for i, (ptype, data) in enumerate(parts):
        n = (len(data) + sector - 1) // sector
        e = 446 + 16 * i
        img[e + 4] = ptype
        struct.pack_into("<II", img, e + 8, lba, n)
        img.extend(data.ljust(n * sector, b"\x00"))
        lba += n
    img[510:512] = b"\x55\xaa"
    return bytes(img)


def android_boot(kernel, ramdisk, page=2048, dtb=b""):
    hdr = bytearray(page)
    hdr[0:8] = b"ANDROID!"
    struct.pack_into("<8I", hdr, 8, len(kernel), 0x10008000, len(ramdisk), 0x11000000, 0, 0,
                     0x10000100, page)
    struct.pack_into("<I", hdr, 40, 2 if dtb else 0)
    hdr[48:56] = b"testboot"
    hdr[64:64 + 20] = b"console=ttyS0 quiet\x00"
    if dtb:
        struct.pack_into("<I", hdr, 1648, len(dtb))

    def padded(b):
        return b + b"\x00" * ((-len(b)) % page)
    return bytes(hdr) + padded(kernel) + padded(ramdisk) + (padded(dtb) if dtb else b"")


def android_sparse(raw, blk=4096):
    """Encode raw (multiple of blk) as raw/fill/dont-care chunks."""
    assert len(raw) % blk == 0
    chunks = []
    nblk = len(raw) // blk
    for i in range(nblk):
        b = raw[i * blk:(i + 1) * blk]
        if b == bytes(blk):
            chunks.append(struct.pack("<HHII", 0xCAC3, 0, 1, 12))
        elif b == b[:4] * (blk // 4):
            chunks.append(struct.pack("<HHII", 0xCAC2, 0, 1, 16) + b[:4])
        else:
            chunks.append(struct.pack("<HHII", 0xCAC1, 0, 1, 12 + blk) + b)
    hdr = struct.pack("<IHHHHIIII", 0xED26FF3A, 1, 0, 28, 12, blk, nblk, len(chunks), 0)
    return hdr + b"".join(chunks)

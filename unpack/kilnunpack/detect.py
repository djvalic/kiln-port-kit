"""Identify a file by its content (magic numbers), never by running it."""

import os
import re
import struct

from . import cramfs, fat, fdt
from .util import read_at, read_head

# Types kiln-unpack can open (directly or with an external tool).
CONTAINERS = {
    "tar", "zip", "cpio", "swu", "7z", "gzip", "xz", "bzip2", "zstd", "lz4", "lzma",
    "openssl-encrypted", "squashfs", "ext2", "ext3", "ext4", "cramfs", "jffs2", "ubi",
    "ubifs", "fat", "iso9660", "disk-gpt", "disk-mbr", "uimage", "fit", "android-boot",
    "android-sparse", "kernel-zimage", "kernel-arm64", "kernel-riscv", "kernel-bzimage",
    "kernel-vmlinux",
}
# Image-like types (also opened when found inside a root filesystem).
IMAGE_TYPES = {
    "squashfs", "ext2", "ext3", "ext4", "cramfs", "jffs2", "ubi", "ubifs", "fat",
    "iso9660", "disk-gpt", "disk-mbr", "uimage", "fit", "android-boot", "android-sparse",
    "swu", "kernel-zimage", "kernel-arm64", "kernel-riscv", "kernel-bzimage",
}
FS_TYPES = {"squashfs", "ext2", "ext3", "ext4", "cramfs", "jffs2", "ubi", "ubifs", "fat",
            "iso9660"}
ARCHIVE_TYPES = {"tar", "zip", "cpio", "swu", "7z"}
COMPRESSED_TYPES = {"gzip", "xz", "bzip2", "zstd", "lz4", "lzma"}

ELF_MACHINES = {
    2: "sparc", 3: "x86", 8: "mips", 20: "ppc", 40: "arm", 62: "x86_64", 83: "avr",
    94: "xtensa", 183: "aarch64", 243: "riscv",
}

_HEX_LINE = re.compile(rb"^:[0-9A-Fa-f]{10,}\r?$")


def _tar_checksum_ok(h):
    if len(h) < 512 or h[0] == 0:
        return False
    try:
        stored = int(h[148:156].split(b"\x00")[0].strip() or b"-1", 8)
    except ValueError:
        return False
    calc = sum(h[:148]) + 8 * 32 + sum(h[156:512])
    return stored == calc


def _mbr_ok(h):
    if len(h) < 512 or h[510:512] != b"\x55\xaa":
        return False
    # A FAT/NTFS boot sector also ends in 55 AA: rule those out.
    if h[3:11] in (b"NTFS    ", b"EXFAT   ") or h[54:59] == b"FAT12" or h[54:59] == b"FAT16" \
            or h[82:87] == b"FAT32":
        return False
    seen = 0
    for i in range(4):
        e = h[446 + 16 * i:446 + 16 * (i + 1)]
        status, ptype = e[0], e[4]
        lba, count = struct.unpack_from("<II", e, 8)
        if status not in (0, 0x80):
            return False
        if ptype == 0:
            continue
        if lba == 0 or count == 0:
            return False
        seen += 1
    return seen > 0


def _jffs2(h):
    if len(h) < 12:
        return False
    for fmt in ("<HHI", ">HHI"):
        magic, ntype, _ = struct.unpack_from(fmt, h, 0)
        if magic == 0x1985 and ntype in (0xE001, 0xE002, 0x2003, 0x2004, 0x2006, 0xE008, 0xE009):
            return True
    return False


def _ext_kind(path, size):
    if size < 2048:
        return None
    sb = read_at(path, 1024, 256)
    if len(sb) < 256 or sb[56:58] != b"\x53\xef":
        return None
    compat, incompat = struct.unpack_from("<II", sb, 92)
    if incompat & (0x40 | 0x80 | 0x200):  # extents, 64bit, flex_bg
        return "ext4"
    if compat & 0x4:
        return "ext3"
    return "ext2"


def is_ihex(head):
    lines = head.split(b"\n", 4)[:4]
    lines = [ln for ln in lines if ln.strip()]
    return bool(lines) and all(_HEX_LINE.match(ln.strip()) for ln in lines[:3])


def elf_info(head):
    if len(head) < 52 or head[:4] != b"\x7fELF":
        return None
    cls, data = head[4], head[5]
    end = "<" if data == 1 else ">"
    etype, mach = struct.unpack_from(end + "HH", head, 16)
    info = {"class": 64 if cls == 2 else 32, "endian": "little" if data == 1 else "big",
            "etype": etype, "machine": ELF_MACHINES.get(mach, "machine-%d" % mach),
            "interp": False, "dynamic": False, "entry": None, "load_addrs": []}
    try:
        if cls == 1:
            entry, phoff = struct.unpack_from(end + "II", head, 24)
            phentsize, phnum = struct.unpack_from(end + "HH", head, 42)
        else:
            entry, phoff = struct.unpack_from(end + "QQ", head, 24)
            phentsize, phnum = struct.unpack_from(end + "HH", head, 54)
        info["entry"] = entry
        for i in range(min(phnum, 64)):
            o = phoff + i * phentsize
            if o + 8 > len(head):
                break
            ptype = struct.unpack_from(end + "I", head, o)[0]
            if ptype == 3:
                info["interp"] = True
            elif ptype == 2:
                info["dynamic"] = True
            elif ptype == 1:
                if cls == 1 and o + 20 <= len(head):
                    info["load_addrs"].append(struct.unpack_from(end + "I", head, o + 12)[0])
                elif cls == 2 and o + 32 <= len(head):
                    info["load_addrs"].append(struct.unpack_from(end + "Q", head, o + 24)[0])
    except struct.error:
        pass
    return info


def detect(path):
    """Return (type, info dict) for a regular file."""
    size = os.path.getsize(path)
    if size == 0:
        return "empty", {}
    h = read_head(path, 65536)
    if h.startswith(b"Salted__"):
        return "openssl-encrypted", {}
    if h.startswith(b"\x1f\x8b\x08"):
        return "gzip", {}
    if h.startswith(b"\xfd7zXZ\x00"):
        return "xz", {}
    if h[:3] == b"BZh" and h[3:4].isdigit() and h[4:10] == b"\x31\x41\x59\x26\x53\x59":
        return "bzip2", {}
    if h.startswith(b"\x28\xb5\x2f\xfd"):
        return "zstd", {}
    if h.startswith(b"\x04\x22\x4d\x18"):
        return "lz4", {}
    if len(h) >= 262 and h[257:262] == b"ustar":
        return "tar", {}
    if _tar_checksum_ok(h):
        return "tar", {"format": "v7"}
    if h.startswith(b"PK\x03\x04") or h.startswith(b"PK\x05\x06"):
        return "zip", {}
    if h[:6] in (b"070701", b"070702", b"070707"):
        info = {"format": "newc" if h[:6] != b"070707" else "odc"}
        if h[:6] != b"070707" and len(h) > 110:
            nlen = int(h[94:102], 16) if re.match(rb"^[0-9A-Fa-f]{8}$", h[94:102]) else 0
            if h[110:110 + max(nlen - 1, 0)] == b"sw-description":
                return "swu", info
        return "cpio", info
    if h.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7z", {}
    if h.startswith(b"Rar!\x1a\x07"):
        return "rar", {}
    if h.startswith(b"\x27\x05\x19\x56"):
        return "uimage", {}
    if h.startswith(fdt.MAGIC_BYTES) and len(h) >= 40:
        total = struct.unpack_from(">I", h, 4)[0]
        if 40 <= total <= min(size, 64 << 20):
            blob = h if total <= len(h) else read_head(path, total)
            if fdt.valid_at(blob):
                try:
                    s = fdt.summary(blob)
                    return ("fit" if s["is_fit"] else "dtb"), s
                except fdt.FdtError:
                    pass
        return "dtb-damaged", {}
    if h.startswith(b"ANDROID!"):
        return "android-boot", {}
    if h.startswith(b"VNDRBOOT"):
        return "android-vendor-boot", {}
    if h.startswith(b"\x3a\xff\x26\xed"):
        return "android-sparse", {}
    if h.startswith(b"hsqs"):
        return "squashfs", {}
    if h.startswith(b"sqsh"):
        return "squashfs-be", {}
    if cramfs.find_super(h) is not None:
        return "cramfs", {}
    if h.startswith(b"UBI#"):
        return "ubi", {}
    if h.startswith(b"\x31\x18\x10\x06"):
        return "ubifs", {}
    if _jffs2(h):
        return "jffs2", {}
    for ss in (512, 4096):
        if h[ss:ss + 8] == b"EFI PART":
            return "disk-gpt", {"sector_size": ss}
    ext = _ext_kind(path, size)
    if ext:
        return ext, {}
    if fat.bpb(h) is not None:
        return "fat", {}
    if _mbr_ok(h):
        return "disk-mbr", {}
    if size > 32774 and read_at(path, 32769, 5) == b"CD001":
        return "iso9660", {}
    if h.startswith(b"RKFW") or h.startswith(b"RKAF"):
        return "rockchip-update", {}
    if h.startswith(b"IMAGEWTY"):
        return "allwinner-image", {}
    if len(h) >= 0x30 and struct.unpack_from("<I", h, 0x24)[0] == 0x016F2818:
        return "kernel-zimage", {"arch": "arm"}
    if len(h) >= 0x40 and h[0x38:0x3C] == b"ARM\x64":
        return "kernel-arm64", {"arch": "arm64"}
    if len(h) >= 0x40 and h[0x38:0x3C] == b"RSC\x05":
        return "kernel-riscv", {"arch": "riscv"}
    if len(h) >= 0x206 and h[0x202:0x206] == b"HdrS":
        return "kernel-bzimage", {"arch": "x86"}
    if h.startswith(b"\x7fELF"):
        info = elf_info(h)
        if os.path.basename(path).startswith("vmlinux") and info and not info["interp"]:
            return "kernel-vmlinux", info
        return "elf", info or {}
    if h.startswith(b"UF2\n") and len(h) >= 8 and h[4:8] == b"\x57\x51\x5d\x9e":
        return "uf2", {}
    if h[:1] == b":" and is_ihex(h):
        return "ihex", {}
    if h.startswith(b"\x02\x21\x4c\x18"):
        return "lz4", {"legacy": True}
    if path.endswith(".lzma") and h[:1] == b"\x5d" and h[1:5] in (b"\x00\x00\x80\x00",
                                                                 b"\x00\x00\x00\x01",
                                                                 b"\x00\x00\x00\x02",
                                                                 b"\x00\x00\x00\x04",
                                                                 b"\x00\x00\x00\x08"):
        return "lzma", {}
    sample = h[:4096]
    if sample and b"\x00" not in sample:
        try:
            sample.decode("utf-8")
            return "text", {}
        except UnicodeDecodeError:
            pass
    return "data", {}

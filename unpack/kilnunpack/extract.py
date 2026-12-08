"""The unpack engine: one handler per container type, recursion with limits."""

import bz2
import lzma
import os
import re
import shutil
import stat
import struct
import tarfile
import zipfile
import zlib

from . import cramfs, extfs, fat, fdt, lzo, squashfs
from .detect import (ARCHIVE_TYPES, COMPRESSED_TYPES, CONTAINERS, FS_TYPES, IMAGE_TYPES,
                     detect)
from .util import (CHUNK, FormatError, LimitError, copy_range, copy_stream, make_dirs,
                   open_new, read_head, safe_path, sanitize_tree, sha256_file, unique_dir,
                   write_bytes)

UIMAGE_ARCH = {2: "arm", 3: "x86", 5: "mips", 6: "mips64", 7: "ppc", 22: "arm64",
               24: "x86_64", 25: "xtensa", 26: "riscv"}
UIMAGE_TYPE = {1: "standalone", 2: "kernel", 3: "ramdisk", 4: "multi", 5: "firmware",
               6: "script", 7: "filesystem", 8: "flat_dt", 14: "kernel_noload"}
UIMAGE_COMP = {0: "none", 1: "gzip", 2: "bzip2", 3: "lzma", 4: "lzo", 5: "lz4", 6: "zstd"}
GPT_TYPES = {
    "0fc63daf-8483-4772-8e79-3d69d8477de4": "linux-data",
    "c12a7328-f81f-11d2-ba4b-00a0c93ec93b": "efi-system",
    "ebd0a0a2-b9e5-4433-87c0-68b6b72699c7": "basic-data",
    "0657fd6d-a4ab-43c4-84e5-0933c84b4f4f": "linux-swap",
    "21686148-6449-6e6f-744e-656564454649": "bios-boot",
    "a2a0d0eb-e5b9-3344-87c0-68b6b72699c7": "basic-data",
}
MBR_TYPES = {0x01: "fat12", 0x04: "fat16", 0x06: "fat16", 0x0B: "fat32", 0x0C: "fat32-lba",
             0x0E: "fat16-lba", 0x05: "extended", 0x0F: "extended-lba", 0x83: "linux",
             0x82: "linux-swap", 0x85: "linux-extended", 0xEE: "gpt-protective",
             0xEF: "efi-system", 0xDA: "non-fs"}
COMP_EXT = {".gz": "", ".tgz": ".tar", ".xz": "", ".txz": ".tar", ".bz2": "", ".tbz2": ".tar",
            ".tbz": ".tar", ".zst": "", ".zstd": "", ".lzma": "", ".lz4": ""}


def _zstd_module():
    try:
        from compression import zstd
        return zstd
    except ImportError:
        return None


# ---------------------------------------------------------------------------
# stream decompression
# ---------------------------------------------------------------------------

def _decompressor(kind):
    if kind == "gzip":
        return zlib.decompressobj(31)
    if kind in ("xz", "lzma"):
        return lzma.LZMADecompressor(lzma.FORMAT_AUTO)
    if kind == "bzip2":
        return bz2.BZ2Decompressor()
    if kind == "zstd":
        z = _zstd_module()
        if z is None:
            return None
        return z.ZstdDecompressor()
    return None


def decompress_file(ctx, src_path, dst_path, kind, offset=0):
    """Stream-decompress src (from offset) into dst with bounded memory.
    Handles concatenated members and stops at trailing data.
    Returns (bytes_out, trailing_bytes, complete)."""
    d = _decompressor(kind)
    if d is None:
        raise FormatError("no built-in %s decompressor" % kind)
    step = 4 * CHUNK
    total = 0
    trailing = 0
    with open(src_path, "rb") as src, open_new(ctx, dst_path) as dst:
        src.seek(offset)
        data = src.read(CHUNK)
        while data:
            # feed one input chunk, draining output in bounded steps
            while True:
                out = d.decompress(data, step)
                if kind == "gzip":
                    data = d.unconsumed_tail
                    more = bool(data)
                else:
                    data = b""
                    more = not d.eof and not d.needs_input
                if out:
                    total += len(out)
                    if total > ctx.limits.max_file_bytes:
                        raise LimitError("decompressed file over the single file limit")
                    ctx.charge(nbytes=len(out))
                    dst.write(out)
                if d.eof or not more:
                    break
            if d.eof:
                rest = d.unused_data or src.read(CHUNK)
                magic = {"gzip": b"\x1f\x8b", "xz": b"\xfd7zXZ\x00",
                         "bzip2": b"BZh", "zstd": b"\x28\xb5\x2f\xfd"}.get(kind)
                if rest and magic and rest.startswith(magic):
                    d = _decompressor(kind)
                    data = rest
                    continue
                left = os.fstat(src.fileno()).st_size - src.tell()
                if rest.strip(b"\x00") or (left and src.read(CHUNK).strip(b"\x00")):
                    trailing = len(rest) + left
                return total, trailing, True
            data = src.read(CHUNK)
    return total, trailing, False


def decompress_bytes(data, kind, limit=256 << 20):
    """Decompress a whole buffer (used inside kernels and uImages)."""
    if kind == "none":
        return data
    if kind == "gzip":
        return zlib.decompressobj(31).decompress(data, limit)
    if kind in ("lzma", "xz"):
        return lzma.LZMADecompressor(lzma.FORMAT_AUTO).decompress(data, limit)
    if kind == "bzip2":
        return bz2.BZ2Decompressor().decompress(data, limit)
    if kind == "zstd":
        z = _zstd_module()
        if z is None:
            raise FormatError("zstd needs Python 3.14+")
        return z.ZstdDecompressor().decompress(data, limit)
    if kind == "lzo":
        return lzo.decompress(data, limit)
    raise FormatError("no built-in %s decompressor" % kind)


# ---------------------------------------------------------------------------
# the engine
# ---------------------------------------------------------------------------

class Engine:
    def __init__(self, ctx):
        self.ctx = ctx
        self.fs_layers = []       # (layer, dest) for file system layers
        self.kernel_layers = []   # layer dicts with kernel info
        self._depth_noted = False
        self.stopped = None
        self.no_open = set()      # files written for reference only (never recursed into)

    # -- public --------------------------------------------------------
    def run(self, input_path):
        ctx = self.ctx
        name = os.path.basename(input_path)
        t, info = detect(input_path)
        layer = {"path": name, "type": t, "size_bytes": os.path.getsize(input_path),
                 "sha256": sha256_file(input_path), "children": []}
        if t in CONTAINERS:
            dest = os.path.join(ctx.out, name + ".d")
            self._open(input_path, layer, dest, info, 0, False)
        else:
            self._unsupported(input_path, layer, t, top=True)
        return layer

    # -- internals -----------------------------------------------------
    def _lpath(self, path):
        return self.ctx.rel(path) if self.ctx.inside(path) else os.path.basename(path)

    def _unsupported(self, path, layer, t, top=False):
        msg = {
            "rockchip-update": "Rockchip update image (RKFW/RKAF): use rkImageMaker/afptool "
                               "to split it, then run kiln-unpack on the parts",
            "allwinner-image": "Allwinner IMAGEWTY image: use imgRePacker or sunxi tools to "
                               "split it, then run kiln-unpack on the parts",
            "squashfs-be": "big-endian or old squashfs: needs unsquashfs",
            "rar": "RAR archive: needs 7z",
            "android-vendor-boot": "Android vendor_boot image: not supported yet",
            "dtb-damaged": "device tree magic found but the blob does not parse",
        }.get(t)
        if msg:
            self.ctx.note("%s: %s" % (layer["path"], msg))
        elif top:
            self.ctx.note("%s: not a known container (%s); nothing to unpack" % (layer["path"], t))
            bw = self.ctx.tool("binwalk", "signature scan of unknown blobs")
            if bw:
                r = self.ctx.run([bw, path], timeout=600)
                lines = [ln for ln in r.stdout.decode("utf-8", "replace").splitlines()
                         if ln.strip() and not ln.startswith(("DECIMAL", "-", "/"))][:60]
                layer["info"] = {"binwalk": lines}

    def _open(self, path, layer, dest, info, depth, in_fs):
        ctx = self.ctx
        dest = unique_dir(dest)
        handler = getattr(self, "_x_" + layer["type"].replace("-", "_"), None)
        layer["extracted_to"] = None
        if handler is None:
            self._unsupported(path, layer, layer["type"])
            return
        ctx.log("unpack %s (%s)" % (ctx.rel(path) if ctx.inside(path) else layer["path"],
                                     layer["type"]))
        symlinks = []
        try:
            res = handler(path, dest, info, symlinks) or {}
        except LimitError as e:
            layer["error"] = str(e)
            ctx.note("stopped: %s (at %s)" % (e, layer["path"]))
            self.stopped = str(e)
            res = {}
        except (FormatError, OSError, EOFError, ValueError, struct.error, zlib.error,
                lzma.LZMAError, tarfile.TarError, zipfile.BadZipFile, lzo.LzoError,
                fdt.FdtError) as e:
            layer["error"] = "%s: %s" % (type(e).__name__, e)
            ctx.note("%s: could not unpack (%s): %s" % (layer["path"], layer["type"], e))
            res = {}
        if res:
            layer["info"] = res
        if symlinks:
            tsv = dest + ".symlinks.tsv"
            with open_new(ctx, tsv) as f:
                for a, b in symlinks:
                    f.write(("%s\t%s\n" % (a, b)).encode("utf-8", "surrogateescape"))
            layer.setdefault("info", {})["symlinks"] = len(symlinks)
            layer["info"]["symlinks_file"] = ctx.rel(tsv)
        if os.path.isdir(dest):
            layer["extracted_to"] = ctx.rel(dest)
            if layer["type"] in FS_TYPES:
                self.fs_layers.append((layer, dest, symlinks))
            if self.stopped is None:
                self._walk(dest, layer, depth, in_fs or layer["type"] in FS_TYPES)

    def _wanted(self, t, size, in_fs):
        if t not in CONTAINERS:
            return False
        if not in_fs or self.ctx.recurse_all:
            return True
        if t in IMAGE_TYPES:
            return True
        return t in (ARCHIVE_TYPES | COMPRESSED_TYPES | {"openssl-encrypted"}) and size >= (1 << 20)

    def _walk(self, dest, layer, depth, in_fs):
        files = []
        for dirpath, dirnames, filenames in os.walk(dest, followlinks=False):
            dirnames.sort()
            for fn in sorted(filenames):
                p = os.path.join(dirpath, fn)
                if os.path.islink(p) or not os.path.isfile(p):
                    continue
                files.append(p)
        for p in files:
            if self.stopped:
                return
            if os.path.realpath(p) in self.no_open:
                continue
            try:
                t, info = detect(p)
            except OSError:
                continue
            size = os.path.getsize(p)
            if not self._wanted(t, size, in_fs):
                continue
            if depth + 1 > self.ctx.limits.max_depth:
                if not self._depth_noted:
                    self.ctx.note("depth limit %d reached: some nested containers were not "
                                  "opened (raise --max-depth)" % self.ctx.limits.max_depth)
                    self._depth_noted = True
                continue
            child = {"path": self.ctx.rel(p), "type": t, "size_bytes": size,
                     "sha256": sha256_file(p), "children": []}
            layer["children"].append(child)
            self._open(p, child, p + ".d", info, depth + 1, in_fs)

    # -- archives ------------------------------------------------------
    def _x_tar(self, path, dest, info, symlinks):
        ctx = self.ctx
        make_dirs(ctx, dest)
        counts = {"files": 0, "dirs": 0, "symlinks": 0, "hardlinks": 0, "refused": 0}
        with tarfile.open(path, "r:") as tf:
            for m in tf:
                target = safe_path(dest, m.name)
                if target is None:
                    counts["refused"] += 1
                    ctx.note("tar %s: refused unsafe member %r" % (os.path.basename(path), m.name))
                    continue
                if m.isdir():
                    make_dirs(ctx, target)
                    counts["dirs"] += 1
                elif m.isreg():
                    if m.size > ctx.limits.max_file_bytes:
                        raise LimitError("tar member over the single file limit: %s" % m.name)
                    src = tf.extractfile(m)
                    with open_new(ctx, target, 0o755 if m.mode & 0o111 else 0o644) as out:
                        copy_stream(ctx, src, out, m.size)
                    counts["files"] += 1
                elif m.issym():
                    symlinks.append((m.name.lstrip("./") or m.name, m.linkname))
                    counts["symlinks"] += 1
                elif m.islnk():
                    srcp = safe_path(dest, m.linkname)
                    if srcp and os.path.isfile(srcp) and not os.path.islink(srcp):
                        with open(srcp, "rb") as s, open_new(ctx, target) as out:
                            copy_stream(ctx, s, out)
                    counts["hardlinks"] += 1
        return counts

    def _x_zip(self, path, dest, info, symlinks):
        ctx = self.ctx
        make_dirs(ctx, dest)
        counts = {"files": 0, "dirs": 0, "symlinks": 0, "refused": 0, "encrypted": 0}
        with zipfile.ZipFile(path) as zf:
            for zi in zf.infolist():
                target = safe_path(dest, zi.filename)
                if target is None:
                    counts["refused"] += 1
                    ctx.note("zip %s: refused unsafe member %r" % (os.path.basename(path),
                                                                    zi.filename))
                    continue
                mode = zi.external_attr >> 16
                if zi.is_dir():
                    make_dirs(ctx, target)
                    counts["dirs"] += 1
                    continue
                if zi.flag_bits & 0x1:
                    counts["encrypted"] += 1
                    continue
                if stat.S_ISLNK(mode):
                    symlinks.append((zi.filename, zf.read(zi)[:4096].decode("utf-8", "replace")))
                    counts["symlinks"] += 1
                    continue
                if zi.file_size > ctx.limits.max_file_bytes:
                    raise LimitError("zip member over the single file limit: %s" % zi.filename)
                with zf.open(zi) as src, open_new(ctx, target,
                                                  0o755 if mode & 0o111 else 0o644) as out:
                    copy_stream(ctx, src, out)
                counts["files"] += 1
        if counts["encrypted"]:
            ctx.note("zip %s: %d encrypted members skipped" % (os.path.basename(path),
                                                               counts["encrypted"]))
        return counts

    def _cpio(self, path, dest, info, symlinks):
        ctx = self.ctx
        make_dirs(ctx, dest)
        counts = {"files": 0, "dirs": 0, "symlinks": 0, "refused": 0, "skipped_special": 0}
        names = []
        with open(path, "rb") as f:
            while True:
                magic = f.read(6)
                if len(magic) < 6:
                    break
                if magic in (b"070701", b"070702"):
                    rest = f.read(104)
                    if len(rest) < 104:
                        raise FormatError("cpio header cut short")
                    try:
                        fields = [int(rest[i:i + 8], 16) for i in range(0, 104, 8)]
                    except ValueError:
                        raise FormatError("bad cpio header")
                    mode, fsize, nsize = fields[1], fields[6], fields[11]
                    name = f.read(nsize)
                    f.read((-(110 + nsize)) % 4)
                    pad = (-fsize) % 4
                elif magic == b"070707":
                    rest = f.read(70)
                    if len(rest) < 70:
                        raise FormatError("cpio header cut short")
                    try:
                        mode = int(rest[12:18], 8)
                        nsize = int(rest[53:59], 8)
                        fsize = int(rest[59:70], 8)
                    except ValueError:
                        raise FormatError("bad cpio header")
                    name = f.read(nsize)
                    pad = 0
                else:
                    if magic.strip(b"\x00"):
                        ctx.note("cpio %s: unknown header after %d entries; stopped"
                                 % (os.path.basename(path), len(names)))
                    break
                name = name.rstrip(b"\x00").decode("utf-8", "surrogateescape")
                if name == "TRAILER!!!":
                    break
                names.append(name)
                target = safe_path(dest, name)
                if target is None:
                    if name not in (".", ""):
                        counts["refused"] += 1
                        ctx.note("cpio %s: refused unsafe member %r" % (os.path.basename(path),
                                                                        name))
                    f.seek(fsize + pad, 1)
                    continue
                if stat.S_ISDIR(mode):
                    make_dirs(ctx, target)
                    counts["dirs"] += 1
                    f.seek(fsize + pad, 1)
                elif stat.S_ISREG(mode):
                    if fsize > ctx.limits.max_file_bytes:
                        raise LimitError("cpio member over the single file limit: %s" % name)
                    with open_new(ctx, target, 0o755 if mode & 0o111 else 0o644) as out:
                        if copy_stream(ctx, f, out, fsize) != fsize:
                            raise FormatError("cpio member cut short: %s" % name)
                    f.seek(pad, 1)
                    counts["files"] += 1
                elif stat.S_ISLNK(mode):
                    symlinks.append((name, f.read(min(fsize, 4096)).decode("utf-8", "replace")))
                    f.seek(max(fsize - 4096, 0) + pad, 1)
                    counts["symlinks"] += 1
                else:
                    counts["skipped_special"] += 1
                    f.seek(fsize + pad, 1)
        counts["_names"] = names
        return counts

    def _x_swu(self, path, dest, info, symlinks):
        counts = self._cpio(path, dest, info, symlinks)
        names = counts.pop("_names", [])
        res = {"entries": names, **counts}
        desc = os.path.join(dest, "sw-description")
        if os.path.isfile(desc):
            with open(desc, "rb") as f:
                text = f.read(1 << 20).decode("utf-8", "replace")
            images = []
            for m in re.finditer(r'filename\s*=\s*"([^"]+)"', text):
                block = text[max(0, text.rfind("{", 0, m.start())):text.find("}", m.end()) + 1]
                ent = {"filename": m.group(1)}
                for key in ("type", "device", "path", "volume", "filesystem", "sha256",
                            "encrypted", "compressed", "installed-directly"):
                    km = re.search(r'\b%s\s*=\s*("?)([^";\n]+)\1' % re.escape(key), block)
                    if km:
                        ent[key] = km.group(2).strip()
                images.append(ent)
            res["sw_description"] = {"images": images}
            vm = re.search(r'\bversion\s*=\s*"([^"]+)"', text)
            if vm:
                res["sw_description"]["version"] = vm.group(1)
            hm = re.search(r'hardware-compatibility\s*[:=]\s*\[([^\]]*)\]', text)
            if hm:
                res["sw_description"]["hardware_compatibility"] = re.findall(r'"([^"]+)"',
                                                                             hm.group(1))
            if any(e.get("encrypted") == "true" for e in images):
                self.ctx.note("%s: some .swu images are encrypted (AES key needed)"
                              % os.path.basename(path))
        res["signed"] = "sw-description.sig" in names
        return res

    def _x_cpio(self, path, dest, info, symlinks):
        counts = self._cpio(path, dest, info, symlinks)
        counts.pop("_names", None)
        return counts

    def _external_7z(self, path, dest, symlinks, why):
        ctx = self.ctx
        tool = ctx.tool("7z", why) or ctx.tool("7zz", why)
        if not tool:
            return None
        make_dirs(ctx, dest)
        r = ctx.run([tool, "x", "-y", "-bd", "-o" + dest, path])
        removed = sanitize_tree(ctx, dest, symlinks)
        if r.returncode not in (0, 1):
            err = r.stderr.decode("utf-8", "replace").strip().splitlines()[-3:]
            ctx.note("7z on %s exited %d: %s" % (os.path.basename(path), r.returncode,
                                                 " / ".join(err)))
        return {"tool": "7z", "special_files_removed": removed}

    def _x_7z(self, path, dest, info, symlinks):
        res = self._external_7z(path, dest, symlinks, "7z/rar/iso archives")
        if res is None:
            raise FormatError("7z archive: install 7z (p7zip or 7zip) to open it")
        return res

    def _x_iso9660(self, path, dest, info, symlinks):
        res = self._external_7z(path, dest, symlinks, "ISO 9660 images")
        if res is None:
            raise FormatError("ISO image: install 7z to open it")
        return res

    # -- compression / encryption --------------------------------------
    def _out_name(self, path, dest_dir):
        base = os.path.basename(path)
        root, ext = os.path.splitext(base)
        if ext.lower() in COMP_EXT and root:
            name = root + COMP_EXT[ext.lower()]
        else:
            name = base + ".out"
        return os.path.join(dest_dir, name)

    def _compressed(self, path, dest, kind):
        ctx = self.ctx
        make_dirs(ctx, dest)
        out = self._out_name(path, dest)
        if _decompressor(kind) is None:
            tool = {"zstd": "zstd", "lz4": "lz4"}.get(kind)
            exe = ctx.tool(tool, "%s decompression" % kind) if tool else None
            if not exe:
                raise FormatError("%s: no built-in decompressor; install %s" % (kind, tool))
            with open(path, "rb") as src, open_new(ctx, out) as dst:
                r = ctx.run([exe, "-d", "-c"], stdin=src)
                if r.returncode != 0:
                    raise FormatError("%s failed: %s" % (tool, r.stderr.decode()[:200]))
                if len(r.stdout) > ctx.limits.max_file_bytes:
                    raise LimitError("decompressed file over the single file limit")
                ctx.charge(nbytes=len(r.stdout))
                dst.write(r.stdout)
            return {"output": ctx.rel(out), "tool": tool}
        n, trailing, complete = decompress_file(ctx, path, out, kind)
        res = {"output": ctx.rel(out), "decompressed_bytes": n}
        if trailing:
            res["trailing_bytes"] = trailing
        if not complete:
            res["truncated"] = True
            ctx.note("%s: compressed stream ends early (file cut short?)"
                     % os.path.basename(path))
        return res

    def _x_gzip(self, path, dest, info, symlinks):
        return self._compressed(path, dest, "gzip")

    def _x_xz(self, path, dest, info, symlinks):
        return self._compressed(path, dest, "xz")

    def _x_lzma(self, path, dest, info, symlinks):
        return self._compressed(path, dest, "lzma")

    def _x_bzip2(self, path, dest, info, symlinks):
        return self._compressed(path, dest, "bzip2")

    def _x_zstd(self, path, dest, info, symlinks):
        return self._compressed(path, dest, "zstd")

    def _x_lz4(self, path, dest, info, symlinks):
        return self._compressed(path, dest, "lz4")

    def _x_openssl_encrypted(self, path, dest, info, symlinks):
        ctx = self.ctx
        if not ctx.password_file:
            ctx.note("%s is OpenSSL-encrypted (Salted__). Give the vendor's update password "
                     "with --password-file FILE to decrypt it (needs the openssl tool)."
                     % os.path.basename(path))
            return {"encrypted": True, "decrypted": False}
        exe = ctx.tool("openssl", "decrypting OpenSSL-encrypted (Salted__) update files")
        if not exe:
            raise FormatError("encrypted file: the openssl tool is needed to decrypt it")
        make_dirs(ctx, dest)
        out = os.path.join(dest, "decrypted.bin")
        tries = [("des3", "md5", []), ("aes-256-cbc", "md5", []), ("aes-256-cbc", "sha256", []),
                 ("aes-256-cbc", "sha256", ["-pbkdf2"]), ("aes-128-cbc", "md5", []),
                 ("des-ede3-cbc", "sha256", [])]
        tmp = out + ".part"
        for cipher, md, extra in tries:
            if os.path.lexists(tmp):
                os.unlink(tmp)
            r = ctx.run([exe, "enc", "-d", "-" + cipher, "-md", md, *extra, "-pass",
                         "file:" + os.path.abspath(ctx.password_file), "-in", path, "-out", tmp])
            if r.returncode == 0 and os.path.isfile(tmp):
                t, _ = detect(tmp)
                if t not in ("data", "text", "empty"):
                    os.replace(tmp, out)
                    ctx.charge(nbytes=os.path.getsize(out), nfiles=1)
                    return {"encrypted": True, "decrypted": True, "cipher": cipher, "md": md,
                            "kdf": "pbkdf2" if extra else "EVP_BytesToKey", "inner_type": t}
        if os.path.lexists(tmp):
            os.unlink(tmp)
        ctx.note("%s: none of the usual OpenSSL ciphers decrypted it with that password"
                 % os.path.basename(path))
        return {"encrypted": True, "decrypted": False}

    # -- file systems --------------------------------------------------
    def _x_squashfs(self, path, dest, info, symlinks):
        ctx = self.ctx
        sb = squashfs.superblock(read_head(path, 96)) or {}
        res = {"compression": sb.get("compression_name"), "block_size": sb.get("block_size"),
               "inodes": sb.get("inodes"),
               "version": "%s.%s" % (sb.get("major"), sb.get("minor")) if sb else None}
        try:
            res.update(squashfs.extract(ctx, path, dest, symlinks))
            res["tool"] = "built-in"
            return res
        except FormatError as e:
            builtin_error = str(e)
        # lz4, zstd on old Python, or a damaged image: try unsquashfs
        exe = ctx.tool("unsquashfs", "squashfs images the built-in reader can't open (lz4)")
        if not exe:
            raise FormatError(builtin_error)
        if os.path.isdir(dest):
            shutil.rmtree(dest)
        del symlinks[:]
        r = ctx.run([exe, "-no-progress", "-no-xattrs", "-d", dest, path])
        if not os.path.isdir(dest):
            raise FormatError("%s; unsquashfs also failed (%d)" % (builtin_error, r.returncode))
        res["special_files_removed"] = sanitize_tree(ctx, dest, symlinks)
        res["tool"] = "unsquashfs"
        res["builtin_error"] = builtin_error
        if r.returncode not in (0, 2):
            ctx.note("unsquashfs on %s exited %d" % (os.path.basename(path), r.returncode))
        return res

    def _x_squashfs_be(self, path, dest, info, symlinks):
        exe = self.ctx.tool("unsquashfs", "big-endian or old squashfs")
        if not exe:
            raise FormatError("big-endian/old squashfs: install unsquashfs")
        r = self.ctx.run([exe, "-no-progress", "-d", dest, path])
        if not os.path.isdir(dest):
            raise FormatError("unsquashfs failed (%d)" % r.returncode)
        return {"tool": "unsquashfs", "special_files_removed": sanitize_tree(self.ctx, dest,
                                                                             symlinks)}

    def _ext(self, path, dest, info, symlinks):
        ctx = self.ctx
        sb = read_head(path, 2048)[1024:]
        blocks, free = struct.unpack_from("<I", sb, 4)[0], struct.unpack_from("<I", sb, 12)[0]
        bsize = 1024 << struct.unpack_from("<I", sb, 24)[0]
        used = max(blocks - free, 0) * bsize
        label = sb[120:136].split(b"\x00")[0].decode("utf-8", "replace")
        res = {"label": label or None, "used_bytes_estimate": used}
        if used > ctx.limits.max_bytes - ctx.bytes_written:
            raise LimitError("ext image holds about %d bytes, more than the output budget left"
                             % used)
        exe = ctx.tool("debugfs", "ext2/3/4 images (from e2fsprogs; 7z also works)")
        if exe:
            try:
                res.update(extfs.extract(ctx, exe, path, dest, symlinks))
                res["tool"] = "debugfs"
                return res
            except FormatError as e:
                ctx.note("debugfs could not read %s: %s" % (os.path.basename(path), e))
        r7 = self._external_7z(path, dest, symlinks, "ext2/3/4 images when debugfs is missing")
        if r7:
            res.update(r7)
            return res
        raise FormatError("ext image: install e2fsprogs (debugfs) or 7z to open it")

    _x_ext2 = _ext
    _x_ext3 = _ext
    _x_ext4 = _ext

    def _x_cramfs(self, path, dest, info, symlinks):
        res = cramfs.extract(self.ctx, path, dest, symlinks)
        res["tool"] = "built-in"
        return res

    def _x_fat(self, path, dest, info, symlinks):
        res = fat.extract(self.ctx, path, dest, symlinks)
        res["tool"] = "built-in"
        return res

    def _x_jffs2(self, path, dest, info, symlinks):
        ctx = self.ctx
        exe = ctx.tool("jefferson", "jffs2 images (pip install jefferson)")
        if not exe:
            raise FormatError("jffs2 image: install jefferson to extract it")
        r = ctx.run([exe, "-d", dest, path])
        if not os.path.isdir(dest):
            raise FormatError("jefferson failed: %s" % r.stderr.decode("utf-8", "replace")[:200])
        return {"tool": "jefferson", "special_files_removed": sanitize_tree(ctx, dest, symlinks)}

    def _x_ubi(self, path, dest, info, symlinks):
        ctx = self.ctx
        exe = ctx.tool("ubireader_extract_files", "UBI/UBIFS images (pip install ubi_reader)")
        if not exe:
            raise FormatError("UBI/UBIFS image: install ubi_reader (ubireader_extract_files)")
        r = ctx.run([exe, "-k", "-o", dest, path])
        if not os.path.isdir(dest):
            raise FormatError("ubireader failed: %s" % r.stderr.decode("utf-8", "replace")[:200])
        return {"tool": "ubireader", "special_files_removed": sanitize_tree(ctx, dest, symlinks)}

    _x_ubifs = _x_ubi

    # -- disks ---------------------------------------------------------
    def _write_parts(self, path, dest, parts, ss):
        ctx = self.ctx
        fsize = os.path.getsize(path)
        make_dirs(ctx, dest)
        out = []
        first = min((p["first_lba"] for p in parts), default=0) * ss
        if first > 34 * ss and fsize > 34 * ss:
            n = min(first, fsize)
            fn = os.path.join(dest, "boot-area.bin")
            copy_range(ctx, path, 0, n, fn)
            self.no_open.add(os.path.realpath(fn))
            ctx.note("%s: the %d bytes before the first partition (boot loader area) were "
                     "saved as boot-area.bin" % (os.path.basename(path), n))
        for p in parts:
            start = p["first_lba"] * ss
            length = (p["last_lba"] - p["first_lba"] + 1) * ss
            p["offset"] = start
            p["size_bytes"] = length
            name = re.sub(r"[^A-Za-z0-9._-]+", "_", p.get("name") or "") or p.get("kind", "part")
            fn = "p%d-%s.img" % (p["index"], name)
            if start >= fsize:
                p["in_file"] = "no"
            else:
                avail = min(length, fsize - start)
                p["in_file"] = "yes" if avail == length else "partial"
                copy_range(ctx, path, start, avail, os.path.join(dest, fn))
                p["file"] = ctx.rel(os.path.join(dest, fn))
                if avail < length:
                    ctx.note("%s: partition %d (%s) is cut short in this file"
                             % (os.path.basename(path), p["index"], name))
            out.append(p)
        missing = [p for p in out if p["in_file"] == "no"]
        if missing:
            ctx.note("%s: %d partition(s) lie beyond the end of this file (only the table is "
                     "here); listed, not extracted" % (os.path.basename(path), len(missing)))
        return out

    def _x_disk_gpt(self, path, dest, info, symlinks):
        ss = info.get("sector_size", 512)
        with open(path, "rb") as f:
            f.seek(ss)
            hdr = f.read(92)
            ent_lba, nent, esize = struct.unpack_from("<QII", hdr, 72)
            if esize < 128 or esize > 4096 or nent > 1024:
                raise FormatError("GPT header looks wrong")
            f.seek(ent_lba * ss)
            table = f.read(nent * esize)
        parts = []
        for i in range(len(table) // esize):
            e = table[i * esize:(i + 1) * esize]
            tguid = e[:16]
            if tguid == bytes(16):
                continue
            first, last = struct.unpack_from("<QQ", e, 32)
            name = e[56:128].decode("utf-16-le", "replace").split("\x00")[0]
            g = _guid(tguid)
            parts.append({"index": i + 1, "name": name, "type_guid": g,
                          "kind": GPT_TYPES.get(g, "unknown"),
                          "first_lba": first, "last_lba": last})
        res = {"scheme": "gpt", "sector_size": ss,
               "partitions": self._write_parts(path, dest, parts, ss)}
        if read_head(path, 4) == b"INGE":
            res["boot_header"] = "Ingenic SPL (INGE) at offset 0"
        return res

    def _x_disk_mbr(self, path, dest, info, symlinks):
        h = read_head(path, 512)
        parts = []
        ext_base = None
        for i in range(4):
            e = h[446 + 16 * i:462 + 16 * i]
            ptype = e[4]
            lba, count = struct.unpack_from("<II", e, 8)
            if ptype == 0 or count == 0:
                continue
            if ptype in (0x05, 0x0F, 0x85):
                ext_base = lba
                continue
            parts.append({"index": i + 1, "name": MBR_TYPES.get(ptype, "type%02x" % ptype),
                          "mbr_type": "0x%02x" % ptype,
                          "kind": MBR_TYPES.get(ptype, "unknown"),
                          "first_lba": lba, "last_lba": lba + count - 1})
        if ext_base is not None:
            ebr = ext_base
            idx = 5
            seen = set()
            fsize = os.path.getsize(path)
            while ebr and ebr not in seen and ebr * 512 + 512 <= fsize and idx < 64:
                seen.add(ebr)
                b = _read_at(path, ebr * 512, 512)
                if b[510:512] != b"\x55\xaa":
                    break
                e1, e2 = b[446:462], b[462:478]
                ptype = e1[4]
                lba, count = struct.unpack_from("<II", e1, 8)
                if ptype and count:
                    parts.append({"index": idx, "name": MBR_TYPES.get(ptype, "type%02x" % ptype),
                                  "mbr_type": "0x%02x" % ptype,
                                  "kind": MBR_TYPES.get(ptype, "unknown"),
                                  "first_lba": ebr + lba, "last_lba": ebr + lba + count - 1})
                    idx += 1
                nlba = struct.unpack_from("<I", e2, 8)[0]
                ebr = ext_base + nlba if e2[4] and nlba else 0
        if any(p["mbr_type"] == "0xee" for p in parts):
            self.ctx.note("%s: protective MBR but no GPT header found" % os.path.basename(path))
        return {"scheme": "mbr", "sector_size": 512,
                "partitions": self._write_parts(path, dest, parts, 512)}

    def _x_android_sparse(self, path, dest, info, symlinks):
        ctx = self.ctx
        make_dirs(ctx, dest)
        out = os.path.join(dest, os.path.splitext(os.path.basename(path))[0] + ".raw")
        with open(path, "rb") as f, open_new(ctx, out) as o:
            hdr = f.read(28)
            _m, major, _minor, fhs, chs, bsz, total, nchunks, _crc = struct.unpack("<IHHHHIIII",
                                                                                  hdr)
            if major != 1 or bsz % 4 or bsz == 0:
                raise FormatError("unsupported sparse image version")
            if total * bsz > ctx.limits.max_file_bytes:
                raise LimitError("sparse image expands beyond the single file limit")
            f.seek(fhs)
            for _ in range(nchunks):
                ch = f.read(chs)
                if len(ch) < 12:
                    raise FormatError("sparse image cut short")
                ctype, _r, csz, tsz = struct.unpack_from("<HHII", ch)
                f.seek(chs - 12, 1) if chs > 12 else None
                n = csz * bsz
                if ctype == 0xCAC1:
                    if copy_stream(ctx, f, o, n) != n:
                        raise FormatError("sparse image cut short")
                elif ctype == 0xCAC2:
                    fill = f.read(4) * (bsz // 4)
                    for _ in range(csz):
                        ctx.charge(nbytes=bsz)
                        o.write(fill)
                elif ctype == 0xCAC3:
                    o.seek(n, 1)
                    o.truncate()
                elif ctype == 0xCAC4:
                    f.read(4)
                else:
                    raise FormatError("unknown sparse chunk 0x%x" % ctype)
            o.truncate(total * bsz)
        return {"output": ctx.rel(out), "block_size": bsz, "blocks": total}

    # -- boot images and kernels ---------------------------------------
    def _x_uimage(self, path, dest, info, symlinks):
        ctx = self.ctx
        with open(path, "rb") as f:
            hdr = f.read(64)
            (_magic, _hcrc, tstamp, size, load, ep, _dcrc, ios, arch, itype,
             comp) = struct.unpack(">IIIIIIIBBBB", hdr[:32])
            name = hdr[32:64].split(b"\x00")[0].decode("utf-8", "replace")
            if size > ctx.limits.max_file_bytes:
                raise LimitError("uImage payload over the single file limit")
            payload = f.read(size)
        res = {"name": name, "arch": UIMAGE_ARCH.get(arch, "arch-%d" % arch),
               "image_type": UIMAGE_TYPE.get(itype, "type-%d" % itype),
               "compression": UIMAGE_COMP.get(comp, "comp-%d" % comp),
               "load_addr": "0x%08x" % load, "entry": "0x%08x" % ep, "timestamp": tstamp,
               "payload_bytes": len(payload)}
        if len(payload) < size:
            ctx.note("%s: uImage payload cut short" % os.path.basename(path))
        make_dirs(ctx, dest)
        parts = [payload]
        if itype == 4:  # multi-file
            sizes = []
            o = 0
            while o + 4 <= len(payload):
                s = struct.unpack_from(">I", payload, o)[0]
                o += 4
                if s == 0:
                    break
                sizes.append(s)
            parts = []
            for s in sizes:
                parts.append(payload[o:o + s])
                o += (s + 3) & ~3
        outs = []
        for i, data in enumerate(parts):
            suffix = "" if len(parts) == 1 else "-%d" % i
            try:
                plain = decompress_bytes(data, UIMAGE_COMP.get(comp, "?"))
            except (FormatError, zlib.error, lzma.LZMAError, lzo.LzoError, OSError) as e:
                ctx.note("%s: could not decompress uImage payload (%s): %s"
                         % (os.path.basename(path), res["compression"], e))
                plain = data
            kind = UIMAGE_TYPE.get(itype, "data")
            if itype == 4:
                kind = "kernel" if i == 0 else "ramdisk" if i == 1 else "part"
            if kind == "script":
                fn = "script%s.txt" % suffix
                body = plain
                # script payloads begin with a zero-terminated list of lengths
                if len(body) >= 8 and struct.unpack_from(">I", body, 4)[0] == 0:
                    body = body[8:]
                write_bytes(ctx, os.path.join(dest, fn), body)
            elif kind == "flat_dt":
                fn = "image%s.dtb" % suffix
                write_bytes(ctx, os.path.join(dest, fn), plain)
            else:
                fn = "%s%s.bin" % (kind if kind in ("kernel", "ramdisk", "firmware",
                                                   "filesystem") else "payload", suffix)
                write_bytes(ctx, os.path.join(dest, fn), plain)
            outs.append(ctx.rel(os.path.join(dest, fn)))
            if kind in ("kernel", "kernel_noload"):
                k = carve_kernel(ctx, plain, dest, res["arch"])
                k["path"] = self._lpath(path)
                k["format"] = "uimage"
                k["name"] = name
                res["kernel"] = k
                self.kernel_layers.append(k)
        res["outputs"] = outs
        return res

    def _x_fit(self, path, dest, info, symlinks):
        ctx = self.ctx
        with open(path, "rb") as f:
            blob = f.read(min(os.path.getsize(path), ctx.limits.max_file_bytes))
        root = fdt.parse(blob)
        total = fdt.header(blob)[0]
        images = root.child("images")
        make_dirs(ctx, dest)
        res = {"description": root.string("description"), "images": [], "configurations": []}
        for img in images.children if images else []:
            data = img.props.get("data")
            if data is None:
                off = img.u32("data-position")
                if off is None and img.u32("data-offset") is not None:
                    off = ((total + 3) & ~3) + img.u32("data-offset")
                sz = img.u32("data-size")
                if off is not None and sz is not None:
                    data = blob[off:off + sz]
            itype = img.string("type") or "unknown"
            comp = img.string("compression") or "none"
            ent = {"node": img.name, "type": itype, "arch": img.string("arch"),
                   "compression": comp, "description": img.string("description")}
            if data is None:
                ent["missing_data"] = True
                res["images"].append(ent)
                continue
            try:
                plain = decompress_bytes(data, comp)
            except Exception as e:  # noqa: BLE001 - keep the raw payload
                ctx.note("FIT %s: %s: could not decompress (%s): %s"
                         % (os.path.basename(path), img.name, comp, e))
                plain = data
            safe = re.sub(r"[^A-Za-z0-9._@-]+", "_", img.name)
            ext = {"kernel": ".bin", "flat_dt": ".dtb", "ramdisk": ".ramdisk",
                   "firmware": ".fw", "script": ".txt"}.get(itype, ".img")
            fn = os.path.join(dest, safe + ext)
            write_bytes(ctx, fn, plain)
            ent["file"] = ctx.rel(fn)
            if itype in ("kernel", "kernel_noload"):
                k = carve_kernel(ctx, plain, dest, img.string("arch"), prefix=safe + ".")
                k["path"] = ent["file"]
                k["format"] = "fit"
                ent["kernel"] = k
                self.kernel_layers.append(k)
            res["images"].append(ent)
        confs = root.child("configurations")
        for c in confs.children if confs else []:
            res["configurations"].append({
                "node": c.name, "description": c.string("description"),
                "kernel": c.string("kernel"), "fdt": c.strings("fdt"),
                "ramdisk": c.string("ramdisk")})
        if confs is not None:
            res["default_configuration"] = confs.string("default")
        return res

    def _x_android_boot(self, path, dest, info, symlinks):
        ctx = self.ctx
        with open(path, "rb") as f:
            h = f.read(1660)
            ver = struct.unpack_from("<I", h, 40)[0]
            make_dirs(ctx, dest)
            res = {"header_version": ver}
            if ver >= 3:
                ksz, rsz, _osv, _hsz = struct.unpack_from("<IIII", h, 8)
                page = 4096
                layout = [("kernel", ksz), ("ramdisk", rsz)]
                res["cmdline"] = h[44:44 + 1536].split(b"\x00")[0].decode("utf-8", "replace")
            else:
                (ksz, _ka, rsz, _ra, ssz, _sa, _ta, page) = struct.unpack_from("<8I", h, 8)
                res["name"] = h[48:64].split(b"\x00")[0].decode("utf-8", "replace")
                res["cmdline"] = h[64:576].split(b"\x00")[0].decode("utf-8", "replace")
                layout = [("kernel", ksz), ("ramdisk", rsz), ("second", ssz)]
                if ver >= 1:
                    dtbo = struct.unpack_from("<I", h, 1632)[0]
                    layout.append(("recovery_dtbo", dtbo))
                if ver >= 2:
                    layout.append(("dtb", struct.unpack_from("<I", h, 1648)[0]))
            if page not in (2048, 4096, 8192, 16384):
                raise FormatError("Android boot image: odd page size %d" % page)
            pos = page
            outs = []
            for name, sz in layout:
                if sz:
                    f.seek(pos)
                    data = f.read(sz)
                    fn = os.path.join(dest, name + (".dtb" if name == "dtb" else ".img"))
                    write_bytes(ctx, fn, data)
                    outs.append(ctx.rel(fn))
                    if name == "kernel":
                        k = carve_kernel(ctx, data, dest, None, prefix="kernel.")
                        k["path"] = ctx.rel(fn)
                        k["format"] = "android-boot"
                        res["kernel"] = k
                        self.kernel_layers.append(k)
                pos += (sz + page - 1) // page * page
            res["outputs"] = outs
        return res

    def _kernel_file(self, path, dest, info, symlinks, fmt):
        ctx = self.ctx
        size = os.path.getsize(path)
        if size > 256 << 20:
            raise LimitError("kernel image too large to scan")
        with open(path, "rb") as f:
            data = f.read()
        make_dirs(ctx, dest)
        k = carve_kernel(ctx, data, dest, info.get("arch") or info.get("machine"))
        k["path"] = self._lpath(path)
        k["format"] = fmt
        self.kernel_layers.append(k)
        if not os.listdir(dest):
            os.rmdir(dest)
        return {"kernel": k}

    def _x_kernel_zimage(self, path, dest, info, symlinks):
        return self._kernel_file(path, dest, info, symlinks, "zImage")

    def _x_kernel_arm64(self, path, dest, info, symlinks):
        return self._kernel_file(path, dest, info, symlinks, "arm64 Image")

    def _x_kernel_riscv(self, path, dest, info, symlinks):
        return self._kernel_file(path, dest, info, symlinks, "riscv Image")

    def _x_kernel_bzimage(self, path, dest, info, symlinks):
        return self._kernel_file(path, dest, info, symlinks, "bzImage")

    def _x_kernel_vmlinux(self, path, dest, info, symlinks):
        return self._kernel_file(path, dest, info, symlinks, "vmlinux ELF")


def _guid(b):
    a, b2, c = struct.unpack_from("<IHH", b, 0)
    d = b[8:10].hex()
    e = b[10:16].hex()
    return "%08x-%04x-%04x-%s-%s" % (a, b2, c, d, e)


def _read_at(path, off, n):
    with open(path, "rb") as f:
        f.seek(off)
        return f.read(n)


_KMAGIC = [
    (b"\x1f\x8b\x08", "gzip"),
    (b"\xfd7zXZ\x00", "xz"),
    (b"\x28\xb5\x2f\xfd", "zstd"),
    (b"\x5d\x00\x00", "lzma"),
    (b"BZh", "bzip2"),
]


def _linux_version(data):
    i = data.find(b"Linux version ")
    if i < 0:
        return None
    end = i
    while end < len(data) and end - i < 300 and data[end] not in (0, 10):
        end += 1
    return data[i + 14:end].decode("utf-8", "replace").strip()


def carve_kernel(ctx, data, dest, arch, prefix=""):
    """Look inside a kernel image: version string, embedded compressed kernel,
    device trees, and the built-in .config (IKCONFIG). Writes what it finds into dest."""
    res = {"arch": arch, "version": _linux_version(data), "dtbs": [], "config": None,
           "decompressed": None}
    inner = None
    if res["version"] is None:
        for magic, kind in _KMAGIC:
            start = 0
            tries = 0
            while tries < 24:
                off = data.find(magic, start)
                if off < 0:
                    break
                start = off + 1
                tries += 1
                try:
                    out = decompress_bytes(data[off:], kind, 160 << 20)
                except Exception:  # noqa: BLE001 - wrong guess, keep looking
                    continue
                if len(out) > 256 << 10 and b"Linux version " in out:
                    inner = out
                    res["inner_compression"] = kind
                    res["inner_offset"] = off
                    break
            if inner is not None:
                break
        if inner is not None:
            fn = os.path.join(dest, prefix + "kernel.decompressed")
            write_bytes(ctx, fn, inner)
            res["decompressed"] = ctx.rel(fn)
            res["version"] = _linux_version(inner)
    seen = set()
    for blob in (data, inner) if inner is not None else (data,):
        start = 0
        while len(res["dtbs"]) < 32:
            off = blob.find(fdt.MAGIC_BYTES, start)
            if off < 0:
                break
            start = off + 4
            total = fdt.valid_at(blob, off)
            if not total:
                continue
            dtb = bytes(blob[off:off + total])
            try:
                s = fdt.summary(dtb)
            except fdt.FdtError:
                continue
            key = hash(dtb)
            if key in seen:
                continue
            seen.add(key)
            fn = os.path.join(dest, "%sembedded-%d.dtb" % (prefix, len(res["dtbs"])))
            write_bytes(ctx, fn, dtb)
            res["dtbs"].append({"path": ctx.rel(fn), "model": s["model"],
                                "compatible": s["compatible"]})
            start = off + total
    for blob in (data, inner) if inner is not None else (data,):
        i = blob.find(b"IKCFG_ST")
        if i >= 0:
            try:
                d = zlib.decompressobj(31)
                cfg = d.decompress(blob[i + 8:i + 8 + (4 << 20)], 16 << 20)
                fn = os.path.join(dest, prefix + "kernel.config")
                write_bytes(ctx, fn, cfg)
                res["config"] = ctx.rel(fn)
                break
            except zlib.error:
                pass
    return res

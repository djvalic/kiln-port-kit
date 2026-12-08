"""kiln-unpack tests. All fixtures are synthetic and built at test time.

Run from the repo root:  python3 -m unittest discover -s unpack/tests
"""

import contextlib
import gzip
import io
import json
import lzma
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import fixtures as fx  # noqa: E402
from kilnunpack import cli, fdt, lzo  # noqa: E402
from kilnunpack.detect import detect  # noqa: E402


def run_unpack(inp, out, *extra):
    buf = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        rc = cli.main([inp, "-o", out, "-q", *extra])
    doc = None
    if os.path.isfile(os.path.join(out, "unpack.json")):
        with open(os.path.join(out, "unpack.json")) as f:
            doc = json.load(f)
    return rc, doc, buf.getvalue() + err.getvalue()


def all_layers(doc):
    out = []

    def walk(layer):
        out.append(layer)
        for c in layer.get("children", []):
            walk(c)
    for layer in doc["layers"]:
        walk(layer)
    return out


def files_under(root):
    res = []
    for d, _dirs, fns in os.walk(root):
        for fn in fns:
            res.append(os.path.relpath(os.path.join(d, fn), root))
    return res


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kiln-unpack-test-")
        self.inp = os.path.join(self.tmp, "in")
        os.makedirs(self.inp)
        self.out = os.path.join(self.tmp, "out")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, name, data):
        p = os.path.join(self.inp, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def assertNothingOutside(self):
        """Only the input dir and the output dir may exist in tmp."""
        self.assertEqual(sorted(os.listdir(self.tmp)), ["in", "out"])


class UnitTests(unittest.TestCase):
    def test_lzo_literal_and_match(self):
        # 4 literals 'abcd', then a match of 8 at distance 4, then the end marker
        stream = b"\x15abcd" + b"\x26\x0c\x00" + b"\x11\x00\x00"
        self.assertEqual(lzo.decompress(stream), b"abcdabcdabcd")

    def test_lzo_rejects_garbage(self):
        with self.assertRaises(lzo.LzoError):
            lzo.decompress(b"\x15ab")

    def test_fdt_parse(self):
        blob = fx.sample_dtb()
        s = fdt.summary(blob)
        self.assertEqual(s["model"], "Test Printer Board")
        self.assertEqual(s["compatible"], ["vendor,test-board", "vendor,soc"])
        self.assertFalse(s["is_fit"])
        self.assertEqual(fdt.valid_at(blob), len(blob))

    def test_dts_summary(self):
        s = fdt.dts_summary('/dts-v1/;\n/ {\n\tmodel = "Board X";\n'
                            '\tcompatible = "a,b", "c,d";\n};\n')
        self.assertEqual(s["model"], "Board X")
        self.assertEqual(s["compatible"], ["a,b", "c,d"])

    def test_cli_size_parser(self):
        self.assertEqual(cli._size("16G"), 16 << 30)
        self.assertEqual(cli._size("500MiB"), 500 << 20)
        self.assertEqual(cli._size("1024"), 1024)


class FirmwareTarTests(Base):
    """An update package: tgz holding a nested tar with Klipper, configs and MCU files."""

    def build(self):
        klippy = [
            ("klipper/klippy/klippy.py", b"# klippy main\n", "reg"),
            ("klipper/klippy/.version", b"v0.12.0-100-gdeadbeef\n", "reg"),
            ("klipper/klippy/extras/bed_mesh.py", b"# vendor changed this\n"
                                                  b"def load_config(config):\n    pass\n", "reg"),
            ("klipper/klippy/extras/vendor_magic.py", b"def load_config(config):\n    pass\n",
             "reg"),
            ("klipper/klippy/extras/__init__.py", b"", "reg"),
            ("moonraker/moonraker/server.py", b"# server\n", "reg"),
            ("moonraker/moonraker/.version", b"v0.9.3-1\n", "reg"),
        ]
        inner = fx.tar_bytes(klippy)
        parts = [
            ("update/run.sh", b"#!/bin/sh\necho update\n", "reg"),
            ("update/printer.cfg", b"[printer]\nkinematics: corexy\n[mcu]\nserial: /dev/x\n",
             "reg"),
            ("update/notes.txt", b"hello\n", "reg"),
            ("update/mcu/main.hex", fx.ihex(fx.cortex_image(reset=0x08008001), 0x08008000),
             "reg"),
            ("update/mcu/klipper.bin", fx.cortex_image(klipper="v0.12.0-test"), "reg"),
            ("update/mcu/rp.uf2", fx.uf2_block() * 2, "reg"),
            ("update/board.dtb", fx.sample_dtb(), "reg"),
            ("update/app/screenapp", fx.fake_screen_elf(), "reg"),
            ("update/extruder.py", b"def add_printer_objects(config):\n    pass\n", "reg"),
            ("update/apps.tar.xz", lzma.compress(inner), "reg"),
        ]
        return self.write("vendor-update.tgz", gzip.compress(fx.tar_bytes(parts)))

    def test_unpack_and_find(self):
        inp = self.build()
        rc, doc, out = run_unpack(inp, self.out)
        self.assertEqual(rc, 0, out)
        self.assertEqual(doc["schema"], 1)
        self.assertEqual(doc["tool"], "kiln-unpack")
        self.assertEqual(doc["input"]["name"], "vendor-update.tgz")
        types = [la["type"] for la in all_layers(doc)]
        self.assertEqual(types[:2], ["gzip", "tar"])
        self.assertIn("xz", types)
        self.assertEqual(types.count("tar"), 2)
        f = doc["found"]
        k = f["klipper"]
        self.assertEqual(len(k["klippy_dirs"]), 1)
        self.assertEqual(k["version"], "v0.12.0-100-gdeadbeef")
        self.assertIn("vendor_magic.py", k["non_upstream_extras"])
        self.assertNotIn("bed_mesh.py", k["non_upstream_extras"])
        self.assertIn("bed_mesh.py", k["extras"])
        self.assertTrue(any(p.endswith("extras/bed_mesh.py") for p in k["modified_upstream"]))
        self.assertTrue(any(c.endswith("printer.cfg") for c in k["config_files"]))
        loose = {os.path.basename(m["path"]): m for m in k["loose_modules"]}
        self.assertIn("extruder.py", loose)
        self.assertTrue(loose["extruder.py"]["upstream_name"])
        self.assertFalse(loose["extruder.py"]["matches_upstream"])
        self.assertTrue(f["moonraker"]["present"])
        self.assertEqual(f["moonraker"]["version"], "v0.9.3-1")
        kinds = {os.path.basename(m["path"]): m for m in f["mcu_firmware"]}
        self.assertEqual(kinds["main.hex"]["kind"], "hex")
        self.assertIn("0x08008000", kinds["main.hex"]["guess"])
        self.assertEqual(kinds["klipper.bin"]["kind"], "bin")
        self.assertIn("Klipper MCU firmware v0.12.0-test", kinds["klipper.bin"]["guess"])
        self.assertEqual(kinds["rp.uf2"]["kind"], "uf2")
        self.assertIn("RP2040", kinds["rp.uf2"]["guess"])
        self.assertEqual(f["dtbs"][0]["model"], "Test Printer Board")
        self.assertEqual(len(f["screen_app"]), 1)
        self.assertEqual(f["screen_app"][0]["kind"], "qt")
        self.assertTrue(any(s.endswith("update/run.sh") for s in f["update_scripts"]))
        self.assertIn("vendor-update.tgz", out)

    def test_output_must_be_empty(self):
        inp = self.build()
        os.makedirs(self.out)
        with open(os.path.join(self.out, "x"), "w") as fh:
            fh.write("x")
        rc, _doc, _ = run_unpack(inp, self.out)
        self.assertEqual(rc, 2)

    def test_input_inside_output_refused(self):
        inp = self.build()
        rc, _doc, _ = run_unpack(inp, self.inp)
        self.assertEqual(rc, 2)

    def test_file_limit(self):
        inp = self.build()
        rc, doc, _ = run_unpack(inp, self.out, "--max-files", "5")
        self.assertEqual(rc, 1)
        self.assertTrue(any("file count limit" in n for n in doc["notes"]))

    def test_depth_limit(self):
        data = b"deep"
        for _ in range(6):
            data = gzip.compress(data)
        inp = self.write("deep.gz", data)
        rc, doc, _ = run_unpack(inp, self.out, "--max-depth", "2")
        self.assertEqual(rc, 0)
        self.assertTrue(any("depth limit" in n for n in doc["notes"]))
        self.assertEqual(len(all_layers(doc)), 3)


class SafetyTests(Base):
    def test_tar_traversal_and_symlink_escape(self):
        evil = fx.tar_bytes([
            ("../escape.txt", b"bad", "reg"),
            ("ok/../../escape2.txt", b"bad", "reg"),
            ("/abs/file.txt", b"abs is made relative", "reg"),
            ("link", "/", "sym"),
            ("link/pwned.txt", b"through symlink", "reg"),
            ("dirlink", "..", "sym"),
            ("dirlink/pwned2.txt", b"bad", "reg"),
            ("hard", "../../etc/passwd", "lnk"),
            ("good/file.txt", b"good", "reg"),
        ])
        inp = self.write("evil.tar", evil)
        rc, doc, _ = run_unpack(inp, self.out)
        self.assertEqual(rc, 0)
        self.assertNothingOutside()
        tree = files_under(self.out)
        self.assertIn("evil.tar.d/good/file.txt", tree)
        self.assertIn("evil.tar.d/abs/file.txt", tree)
        self.assertFalse(any("escape" in t for t in tree))
        # symlinks are recorded, never created
        for d, dirs, fns in os.walk(self.out):
            for n in dirs + fns:
                self.assertFalse(os.path.islink(os.path.join(d, n)))
        layer = doc["layers"][0]
        self.assertEqual(layer["info"]["symlinks"], 2)
        self.assertGreaterEqual(layer["info"]["refused"], 2)
        # "link/pwned.txt" is written as a plain directory entry inside the output
        self.assertIn("evil.tar.d/link/pwned.txt", tree)

    def test_zip_traversal(self):
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, "w") as zf:
            zf.writestr("../../zip-escape.txt", b"bad")
            zf.writestr("fine/a.txt", b"ok")
        inp = self.write("evil.zip", bio.getvalue())
        rc, doc, _ = run_unpack(inp, self.out)
        self.assertEqual(rc, 0)
        self.assertNothingOutside()
        self.assertEqual(files_under(os.path.join(self.out, "evil.zip.d")), ["fine/a.txt"])
        self.assertTrue(any("refused unsafe" in n for n in doc["notes"]))

    def test_cpio_traversal(self):
        data = fx.cpio_newc([("../../cpio-escape", 0o100644, b"bad"),
                             ("etc", 0o040755, b""),
                             ("etc/os-release", 0o100644, b"NAME=x\n")])
        inp = self.write("x.cpio", data)
        rc, _doc, _ = run_unpack(inp, self.out)
        self.assertEqual(rc, 0)
        self.assertNothingOutside()
        self.assertEqual(files_under(os.path.join(self.out, "x.cpio.d")), ["etc/os-release"])

    def test_gzip_bomb_limited(self):
        inp = self.write("bomb.gz", gzip.compress(b"\x00" * (64 << 20)))
        rc, doc, _ = run_unpack(inp, self.out, "--max-file-bytes", "8M")
        self.assertEqual(rc, 1)
        self.assertTrue(any("limit" in n for n in doc["notes"]))


class ArchiveTests(Base):
    def test_swu(self):
        desc = b'''software = { version = "1.2.3"; hardware-compatibility: [ "1.0" ];
 images: ( { filename = "rootfs.ext4.gz"; type = "raw"; device = "/dev/mmcblk0p2";
   compressed = "zlib"; } ); scripts: ( { filename = "update.sh"; type = "shellscript"; } ); };
'''
        swu = fx.cpio_newc([("sw-description", 0o100644, desc),
                            ("update.sh", 0o100755, b"#!/bin/sh\necho hi\n"),
                            ("rootfs.ext4.gz", 0o100644, gzip.compress(b"not really"))])
        inp = self.write("fw.swu", swu)
        rc, doc, _ = run_unpack(inp, self.out)
        self.assertEqual(rc, 0)
        top = doc["layers"][0]
        self.assertEqual(top["type"], "swu")
        sd = top["info"]["sw_description"]
        self.assertEqual(sd["version"], "1.2.3")
        self.assertEqual(sd["images"][0]["filename"], "rootfs.ext4.gz")
        self.assertEqual(sd["images"][0]["device"], "/dev/mmcblk0p2")
        self.assertFalse(top["info"]["signed"])
        self.assertEqual(top["children"][0]["type"], "gzip")
        self.assertTrue(any(s.endswith("update.sh") for s in doc["found"]["update_scripts"]))

    @unittest.skipUnless(shutil.which("openssl"), "needs openssl")
    def test_openssl_encrypted(self):
        plain = self.write("plain.tar", fx.tar_bytes([("a/run.sh", b"#!/bin/sh\n", "reg")]))
        enc = os.path.join(self.inp, "pkg.tgz")
        pw = self.write("pw.txt", b"test-password")
        subprocess.run(["openssl", "enc", "-des3", "-md", "md5", "-salt", "-pass",
                        "file:" + pw, "-in", plain, "-out", enc], check=True,
                       stderr=subprocess.DEVNULL)
        rc, doc, _ = run_unpack(enc, self.out)
        self.assertEqual(rc, 0)
        self.assertFalse(doc["layers"][0]["info"]["decrypted"])
        self.assertTrue(any("--password-file" in n for n in doc["notes"]))
        shutil.rmtree(self.out)
        rc, doc, _ = run_unpack(enc, self.out, "--password-file", pw)
        self.assertEqual(rc, 0)
        top = doc["layers"][0]
        self.assertTrue(top["info"]["decrypted"])
        self.assertEqual(top["info"]["cipher"], "des3")
        self.assertEqual(top["children"][0]["type"], "tar")


class ImageTests(Base):
    def test_uimage_with_gzip_kernel_and_dtb(self):
        kernel = fx.fake_kernel() + fx.sample_dtb(model="Embedded Board")
        img = fx.uimage(gzip.compress(kernel), comp=1)
        inp = self.write("uImage", img)
        rc, doc, _ = run_unpack(inp, self.out)
        self.assertEqual(rc, 0)
        k = doc["found"]["kernels"][0]
        self.assertEqual(k["format"], "uimage")
        self.assertEqual(k["arch"], "mips")
        self.assertTrue(k["version"].startswith("6.1.0-kilntest"))
        self.assertEqual(k["path"], "uImage")
        self.assertEqual(doc["found"]["dtbs"][0]["model"], "Embedded Board")

    def test_self_extracting_kernel_with_config(self):
        inner = fx.fake_kernel() + b"IKCFG_ST" + gzip.compress(b"CONFIG_TEST=y\n") + \
            b"IKCFG_ED" + fx.sample_dtb()
        img = fx.uimage(fx.self_extracting_kernel(inner), comp=0)
        inp = self.write("xImage", img)
        rc, doc, _ = run_unpack(inp, self.out)
        self.assertEqual(rc, 0)
        k = doc["found"]["kernels"][0]
        self.assertTrue(k["version"].startswith("6.1.0-kilntest"))
        self.assertTrue(k["decompressed"])
        with open(os.path.join(self.out, k["config"])) as fh:
            self.assertEqual(fh.read(), "CONFIG_TEST=y\n")
        self.assertEqual(len(doc["found"]["dtbs"]), 1)

    def test_fit(self):
        dtb = fx.sample_dtb(model="FIT Board")
        kern = gzip.compress(fx.fake_kernel())
        fit = fx.fdt_build(("", {"description": "test fit", "#address-cells": 1}, [
            ("images", {}, [
                ("kernel-1", {"description": "Linux", "data": kern, "type": "kernel",
                              "arch": "arm64", "compression": "gzip"}, []),
                ("fdt-1", {"data": dtb, "type": "flat_dt", "compression": "none"}, []),
            ]),
            ("configurations", {"default": "conf-1"}, [
                ("conf-1", {"kernel": "kernel-1", "fdt": "fdt-1"}, []),
            ]),
        ]))
        inp = self.write("image.itb", fit)
        self.assertEqual(detect(inp)[0], "fit")
        rc, doc, _ = run_unpack(inp, self.out)
        self.assertEqual(rc, 0)
        info = doc["layers"][0]["info"]
        self.assertEqual(info["default_configuration"], "conf-1")
        self.assertEqual([i["type"] for i in info["images"]], ["kernel", "flat_dt"])
        self.assertEqual(doc["found"]["kernels"][0]["arch"], "arm64")
        self.assertIn("FIT Board", [d["model"] for d in doc["found"]["dtbs"]])

    def test_android_boot(self):
        ramdisk = gzip.compress(fx.cpio_newc([
            ("init.rc", 0o100644, b"service x /bin/x\n"),
            ("etc", 0o040755, b""),
            ("etc/init.d", 0o040755, b""),
            ("etc/init.d/S50app", 0o100755, b"#!/bin/sh\n")]))
        img = fx.android_boot(fx.fake_kernel(), ramdisk, dtb=fx.sample_dtb(model="Droid"))
        inp = self.write("boot.img", img)
        rc, doc, _ = run_unpack(inp, self.out)
        self.assertEqual(rc, 0)
        top = doc["layers"][0]
        self.assertEqual(top["type"], "android-boot")
        self.assertEqual(top["info"]["cmdline"], "console=ttyS0 quiet")
        self.assertTrue(doc["found"]["kernels"][0]["version"].startswith("6.1.0"))
        self.assertIn("Droid", [d["model"] for d in doc["found"]["dtbs"]])
        types = [la["type"] for la in all_layers(doc)]
        self.assertIn("cpio", types)
        self.assertTrue(any(s.endswith("etc/init.d/S50app") for s in doc["found"]["init_scripts"]))

    def test_gpt_with_fat_partition(self):
        fat = fx.fat12_image([("long-file-name.txt", b"hello fat"),
                              ("zImage-notes.txt", b"second")])
        img = fx.gpt_image([("boot", fat), ("data", b"\x00" * 4096)])
        inp = self.write("disk.img", img)
        rc, doc, _ = run_unpack(inp, self.out)
        self.assertEqual(rc, 0)
        top = doc["layers"][0]
        self.assertEqual(top["type"], "disk-gpt")
        names = [p["name"] for p in top["info"]["partitions"]]
        self.assertEqual(names, ["boot", "data"])
        self.assertEqual(top["children"][0]["type"], "fat")
        fat_dir = os.path.join(self.out, top["children"][0]["extracted_to"])
        with open(os.path.join(fat_dir, "long-file-name.txt"), "rb") as fh:
            self.assertEqual(fh.read(), b"hello fat")

    def test_gpt_table_only(self):
        img = fx.gpt_image([("kernel", b"k" * 1024)], total_sectors=None)
        img = img[:34 * 512]  # only the partition table survives
        inp = self.write("table.img", img)
        rc, doc, _ = run_unpack(inp, self.out)
        self.assertEqual(rc, 0)
        part = doc["layers"][0]["info"]["partitions"][0]
        self.assertEqual(part["in_file"], "no")
        self.assertTrue(any("beyond the end" in n for n in doc["notes"]))

    def test_mbr_with_fat(self):
        img = fx.mbr_image([(0x01, fx.fat12_image([("a.txt", b"A")]))])
        inp = self.write("sd.img", img)
        self.assertEqual(detect(inp)[0], "disk-mbr")
        rc, doc, _ = run_unpack(inp, self.out)
        self.assertEqual(rc, 0)
        self.assertEqual(doc["layers"][0]["children"][0]["type"], "fat")

    def test_android_sparse(self):
        raw = os.urandom(4096) + bytes(4096) + b"\xab\xcd\xef\x01" * 1024
        inp = self.write("system.simg", fx.android_sparse(raw))
        rc, doc, _ = run_unpack(inp, self.out)
        self.assertEqual(rc, 0)
        out = os.path.join(self.out, doc["layers"][0]["info"]["output"])
        with open(out, "rb") as fh:
            self.assertEqual(fh.read(), raw)


def _mk_tree(root):
    os.makedirs(os.path.join(root, "etc", "init.d"))
    os.makedirs(os.path.join(root, "usr", "lib"))
    os.makedirs(os.path.join(root, "opt", "klipper", "klippy", "extras"))
    with open(os.path.join(root, "usr", "lib", "os-release"), "w") as fh:
        fh.write('NAME="TestOS"\nPRETTY_NAME="TestOS 1.0"\nID=testos\n')
    os.symlink("../usr/lib/os-release", os.path.join(root, "etc", "os-release"))
    with open(os.path.join(root, "etc", "init.d", "S90printer"), "w") as fh:
        fh.write("#!/bin/sh\nexec /opt/klipper/klippy/klippy.py\n")
    with open(os.path.join(root, "opt", "klipper", "klippy", "klippy.py"), "w") as fh:
        fh.write("# main\n")
    with open(os.path.join(root, "opt", "klipper", "klippy", "extras", "custom_x.py"), "w") as fh:
        fh.write("def load_config(config):\n    pass\n")
    with open(os.path.join(root, "big.bin"), "wb") as fh:
        fh.write(os.urandom(300 << 10) + b"\x00" * (300 << 10))
    os.mkfifo(os.path.join(root, "fifo"))


class FilesystemTests(Base):
    def _check_fs(self, doc, fs_type):
        roots = doc["found"]["rootfs"]
        self.assertEqual(len(roots), 1)
        self.assertEqual(roots[0]["fs"], fs_type)
        self.assertEqual(roots[0]["os_release"]["PRETTY_NAME"], "TestOS 1.0")
        k = doc["found"]["klipper"]
        self.assertIn("custom_x.py", k["non_upstream_extras"])
        self.assertTrue(any(s.endswith("etc/init.d/S90printer")
                            for s in doc["found"]["init_scripts"]))

    def _squash(self, comp, builtin):
        if not shutil.which("mksquashfs"):
            self.skipTest("needs mksquashfs")
        src = os.path.join(self.tmp, "src")
        _mk_tree(src)
        img = os.path.join(self.inp, "rootfs.squashfs")
        r = subprocess.run(["mksquashfs", src, img, "-comp", comp, "-noappend", "-no-progress",
                            "-quiet"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        shutil.rmtree(src)
        if r.returncode != 0:
            self.skipTest("mksquashfs has no %s" % comp)
        args = ["--builtin-only"] if builtin else []
        rc, doc, out = run_unpack(img, self.out, *args)
        self.assertEqual(rc, 0, out)
        self._check_fs(doc, "squashfs")
        info = doc["layers"][0]["info"]
        self.assertEqual(info["tool"], "built-in" if builtin else "unsquashfs")
        self.assertEqual(info["compression"], comp)
        big = os.path.join(self.out, "rootfs.squashfs.d", "big.bin")
        self.assertEqual(os.path.getsize(big), 600 << 10)
        self.assertNothingOutside()

    def test_squashfs_builtin_gzip(self):
        self._squash("gzip", True)

    def test_squashfs_builtin_xz(self):
        self._squash("xz", True)

    def test_squashfs_builtin_lzo(self):
        self._squash("lzo", True)

    def test_squashfs_builtin_zstd(self):
        try:
            import compression.zstd  # noqa: F401
        except ImportError:
            self.skipTest("needs Python 3.14+")
        self._squash("zstd", True)

    @unittest.skipUnless(shutil.which("unsquashfs"), "needs unsquashfs")
    def test_squashfs_lz4_uses_unsquashfs(self):
        # the built-in reader has no lz4, so this goes to unsquashfs
        self._squash("lz4", False)

    def test_ext4(self):
        if not (shutil.which("mke2fs") and shutil.which("debugfs")):
            self.skipTest("needs mke2fs and debugfs")
        src = os.path.join(self.tmp, "src")
        _mk_tree(src)
        os.unlink(os.path.join(src, "fifo"))
        img = os.path.join(self.inp, "rootfs.ext4")
        r = subprocess.run(["mke2fs", "-q", "-t", "ext4", "-d", src, "-L", "testroot", img,
                            "8M"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        shutil.rmtree(src)
        if r.returncode != 0:
            self.skipTest("mke2fs -d failed: %s" % r.stderr[:200])
        rc, doc, out = run_unpack(img, self.out)
        self.assertEqual(rc, 0, out)
        self._check_fs(doc, "ext4")
        self.assertEqual(doc["layers"][0]["info"]["label"], "testroot")
        self.assertNothingOutside()

    def test_cramfs(self):
        if not shutil.which("mkfs.cramfs"):
            self.skipTest("needs mkfs.cramfs")
        src = os.path.join(self.tmp, "src")
        _mk_tree(src)
        os.unlink(os.path.join(src, "fifo"))
        img = os.path.join(self.inp, "root.cramfs")
        r = subprocess.run(["mkfs.cramfs", src, img], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE)
        shutil.rmtree(src)
        if r.returncode != 0:
            self.skipTest("mkfs.cramfs failed")
        rc, doc, out = run_unpack(img, self.out)
        self.assertEqual(rc, 0, out)
        self._check_fs(doc, "cramfs")
        self.assertNothingOutside()


class DetectTests(Base):
    def test_magic_detection(self):
        cases = {
            "a.gz": (gzip.compress(b"x"), "gzip"),
            "a.xz": (lzma.compress(b"x"), "xz"),
            "a.tar": (fx.tar_bytes([("f", b"1", "reg")]), "tar"),
            "a.cpio": (fx.cpio_newc([("f", 0o100644, b"1")]), "cpio"),
            "a.dtb": (fx.sample_dtb(), "dtb"),
            "a.hex": (fx.ihex(b"\x01\x02\x03\x04", 0x08000000), "ihex"),
            "a.uf2": (fx.uf2_block(), "uf2"),
            "a.bin": (b"\xfe\xff" * 100, "data"),
            "a.txt": (b"just text\n", "text"),
            "empty": (b"", "empty"),
            "enc": (b"Salted__12345678" + os.urandom(64), "openssl-encrypted"),
            "u.img": (fx.uimage(b"abc"), "uimage"),
            "fat.img": (fx.fat12_image([("x.txt", b"x")]), "fat"),
        }
        for name, (data, want) in cases.items():
            p = self.write(name, data)
            self.assertEqual(detect(p)[0], want, name)

    def test_unknown_input_is_reported(self):
        inp = self.write("blob.bin", os.urandom(4096))
        rc, doc, _ = run_unpack(inp, self.out)
        self.assertEqual(rc, 0)
        self.assertEqual(doc["layers"][0]["type"], "data")
        self.assertTrue(any("not a known container" in n for n in doc["notes"]))


if __name__ == "__main__":
    unittest.main()

"""Tests for kiln-profile: python3 -m unittest discover -s profile/tests"""

import copy
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from kiln_profile import board, schema, survey, tomlw

AD5X = os.path.join(ROOT, "devices", "ad5x.toml")
TEMPLATE = os.path.join(ROOT, "devices", "template.toml")
SURVEY = os.path.join(HERE, "data", "survey-stock.json")
TOOL = os.path.join(ROOT, "kiln-profile")


def _read(path, mode="r"):
    with open(path, mode) as f:
        return f.read()


def errors(p):
    return [i for i in schema.validate(p) if i.level == "error"]


def ad5x():
    return schema.load(AD5X)


class TestShippedProfiles(unittest.TestCase):
    def test_ad5x_is_valid_and_complete(self):
        issues = schema.validate(ad5x())
        self.assertEqual([str(i) for i in issues if i.level == "error"], [])
        self.assertEqual([str(i) for i in issues if i.message.startswith("placeholder")], [])

    def test_ad5x_facts(self):
        p = ad5x()
        self.assertEqual(p["device"]["id"], "ad5x")
        self.assertEqual(p["soc"]["arch"], "mips")
        parts = {x["name"]: x for x in p["storage"]["partitions"]}
        self.assertEqual(parts["rootfs2"]["role"], "rootfs_b")
        self.assertEqual(parts["rootfs2"]["start_lba"], 0x3A800)
        self.assertEqual(schema.parse_size(parts["rootfs"]["size"]), 0x32000 * 512)
        mcus = {m["name"]: m for m in p["mcus"]}
        self.assertEqual(mcus["mainboard"]["path"], "/dev/ttyS2")
        self.assertEqual(mcus["eboard"]["klipper_name"], "mcu eboard")
        self.assertFalse(mcus["ifs"]["required"])
        self.assertEqual(p["display"]["resolution"], "800x480")
        self.assertEqual(p["updates"]["recovery_location"], "slot_a")

    def test_template_is_valid_with_placeholders(self):
        p = schema.load(TEMPLATE)
        issues = schema.validate(p)
        self.assertEqual([str(i) for i in issues if i.level == "error"], [])
        self.assertTrue(any(i.message.startswith("placeholder") for i in issues))


class TestValidator(unittest.TestCase):
    def test_missing_required(self):
        p = ad5x()
        del p["soc"]["arch"]
        self.assertIn("soc.arch", [i.path for i in errors(p)])

    def test_wrong_type_message(self):
        p = ad5x()
        p["mcus"][0]["baud"] = "230400"
        e = errors(p)
        self.assertEqual(e[0].path, "mcus[0].baud")
        self.assertIn("expected an integer, got string", e[0].message)

    def test_bool_is_not_int(self):
        p = ad5x()
        p["soc"]["ram_mb"] = True
        self.assertIn("soc.ram_mb", [i.path for i in errors(p)])

    def test_enum(self):
        p = ad5x()
        p["soc"]["arch"] = "x86"
        e = errors(p)
        self.assertIn("is not one of", e[0].message)

    def test_unknown_key_is_error_but_features_open(self):
        p = ad5x()
        p["display"]["resolutoin"] = "1x1"
        self.assertIn("display.resolutoin", [i.path for i in errors(p)])
        p = ad5x()
        p["features"]["laser"] = True
        self.assertEqual(errors(p), [])

    def test_slug(self):
        p = ad5x()
        p["device"]["id"] = "AD 5X"
        self.assertIn("device.id", [i.path for i in errors(p)])

    def test_sizes(self):
        self.assertEqual(schema.parse_size("8MiB"), 8 << 20)
        self.assertEqual(schema.parse_size("1G"), 1 << 30)
        self.assertEqual(schema.parse_size(512), 512)
        self.assertIsNone(schema.parse_size("rest"))
        for bad in ("8 parsecs", -1, True, "1.5"):
            with self.assertRaises(ValueError):
                schema.parse_size(bad)
        self.assertEqual(schema.format_size(100 << 20), "100MiB")

    def test_rest_only_last(self):
        p = ad5x()
        p["storage"]["partitions"][0]["size"] = "rest"
        self.assertTrue(any("only allowed on the last" in i.message for i in errors(p)))

    def test_overlap(self):
        p = ad5x()
        p["storage"]["partitions"][1]["start_lba"] = 0x900
        self.assertTrue(any("inside 'kernel'" in i.message for i in errors(p)))

    def test_duplicate_role_and_name(self):
        p = ad5x()
        p["storage"]["partitions"][3]["role"] = "rootfs_a"
        self.assertTrue(any("already used" in i.message for i in errors(p)))
        p = ad5x()
        p["storage"]["partitions"][2]["name"] = "kernel"
        self.assertTrue(any("duplicate partition name" in i.message for i in errors(p)))

    def test_ab_needs_slots(self):
        p = ad5x()
        p["storage"]["partitions"] = [x for x in p["storage"]["partitions"]
                                      if x["role"] != "rootfs_b"]
        self.assertTrue(any("rootfs_b" in i.message for i in errors(p)))

    def test_recovery_and_main_slot_clash(self):
        p = ad5x()
        p["updates"]["main_slot"] = "a"
        self.assertIn("updates.main_slot", [i.path for i in errors(p)])

    def test_recovery_partition_missing(self):
        p = ad5x()
        p["updates"]["recovery_location"] = "partition"
        self.assertTrue(any("role 'recovery'" in i.message for i in errors(p)))

    def test_helixscreen_needs_display(self):
        p = ad5x()
        p["display"] = {"present": False}
        self.assertIn("kiln.helixscreen", [i.path for i in errors(p)])

    def test_mcu_rules(self):
        p = ad5x()
        del p["mcus"][0]["klipper_name"]
        self.assertIn("mcus[0].klipper_name", [i.path for i in errors(p)])
        p = ad5x()
        del p["mcus"][1]["baud"]
        self.assertIn("mcus[1].baud", [i.path for i in errors(p)])
        p = ad5x()
        p["mcus"][1]["klipper_name"] = "mcu"
        self.assertTrue(any("duplicate Klipper name" in i.message for i in errors(p)))
        p = ad5x()
        p["mcus"][0]["klipper_name"] = "eboard"
        self.assertIn("mcus[0].klipper_name", [i.path for i in errors(p)])

    def test_status_per_stage(self):
        p = ad5x()
        del p["kiln"]["status"]["screen"]
        self.assertIn("kiln.status.screen", [i.path for i in errors(p)])
        p = ad5x()
        p["kiln"]["status"]["screen"] = "half"
        self.assertIn("kiln.status.screen", [i.path for i in errors(p)])

    def test_todo_placeholder_any_scalar(self):
        p = ad5x()
        p["soc"]["ram_mb"] = "TODO(port): measure"
        p["display"]["rotation"] = "TODO"
        issues = schema.validate(p)
        self.assertEqual([i for i in issues if i.level == "error"], [])
        self.assertEqual(len([i for i in issues if i.message.startswith("placeholder")]), 2)

    def test_not_a_table(self):
        self.assertEqual(schema.validate([])[0].level, "error")


class TestTomlWriter(unittest.TestCase):
    def test_round_trip_ad5x(self):
        p = ad5x()
        self.assertEqual(tomllib.loads(tomlw.dumps(p)), p)

    def test_escapes_and_header(self):
        d = {"a": 'q"\\\n\tx\x01', "k e y": [1, 2.5, True], "t": {"x": 1},
             "aot": [{"n": 1}, {"n": 2, "sub": {"z": "y"}}]}
        text = tomlw.dumps(d, header="hello\nworld", comments={"t": "a table"})
        self.assertTrue(text.startswith("# hello\n# world\n"))
        self.assertIn("# a table\n[t]", text)
        self.assertEqual(tomllib.loads(text), d)

    def test_rejects(self):
        with self.assertRaises(ValueError):
            tomlw.dumps({"x": float("nan")})
        with self.assertRaises(ValueError):
            tomlw.dumps({"x": object()})


class TestSurveyInit(unittest.TestCase):
    def test_from_json(self):
        p = survey.from_survey(survey.read_survey(SURVEY))
        self.assertEqual(errors(p), [])
        self.assertEqual(p["soc"]["ram_mb"], 256)
        self.assertEqual(p["soc"]["arch"], "mips")
        self.assertTrue(schema.is_todo(p["soc"]["endianness"]))
        roles = [x["role"] for x in p["storage"]["partitions"]]
        self.assertEqual(roles, ["kernel_a", "rootfs_a", "kernel_b", "rootfs_b",
                                 "boot_flag", "vendor", "data"])
        self.assertEqual(p["storage"]["partitions"][6]["number"], 7)
        mcus = {m["name"]: m for m in p["mcus"]}
        self.assertEqual(mcus["mainboard"]["klipper_name"], "mcu")
        self.assertEqual(mcus["eboard"]["klipper_name"], "mcu eboard")
        self.assertEqual(mcus["eboard"]["baud"], 230400)
        self.assertIn("ttys7", mcus)          # used by Klipper, no [mcu]
        self.assertEqual(p["display"]["resolution"], "800x480")
        self.assertEqual(p["display"]["touch_name"], "TSC2007 Touchscreen")
        self.assertEqual(p["boot"]["console"], "ttyS0,115200n8")
        self.assertEqual(p["klipper"]["stock_config"], "/usr/data/config/printer.cfg")
        self.assertIs(p["features"]["wifi"], True)
        self.assertEqual(p["kiln"]["status"]["survey"], "done")
        # written TOML reads back the same
        self.assertEqual(tomllib.loads(tomlw.dumps(p, header=survey.HEADER)), p)

    def test_from_targz(self):
        with tempfile.TemporaryDirectory() as d:
            tgz = os.path.join(d, "survey.tar.gz")
            data = _read(SURVEY, "rb")
            with tarfile.open(tgz, "w:gz") as tf:
                info = tarfile.TarInfo("kiln-survey-x/survey.json")
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
            s = survey.read_survey(tgz)
            self.assertEqual(s["soc"]["model"], "Ingenic X2600")

    def test_bad_inputs(self):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "s.json")
            for content, msg in (("{", "not valid JSON"), ("[]", "JSON object"),
                                 ('{"schema": 2}', "schema 2")):
                with open(f, "w") as fh:
                    fh.write(content)
                with self.assertRaisesRegex(ValueError, msg):
                    survey.read_survey(f)
            tgz = os.path.join(d, "empty.tar.gz")
            with tarfile.open(tgz, "w:gz"):
                pass
            with self.assertRaisesRegex(ValueError, "no survey.json"):
                survey.read_survey(tgz)

    def test_minimal_survey_is_valid(self):
        p = survey.from_survey({"schema": 1})
        self.assertEqual(errors(p), [])
        self.assertFalse(p["display"]["present"])

    def test_guesses(self):
        self.assertEqual(survey.guess_role("system_a"), "rootfs_a")
        self.assertEqual(survey.guess_role("boot_b"), "kernel_b")
        self.assertEqual(survey.guess_role("userdata"), "data")
        self.assertIsNone(survey.guess_role("weird"))
        self.assertEqual(survey.ram_from_kb(498812), 512)
        self.assertEqual(survey.ram_from_kb(1000000), 1024)
        survey_usb = copy.deepcopy(json.loads(_read(SURVEY)))
        survey_usb["klipper"]["mcus"] = [{"name": "mcu", "serial": "/dev/serial/by-id/usb-x"}]
        p = survey.from_survey(survey_usb)
        self.assertEqual(p["mcus"][0]["connection"], "usb")


class TestBoard(unittest.TestCase):
    def test_generate_ad5x(self):
        p = ad5x()
        with tempfile.TemporaryDirectory() as d:
            written = board.generate(p, d, profile_text=_read(AD5X))
            for f in ("external.desc", "configs/ad5x_defconfig", "board/ad5x/post-build.sh",
                      "board/ad5x/post-image.sh", "board/ad5x/genimage.cfg",
                      "board/ad5x/linux/ad5x.dts", "board/ad5x/device.toml", "README.md"):
                self.assertIn(f, written)
            self.assertTrue(os.access(os.path.join(d, "board/ad5x/post-build.sh"), os.X_OK))
            desc = _read(os.path.join(d, "external.desc"))
            self.assertIn("name: KILN_AD5X", desc)
            dc = _read(os.path.join(d, "configs/ad5x_defconfig"))
            for line in ("BR2_mipsel=y", "BR2_MIPS_ENABLE_NAN_2008=y",
                         'BR2_TARGET_GENERIC_GETTY_PORT="ttyS0"',
                         "BR2_TARGET_GENERIC_GETTY_BAUDRATE_115200=y",
                         "BR2_TARGET_ROOTFS_SQUASHFS4_LZO=y", "BR2_PACKAGE_HELIXSCREEN=y",
                         "BR2_PACKAGE_KILN_HOST=y", "$(BR2_EXTERNAL_KILN_AD5X_PATH)/board/ad5x"):
                self.assertIn(line, dc)
            gi = _read(os.path.join(d, "board/ad5x/genimage.cfg"))
            self.assertIn('partition-table-type = "gpt"', gi)
            self.assertIn(f"offset = {0x3A800 * 512}", gi)
            self.assertIn('image = "recovery.squashfs"', gi)
            readme = _read(os.path.join(d, "README.md"))
            self.assertIn("TODO(port)", readme)
            self.assertIn("configs/ad5x_defconfig:", readme)
            dts = _read(os.path.join(d, "board/ad5x/linux/ad5x.dts"))
            self.assertIn('model = "Flashforge Adventurer 5X";', dts)
            self.assertEqual(tomllib.loads(_read(os.path.join(d, "board/ad5x/device.toml"))),
                             p)
            with self.assertRaises(FileExistsError):
                board.generate(p, d)

    def test_generate_from_survey_profile(self):
        p = survey.from_survey(survey.read_survey(SURVEY))
        with tempfile.TemporaryDirectory() as d:
            board.generate(p, d)
            did = p["device"]["id"]
            dc = _read(os.path.join(d, f"configs/{did}_defconfig"))
            self.assertIn("BR2_mipsel=y", dc)
            self.assertIn("TODO(port): the ISA", dc)
            self.assertIn("TODO(port): BR2_KERNEL_HEADERS_X_Y", dc)
            readme = _read(os.path.join(d, "README.md"))
            self.assertIn("Placeholders still in the profile", readme)

    def test_arch_lines(self):
        for arch, endian, want in (("arm", "little", "BR2_arm=y"),
                                   ("aarch64", "little", "BR2_aarch64=y"),
                                   ("riscv", "little", "BR2_riscv=y"),
                                   ("mips", "big", "BR2_mips=y")):
            p = {"soc": {"arch": arch, "endianness": endian, "toolchain": {"libc": "musl"}}}
            lines = board.arch_lines(p)
            self.assertEqual(lines[0], want)
            self.assertIn("BR2_TOOLCHAIN_BUILDROOT_MUSL=y", lines)


class TestCli(unittest.TestCase):
    def run_tool(self, *args):
        return subprocess.run([sys.executable, TOOL, *args], capture_output=True, text=True,
                              check=False)

    def test_validate(self):
        r = self.run_tool("validate", AD5X)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("valid", r.stdout)
        r = self.run_tool("validate", "--strict", TEMPLATE)
        self.assertEqual(r.returncode, 1)
        self.assertIn("INVALID", r.stdout)

    def test_validate_bad_toml(self):
        with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as f:
            f.write("[device\n")
        try:
            r = self.run_tool("validate", f.name)
            self.assertEqual(r.returncode, 2)
            self.assertIn("not valid TOML", r.stderr)
        finally:
            os.unlink(f.name)

    def test_init_board_show(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "device.toml")
            r = self.run_tool("init", "--from", SURVEY, "-o", out)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = self.run_tool("init", "--from", SURVEY, "-o", out)
            self.assertEqual(r.returncode, 2)            # no overwrite
            r = self.run_tool("validate", out)
            self.assertEqual(r.returncode, 0, r.stdout)
            r = self.run_tool("board", out, "-o", os.path.join(d, "tree"))
            self.assertEqual(r.returncode, 0, r.stderr)
            r = self.run_tool("show", AD5X)
            self.assertEqual(r.returncode, 0)
            self.assertIn("Flashforge Adventurer 5X  [ad5x]", r.stdout)
            self.assertIn("rootfs2", r.stdout)

    def test_board_refuses_invalid(self):
        with tempfile.TemporaryDirectory() as d:
            bad = os.path.join(d, "bad.toml")
            with open(bad, "w") as f:
                f.write("profile_version = 1\n")
            r = self.run_tool("board", bad, "-o", os.path.join(d, "o"))
            self.assertEqual(r.returncode, 1)
            self.assertFalse(os.path.exists(os.path.join(d, "o")))


if __name__ == "__main__":
    unittest.main()

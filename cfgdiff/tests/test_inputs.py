import io
import json
import os
import tarfile
import unittest

from helpers import KILN_FIXTURE, TempTree

from kiln_cfgdiff import inputs


STOCK_MAIN = """
[include /opt/config/base.cfg]
[printer]
kinematics: cartesian
"""
STOCK_BASE = """
[mcu]
serial: /dev/ttyS1
[stepper_x]
step_pin: PA1
"""


def add(tar, name, text):
    data = text.encode()
    info = tarfile.TarInfo(name)
    info.size = len(data)
    tar.addfile(info, io.BytesIO(data))


class SurveyTarTest(unittest.TestCase):
    def setUp(self):
        self.t = TempTree()

    def tearDown(self):
        self.t.cleanup()

    def make_tar(self, survey, members):
        path = self.t.join("survey.tar.gz")
        with tarfile.open(path, "w:gz") as tar:
            add(tar, "kiln-survey-x/survey.json", json.dumps(survey))
            for name, text in members.items():
                add(tar, "kiln-survey-x/" + name, text)
        return path

    def test_survey_files_and_absolute_include(self):
        path = self.make_tar(
            {"klipper": {"files": ["raw/klipper/printer.cfg",
                                   "raw/klipper/base.cfg",
                                   "raw/klipper/spare.cfg"]}},
            {"raw/klipper/printer.cfg": STOCK_MAIN,
             "raw/klipper/base.cfg": STOCK_BASE,
             "raw/klipper/spare.cfg": "[fan]\npin: PB1\n",
             "../evil.cfg": "[x]\n"})
        cfg = inputs.load_stock(path)
        self.assertEqual(cfg.get("printer", "kinematics"), "cartesian")
        # /opt/config/base.cfg found by its tail inside the archive
        self.assertEqual(cfg.get("stepper_x", "step_pin"), "PA1")
        self.assertEqual(cfg.warnings, [])
        self.assertEqual(cfg.input_kind, "kiln-survey archive")
        self.assertEqual(cfg.unread_files,
                         ["kiln-survey-x/raw/klipper/spare.cfg"])
        self.assertIsNone(cfg.section("x"))

    def test_survey_outside_files_and_their_relative_includes(self):
        # kiln-survey keeps files from outside the config folder as
        # raw/klipper/outside/<path with / as _>; a relative include in one
        # of them resolves against its printer path
        path = self.make_tar(
            {"klipper": {"files": [
                "raw/klipper/printer.cfg",
                "raw/klipper/outside/_usr_share_vendor_main.cfg",
                "raw/klipper/outside/_usr_share_vendor_extra.cfg"]}},
            {"raw/klipper/printer.cfg":
                "[include /usr/share/vendor/main.cfg]\n",
             "raw/klipper/outside/_usr_share_vendor_main.cfg":
                "[include extra.cfg]\n[printer]\nkinematics: corexy\n",
             "raw/klipper/outside/_usr_share_vendor_extra.cfg":
                "[stepper_x]\nstep_pin: PC2\n"})
        cfg = inputs.load_stock(path)
        self.assertEqual(cfg.get("printer", "kinematics"), "corexy")
        self.assertEqual(cfg.get("stepper_x", "step_pin"), "PC2")
        self.assertEqual(cfg.warnings, [])

    def test_survey_without_survey_json(self):
        path = self.t.join("bad.tar.gz")
        with tarfile.open(path, "w:gz") as tar:
            add(tar, "printer.cfg", "[fan]\n")
        with self.assertRaises(inputs.InputError):
            inputs.load_stock(path)


class DirInputTest(unittest.TestCase):
    def setUp(self):
        self.t = TempTree()

    def tearDown(self):
        self.t.cleanup()

    def test_unpack_dir(self):
        self.t.write("rootfs/opt/config/printer.cfg", STOCK_MAIN)
        self.t.write("rootfs/opt/config/base.cfg", STOCK_BASE)
        with open(self.t.join("unpack.json"), "w") as f:
            json.dump({"found": {"klipper": {"config_files": [
                "rootfs/opt/config/printer.cfg",
                "rootfs/opt/config/base.cfg"]}}}, f)
        cfg = inputs.load_stock(self.t.path)
        self.assertEqual(cfg.input_kind, "kiln-unpack directory")
        self.assertEqual(cfg.get("mcu", "serial"), "/dev/ttyS1")

    def test_plain_dir_finds_printer_cfg(self):
        self.t.write("config/printer.cfg", "[include base.cfg]\n")
        self.t.write("config/base.cfg", STOCK_BASE)
        cfg = inputs.load_stock(self.t.path)
        self.assertEqual(cfg.get("stepper_x", "step_pin"), "PA1")

    def test_dir_without_printer_cfg_reads_all(self):
        self.t.write("b.cfg", "[fan]\npin: PB1\n")
        self.t.write("a.cfg", "[fan]\npin: PA1\nmax_power: 1\n")
        cfg = inputs.load_stock(self.t.path)
        self.assertEqual(cfg.get("fan", "pin"), "PB1")
        self.assertEqual(cfg.get("fan", "max_power"), "1")
        self.assertTrue(cfg.warnings)

    def test_slicer_profile_found_next_to_config(self):
        self.t.write("printer.cfg", "[fan]\npin: PA1\n")
        self.t.write("profile.ini",
                     "machine_start_gcode = G28\\nMY_START T=1\\n\n"
                     "layer_height = 0.2\n")
        cfg = inputs.load_stock(self.t.join("printer.cfg"))
        self.assertEqual([os.path.basename(f) for f in cfg.slicer_files],
                         ["profile.ini"])


class SlicerTest(unittest.TestCase):
    def test_json_profile(self):
        text = json.dumps({"machine_start_gcode": "G28\nSTART_PRINT A=1",
                           "machine_end_gcode": "END_PRINT",
                           "layer_height": "0.2",
                           "notes": "CALL_ME is not G-code"})
        calls = inputs.slicer_commands(text, "p.json")
        self.assertEqual(sorted(calls), ["END_PRINT", "G28", "START_PRINT"])
        self.assertEqual(calls["START_PRINT"], ["machine_start_gcode"])

    def test_gcode_file(self):
        calls = inputs.slicer_commands("; header\nPRINT_START\nG1 X1\n",
                                       "a.gcode")
        self.assertEqual(sorted(calls), ["G1", "PRINT_START"])


class KilnTreeTest(unittest.TestCase):
    def test_load_fixture(self):
        tree = inputs.KilnTree(KILN_FIXTURE)
        cfg = tree.load()
        self.assertEqual(cfg.warnings, [])
        # /usr/share/ad5x/config/ad5x.cfg, macros/*.cfg and the default
        # plugin were all mapped into the checkout
        self.assertIn("ad5x.cfg", cfg.files)
        self.assertIn("macros/a_start.cfg", cfg.files)
        self.assertIn("plugins/compat/plugin.cfg", cfg.files)
        macros = cfg.macros()
        self.assertIn("START_PRINT", macros)
        self.assertIn("PURGE_LINE", macros)
        self.assertNotIn("M600", macros)  # opt-in plugin
        # macros/a_start.cfg replaced the factory PRINT_START body
        self.assertNotIn("BED_MESH", macros["PRINT_START"].get("gcode"))
        plugins = {p["name"]: p["default_on"] for p in tree.plugins()}
        self.assertEqual(plugins, {"compat": True, "extra-fun": False})
        cmds = tree.commands()
        self.assertEqual(cmds["TEST_WIDGET_ON"], "test_widget")
        self.assertEqual(cmds["TEST_WIDGET_OFF"], "test_widget")
        self.assertEqual(cmds["FUN_THING"], "fun_thing")
        self.assertEqual(tree.modules()["fun_thing"], "plugin extra-fun")

    def test_klipper_dir_accepted(self):
        tree = inputs.KilnTree(os.path.join(KILN_FIXTURE, "klipper"))
        self.assertTrue(tree.load().sections)

    def test_not_a_checkout(self):
        t = TempTree({"x.cfg": "[fan]\n"})
        try:
            with self.assertRaises(inputs.InputError):
                inputs.KilnTree(t.path)
        finally:
            t.cleanup()

    def test_env_default(self):
        old = os.environ.get("KILN_OS")
        os.environ["KILN_OS"] = KILN_FIXTURE
        try:
            self.assertEqual(inputs.find_kiln(None).root, KILN_FIXTURE)
            del os.environ["KILN_OS"]
            with self.assertRaises(inputs.InputError):
                inputs.find_kiln(None)
        finally:
            if old is not None:
                os.environ["KILN_OS"] = old


if __name__ == "__main__":
    unittest.main()

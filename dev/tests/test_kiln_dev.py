"""Unit tests for kiln-dev's parts that need no container: the checkout
reader, the printer list, the L1 report parsers.

The checkout tests need KILN_DEV_KILN=/path/to/kiln-os (skipped without).
Run from the repo root:  python3 -m unittest discover -s dev/tests
"""

import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from kiln_dev import printers, tests  # noqa: E402
from kiln_dev.kiln_repo import KilnRepo  # noqa: E402
from kiln_dev.sim import l1  # noqa: E402

KILN = os.environ.get("KILN_DEV_KILN", "")
HAVE_KILN = os.path.isfile(os.path.join(KILN, "buildroot", "PINS"))

LOG = """Start printer at ...
===== Config file =====
[stepper_x]
step_pin = PB1
dir_pin = !PB2

[extruder]
step_pin = eboard:PA5
rotation_distance = 4.5
=======================
"""


class Parsers(unittest.TestCase):
    def test_gcode_lines(self):
        with tempfile.NamedTemporaryFile("w", suffix=".gcode", delete=False) as f:
            f.write("; header\nG28 ; home\n\n  G1 X10\n;only a comment\nM104 S200\n")
        try:
            self.assertEqual(list(l1.gcode_lines(f.name)), [(2, "G28"), (4, "G1 X10"), (6, "M104 S200")])
            self.assertEqual(list(l1.gcode_lines(f.name, max_lines=2)), [(2, "G28")])
        finally:
            os.unlink(f.name)

    def test_merged_config(self):
        cfg = l1.merged_config(LOG)
        self.assertEqual(cfg["stepper_x"]["dir_pin"], "!PB2")
        self.assertEqual(cfg["extruder"]["rotation_distance"], "4.5")
        self.assertEqual(l1.merged_config("no config here"), {})

    def test_norm_pin(self):
        self.assertEqual(l1.norm_pin("^!eboard:PA5"), "PA5")
        self.assertEqual(l1.norm_pin(" !PB2 "), "PB2")

    def test_stream_summary(self):
        cfg = l1.merged_config(LOG)
        lines = [
            "config_stepper oid=3 step_pin=PB1 dir_pin=PB2 invert_step=0 step_pulse_ticks=0",
            "queue_step oid=3 interval=100 count=40 add=0",
            "queue_step oid=3 interval=100 count=2 add=0",
            "endstop_home oid=5 clock=1 sample_ticks=1 sample_count=4 rest_ticks=1",
            "endstop_home oid=5 clock=0 sample_ticks=0 sample_count=0 rest_ticks=0",
        ]
        s = l1.stream_summary(lines, cfg, "mcu")
        self.assertEqual(s["steps"], {"stepper_x": 42})
        self.assertEqual(s["homing_moves"], 1)
        self.assertEqual(s["commands"], 5)
        e = l1.stream_summary(["config_stepper oid=1 step_pin=PA5", "queue_step oid=1 count=7"],
                              cfg, "eboard")
        self.assertEqual(e["steps"], {"extruder": 7})

    def test_step_list(self):
        names = tests.step_names()
        self.assertEqual(len(names), len(set(names)), "a test step listed twice")
        self.assertIn("helixscreen", names)
        self.assertIn("install", names)


@unittest.skipUnless(HAVE_KILN, "set KILN_DEV_KILN to a Kiln OS checkout")
class Checkout(unittest.TestCase):
    def setUp(self):
        self.repo = KilnRepo(KILN)

    def test_pins(self):
        pins = self.repo.pins()
        self.assertIn("BUILDROOT_VERSION", pins)

    def test_upstreams(self):
        for pkg in ("klipper", "moonraker"):
            ver, desc, sha = self.repo.upstream(pkg)
            self.assertRegex(ver, r"^[0-9a-f]{40}$")
            self.assertTrue(desc.startswith("v"))
            self.assertRegex(sha, r"^[0-9a-f]{64}$")
        for ui in ("fluidd", "mainsail"):
            ver, url, sha = self.repo.web_ui(ui)
            self.assertTrue(url.startswith("https://github.com/"), url)
            self.assertRegex(sha, r"^[0-9a-f]{64}$")

    def test_mcu_dicts_exist(self):
        dicts = self.repo.mcu_dicts()
        self.assertIn("mcu", dicts)
        for p in dicts.values():
            self.assertTrue(os.path.isfile(p), p)

    def test_printers(self):
        found = printers.printers(self.repo)
        names = [p["name"] for p in found]
        self.assertIn("ad5x", names)
        self.assertNotIn("ad5x_recovery", names)
        ad5x = printers.find(self.repo, "ad5x")
        self.assertTrue(ad5x["recovery"].endswith("ad5x_recovery_defconfig"))


if __name__ == "__main__":
    unittest.main()

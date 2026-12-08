import contextlib
import io
import json
import os
import unittest

from helpers import KILN_FIXTURE, TempTree

from kiln_cfgdiff import analyze, cli, inputs, render

# A made-up stock printer: cartesian, one MCU on CAN, a vendor module,
# its own start macro, and a slicer profile that calls a vendor macro.
STOCK = {
    "printer.cfg": """
        [include hw.cfg]
        [include macros.cfg]

        #*# <---------------------- SAVE_CONFIG ---------------------->
        #*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.
        #*#
        #*# [bed_mesh default]
        #*# version = 1
        """,
    "hw.cfg": """
        [mcu]
        canbus_uuid: 0123456789ab
        [mcu host]
        serial: /tmp/klipper_host_mcu
        [printer]
        kinematics: cartesian
        max_velocity: 300
        max_accel: 3000
        [stepper_x]
        step_pin: PA1
        dir_pin: PA2
        enable_pin: !PA3
        microsteps: 32
        rotation_distance: 40
        endstop_pin: ^PB1
        position_endstop: 0
        position_max: 300
        [stepper_y]
        step_pin: PA4
        dir_pin: PA5
        enable_pin: !PA6
        microsteps: 16
        rotation_distance: 40
        endstop_pin: ^PB2
        position_endstop: 0
        position_max: 310
        [stepper_z]
        step_pin: PA7
        dir_pin: PA8
        enable_pin: !PA9
        microsteps: 16
        rotation_distance: 8
        endstop_pin: probe:z_virtual_endstop
        position_max: 350
        [tmc2209 stepper_x]
        uart_pin: PC1
        run_current: 0.8
        [extruder]
        step_pin: PB5
        dir_pin: PB6
        enable_pin: !PB7
        microsteps: 16
        rotation_distance: 22.6
        nozzle_diameter: 0.4
        filament_diameter: 1.75
        heater_pin: PB8
        sensor_type: ATC Semitec 104GT-2
        sensor_pin: PA0
        control: pid
        pid_kp: 20
        pid_ki: 1
        pid_kd: 100
        min_temp: 0
        max_temp: 300
        [heater_bed]
        heater_pin: PB9
        sensor_type: Generic 3950
        sensor_pin: PA0
        control: watermark
        min_temp: 0
        max_temp: 110
        [fan]
        pin: PB4
        [bltouch]
        sensor_pin: ^PC5
        control_pin: PC6
        [filament_switch_sensor runout]
        switch_pin: ^PC7
        [adxl345]
        cs_pin: host:None
        [z_tilt]
        z_positions: 0,0
        [vendor_magic]
        level: 3
        [vendor_magic second]
        level: 4
        """,
    "macros.cfg": """
        [gcode_macro PRINT_START]
        gcode:
          G28
          VENDOR_CLEAN
          {% if 1 %}
          M117 hi
          {% endif %}
        [gcode_macro VENDOR_PURGE]
        gcode:
          G1 E10
        [gcode_macro _HELPER]
        gcode:
          M400
        """,
    "orca.json": """
        {"machine_start_gcode": "PRINT_START\\nVENDOR_PURGE\\nSTART_PRINT",
         "machine_end_gcode": "END_PRINT\\nNOT_ANYWHERE",
         "change_filament_gcode": "M600"}
        """,
}


class ReportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = TempTree(STOCK)
        cls.stock = inputs.load_stock(cls.t.join("printer.cfg"))
        cls.tree = inputs.KilnTree(KILN_FIXTURE)
        cls.kiln = cls.tree.load()
        calls = {}
        for f in cls.stock.slicer_files:
            with open(f) as fh:
                for cmd, keys in inputs.slicer_commands(fh.read(), f).items():
                    calls.setdefault(cmd, []).extend(keys)
        cls.report = analyze.build_report(cls.stock, cls.kiln, cls.tree,
                                          calls)

    @classmethod
    def tearDownClass(cls):
        cls.t.cleanup()

    def test_json_serialisable(self):
        json.dumps(self.report)

    def test_kinematics_and_volume(self):
        r = self.report
        self.assertEqual(r["kinematics"]["stock"]["kinematics"], "cartesian")
        self.assertEqual(r["kinematics"]["kiln"]["kinematics"], "corexy")
        self.assertEqual(r["build_volume"]["stock"]["x"]["size"], 300)
        self.assertEqual(r["build_volume"]["kiln"]["x"]["size"], 205)

    def test_mcus(self):
        stock = {m["name"]: m for m in self.report["mcus"]["stock"]}
        self.assertEqual(stock["mcu"]["link"], "canbus")
        self.assertEqual(stock["host"]["link"], "host")
        self.assertIn("x stepper", stock["mcu"]["role"])
        kiln = {m["name"]: m for m in self.report["mcus"]["kiln"]}
        self.assertIn("extruder stepper", kiln["head"]["role"])
        self.assertIn("accelerometer", kiln["head"]["role"])

    def test_steppers(self):
        rows = {r["name"]: r for r in self.report["steppers"]}
        x = rows["stepper_x"]
        self.assertEqual(x["stock"]["microsteps"], "32")
        self.assertIn("microsteps", x["differs"])
        self.assertIn("run_current", x["differs"])
        self.assertNotIn("step_pin", x["differs"])  # PA1 both
        self.assertNotIn("rotation_distance", x["differs"])
        self.assertIn("dir_pin", x["differs"])  # PA2 vs !PA2
        self.assertEqual(x["kiln"]["driver"], "tmc2209")
        self.assertIsNone(rows["stepper_y"]["stock"]["driver"])

    def test_heaters_and_sensors(self):
        rows = {r["name"]: r for r in self.report["heaters"]}
        self.assertIn("sensor_type", rows["extruder"]["differs"])
        self.assertIn("control", rows["heater_bed"]["differs"])
        s = self.report["sensors"]["stock"]
        self.assertEqual([d["name"] for d in s["probe"]], ["bltouch"])
        self.assertEqual([d["name"] for d in s["filament"]],
                         ["filament_switch_sensor runout"])
        self.assertEqual([d["name"] for d in s["accelerometer"]], ["adxl345"])
        self.assertIn("ATC Semitec 104GT-2", s["sensor_types"])

    def test_sections_grouped(self):
        secs = self.report["sections"]
        so = {d["name"]: d for d in secs["stock_only"]}
        ko = {d["name"]: d for d in secs["kiln_only"]}
        self.assertEqual(so["bltouch"]["group"], "hardware")
        self.assertEqual(so["z_tilt"]["group"], "machine")
        self.assertEqual(so["vendor_magic"]["group"], "vendor")
        self.assertTrue(so["bed_mesh default"].get("saved"))
        self.assertEqual(ko["test_widget"]["group"], "kiln")
        self.assertEqual(ko["virtual_sdcard"]["group"], "software")
        self.assertEqual(secs["vendor_modules"],
                         [{"module": "vendor_magic",
                           "sections": ["vendor_magic",
                                        "vendor_magic second"]}])

    def test_macros(self):
        m = self.report["macros"]
        both = [d["name"] for d in m["both"]]
        self.assertEqual(both, ["PRINT_START"])
        so = {d["name"]: d for d in m["stock_only"]}
        self.assertTrue(so["VENDOR_PURGE"]["slicer_entry"])  # slicer calls it
        self.assertTrue(so["_HELPER"]["internal"])
        self.assertIn("START_PRINT", m["kiln_only"])
        self.assertEqual(m["kiln_opt_in"],
                         [{"name": "M600",
                           "plugin": "extra-fun (opt-in)"}])
        unknown = {d["command"]: d for d in m["stock_macro_calls_unknown"]}
        self.assertEqual(unknown["VENDOR_CLEAN"]["used_by"], ["PRINT_START"])
        self.assertIsNone(unknown["VENDOR_CLEAN"]["kiln"])
        slicer = {d["command"]: d for d in m["slicer_calls"]}
        self.assertEqual(slicer["START_PRINT"]["kiln"],
                         "macro (plugin compat)")
        self.assertEqual(slicer["M600"]["kiln"],
                         "macro in plugin extra-fun (opt-in)")
        self.assertEqual(sorted(m["slicer_missing"]),
                         ["NOT_ANYWHERE", "VENDOR_PURGE"])

    def test_kiln_macro_portability(self):
        m = self.report["macros"]
        needs = {d["name"]: d for d in m["kiln_needs_modules"]}
        # PRINT_START reads printer.test_widget and calls its command;
        # START_PRINT calls PRINT_START, so it needs the module too
        self.assertEqual(needs["PRINT_START"]["modules"], ["test_widget"])
        self.assertEqual(needs["START_PRINT"]["modules"], ["test_widget"])
        parts = {d["name"]: d for d in m["kiln_needs_parts"]}
        self.assertEqual(parts["_USES_FAN"]["parts"],
                         ["fan_generic chamber_blower"])
        self.assertIn("PURGE_LINE", m["kiln_portable"])
        self.assertIn("PRINT_END", m["kiln_portable"])

    def test_pins(self):
        p = self.report["pins"]
        diff = {(d["section"], d["option"]) for d in p["different"]}
        self.assertIn(("stepper_x", "endstop_pin"), diff)  # head:PB1 vs PB1
        self.assertIn(("fan", "pin"), diff)
        mods = {(d["section"], d["option"]) for d in p["modifiers_only"]}
        self.assertIn(("stepper_x", "dir_pin"), mods)

    def test_carry_over(self):
        co = self.report["carry_over"]
        self.assertIn("virtual_sdcard", co["reuse_as_is"]["sections"])
        self.assertIn("PURGE_LINE", co["reuse_as_is"]["macros"])
        take = co["take_from_stock"]["sections"]
        self.assertIn("bltouch", take)
        self.assertIn("stepper_x", take)
        self.assertNotIn("bed_mesh default", take)
        nv = {d["section"]: d for d in co["needs_new_values"]["items"]}
        self.assertIn("microsteps", nv["stepper_x"]["differs"])
        self.assertIn("note", nv["lis2dw"])  # Kiln-only hardware
        self.assertIn("gcode_macro _USES_FAN", nv)
        code = {(d["kind"], d["module"]) for d in
                co["needs_new_code"]["items"]}
        self.assertIn(("vendor module", "vendor_magic"), code)
        self.assertIn(("kiln module", "test_widget"), code)
        self.assertIn(("slicer command", "NOT_ANYWHERE"), code)
        self.assertIn(("stock command", "VENDOR_CLEAN"), code)

    def test_render_text_and_markdown(self):
        text = render.render(self.report, markdown=False, limit=5)
        self.assertIn("Carry-over summary", text)
        self.assertIn("vendor_magic.py", text)
        self.assertIn("NOT_ANYWHERE", text)
        md = render.render(self.report, markdown=True, limit=0)
        self.assertIn("## Kiln OS carry-over", md)
        self.assertIn("| reuse as is |", md)
        self.assertNotIn("more (--json", md)
        brief = render.render(self.report, markdown=True, brief=True)
        self.assertIn("Carry-over summary", brief)
        self.assertIn("Kinematics", brief)
        self.assertNotIn("Pins", brief)
        self.assertNotIn("Needs new values", brief)


class CliTest(unittest.TestCase):
    def setUp(self):
        self.t = TempTree(STOCK)

    def tearDown(self):
        self.t.cleanup()

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(list(args))
        return rc, out.getvalue(), err.getvalue()

    def test_json_output(self):
        rc, out, _ = self.run_cli(self.t.path, "--kiln", KILN_FIXTURE,
                                  "--json")
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertEqual(data["tool"], "kiln-cfgdiff")
        self.assertEqual(data["slicer_sources"], ["orca.json"])

    def test_gcode_option_and_output_file(self):
        g = self.t.write("print.gcode", "PRINT_START\nODD_ONE\nG1 X1\n")
        dest = self.t.join("report.md")
        rc, out, _ = self.run_cli(self.t.join("printer.cfg"), "--kiln",
                                  KILN_FIXTURE, "--markdown",
                                  "--no-auto-slicer", "--gcode", g,
                                  "-o", dest)
        self.assertEqual(rc, 0)
        self.assertEqual(out, "")
        with open(dest) as f:
            md = f.read()
        self.assertIn("ODD_ONE", md)
        self.assertNotIn("NOT_ANYWHERE", md)

    def test_errors(self):
        rc, _, err = self.run_cli(self.t.join("nope.cfg"), "--kiln",
                                  KILN_FIXTURE)
        self.assertEqual(rc, 2)
        self.assertIn("not found", err)
        rc, _, err = self.run_cli(self.t.path, "--kiln", self.t.path)
        self.assertEqual(rc, 2)
        self.assertIn("not a kiln-os checkout", err)

    def test_script_runs(self):
        import subprocess
        import sys
        script = os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "kiln-cfgdiff")
        res = subprocess.run([sys.executable, script, self.t.path,
                              "--kiln", KILN_FIXTURE, "--limit", "3"],
                             capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Carry-over summary", res.stdout)


if __name__ == "__main__":
    unittest.main()

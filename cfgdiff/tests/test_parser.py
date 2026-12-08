import unittest

from helpers import TempTree

from kiln_cfgdiff.kconfig import DiskSource, Reader, command_word, gcode_commands


def read(tree, main="printer.cfg"):
    return Reader(DiskSource(tree.path)).read_main(tree.join(main))


class ParserTest(unittest.TestCase):
    def setUp(self):
        self.t = TempTree()

    def tearDown(self):
        self.t.cleanup()

    def test_comments_and_values(self):
        self.t.write("printer.cfg", """
            # full line comment
            ; also a comment
            [stepper_x]
            step_pin: PA1  # trailing hash comment
            dir_pin: PA2 ; trailing semicolon comment
            Enable_Pin = !PA3
            sensor_type: Foo;Bar
            """)
        cfg = read(self.t)
        s = cfg.section("stepper_x")
        self.assertEqual(s.get("step_pin"), "PA1")
        self.assertEqual(s.get("dir_pin"), "PA2")
        self.assertEqual(s.get("enable_pin"), "!PA3")  # names lowercased
        self.assertEqual(s.get("sensor_type"), "Foo;Bar")  # no space: kept

    def test_multiline_gcode(self):
        self.t.write("printer.cfg", """
            [gcode_macro HELLO]
            description: says hello
            gcode:
              G28

              # comment inside: dropped by Klipper
              ; semicolon comment line: dropped
              M117 hi ; inline comment cut
              {% if x %}#not a comment in Jinja? Klipper cuts it anyway
              {% endif %}

            [printer]
            kinematics: corexy
            """)
        cfg = read(self.t)
        g = cfg.get("gcode_macro HELLO", "gcode")
        # blank line and the line whose '#' part was cut stay as blank lines
        # configparser keeps the empty first line of "gcode:"
        self.assertEqual(g.split("\n")[:2], ["", "G28"])
        self.assertIn("M117 hi", g)
        self.assertNotIn("comment inside", g)
        self.assertNotIn("semicolon comment line", g)
        self.assertNotIn("inline comment cut", g)
        self.assertNotIn("not a comment", g)
        self.assertTrue(g.endswith("{% endif %}"))  # trailing blanks cut
        self.assertEqual(cfg.get("printer", "kinematics"), "corexy")
        self.assertIn("HELLO", cfg.macros())

    def test_duplicate_sections_merge_in_include_order(self):
        self.t.write("printer.cfg", """
            [extruder]
            rotation_distance: 1
            nozzle_diameter: 0.4
            [include parts/*.cfg]
            [extruder]
            max_temp: 300
            """)
        self.t.write("parts/b.cfg", """
            [extruder]
            rotation_distance: 3
            """)
        self.t.write("parts/a.cfg", """
            [extruder]
            rotation_distance: 2
            pid_kp: 1
            """)
        cfg = read(self.t)
        e = cfg.section("extruder")
        self.assertEqual(e.get("rotation_distance"), "3")  # b after a
        self.assertEqual(e.get("nozzle_diameter"), "0.4")
        self.assertEqual(e.get("pid_kp"), "1")
        self.assertEqual(e.get("max_temp"), "300")
        self.assertEqual(e.options["rotation_distance"].file,
                         "parts/b.cfg")
        self.assertEqual(cfg.files, ["printer.cfg", "parts/a.cfg",
                                     "parts/b.cfg"])

    def test_macro_body_replaced_whole(self):
        self.t.write("printer.cfg", """
            [gcode_macro START]
            variable_a: 1
            variable_b: 2
            gcode:
              G28
              G29
            [include over.cfg]
            """)
        self.t.write("over.cfg", """
            [gcode_macro START]
            variable_b: 5
            gcode:
              M117 new
            """)
        s = read(self.t).section("gcode_macro START")
        self.assertEqual(s.get("gcode"), "\nM117 new")
        self.assertEqual(s.get("variable_a"), "1")
        self.assertEqual(s.get("variable_b"), "5")

    def test_relative_include_from_subdir(self):
        self.t.write("printer.cfg", "[include sub/one.cfg]\n")
        self.t.write("sub/one.cfg", "[include two.cfg]\n")
        self.t.write("sub/two.cfg", "[fan]\npin: PA1\n")
        cfg = read(self.t)
        self.assertEqual(cfg.get("fan", "pin"), "PA1")
        self.assertEqual(cfg.warnings, [])

    def test_missing_includes(self):
        self.t.write("printer.cfg", """
            [include nothere.cfg]
            [include none/*.cfg]
            [include opt[i]onal.cfg]
            [fan]
            pin: PA1
            """)
        cfg = read(self.t)
        self.assertEqual(len(cfg.warnings), 1)
        self.assertIn("nothere.cfg", cfg.warnings[0])
        self.assertEqual(cfg.get("fan", "pin"), "PA1")

    def test_recursive_include(self):
        self.t.write("printer.cfg", "[include a.cfg]\n")
        self.t.write("a.cfg", "[include printer.cfg]\n[fan]\npin: PA1\n")
        cfg = read(self.t)
        self.assertTrue(any("recursive" in w for w in cfg.warnings))
        self.assertEqual(cfg.get("fan", "pin"), "PA1")

    def test_options_after_include_need_a_header(self):
        # Klipper parses the text after an include as a new chunk.
        self.t.write("printer.cfg", """
            [fan]
            pin: PA1
            [include other.cfg]
            max_power: 0.5
            """)
        self.t.write("other.cfg", "[led x]\nred_pin: PA2\n")
        cfg = read(self.t)
        self.assertIsNone(cfg.get("fan", "max_power"))
        self.assertTrue(any("outside any section" in w for w in cfg.warnings))

    def test_save_config_block(self):
        self.t.write("printer.cfg", """
            [extruder]
            control: pid
            pid_kp: 10

            #*# <---------------------- SAVE_CONFIG ---------------------->
            #*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.
            #*#
            #*# [extruder]
            #*# pid_kp = 99
            #*# pid_ki = 2
            #*#
            #*# [bed_mesh default]
            #*# points =
            #*# 	0.1, 0.2
            #*# 	0.3, 0.4
            """)
        cfg = read(self.t)
        e = cfg.section("extruder")
        self.assertEqual(e.get("pid_kp"), "10")  # set above: SAVE_CONFIG loses
        self.assertEqual(e.get("pid_ki"), "2")
        self.assertEqual(e.options["pid_ki"].file, "SAVE_CONFIG")
        mesh = cfg.section("bed_mesh default")
        self.assertEqual(mesh.get("points"), "\n0.1, 0.2\n0.3, 0.4")
        self.assertEqual(mesh.type, "bed_mesh")
        self.assertIn("bed_mesh default", cfg.autosave_sections)
        self.assertEqual(mesh.files, ["SAVE_CONFIG"])

    def test_section_types(self):
        self.t.write("printer.cfg", """
            [stepper_z1]
            [extruder2]
            [tmc5160 stepper_x]
            [gcode_macro  lower_name ]
            """)
        cfg = read(self.t)
        self.assertEqual(cfg.section("stepper_z1").type, "stepper")
        self.assertEqual(cfg.section("extruder2").type, "extruder")
        self.assertEqual(cfg.section("tmc5160 stepper_x").arg, "stepper_x")
        self.assertIn("LOWER_NAME", cfg.macros())


class CommandWordTest(unittest.TestCase):
    def test_words(self):
        self.assertEqual(command_word("G1 X10"), "G1")
        self.assertEqual(command_word("g1x10 y5"), "G1")
        self.assertEqual(command_word("M190.1 S60"), "M190")
        self.assertEqual(command_word("START_PRINT BED=[bed_temp]"),
                         "START_PRINT")
        self.assertEqual(command_word("{% if x %}G28{% endif %}"), "G28")
        self.assertEqual(command_word("N10 G28"), "G28")
        self.assertIsNone(command_word("; comment"))
        self.assertIsNone(command_word("{action_respond_info('x')}"))
        self.assertIsNone(command_word("{% set x = 1 %}"))
        self.assertIsNone(command_word("lowercase jinja text"))
        self.assertIsNone(command_word("'key': 1,"))
        self.assertEqual(command_word("SET_GCODE_VARIABLE MACRO=A"),
                         "SET_GCODE_VARIABLE")

    def test_gcode_commands_unique_ordered(self):
        text = "G28\nPRINT_START\nG28\n;x\nT0\n"
        self.assertEqual(gcode_commands(text), ["G28", "PRINT_START", "T0"])


if __name__ == "__main__":
    unittest.main()

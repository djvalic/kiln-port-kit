import unittest

from helpers import TempTree

from kiln_cfgdiff import analyze
from kiln_cfgdiff.kconfig import (DiskSource, Reader, board_aliases,
                                  parse_pin, section_pins)


def cfg_from(text):
    t = TempTree({"printer.cfg": text})
    try:
        return Reader(DiskSource(t.path)).read_main(t.join("printer.cfg"))
    finally:
        t.cleanup()


class PinTest(unittest.TestCase):
    def test_parse_pin(self):
        p = parse_pin(" ^!head:PA15 ")
        self.assertEqual((p.mcu, p.name, p.mods), ("head", "PA15", "!^"))
        p = parse_pin("~PB2")
        self.assertEqual((p.mcu, p.name, p.mods), ("mcu", "PB2", "~"))
        p = parse_pin("! PC3")
        self.assertEqual((p.mcu, p.name, p.mods), ("mcu", "PC3", "!"))
        p = parse_pin("probe:z_virtual_endstop")
        self.assertEqual((p.mcu, p.name), ("probe", "z_virtual_endstop"))

    def test_board_pins_aliases(self):
        cfg = cfg_from("""
            [board_pins arduino]
            mcu: mcu, head
            aliases:
                ar1=PA1, ar2=PA2,
                ar3=PB3
            aliases_extra: EXP1_1=PC1

            [fan]
            pin: ^ar2
            [led x]
            red_pin: head:EXP1_1
            [multi_pin both]
            pins: ar1, head:ar3
            """)
        aliases = board_aliases(cfg)
        self.assertEqual(aliases["mcu"]["ar3"], "PB3")
        self.assertEqual(aliases["head"]["EXP1_1"], "PC1")
        fan = section_pins(cfg.section("fan"), aliases)["pin"][0]
        self.assertEqual((fan.resolved, fan.mods, fan.text()),
                         ("PA2", "^", "^PA2"))
        led = section_pins(cfg.section("led x"), aliases)["red_pin"][0]
        self.assertEqual(led.key(), ("head", "PC1"))
        multi = section_pins(cfg.section("multi_pin both"), aliases)["pins"]
        self.assertEqual([p.key() for p in multi],
                         [("mcu", "PA1"), ("head", "PB3")])

    def test_pin_diff(self):
        stock = cfg_from("""
            [board_pins b]
            aliases: X_STEP=PA1
            [stepper_x]
            step_pin: X_STEP
            dir_pin: !PA2
            enable_pin: PA3
            endstop_pin: ^PB1
            [extruder]
            heater_pin: mcu:PC1
            """)
        kiln = cfg_from("""
            [stepper_x]
            step_pin: pa1
            dir_pin: PA2
            enable_pin: PA9
            [extruder]
            heater_pin: PC1
            sensor_pin: PC2
            """)
        p = analyze.pins(stock, kiln)
        self.assertEqual(p["same"], 2)  # step_pin via alias, heater_pin
        self.assertEqual([(d["section"], d["option"]) for d in p["different"]],
                         [("stepper_x", "enable_pin")])
        self.assertEqual([d["option"] for d in p["modifiers_only"]],
                         ["dir_pin"])
        self.assertEqual([d["option"] for d in p["only_stock"]],
                         ["endstop_pin"])
        self.assertEqual([d["option"] for d in p["only_kiln"]],
                         ["sensor_pin"])


if __name__ == "__main__":
    unittest.main()

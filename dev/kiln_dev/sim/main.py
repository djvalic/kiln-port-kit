"""kiln-dev sim: command line of the emulator."""



def add_parser(sub):
    s = sub.add_parser("sim", help="the emulator (layers 1-3)",
                       description="The Kiln OS emulator. Layer 1: Klipper with Kiln's config. "
                       "Layer 2: Moonraker with kiln_os, nginx, Fluidd and Mainsail. "
                       "Layer 3: HelixScreen in a browser. docs/emulator.md.")
    ss = s.add_subparsers(dest="sim_cmd")

    a = ss.add_parser("l1", help="layer 1 on a G-code file",
                      description="Run a G-code file through Kiln's macros (macro mode: jinja2 "
                      "only, Kiln's tools/test_print_start.py Sim) or through real Klipper "
                      "in batch mode (batch: Klipper at klipper.mk's pin with Kiln's patches "
                      "and extras, the printer's config, Kiln's MCU dictionaries), and print "
                      "a short report.")
    a.add_argument("gcode", help="the G-code file")
    a.add_argument("--mode", choices=("macro", "batch", "both"), default="both")
    a.add_argument("--config", help="batch: another printer.cfg (path in the checkout, e.g. "
                   "klipper/creator5/printer.cfg) run as it is, instead of the AD5X layout")
    a.add_argument("-d", "--dict", action="append", default=[], metavar="[MCU=]FILE",
                   help="batch: an MCU data dictionary (default: klipper/mcu-dicts FLASHED)")
    a.add_argument("--extras", action="append", default=[], metavar="DIR",
                   help="batch: also copy DIR/*.py into klippy/extras (path in the checkout)")
    a.add_argument("--no-soak", action="store_true",
                   help="batch: no bed heat soak (local.cfg: PRINT_START variable_soak_max: 0); "
                   "the soak waits in real time")
    a.add_argument("--max-lines", type=int, default=0,
                   help="only the first N lines of the file (0: all)")
    a.add_argument("--keep", metavar="DIR", help="keep the run's files (klippy.log, "
                   "out.serial, decoded streams) in DIR (in /work)")
    a.add_argument("--json", action="store_true", help="the report as JSON")

    u = ss.add_parser("up", help="start layers 1-3")
    u.add_argument("--layers", default="1,2,3", help="1,2 or 1,2,3 (default)")
    u.add_argument("--foreground", action="store_true")
    u.add_argument("--no-klipper", action="store_true",
                   help="layer 2 without Klipper (the web UIs show it not connected)")
    u.add_argument("--helix-mock", action="store_true",
                   help="HelixScreen on its own mock printer (--test) instead of Moonraker")

    ss.add_parser("check", help="smoke checks against the running emulator")
    sh = ss.add_parser("shot", help="screenshot of the emulated touch screen")
    sh.add_argument("out", nargs="?", default="/work/sim/screen.png")
    return s


def run(args):
    cmd = getattr(args, "sim_cmd", None)
    if cmd == "l1":
        from . import l1
        return l1.main(args)
    if cmd == "up":
        from . import stack
        return stack.up(args)
    if cmd == "check":
        from . import stack
        return stack.check(args)
    if cmd == "shot":
        from . import l3
        return l3.shot(args.out)
    print("usage: kiln-dev sim l1|up|check|shot (kiln-dev sim --help)")
    return 2

"""kiln-dev's commands inside the container (python3 -m kiln_dev ...).

The launcher (kiln-dev in the kit's root) starts the container and passes
its command line here.
"""

import argparse
import json
import os
import sys

from . import __version__

HELP = """\
Kiln OS device-maintainer tools (kiln-port-kit %s).

The Kiln OS checkout is mounted read-only at /kiln; /work is the volume (or
the host folder given with --work) for Buildroot, downloads, caches and
outputs.

commands:
  printers               the printers the checkout can build
  info                   the checkout's pins (Klipper, Moonraker, web UIs,
                         HelixScreen, Buildroot, SDK) and git state
  build PRINTER          build PRINTER's image, update files and run the tests
                         (--mcu: the boards' firmware too)
  tests                  the test list a build runs
  sim l1 FILE.gcode      emulator layer 1: Kiln's macros (--mode macro) or
                         real Klipper in batch mode (--mode batch) on a G-code file
  sim up [--layers 1,2,3]
                         emulator layers 1-3 running: Klipper (file output),
                         Moonraker with kiln_os, nginx with Fluidd/Mainsail,
                         HelixScreen in a browser (noVNC)
  sim check              smoke checks against a running emulator
  sim shot [FILE.png]    a screenshot of the emulated touch screen

Each command has --help. Guides: docs/builder.md, docs/emulator.md,
docs/maintaining-a-printer.md.
""" % __version__


def cmd_info(args):
    from .kiln_repo import default_repo
    repo = default_repo()
    out = {"checkout": os.environ.get("KILN_DEV_HOST_KILN", repo.path),
           "git": repo.git_state(), "pins": repo.pins()}
    for pkg in ("klipper", "moonraker"):
        v, d, h = repo.upstream(pkg)
        out[pkg] = {"commit": v, "describe": d, "sha256": h,
                    "patches": len(repo.patches(pkg))}
    for ui in ("fluidd", "mainsail"):
        v, url, h = repo.web_ui(ui)
        out[ui] = {"version": v, "url": url, "sha256": h}
    out["helixscreen"] = {"version": repo.mk_var("helixscreen", "HELIXSCREEN_VERSION"),
                          "patches": len(repo.patches("helixscreen"))}
    out["mcu_dicts"] = {k: os.path.relpath(v, repo.path) for k, v in repo.mcu_dicts().items()}
    out["device_json"] = repo.device_json()
    if args.json:
        print(json.dumps(out, indent=2))
        return 0
    print("checkout    %s" % out["checkout"])
    g = out["git"]
    print("git         %s %s%s" % (g["branch"], g["commit"][:12],
                                   " (%d uncommitted)" % len(g["dirty"]) if g["dirty"] else ""))
    for pkg in ("klipper", "moonraker"):
        print("%-11s %s, %d Kiln patches" % (pkg, out[pkg]["describe"], out[pkg]["patches"]))
    for ui in ("fluidd", "mainsail"):
        print("%-11s %s" % (ui, out[ui]["version"]))
    print("helixscreen %s, %d Kiln patches" % (out["helixscreen"]["version"],
                                              out["helixscreen"]["patches"]))
    print("buildroot   %s" % out["pins"].get("BUILDROOT_VERSION"))
    print("mcu dicts   %s" % ", ".join("%s=%s" % kv for kv in out["mcu_dicts"].items()))
    print("device.json %s" % (out["device_json"] or "none (public layout)"))
    return 0


def cmd_printers(args):
    from .kiln_repo import default_repo
    from .printers import printers
    for p in printers(default_repo()):
        print("%-12s %s%s" % (p["name"], p["defconfig"],
                              "  (recovery: %s)" % p["recovery"] if p["recovery"] else ""))
    return 0


def cmd_tests(args):
    import os.path
    from .kiln_repo import default_repo
    from . import tests
    repo = default_repo()
    if os.path.isfile(repo.p("tools", "test_printer.sh")):
        print("this checkout has tools/test_printer.sh: a build runs it")
        return 0
    for name, cmd in tests.STEPS:
        if cmd is None:
            continue
        note = ""
        if name in tests.STOCK_FILES:
            note = "  [needs stock files: %s]" % ", ".join(tests.STOCK_FILES[name])
        elif name in tests.STOCK_PARTS:
            note = "  [skips without stock files: %s]" % tests.STOCK_PARTS[name]
        print("%-22s %s%s" % (name, cmd if len(cmd) < 70 else cmd[:67] + "...", note))
    return 0


def cmd_build(args):
    from . import build
    return build.main(args)


def cmd_sim(args):
    from .sim import main as sim_main
    return sim_main.run(args)


def parser():
    p = argparse.ArgumentParser(prog="kiln-dev", add_help=False,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-h", "--help", action="store_true")
    p.add_argument("--version", action="version", version="kiln-dev " + __version__)
    sub = p.add_subparsers(dest="cmd")

    s = sub.add_parser("info", help="pins and git state of the checkout")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_info)

    s = sub.add_parser("printers", help="printers in buildroot/configs")
    s.set_defaults(func=cmd_printers)

    s = sub.add_parser("tests", help="the tests a build runs")
    s.set_defaults(func=cmd_tests)

    s = sub.add_parser("build", help="build a printer's image",
                       description="Build PRINTER's image from the mounted checkout (copied "
                       "into /work first; the checkout itself is never changed), then run "
                       "the tests. About 65 min on 16 cores; the first run also downloads "
                       "Buildroot, the SDK and every package (about 60 GB in /work).")
    s.add_argument("printer", nargs="?")
    s.add_argument("--list", action="store_true", help="list the printers")
    s.add_argument("--no-tests", action="store_true", help="images and update files only")
    s.add_argument("--tests-only", action="store_true",
                   help="the tests on the last build's output (no build)")
    s.add_argument("--only", nargs="+", metavar="NAME", help="only these test steps")
    s.add_argument("--test-jobs", type=int, help="test steps at once (default half the CPUs, at most 6)")
    s.add_argument("--keep-output", action="store_true",
                   help="don't start from an empty buildroot/output (faster, less clean)")
    s.add_argument("--version", dest="version", help="version string for the image "
                   "(default: from git, as post-build.sh)")
    s.add_argument("--with-stock-files", action="store_true",
                   help="also copy the checkout's git-ignored firmware/ (stock files for "
                   "tools/test_install.sh); never put them in anything you publish")
    s.add_argument("--mcu", action="store_true",
                   help="also build the boards' firmware with the checkout's tools/build_mcu.sh "
                   "--printer PRINTER (before the tests; output in mcu/)")
    s.add_argument("--mcu-args", metavar="ARGS",
                   help="more arguments for build_mcu.sh, one string (--mcu-args='--stage-b --bench')")
    s.add_argument("--arm-toolchain", metavar="NAME",
                   help="the Arm compiler for --mcu and the tests: system (the image's "
                   "gcc-arm-none-eabi) or a pinned Arm GNU toolchain (10.3-2021.10), fetched into "
                   "/work/toolchains once; default: the printer's (printers.MCU, or the "
                   "checkout's tools/arm_toolchain.version)")
    s.add_argument("--tests-as-root", action="store_true",
                   help="run the tests as root, as Kiln's own builder does (default: as a user "
                   "with your uid; several tests refuse root)")
    s.set_defaults(func=cmd_build)

    from .sim import main as sim_main
    sim_main.add_parser(sub)
    s = sub.choices["sim"]
    s.set_defaults(func=cmd_sim)
    return p


def main(argv=None):
    p = parser()
    args = p.parse_args(argv)
    if args.help or not args.cmd:
        print(HELP)
        return 0
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())

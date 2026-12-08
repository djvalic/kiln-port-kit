"""Command line of kiln-cfgdiff."""

import argparse
import json
import os
import sys

from . import __version__
from . import analyze, inputs, klipper_data, render
from .kconfig import DiskSource, MemorySource

USAGE = """\
kiln-cfgdiff STOCK [--kiln PATH] [--json | --markdown] [options]

STOCK is the printer's stock Klipper config: a printer.cfg, a config
directory, a kiln-survey .tar.gz (or its extracted directory with
survey.json) or a kiln-unpack output directory (with unpack.json).
Kiln's config comes from a kiln-os checkout: --kiln PATH or $KILN_OS.
"""


def parse_args(argv):
    ap = argparse.ArgumentParser(
        prog="kiln-cfgdiff", usage=USAGE,
        description="Compare a printer's stock Klipper config with Kiln "
                    "OS's AD5X config: what carries over, what needs new "
                    "values, what needs new code.")
    ap.add_argument("stock", help="stock config (see above)")
    ap.add_argument("--kiln", metavar="PATH",
                    help="kiln-os checkout (default: $KILN_OS)")
    fmt = ap.add_mutually_exclusive_group()
    fmt.add_argument("--json", action="store_true", help="JSON report")
    fmt.add_argument("--markdown", action="store_true",
                     help="Markdown, for a GitHub or Discord post")
    ap.add_argument("--gcode", metavar="FILE", action="append", default=[],
                    help="slicer G-code file or slicer profile (.ini/.json) "
                         "whose start/end G-code to check; repeatable")
    ap.add_argument("--no-auto-slicer", action="store_true",
                    help="don't look for slicer profiles next to the stock "
                         "config")
    ap.add_argument("--klipper", metavar="PATH",
                    help="Klipper checkout whose klippy/extras count as "
                         "upstream modules (in addition to the built-in list)")
    ap.add_argument("--brief", action="store_true",
                    help="text/Markdown: only the summary, needs-new-code "
                         "list and kinematics (fits a Discord message)")
    ap.add_argument("--limit", type=int, default=15,
                    help="longest list in text/Markdown output (0 = all)")
    ap.add_argument("-o", "--output", metavar="FILE",
                    help="write the report here instead of stdout")
    ap.add_argument("--version", action="version",
                    version="kiln-cfgdiff " + __version__)
    return ap.parse_args(argv)


def collect_slicer(files, source_for):
    """{command: ['file (key)', ...]} and the list of files read."""
    calls, used = {}, []
    for f in files:
        src = source_for(f)
        try:
            text = src.read(f)
        except (OSError, KeyError) as e:
            print("kiln-cfgdiff: can't read %s: %s" % (f, e), file=sys.stderr)
            continue
        found = inputs.slicer_commands(text, f)
        if not found:
            continue
        name = os.path.basename(f)
        used.append(name)
        for cmd, keys in found.items():
            for k in keys:
                where = name if k == "gcode" else "%s (%s)" % (name, k)
                calls.setdefault(cmd, [])
                if where not in calls[cmd]:
                    calls[cmd].append(where)
    return calls, used


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        stock = inputs.load_stock(args.stock)
        tree = inputs.find_kiln(args.kiln)
        kiln = tree.load()
    except inputs.InputError as e:
        print("kiln-cfgdiff: %s" % e, file=sys.stderr)
        return 2

    extra = None
    if args.klipper:
        extra = klipper_data.modules_from_klipper_checkout(args.klipper)
        if not extra:
            print("kiln-cfgdiff: %s has no klippy/extras" % args.klipper,
                  file=sys.stderr)
            return 2

    disk = DiskSource()
    slicer_files = list(args.gcode)
    tar_files = []
    if not args.no_auto_slicer:
        for f in getattr(stock, "slicer_files", []):
            if isinstance(stock.source, MemorySource):
                tar_files.append(f)
            else:
                slicer_files.append(f)
    calls, used = collect_slicer(slicer_files, lambda f: disk)
    if tar_files:
        c2, u2 = collect_slicer(tar_files, lambda f: stock.source)
        for k, v in c2.items():
            calls.setdefault(k, []).extend(x for x in v
                                           if x not in calls.get(k, []))
        used += u2

    report = analyze.build_report(stock, kiln, tree, calls, extra)
    report["slicer_sources"] = used
    report["version"] = __version__

    if args.json:
        out = json.dumps(report, indent=2, sort_keys=False) + "\n"
    else:
        out = render.render(report, markdown=args.markdown,
                            limit=max(args.limit, 0), brief=args.brief)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(out)
    else:
        sys.stdout.write(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())

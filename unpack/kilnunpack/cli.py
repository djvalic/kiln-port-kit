"""Command line front end."""

import argparse
import json
import os
import re
import shutil
import sys

from . import SCHEMA, TOOL, VERSION
from .extract import Engine
from .scan import Scanner
from .util import Context, Limits, LimitError, human, sha256_file

TOOLS_OPTIONAL = {
    "unsquashfs": "squashfs (faster; built-in reader used otherwise, no lz4)",
    "debugfs": "ext2/3/4 images (e2fsprogs)",
    "7z": "7z/ISO archives, and ext images when debugfs is missing",
    "openssl": "OpenSSL-encrypted (Salted__) update files, with --password-file",
    "jefferson": "jffs2 images",
    "ubireader_extract_files": "UBI/UBIFS images",
    "zstd": "zstd streams on Python older than 3.14",
    "lz4": "lz4 streams",
    "binwalk": "signature listing of unknown blobs (optional)",
}


def _size(text):
    """'500M', '16G', '1.5GiB', '1048576' -> bytes."""
    m = re.match(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([KMGT]?)(?:I?B)?\s*$", text.upper())
    if not m:
        raise argparse.ArgumentTypeError("bad size %r (use e.g. 500M, 16G)" % text)
    mult = {"": 1, "K": 1 << 10, "M": 1 << 20, "G": 1 << 30, "T": 1 << 40}[m.group(2)]
    return int(float(m.group(1)) * mult)


def build_parser():
    p = argparse.ArgumentParser(
        prog="kiln-unpack",
        description="Unpack a vendor printer update file or image and report what is "
                    "inside (kernel, device trees, root filesystem, Klipper, MCU firmware).")
    p.add_argument("input", help="update file or image to unpack")
    p.add_argument("-o", "--output", help="output directory (must be new or empty; "
                                          "default: ./<input>.unpacked)")
    p.add_argument("--password-file", help="file holding the password of an OpenSSL-"
                                           "encrypted update (Salted__)")
    p.add_argument("--max-depth", type=int, default=6, help="nesting depth limit (default 6)")
    p.add_argument("--max-bytes", type=_size, default=_size("16G"),
                   help="total output size limit (default 16G)")
    p.add_argument("--max-file-bytes", type=_size, default=_size("8G"),
                   help="single file size limit (default 8G)")
    p.add_argument("--max-files", type=int, default=500000,
                   help="total file count limit (default 500000)")
    p.add_argument("--recurse-all", action="store_true",
                   help="also open small archives found inside root filesystems")
    p.add_argument("--builtin-only", action="store_true",
                   help="use no external tools (built-in readers only)")
    p.add_argument("--json-only", action="store_true", help="print unpack.json, no summary")
    p.add_argument("-q", "--quiet", action="store_true", help="no progress lines")
    p.add_argument("--version", action="version", version="%s %s" % (TOOL, VERSION))
    return p


def summary(doc):
    f = doc["found"]
    lines = []
    inp = doc["input"]
    lines.append("kiln-unpack %s: %s (%s)" % (doc["version"], inp["name"],
                                            human(inp["size_bytes"])))
    n = [0]

    def count(layer):
        n[0] += 1
        for c in layer.get("children", []):
            count(c)
    for layer in doc["layers"]:
        count(layer)
    top = doc["layers"][0] if doc["layers"] else {}
    lines.append("  layers: %d (top: %s)  output: %s" % (n[0], top.get("type"), doc["output"]))
    lines.append("  kernels: %d" % len(f["kernels"]))
    for k in f["kernels"][:6]:
        lines.append("    %s  [%s%s] %s" % (k.get("path"), k.get("format"),
                                           ", " + k["arch"] if k.get("arch") else "",
                                           (k.get("version") or "")[:70]))
    lines.append("  device trees: %d" % len(f["dtbs"]))
    for d in f["dtbs"][:6]:
        lines.append("    %s  model=%r compatible=%s" % (d["path"], d.get("model"),
                                                       ",".join(d.get("compatible", [])[:3])))
    lines.append("  root filesystems: %d" % len(f["rootfs"]))
    for r in f["rootfs"][:6]:
        osr = r.get("os_release") or {}
        lines.append("    %s  [%s] %s %s" % (r["path"], r["fs"],
                                             osr.get("PRETTY_NAME") or osr.get("NAME") or "",
                                             r.get("arch") or ""))
    lines.append("  MCU firmware: %d" % len(f["mcu_firmware"]))
    for m in f["mcu_firmware"][:8]:
        lines.append("    %s  [%s, %s] %s" % (m["path"], m["kind"], human(m["size_bytes"]),
                                              m["guess"][:110]))
    k = f["klipper"]
    lines.append("  Klipper: %d klippy dir(s), version %s, %d config file(s), %d extras "
                 "(%d not upstream, %d upstream files modified), %d loose modules"
                 % (len(k["klippy_dirs"]), k["version"], len(k["config_files"]),
                    len(k["extras"]), len(k["non_upstream_extras"]),
                    len(k.get("modified_upstream", [])), len(k.get("loose_modules", []))))
    for d in k["klippy_dirs"][:4]:
        lines.append("    klippy: %s" % d)
    if k["non_upstream_extras"]:
        lines.append("    not upstream: %s" % ", ".join(k["non_upstream_extras"][:20]))
    for c in k["config_files"][:8]:
        lines.append("    config: %s" % c)
    for m in k.get("loose_modules", [])[:8]:
        lines.append("    module: %s%s" % (m["path"], "" if m["matches_upstream"] else
                                          (" (modified upstream file)" if m["upstream_name"]
                                           else " (not upstream)")))
    mr = f["moonraker"]
    lines.append("  Moonraker: %s%s" % ("yes" if mr["present"] else "no",
                                        (" " + mr["version"]) if mr.get("version") else ""))
    lines.append("  screen apps: %d" % len(f["screen_app"]))
    for s in f["screen_app"][:5]:
        lines.append("    %s  [%s] %s" % (s["path"], s["kind"], ",".join(s.get("markers", []))))
    lines.append("  init scripts: %d   update scripts: %d" % (len(f["init_scripts"]),
                                                            len(f["update_scripts"])))
    for s in f["update_scripts"][:8]:
        lines.append("    update: %s" % s)
    if doc["notes"]:
        lines.append("  notes:")
        for nt in doc["notes"][:40]:
            lines.append("    - %s" % nt)
        if len(doc["notes"]) > 40:
            lines.append("    ... %d more in unpack.json" % (len(doc["notes"]) - 40))
    return "\n".join(lines)


def main(argv=None):
    args = build_parser().parse_args(argv)
    inp = os.path.abspath(args.input)
    if not os.path.isfile(inp):
        print("kiln-unpack: %s is not a file" % args.input, file=sys.stderr)
        return 2
    out = os.path.abspath(args.output or os.path.basename(inp) + ".unpacked")
    if os.path.lexists(out):
        if os.path.islink(out) or not os.path.isdir(out) or os.listdir(out):
            print("kiln-unpack: output %s exists and is not an empty directory" % out,
                  file=sys.stderr)
            return 2
    real_out = os.path.realpath(out)
    if os.path.commonpath([real_out, os.path.realpath(inp)]) == real_out:
        print("kiln-unpack: the input must not be inside the output directory", file=sys.stderr)
        return 2
    os.makedirs(out, exist_ok=True)
    if args.password_file and not os.path.isfile(args.password_file):
        print("kiln-unpack: password file %s not found" % args.password_file, file=sys.stderr)
        return 2

    def log(msg):
        if not args.quiet and not args.json_only:
            print("  .. " + msg, file=sys.stderr)

    ctx = Context(out, Limits(max_bytes=args.max_bytes, max_files=args.max_files,
                              max_file_bytes=args.max_file_bytes, max_depth=args.max_depth),
                  password_file=args.password_file, recurse_all=args.recurse_all,
                  builtin_only=args.builtin_only, log=log)
    eng = Engine(ctx)
    try:
        root = eng.run(inp)
    except LimitError as e:  # raised outside a layer handler
        ctx.note("stopped: %s" % e)
        root = {"path": os.path.basename(inp), "type": "unknown", "size_bytes":
                os.path.getsize(inp), "sha256": sha256_file(inp), "children": []}
    found = Scanner(ctx, eng).run()
    for name, why in sorted(ctx.missing_tools.items()):
        if name == "7zz" and shutil.which("7z"):
            continue
        ctx.note("missing tool %s: needed for %s" % (name, why))
    doc = {
        "schema": SCHEMA, "tool": TOOL, "version": VERSION,
        "input": {"name": os.path.basename(inp), "size_bytes": os.path.getsize(inp),
                  "sha256": root.get("sha256") or sha256_file(inp)},
        "output": out,
        "tools_used": sorted(ctx.used_tools),
        "limits": {"max_depth": args.max_depth, "max_bytes": args.max_bytes,
                   "max_file_bytes": args.max_file_bytes, "max_files": args.max_files,
                   "bytes_written": ctx.bytes_written, "files_written": ctx.files_written},
        "layers": [root],
        "found": found,
        "notes": ctx.notes,
    }
    with open(os.path.join(out, "unpack.json"), "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    if args.json_only:
        print(json.dumps(doc, indent=2, ensure_ascii=False))
    else:
        print(summary(doc))
    return 1 if eng.stopped else 0


if __name__ == "__main__":
    sys.exit(main())

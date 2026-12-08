"""kiln-profile: validate, init, board, show."""

import argparse
import os
import sys

from . import board, schema, survey, tomlw
from .schema import format_size, is_todo, parse_size


def _load_or_exit(path):
    try:
        return schema.load(path)
    except ValueError as e:
        print(f"kiln-profile: {e}", file=sys.stderr)
        sys.exit(2)


def cmd_validate(a):
    rc = 0
    for path in a.files:
        p = _load_or_exit(path)
        issues = schema.validate(p)
        errors = [i for i in issues if i.level == "error"]
        warns = [i for i in issues if i.level == "warning"]
        if a.strict:
            errors += [i for i in warns if i.message.startswith("placeholder")]
            warns = [i for i in warns if not i.message.startswith("placeholder")]
        for i in errors:
            print(f"{path}: error: {i.path or '(top)'}: {i.message}")
        if not a.quiet:
            todo = sum(1 for i in warns if i.message.startswith("placeholder"))
            for i in warns:
                if not i.message.startswith("placeholder") or a.verbose:
                    print(f"{path}: warning: {i.path}: {i.message}")
            if todo and not a.verbose:
                print(f"{path}: {todo} TODO placeholder(s) left (--verbose lists them, "
                      "--strict refuses them)")
        if errors:
            print(f"{path}: INVALID ({len(errors)} error(s))")
            rc = 1
        else:
            print(f"{path}: valid")
    return rc


def cmd_init(a):
    try:
        s = survey.read_survey(a.source)
    except (OSError, ValueError) as e:
        print(f"kiln-profile: {e}", file=sys.stderr)
        return 2
    p = survey.from_survey(s)
    text = tomlw.dumps(p, header=survey.HEADER)
    issues = [i for i in schema.validate(p) if i.level == "error"]
    if a.output and a.output != "-":
        if os.path.exists(a.output) and not a.force:
            print(f"kiln-profile: {a.output} exists (--force overwrites)", file=sys.stderr)
            return 2
        with open(a.output, "w", encoding="utf-8") as f:
            f.write(text)
        todo = text.count("TODO(port)")
        print(f"wrote {a.output}: {todo} TODO(port) value(s) to fill in")
    else:
        sys.stdout.write(text)
    for i in issues:
        print(f"kiln-profile: warning: generated profile: {i}", file=sys.stderr)
    return 0


def cmd_board(a):
    p = _load_or_exit(a.file)
    errors = [i for i in schema.validate(p) if i.level == "error"]
    if errors:
        for i in errors:
            print(f"{a.file}: error: {i.path}: {i.message}", file=sys.stderr)
        print("kiln-profile: fix the profile first (kiln-profile validate)", file=sys.stderr)
        return 1
    with open(a.file, encoding="utf-8") as f:
        text = f.read()
    try:
        written = board.generate(p, a.output, profile_text=text)
    except (FileExistsError, OSError) as e:
        print(f"kiln-profile: {e}", file=sys.stderr)
        return 2
    marks = 0
    for rel in written:
        with open(os.path.join(a.output, rel), encoding="utf-8") as f:
            marks += f.read().count(board.MARK) if rel != "README.md" else 0
    print(f"wrote {len(written)} files to {a.output} ({marks} TODO(port) marks; "
          f"see {os.path.join(a.output, 'README.md')})")
    return 0


def _v(x):
    if x is None:
        return "-"
    if isinstance(x, bool):
        return "yes" if x else "no"
    if isinstance(x, list):
        return ", ".join(_v(i) for i in x) or "-"
    return str(x)


def show_text(p):
    out = []
    d = p.get("device", {})
    soc = p.get("soc", {})
    st = p.get("storage", {})
    boot = p.get("boot", {})
    k = boot.get("kernel", {}) or {}
    disp = p.get("display", {})
    kl = p.get("klipper", {})
    upd = p.get("updates", {})
    kiln = p.get("kiln", {})
    out.append(f"{_v(d.get('name'))}  [{_v(d.get('id'))}]")
    out.append(f"  vendor/model  {_v(d.get('vendor'))} / {_v(d.get('model'))}")
    out.append(f"  DT model      {_v(d.get('dt_model'))}")
    ram = soc.get("ram_mb")
    variants = soc.get("ram_variants_mb")
    out.append(f"  SoC           {_v(soc.get('name'))}, {_v(soc.get('arch'))} "
               f"{_v(soc.get('endianness'))} endian, {_v(soc.get('cores'))} core(s), "
               f"{_v(ram)} MiB" + (f" (variants {_v(variants)})" if variants else ""))
    out.append(f"  Storage       {_v(st.get('type'))} {_v(st.get('device'))}, "
               f"{_v(st.get('table'))}")
    for part in st.get("partitions", []):
        size = part.get("size")
        try:
            size = format_size(parse_size(size)) if not is_todo(size) else size
        except ValueError:
            pass
        num = part.get("number")
        out.append(f"    {('p' + str(num)) if num is not None else '  ':<4}"
                   f"{_v(part.get('name')):<12}{_v(size):>9}  {_v(part.get('role')):<10}"
                   f"{_v(part.get('fs')) if part.get('fs') else ''}"
                   f"{('  ' + part['mount']) if part.get('mount') else ''}")
    out.append(f"  Boot          {_v(boot.get('bootloader'))}, Kiln kernel via "
               f"{_v(boot.get('kernel_start'))}; Kiln boot loader: "
               f"{_v(boot.get('kiln_bootloader'))}")
    vk = boot.get("vendor_kernel", {}) or {}
    out.append(f"  Kernel        {_v(k.get('release'))} (vendor: {_v(vk.get('release'))})")
    for ek in boot.get("extra_kernels", []) or []:
        out.append(f"                + {_v(ek.get('name'))}: {_v(ek.get('release'))}")
    out.append("  MCUs")
    for m in p.get("mcus", []) or []:
        where = m.get("path") or m.get("canbus_uuid") or "-"
        baud = f"@{m['baud']}" if m.get("baud") else ""
        kn = m.get("klipper_name") or "(not Klipper)"
        req = "" if m.get("required", True) else ", optional"
        out.append(f"    {_v(m.get('name')):<11}{_v(m.get('chip')):<18} {where}{baud}  "
                   f"[{kn}] {_v(m.get('firmware'))}{req}")
    if disp.get("present"):
        out.append(f"  Display       {_v(disp.get('resolution'))} {_v(disp.get('bpp'))} bpp, "
                   f"{_v(disp.get('interface'))}, {_v(disp.get('api'))}, touch "
                   f"{_v(disp.get('touch_controller'))}, rotation {_v(disp.get('rotation'))}")
    else:
        out.append("  Display       none")
    out.append(f"  Klipper       {_v(kl.get('kinematics'))}, host {_v(kl.get('host'))}, "
               f"stock config {_v(kl.get('stock_config'))}")
    feats = p.get("features", {})
    on = [k for k, v in feats.items()
          if k != "notes" and v not in (False, "none", None, 0) and not is_todo(v)]
    unknown = [k for k, v in feats.items() if is_todo(v)]
    out.append(f"  Features      {', '.join(on) or '-'}"
               + (f"  (to check: {', '.join(unknown)})" if unknown else ""))
    out.append(f"  Updates       A/B {_v(upd.get('ab_slots'))}, main slot "
               f"{_v(upd.get('main_slot'))}, recovery {_v(upd.get('recovery_location'))}")
    parts = [n for n in ("helixscreen", "recovery", "ab_updates", "kiln_host", "plugins")
             if kiln.get(n) is True]
    out.append(f"  Kiln parts    {', '.join(parts) or '-'}")
    status = kiln.get("status", {})
    out.append("  Port status   " + "  ".join(f"{s}={status.get(s, '?')}" for s in schema.STAGES))
    issues = schema.validate(p)
    ne = sum(1 for i in issues if i.level == "error")
    nt = sum(1 for i in issues if i.message.startswith("placeholder"))
    out.append(f"  Profile       {'valid' if not ne else f'{ne} error(s)'}, "
               f"{nt} TODO placeholder(s)")
    return "\n".join(out) + "\n"


def cmd_show(a):
    p = _load_or_exit(a.file)
    sys.stdout.write(show_text(p))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="kiln-profile",
                                 description="Kiln OS device profiles: validate, create "
                                             "from a survey, generate a Buildroot board skeleton.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate", help="check one or more profiles")
    v.add_argument("files", nargs="+", metavar="FILE")
    v.add_argument("--strict", action="store_true", help="TODO placeholders are errors")
    v.add_argument("-v", "--verbose", action="store_true", help="list every placeholder")
    v.add_argument("-q", "--quiet", action="store_true", help="errors only")
    v.set_defaults(fn=cmd_validate)
    i = sub.add_parser("init", help="make a profile from kiln-survey output")
    i.add_argument("--from", dest="source", required=True, metavar="SURVEY",
                   help="survey.json or the survey .tar.gz")
    i.add_argument("-o", "--output", metavar="FILE", help="write here (default: stdout)")
    i.add_argument("--force", action="store_true", help="overwrite FILE")
    i.set_defaults(fn=cmd_init)
    b = sub.add_parser("board", help="generate a Buildroot BR2_EXTERNAL board skeleton")
    b.add_argument("file", metavar="DEVICE.toml")
    b.add_argument("-o", "--output", required=True, metavar="DIR")
    b.set_defaults(fn=cmd_board)
    s = sub.add_parser("show", help="print a summary")
    s.add_argument("file", metavar="FILE")
    s.set_defaults(fn=cmd_show)
    a = ap.parse_args(argv)
    return a.fn(a)

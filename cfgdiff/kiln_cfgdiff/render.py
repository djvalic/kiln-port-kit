"""Text and Markdown output of a report."""


class _Text:
    def __init__(self):
        self.out = []

    def h1(self, s):
        self.out += [s, "=" * len(s), ""]

    def h2(self, s):
        self.out += [s, "-" * len(s)]

    def para(self, s):
        self.out += [s, ""]

    def bullets(self, items):
        for i in items:
            self.out.append("  - " + i)
        self.out.append("")

    def table(self, head, rows):
        if not rows:
            return
        cells = [head] + [["" if c is None else str(c) for c in r]
                          for r in rows]
        widths = [max(len(r[i]) for r in cells) for i in range(len(head))]
        for n, r in enumerate(cells):
            self.out.append("  " + "  ".join(
                c.ljust(widths[i]) for i, c in enumerate(r)).rstrip())
            if n == 0:
                self.out.append("  " + "  ".join("-" * w for w in widths))
        self.out.append("")

    def text(self):
        return "\n".join(self.out).rstrip() + "\n"


class _Markdown(_Text):
    def h1(self, s):
        self.out += ["## " + s, ""]

    def h2(self, s):
        self.out += ["**%s**" % s, ""]

    def bullets(self, items):
        for i in items:
            self.out.append("- " + i)
        self.out.append("")

    def table(self, head, rows):
        if not rows:
            return

        def esc(c):
            return ("" if c is None else str(c)).replace("|", "\\|")
        self.out.append("| " + " | ".join(head) + " |")
        self.out.append("|" + "---|" * len(head))
        for r in rows:
            self.out.append("| " + " | ".join(esc(c) for c in r) + " |")
        self.out.append("")


def _cut(items, limit, fmt=str):
    items = list(items)
    shown = [fmt(i) for i in items[:limit]] if limit else [fmt(i) for i in items]
    if limit and len(items) > limit:
        shown.append("... and %d more (--json or --limit 0 for all)"
                     % (len(items) - limit))
    return shown


def _fmt_num(v):
    if v is None:
        return "-"
    if float(v).is_integer():
        return "%d" % v
    return "%g" % v


def _volume(vol):
    parts = []
    for axis in ("x", "y", "z"):
        a = vol.get(axis)
        if a and a.get("size") is not None:
            parts.append(_fmt_num(a["size"]))
        else:
            parts.append("?")
    extra = [k for k in vol if k not in ("x", "y", "z")]
    s = " x ".join(parts) + " mm"
    if extra:
        s += " (also: %s)" % ", ".join("stepper_" + k for k in extra)
    return s


def _mark(row, field):
    return "*" if field in row["differs"] else ""


def render(report, markdown=False, limit=15, brief=False):
    w = _Markdown() if markdown else _Text()
    inp = report["inputs"]
    co = report["carry_over"]
    mac = report["macros"]
    secs = report["sections"]

    w.h1("Kiln OS carry-over: stock config vs Kiln's AD5X config")
    w.table(["", "Stock", "Kiln OS"], [
        ["input", inp["stock"]["kind"], inp["kiln"]["kind"]],
        ["files read", len(inp["stock"]["files"]), len(inp["kiln"]["files"])],
        ["sections", inp["stock"]["sections"], inp["kiln"]["sections"]],
        ["gcode macros", mac["counts"]["stock"], mac["counts"]["kiln"]],
    ])
    for side in ("stock", "kiln"):
        i = inp[side]
        notes = (i["warnings"]
                 + ["listed but not included: " + x
                    for x in i["unread_listed_files"]])
        if notes:
            w.h2("Notes (%s)" % side)
            w.bullets(_cut(notes, limit))

    # summary first: it is what people paste
    w.h2("Carry-over summary")
    w.table(["", "count", "what"], [
        ["reuse as is", co["reuse_as_is"]["count"],
         "Kiln sections and macros with no AD5X hardware in them"],
        ["take from stock", co["take_from_stock"]["count"],
         "hardware and machine sections: the port's values come from here"],
        ["needs new values", co["needs_new_values"]["count"],
         "Kiln sections/macros whose AD5X values must change"],
        ["needs new code", co["needs_new_code"]["count"],
         "modules or commands nobody has for this printer yet"],
    ])
    nc = co["needs_new_code"]["items"]
    if nc:
        w.h2("Needs new code")
        w.bullets(_cut(nc, limit, lambda d: "%s `%s`: %s" % (
            d["kind"], d["module"],
            d.get("what") or "") + (" [%s]" % d["tied_to"]
                                    if d.get("tied_to") else "")))
    nv = co["needs_new_values"]["items"]
    if nv and not brief:
        w.h2("Needs new values")

        def fmt_nv(d):
            if d.get("note"):
                return "[%s] %s" % (d["section"], d["note"])
            bits = []
            if d["differs"]:
                bits.append("differs: " + ", ".join(d["differs"][:8]))
            if d["kiln_only_options"]:
                bits.append("Kiln-only options: "
                            + ", ".join(d["kiln_only_options"][:6]))
            return "[%s] %s" % (d["section"], "; ".join(bits))
        w.bullets(_cut(nv, limit, fmt_nv))

    # kinematics
    w.h2("Kinematics and build volume")
    ks, kk = report["kinematics"]["stock"], report["kinematics"]["kiln"]
    rows = [[f, ks.get(f) or "-", kk.get(f) or "-"] for f in ks
            if ks.get(f) or kk.get(f)]
    rows.append(["travel (min..max)", _volume(report["build_volume"]["stock"]),
                 _volume(report["build_volume"]["kiln"])])
    w.table(["", "stock", "kiln"], rows)
    if brief:
        return w.text()

    # MCUs
    w.h2("MCUs")
    rows = []
    for side in ("stock", "kiln"):
        for m in report["mcus"][side]:
            rows.append([side, m["name"], m["link"],
                         m["canbus_uuid"] or m["serial"] or "-",
                         m["role"], len(m["sections_using"])])
    w.table(["side", "name", "link", "serial / uuid", "role", "sections"],
            rows)

    # steppers
    w.h2("Steppers (* = differs)")
    rows = []
    for r in report["steppers"]:
        for side in ("stock", "kiln"):
            d = r[side]
            if d is None:
                rows.append([r["name"], side, "(none)", "", "", "", "", ""])
                continue
            rows.append([
                r["name"], side,
                "%s / %s / %s" % (d.get("step_pin") or "-",
                                  d.get("dir_pin") or "-",
                                  d.get("enable_pin") or "-")
                + ("*" if {"step_pin", "dir_pin", "enable_pin"}
                   & set(r["differs"]) else ""),
                (d.get("microsteps") or "-") + _mark(r, "microsteps"),
                (d.get("rotation_distance") or "-")
                + _mark(r, "rotation_distance"),
                ("%s %s" % (d.get("driver") or "-",
                            d.get("run_current") or "")).strip()
                + ("*" if {"driver", "run_current"} & set(r["differs"])
                   else ""),
                (d.get("endstop_pin") or "-") + _mark(r, "endstop_pin"),
                ("%s..%s" % (d.get("position_min") or "0",
                             d.get("position_max"))
                 if d.get("position_max") else "-")
                + _mark(r, "position_max"),
            ])
    w.table(["stepper", "side", "step/dir/enable", "usteps", "rot.dist",
             "driver current", "endstop", "range"], rows)

    # heaters
    w.h2("Heaters (* = differs)")
    rows = []
    for r in report["heaters"]:
        for side in ("stock", "kiln"):
            d = r[side]
            if d is None:
                rows.append([r["name"], side, "(none)", "", "", ""])
                continue
            rows.append([r["name"], side,
                         (d.get("heater_pin") or "-") + _mark(r, "heater_pin"),
                         "%s @ %s" % (d.get("sensor_type") or "-",
                                      d.get("sensor_pin") or "-")
                         + _mark(r, "sensor_type") + _mark(r, "sensor_pin"),
                         (d.get("control") or "-"),
                         "%s..%s" % (d.get("min_temp") or "?",
                                     d.get("max_temp") or "?")
                         + _mark(r, "max_temp")])
    w.table(["heater", "side", "pin", "sensor", "control", "temp range"],
            rows)

    # fans and sensors
    w.h2("Fans")
    rows = []
    for side in ("stock", "kiln"):
        for f in report["fans"][side]:
            rows.append([side, f["name"], f.get("pin") or "-",
                         f.get("heater") or ""])
    w.table(["side", "fan", "pin", "heater"], rows)

    w.h2("Sensors")
    rows = []
    for kind in ("probe", "filament", "accelerometer", "temperature"):
        s = [d["name"] for d in report["sensors"]["stock"][kind]]
        k = [d["name"] for d in report["sensors"]["kiln"][kind]]
        if s or k:
            rows.append([kind, ", ".join(s) or "-", ", ".join(k) or "-"])
    st = report["sensors"]["stock"]["sensor_types"]
    kt = report["sensors"]["kiln"]["sensor_types"]
    if st or kt:
        rows.append(["thermistor types", ", ".join(st) or "-",
                     ", ".join(kt) or "-"])
    w.table(["", "stock", "kiln"], rows)

    # sections
    c = secs["counts"]
    w.h2("Sections: %d in both, %d stock only, %d Kiln only"
         % (c["both"], c["stock_only"], c["kiln_only"]))
    groups = ("hardware", "machine", "software", "vendor", "kiln")
    rows = []
    for g in groups:
        so = [d["name"] for d in secs["stock_only"] if d["group"] == g]
        ko = [d["name"] for d in secs["kiln_only"] if d["group"] == g]
        if so or ko:
            rows.append([g, len(so), len(ko)])
    w.table(["group", "stock only", "Kiln only"], rows)
    so_hw = [d["name"] for d in secs["stock_only"]
             if d["group"] in ("hardware", "machine") and not d.get("saved")]
    saved = [d["name"] for d in secs["stock_only"] if d.get("saved")]
    if saved:
        w.para("Stock SAVE_CONFIG results (calibration, redo on the port): "
               + ", ".join(_cut(saved, limit)))
    if so_hw:
        w.para("Stock hardware/machine sections Kiln doesn't have (port "
               "them): " + ", ".join(_cut(so_hw, limit)))
    if secs["vendor_modules"]:
        w.para("Vendor modules (stock section types not in upstream "
               "Klipper):")
        w.bullets(_cut(secs["vendor_modules"], limit, lambda v: "%s.py: %s" % (
            v["module"], ", ".join(v["sections"][:5]))))
    ko_hw = [d["name"] for d in secs["kiln_only"]
             if d["group"] in ("hardware", "machine")]
    if ko_hw:
        w.para("Kiln hardware/machine sections stock doesn't have: "
               + ", ".join(_cut(ko_hw, limit)))
    ko_k = sorted({d["module"] for d in secs["kiln_only"]
                   if d["group"] == "kiln"})
    if ko_k:
        w.para("Kiln modules used: " + ", ".join(ko_k))

    # macros
    mc = mac["counts"]
    w.h2("G-code macros: %d stock, %d Kiln, %d in both"
         % (mc["stock"], mc["kiln"], mc["both"]))
    if mac["stock_only"]:
        def fm(d):
            tag = []
            if d["slicer_entry"]:
                tag.append("slicer")
            if d["kiln"]:
                tag.append("Kiln has it as " + d["kiln"])
            return d["name"] + (" (%s)" % "; ".join(tag) if tag else "")
        first = sorted(mac["stock_only"],
                       key=lambda d: (not d["slicer_entry"], d["internal"],
                                      d["name"]))
        w.para("Stock macros Kiln doesn't define:")
        w.bullets(_cut(first, limit, fm))
    if report["slicer_sources"]:
        w.para("Slicer G-code read from: " + ", ".join(
            _cut(report["slicer_sources"], 5)))
        if mac["slicer_missing"]:
            w.para("Called by slicer G-code, missing in Kiln: "
                   + ", ".join(mac["slicer_missing"]))
        else:
            w.para("Every command the slicer G-code calls exists in Kiln.")
    unk = [d for d in mac["stock_macro_calls_unknown"] if not d["kiln"]]
    if unk:
        w.para("Commands stock macros call that neither upstream Klipper "
               "nor Kiln has (vendor code):")
        w.bullets(_cut(unk, limit, lambda d: "%s (in %s)" % (
            d["command"], ", ".join(d["used_by"][:3]))))
    w.para("Kiln macros: %d portable as is, %d need Kiln modules, %d refer "
           "to AD5X parts stock lacks."
           % (len(mac["kiln_portable"]), len(mac["kiln_needs_modules"]),
              len(mac["kiln_needs_parts"])))

    # pins
    p = report["pins"]
    w.h2("Pins (same section and option): %d same, %d different, %d "
         "inversion/pull-up only" % (p["same"], len(p["different"]),
                                     len(p["modifiers_only"])))
    rows = [["[%s] %s" % (d["section"], d["option"]), ", ".join(d["stock"]),
             ", ".join(d["kiln"])]
            for d in p["different"] + p["modifiers_only"]]
    if limit and len(rows) > limit:
        more = len(rows) - limit
        rows = rows[:limit] + [["... %d more" % more, "", ""]]
    w.table(["option", "stock", "kiln"], rows)
    return w.text()

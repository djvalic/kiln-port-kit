"""Compare two read configs and build the report (a JSON-ready dict)."""

import re

from . import klipper_data as kd
from .kconfig import section_pins, board_aliases, gcode_commands, parse_pin

# What each Kiln OS Klipper module is tied to, for the carry-over summary.
# "hardware": written for an AD5X part, a port needs its own module (or
# drops the feature); "machine": portable code with AD5X numbers or
# assumptions to change; "generic": portable as is.
KILN_MODULE_NOTES = {
    "ad5x_config": ("generic", "editable macros: update notices, backups"),
    "ad5x_log": ("generic", "klippy.log Stats line modes"),
    "ad5x_mlock": ("generic", "keeps klippy in RAM"),
    "ad5x_nozzle": ("generic", "nozzle size setting (nozzle.cfg)"),
    "ad5x_plugins": ("generic", "plugin system"),
    "ad5x_resume": ("generic", "power-loss resume"),
    "ad5x_setup": ("machine", "setup wizard; steps assume AD5X parts"),
    "ad5x_envelope": ("machine", "jog safe area; AD5X frame numbers"),
    "ad5x_soak": ("machine", "bed heat soak, calibrated with a load-cell probe"),
    "ad5x_sound": ("hardware", "AD5X speaker via /usr/bin/ad5x-sound"),
    "ad5x_weight": ("hardware", "AD5X bed weighing board (strain gauges)"),
    "ad5x_zestimate": ("hardware", "Z offset from the AD5X bed load cells"),
    "ad5x_nozzle_guard": ("hardware", "nozzle hit guard on the weighing board"),
    "adc_filament_sensor": ("generic", "analog filament runout sensor"),
    "ifs": ("hardware", "Flashforge IFS 4-channel filament switcher"),
    "pcb_fan_watch": ("machine", "board fan kept on while busy; fan name"),
}

STEPPER_FIELDS = [
    "step_pin", "dir_pin", "enable_pin", "microsteps", "rotation_distance",
    "gear_ratio", "full_steps_per_rotation", "endstop_pin",
    "position_endstop", "position_min", "position_max", "homing_speed",
    "second_homing_speed", "homing_retract_dist", "homing_positive_dir",
]
TMC_FIELDS = [
    "run_current", "hold_current", "sense_resistor", "interpolate",
    "stealthchop_threshold", "uart_pin", "cs_pin", "diag_pin",
    "driver_sgthrs",
]
HEATER_FIELDS = [
    "heater_pin", "sensor_type", "sensor_pin", "pullup_resistor", "control",
    "pid_kp", "pid_ki", "pid_kd", "max_power", "min_temp", "max_temp",
    "nozzle_diameter", "filament_diameter", "max_extrude_only_distance",
    "pressure_advance",
]
PRINTER_FIELDS = ["kinematics", "max_velocity", "max_accel",
                  "max_z_velocity", "max_z_accel", "square_corner_velocity",
                  "minimum_cruise_ratio"]
UNIVERSAL_NAMES = {"extruder", "heater_bed", "mcu", "printer", "probe",
                   "toolhead", "bed_mesh", "stepper_x", "stepper_y",
                   "stepper_z", "fan", "print_stats", "virtual_sdcard",
                   "pause_resume", "idle_timeout", "gcode_move"}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _same_value(a, b, pin=False):
    if a is None or b is None:
        return a == b
    if pin:
        pa, pb = parse_pin(a), parse_pin(b)
        return (pa.mcu, pa.name.upper(), pa.mods) == (pb.mcu, pb.name.upper(),
                                                     pb.mods)
    na, nb = _num(a), _num(b)
    if na is not None and nb is not None:
        return abs(na - nb) < 1e-9
    return " ".join(a.split()).lower() == " ".join(b.split()).lower()


def group_of(stype, kiln_modules, extra_modules=None):
    if stype in kiln_modules:
        return "kiln"
    if not kd.is_upstream_type(stype, extra_modules):
        return "vendor"
    if stype in kd.HARDWARE_TYPES:
        return "hardware"
    if stype in kd.MACHINE_TYPES:
        return "machine"
    return "software"


def _first_line(v, width=60):
    if v is None:
        return None
    line = v.split("\n", 1)[0]
    return line if len(line) <= width else line[:width - 3] + "..."


# ---------------------------------------------------------------------------
# blocks of the report
# ---------------------------------------------------------------------------

def kinematics(cfg):
    out = {}
    sec = cfg.section("printer")
    for f in PRINTER_FIELDS:
        out[f] = sec.get(f) if sec else None
    return out


def build_volume(cfg):
    out = {}
    for sec in cfg.of_type("stepper"):
        axis = sec.name[len("stepper_"):]
        lo, hi = _num(sec.get("position_min", "0")), _num(sec.get("position_max"))
        out[axis] = {"min": lo, "max": hi,
                     "size": (hi - lo) if (lo is not None and hi is not None)
                     else None,
                     "endstop": _num(sec.get("position_endstop"))}
    return out


def _mcu_role(cfg, mcu, aliases):
    """Main parts driven from this MCU: steppers by step pin, heaters by
    heater pin, accelerometer and probe sections."""
    parts = []
    for sec in cfg.sections.values():
        pins = section_pins(sec, aliases)
        main = None
        if sec.type in ("stepper", "extruder", "extruder_stepper",
                        "manual_stepper") and "step_pin" in pins:
            main = pins["step_pin"]
            label = sec.name.replace("stepper_", "") + " stepper"
            if sec.type == "extruder" and "heater_pin" in pins:
                if pins["heater_pin"][0].mcu == mcu:
                    parts.append("hotend heater")
        elif sec.type in ("heater_bed", "heater_generic"):
            main = pins.get("heater_pin")
            label = "bed heater" if sec.type == "heater_bed" else sec.name
        elif sec.type in kd.ACCELEROMETERS:
            main = pins.get("cs_pin")
            label = "accelerometer"
            if not main and sec.get("i2c_mcu"):
                if sec.get("i2c_mcu") == mcu:
                    parts.append(label)
                continue
        elif sec.type in kd.PROBES:
            main = pins.get("pin") or pins.get("sensor_pin") \
                or pins.get("control_pin")
            label = "probe"
        if main and main[0].mcu == mcu:
            parts.append(label)
    seen = []
    for p in parts:
        if p not in seen:
            seen.append(p)
    return ", ".join(seen)


def mcus(cfg):
    aliases = board_aliases(cfg)
    usage = {}
    for sec in cfg.sections.values():
        for pins in section_pins(sec, aliases).values():
            for p in pins:
                usage.setdefault(p.mcu, [])
                if sec.name not in usage[p.mcu]:
                    usage[p.mcu].append(sec.name)
    out = []
    for sec in cfg.of_type("mcu"):
        name = sec.arg or "mcu"
        serial = sec.get("serial")
        uuid = sec.get("canbus_uuid")
        if uuid:
            link = "canbus"
        elif serial and "klipper_host_mcu" in serial:
            link = "host"
        elif serial:
            link = "serial"
        else:
            link = "unknown"
        used = usage.get(name, [])
        role = _mcu_role(cfg, name, aliases) or (
            "host process" if link == "host" else
            ("other" if used else "no pins used"))
        out.append({
            "name": name, "link": link, "serial": serial,
            "canbus_uuid": uuid, "baud": sec.get("baud"),
            "restart_method": sec.get("restart_method"),
            "role": role, "sections_using": used,
        })
    return out


def _stepper_row(cfg, name):
    sec = cfg.section(name)
    if sec is None:
        return None
    row = {"section": name, "files": sec.files}
    for f in STEPPER_FIELDS:
        row[f] = sec.get(f)
    tmc = None
    for t in kd.TMC_TYPES:
        tmc = cfg.section("%s %s" % (t, name))
        if tmc:
            row["driver"] = t
            break
    if tmc is None:
        row["driver"] = None
    for f in TMC_FIELDS:
        row[f] = tmc.get(f) if tmc else None
    return row


def compare_rows(names, stock, kiln, builder, fields):
    out = []
    for name in names:
        s = builder(stock, name)
        k = builder(kiln, name)
        differs = []
        if s and k:
            for f in fields:
                if s.get(f) is None and k.get(f) is None:
                    continue
                if not _same_value(s.get(f), k.get(f), f.endswith("_pin")):
                    differs.append(f)
        out.append({"name": name, "stock": s, "kiln": k, "differs": differs})
    return out


def _union_names(stock, kiln, types):
    names = [s.name for s in stock.of_type(*types)]
    for s in kiln.of_type(*types):
        if s.name not in names:
            names.append(s.name)
    return names


def steppers(stock, kiln):
    types = ("stepper", "extruder", "extruder_stepper", "manual_stepper")
    names = _union_names(stock, kiln, types)
    fields = STEPPER_FIELDS + ["driver"] + TMC_FIELDS
    return compare_rows(names, stock, kiln, _stepper_row, fields)


def _heater_row(cfg, name):
    sec = cfg.section(name)
    if sec is None:
        return None
    row = {"section": name}
    for f in HEATER_FIELDS:
        row[f] = sec.get(f)
    return row


def heaters(stock, kiln):
    names = _union_names(stock, kiln, tuple(kd.HEATER_TYPES))
    return compare_rows(names, stock, kiln, _heater_row, HEATER_FIELDS)


def _brief(sec, keys):
    d = {"name": sec.name, "type": sec.type}
    for k in keys:
        v = sec.get(k)
        if v is not None:
            d[k] = _first_line(v)
    return d


def fans(cfg):
    keys = ["pin", "heater", "heater_temp", "max_power", "kick_start_time",
            "tachometer_pin", "sensor_type", "target_temp", "fan_speed"]
    return [_brief(s, keys) for s in cfg.of_type(*kd.FAN_TYPES)]


def sensors(cfg, kiln_modules):
    probe_keys = ["pin", "sensor_type", "x_offset", "y_offset", "z_offset",
                  "speed", "samples", "control_pin", "sensor_pin"]
    out = {"probe": [], "filament": [], "accelerometer": [],
           "temperature": [], "thermistors": [], "other": []}
    for s in cfg.sections.values():
        t = s.type
        custom = t not in kd.EXTRAS_MODULES
        if t in kd.PROBES or t == "load_cell" or (custom and any(
                w in t for w in ("probe", "load_cell", "weight", "strain"))):
            out["probe"].append(_brief(s, probe_keys))
        elif t in kd.FILAMENT_SENSORS or "filament" in t:
            out["filament"].append(_brief(s, ["switch_pin", "pin", "adc_pin",
                                              "sensor_pin", "detection_length",
                                              "runout_gcode"]))
        elif t in kd.ACCELEROMETERS:
            out["accelerometer"].append(_brief(s, ["cs_pin", "spi_bus",
                                                   "i2c_bus", "i2c_mcu",
                                                   "spi_software_sclk_pin",
                                                   "axes_map"]))
        elif t == "temperature_sensor":
            out["temperature"].append(_brief(s, ["sensor_type", "sensor_pin",
                                                 "min_temp", "max_temp"]))
        elif t in ("thermistor", "adc_temperature"):
            out["thermistors"].append(_brief(s, ["temperature1",
                                                 "resistance1", "beta"]))
    rt = cfg.section("resonance_tester")
    if rt:
        out["resonance_tester_accel_chip"] = rt.get("accel_chip")
    types = set()
    for s in cfg.sections.values():
        st = s.get("sensor_type")
        if st and s.type in ("extruder", "heater_bed", "heater_generic",
                             "temperature_sensor", "temperature_fan"):
            types.add(st)
    out["sensor_types"] = sorted(types)
    return out


def sections(stock, kiln, kiln_modules, extra_modules=None):
    def item(sec, cfg_side):
        g = group_of(sec.type, kiln_modules, extra_modules)
        d = {"name": sec.name, "type": sec.type, "group": g}
        if sec.files == ["SAVE_CONFIG"]:
            d["saved"] = True  # only in the SAVE_CONFIG block
        if g == "vendor":
            d["module"] = sec.type
        if g == "kiln":
            d["module"] = sec.type
            d["owner"] = kiln_modules.get(sec.type)
        return d

    both, stock_only, kiln_only = [], [], []
    for name, sec in stock.sections.items():
        if name in kiln.sections:
            both.append(item(sec, "stock"))
        else:
            stock_only.append(item(sec, "stock"))
    for name, sec in kiln.sections.items():
        if name not in stock.sections:
            kiln_only.append(item(sec, "kiln"))
    vendor = {}
    for d in stock_only + both:
        if d["group"] == "vendor":
            vendor.setdefault(d["module"], []).append(d["name"])
    kiln_vendor = {}
    for d in kiln_only + both:
        if d["group"] == "vendor":
            kiln_vendor.setdefault(d["module"], []).append(d["name"])
    return {
        "both": both, "stock_only": stock_only, "kiln_only": kiln_only,
        "vendor_modules": [{"module": m, "sections": v}
                           for m, v in sorted(vendor.items())],
        "kiln_unknown_modules": [{"module": m, "sections": v}
                                 for m, v in sorted(kiln_vendor.items())],
        "counts": {
            "stock": len(stock.sections), "kiln": len(kiln.sections),
            "both": len(both), "stock_only": len(stock_only),
            "kiln_only": len(kiln_only),
        },
    }


def _group_counts(items):
    out = {}
    for d in items:
        out[d["group"]] = out.get(d["group"], 0) + 1
    return out


def pins(stock, kiln):
    sa, ka = board_aliases(stock), board_aliases(kiln)
    same, different, modifiers, only_stock, only_kiln = 0, [], [], [], []
    for name, ssec in stock.sections.items():
        ksec = kiln.sections.get(name)
        if ksec is None:
            continue
        sp = section_pins(ssec, sa)
        kp = section_pins(ksec, ka)
        for opt in sorted(set(sp) | set(kp)):
            if opt not in kp:
                only_stock.append({"section": name, "option": opt,
                                   "stock": [p.text() for p in sp[opt]]})
                continue
            if opt not in sp:
                only_kiln.append({"section": name, "option": opt,
                                  "kiln": [p.text() for p in kp[opt]]})
                continue
            skeys = [p.key() for p in sp[opt]]
            kkeys = [p.key() for p in kp[opt]]
            stxt = [p.text() for p in sp[opt]]
            ktxt = [p.text() for p in kp[opt]]
            if skeys != kkeys:
                different.append({"section": name, "option": opt,
                                  "stock": stxt, "kiln": ktxt})
            elif [p.mods for p in sp[opt]] != [p.mods for p in kp[opt]]:
                modifiers.append({"section": name, "option": opt,
                                  "stock": stxt, "kiln": ktxt})
            else:
                same += 1
    return {"same": same, "different": different,
            "modifiers_only": modifiers, "only_stock": only_stock,
            "only_kiln": only_kiln}


# ---------------------------------------------------------------------------
# macros
# ---------------------------------------------------------------------------

_OBJ_REF = re.compile(r"printer\s*(?:\.\s*([A-Za-z_]\w*)|\[\s*['\"]([^'\"]+)['\"]\s*\])")


def _macro_calls(sec):
    return gcode_commands(sec.get("gcode") or "")


def _where(sec):
    f = sec.files[-1] if sec.files else ""
    m = re.search(r"plugins/([^/]+)/", f.replace("\\", "/"))
    return ("plugin " + m.group(1)) if m else "kiln"


def macros(stock, kiln, kiln_plugins, kiln_commands, kiln_modules,
           slicer_calls):
    smac = stock.macros()
    kmac = kiln.macros()
    kwhere = {n: _where(s) for n, s in kmac.items()}
    optin = {}
    for p in kiln_plugins:
        for n in p["cfg"].macros():
            if n not in kmac:
                optin.setdefault(n, p["name"] + (" (on by default)"
                                                if p["default_on"]
                                                else " (opt-in)"))

    def kiln_has(name):
        if name in kmac:
            return "macro (%s)" % kwhere[name]
        if name in optin:
            return "macro in plugin " + optin[name]
        if name in kiln_commands:
            return "command (Kiln module %s)" % kiln_commands[name]
        if name in kd.COMMANDS:
            return "Klipper command"
        return None

    both, stock_only = [], []
    for name, sec in smac.items():
        if name in kmac:
            both.append({"name": name, "kiln": kwhere[name],
                         "stock_renames": sec.get("rename_existing")})
        else:
            stock_only.append({
                "name": name,
                "kiln": kiln_has(name),
                "slicer_entry": name in kd.SLICER_ENTRY_NAMES
                or name in slicer_calls,
                "internal": name.startswith("_"),
                "rename_existing": sec.get("rename_existing"),
            })
    kiln_only = sorted(n for n in kmac if n not in smac)

    # commands the stock macros run that nothing defines
    stock_defined = set(smac)
    unknown_calls = {}
    for name, sec in smac.items():
        for cmd in _macro_calls(sec):
            if cmd in stock_defined or cmd in kd.COMMANDS:
                continue
            if re.match(r"^[GMT]\d+$", cmd) and cmd in kd.COMMANDS:
                continue
            unknown_calls.setdefault(cmd, []).append(name)
    vendor_calls = []
    for cmd, users in sorted(unknown_calls.items()):
        vendor_calls.append({"command": cmd, "used_by": users,
                             "kiln": kiln_has(cmd)})

    # slicer calls
    slicer = []
    for cmd, where in sorted(slicer_calls.items()):
        have = kiln_has(cmd)
        stock_has = ("macro" if cmd in smac else
                     ("Klipper command" if cmd in kd.COMMANDS else None))
        slicer.append({"command": cmd, "from": where, "kiln": have,
                       "stock": stock_has})

    # which Kiln macros are portable as is
    kiln_obj_names = set(kiln_modules)
    for s in kiln.sections.values():
        if s.type in kiln_modules:
            kiln_obj_names.add(s.name)
    stock_names = set(stock.sections)
    hw_names = {}
    for s in kiln.sections.values():
        g = group_of(s.type, kiln_modules)
        if g == "hardware" and s.name not in stock_names:
            label = s.arg or s.name
            if len(label) >= 4 and label not in UNIVERSAL_NAMES:
                hw_names[label] = s.name
    status = {}
    for name, sec in kmac.items():
        text = sec.get("gcode") or ""
        for opt in sec.options:
            if opt.startswith("variable_"):
                text += "\n" + (sec.get(opt) or "")
        mods = set()
        for cmd in _macro_calls(sec):
            if cmd in kiln_commands and cmd not in kd.COMMANDS:
                mods.add(kiln_commands[cmd])
        for m in _OBJ_REF.finditer(text):
            obj = (m.group(1) or m.group(2) or "").strip()
            if obj in kiln_obj_names:
                mods.add(obj.split()[0])
        for obj in kiln_obj_names:
            if re.search(r"(?<![\w])%s(?![\w])" % re.escape(obj), text):
                mods.add(obj.split()[0])
        parts = set()
        for label, secname in hw_names.items():
            if re.search(r"(?<![\w])%s(?![\w])" % re.escape(label), text):
                parts.add(secname)
        status[name] = {"modules": sorted(mods), "parts": sorted(parts),
                        "calls": [c for c in _macro_calls(sec) if c in kmac]}
    # a macro that calls a non-portable macro is not portable either
    changed = True
    while changed:
        changed = False
        for name, st in status.items():
            for callee in st["calls"]:
                cst = status.get(callee)
                if not cst or callee == name:
                    continue
                for key in ("modules", "parts"):
                    add = set(cst[key]) - set(st[key])
                    if add:
                        st[key] = sorted(set(st[key]) | add)
                        changed = True
    portable, needs_modules, needs_parts = [], [], []
    for name in sorted(status):
        st = status[name]
        if st["modules"]:
            needs_modules.append({"name": name, "modules": st["modules"],
                                  "where": kwhere[name]})
        elif st["parts"]:
            needs_parts.append({"name": name, "parts": st["parts"],
                                "where": kwhere[name]})
        else:
            portable.append(name)

    return {
        "counts": {"stock": len(smac), "kiln": len(kmac),
                   "both": len(both), "stock_only": len(stock_only),
                   "kiln_only": len(kiln_only),
                   "kiln_opt_in_plugins": len(optin)},
        "both": both,
        "stock_only": stock_only,
        "kiln_only": kiln_only,
        "kiln_opt_in": [{"name": n, "plugin": p}
                        for n, p in sorted(optin.items())],
        "stock_macro_calls_unknown": vendor_calls,
        "slicer_calls": slicer,
        "slicer_missing": [s["command"] for s in slicer if not s["kiln"]],
        "kiln_portable": portable,
        "kiln_needs_modules": needs_modules,
        "kiln_needs_parts": needs_parts,
    }


# ---------------------------------------------------------------------------
# carry-over summary
# ---------------------------------------------------------------------------

def _option_diffs(ssec, ksec):
    diffs = []
    kiln_extra = []
    for oname, kopt in ksec.options.items():
        if oname == "gcode":
            continue
        sval = ssec.get(oname)
        if sval is None:
            kiln_extra.append(oname)
        elif not _same_value(sval, kopt.value, oname.endswith("_pin")):
            diffs.append(oname)
    stock_extra = [o for o in ssec.options if o not in ksec.options]
    return diffs, kiln_extra, stock_extra


def carry_over(stock, kiln, secs, mac, kiln_modules):
    reuse, take, new_values, new_code = [], [], [], []
    for d in secs["kiln_only"] + secs["both"]:
        if d["group"] == "software" and d["type"] not in ("gcode_macro",):
            reuse.append(d["name"])
    for d in secs["stock_only"] + secs["both"]:
        if d["group"] in ("hardware", "machine") and not d.get("saved"):
            take.append(d["name"])
    for d in secs["both"]:
        if d["group"] not in ("hardware", "machine"):
            continue
        diffs, kextra, sextra = _option_diffs(stock.section(d["name"]),
                                              kiln.section(d["name"]))
        if diffs or kextra:
            new_values.append({"section": d["name"], "differs": diffs,
                               "kiln_only_options": kextra,
                               "stock_only_options": sextra})
    for d in secs["kiln_only"]:
        if d["group"] in ("hardware", "machine") and not d.get("saved"):
            new_values.append({"section": d["name"], "differs": [],
                               "kiln_only_options": [],
                               "stock_only_options": [],
                               "note": "no such section in stock: find the "
                                       "values for this printer or drop it"})
    for d in mac["kiln_needs_parts"]:
        new_values.append({"section": "gcode_macro " + d["name"],
                           "note": "refers to AD5X parts stock doesn't have: "
                                   + ", ".join(d["parts"])})
    seen = set()
    for d in secs["kiln_only"] + secs["both"]:
        if d["group"] != "kiln" or d["module"] in seen:
            continue
        seen.add(d["module"])
        tie, what = KILN_MODULE_NOTES.get(d["module"], ("unknown", ""))
        if tie == "generic":
            reuse.append("[%s] (Kiln module, generic)" % d["name"])
            continue
        new_code.append({"kind": "kiln module", "module": d["module"],
                         "tied_to": tie, "what": what})
    for v in secs["vendor_modules"]:
        new_code.append({"kind": "vendor module", "module": v["module"],
                         "sections": v["sections"],
                         "what": "stock section type not in upstream Klipper: "
                                 "needs klippy/extras/%s.py (or a replacement)"
                                 % v["module"]})
    for cmd in mac["slicer_missing"]:
        new_code.append({"kind": "slicer command", "module": cmd,
                         "what": "slicer G-code calls it, Kiln has no macro "
                                 "or command of that name"})
    for d in mac["stock_macro_calls_unknown"]:
        if not d["kiln"]:
            new_code.append({"kind": "stock command", "module": d["command"],
                             "what": "stock macros call it (%s); not upstream "
                                     "Klipper, not defined in the config"
                                     % ", ".join(d["used_by"][:3])})
    portable = mac["kiln_portable"]
    return {
        "reuse_as_is": {"sections": reuse, "macros": portable,
                        "count": len(reuse) + len(portable)},
        "take_from_stock": {"sections": take, "count": len(take)},
        "needs_new_values": {"items": new_values, "count": len(new_values)},
        "needs_new_code": {"items": new_code, "count": len(new_code)},
        "macros_needing_kiln_modules": mac["kiln_needs_modules"],
    }


# ---------------------------------------------------------------------------

def _input_info(cfg):
    missing = [(f, s) for f, s, r in cfg.includes if not r]
    return {
        "label": cfg.label,
        "kind": getattr(cfg, "input_kind", ""),
        "files": cfg.files,
        "sections": len(cfg.sections),
        "save_config_sections": cfg.autosave_sections,
        "includes_without_match": ["%s: [include %s]" % (f, s)
                                   for f, s in missing],
        "unread_listed_files": getattr(cfg, "unread_files", []),
        "warnings": cfg.warnings,
    }


def build_report(stock, kiln, kiln_tree=None, slicer_calls=None,
                 extra_modules=None):
    slicer_calls = slicer_calls or {}
    if kiln_tree is not None:
        kiln_modules = kiln_tree.modules()
        kiln_commands = kiln_tree.commands()
        kiln_plugins = kiln_tree.plugins()
    else:
        kiln_modules, kiln_commands, kiln_plugins = {}, {}, []
    secs = sections(stock, kiln, kiln_modules, extra_modules)
    mac = macros(stock, kiln, kiln_plugins, kiln_commands, kiln_modules,
                 slicer_calls)
    report = {
        "tool": "kiln-cfgdiff",
        "inputs": {"stock": _input_info(stock), "kiln": _input_info(kiln)},
        "kinematics": {"stock": kinematics(stock), "kiln": kinematics(kiln)},
        "build_volume": {"stock": build_volume(stock),
                         "kiln": build_volume(kiln)},
        "mcus": {"stock": mcus(stock), "kiln": mcus(kiln)},
        "steppers": steppers(stock, kiln),
        "heaters": heaters(stock, kiln),
        "fans": {"stock": fans(stock), "kiln": fans(kiln)},
        "sensors": {"stock": sensors(stock, kiln_modules),
                    "kiln": sensors(kiln, kiln_modules)},
        "sections": secs,
        "section_groups": {"stock_only": _group_counts(secs["stock_only"]),
                           "kiln_only": _group_counts(secs["kiln_only"]),
                           "both": _group_counts(secs["both"])},
        "macros": mac,
        "pins": pins(stock, kiln),
        "kiln_plugins": [{"name": p["name"], "default_on": p["default_on"],
                          "macros": sorted(p["cfg"].macros())}
                         for p in kiln_plugins],
        "slicer_sources": [],
    }
    report["carry_over"] = carry_over(stock, kiln, secs, mac, kiln_modules)
    return report

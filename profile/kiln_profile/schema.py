"""The device profile format and its validator (standard library only).

The format is described here as data (SPEC), in a small JSON-schema-like
style: each key has a type, whether it is required, and optional enum,
pattern or nested fields. validate() checks a loaded profile against it and
then runs the checks that span several fields (partition roles, A/B slots,
MCU names, ...).

A string value that starts with "TODO" is accepted in place of any scalar
value: `kiln-profile init` writes such placeholders for what a survey can't
know. They are reported as warnings, and as errors with --strict.
"""

import re
import tomllib
from dataclasses import dataclass

from . import PROFILE_VERSION

ARCHES = ["mips", "arm", "aarch64", "riscv"]
PART_ROLES = [
    "bootloader",       # boot loader stored in a partition
    "boot",             # boot files (FAT /boot, U-Boot script, kernel files)
    "kernel",           # the only kernel partition (no A/B)
    "kernel_a", "kernel_b",
    "rootfs",           # the only root file system (no A/B)
    "rootfs_a", "rootfs_b",
    "boot_flag",        # A/B selector read by the boot loader
    "data",             # persistent user data (/data)
    "recovery",         # a separate recovery system
    "recovery_kernel",
    "vendor",           # vendor files kept (calibration, MAC, licences)
    "other",
]
SINGLE_ROLES = {"bootloader", "boot", "kernel", "kernel_a", "kernel_b", "rootfs",
                "rootfs_a", "rootfs_b", "boot_flag", "data", "recovery",
                "recovery_kernel"}
STAGES = ["survey", "kernel", "klipper", "screen", "updates", "plugins"]
STAGE_STATES = ["todo", "in-progress", "done", "n/a"]
KINEMATICS = ["cartesian", "corexy", "corexz", "hybrid_corexy", "hybrid_corexz",
              "delta", "deltesian", "polar", "rotary_delta", "winch", "limited_cartesian",
              "limited_corexy", "limited_corexz", "none"]

SLUG = r"^[a-z0-9][a-z0-9-]*$"


@dataclass
class F:
    """One field: type is a name or a tuple of names (str, int, float,
    bool, size, table, list); items/fields describe list items and table
    members."""
    type: object
    required: bool = False
    enum: list = None
    pattern: str = None
    items: "F" = None
    fields: dict = None
    open: bool = False       # table: unknown keys only warn
    doc: str = ""


def T(fields, required=False, open=False, doc=""):
    return F("table", required=required, fields=fields, open=open, doc=doc)


def L(items, required=False, doc=""):
    return F("list", required=required, items=items, doc=doc)


KERNEL_FIELDS = {
    "name": F("str", doc="Short name, for extra kernels"),
    "release": F("str", doc="uname -r of this kernel"),
    "source": F("str", doc="Source tree (URL or path)"),
    "source_ref": F("str", doc="Commit or tag of the source"),
    "defconfig": F("str", doc="Base defconfig"),
    "config_fragment": F("str", doc="Config fragment merged on top"),
    "dts": F("str", doc="Board device tree source"),
    "image_format": F("str", enum=["uimage", "zimage", "image", "fit", "vmlinux", "other"]),
    "load_addr": F("str", pattern=r"^0x[0-9a-fA-F]+$"),
    "default": F("bool"),
    "cmdline_expect": L(F("str"), doc="Words the running kernel's /proc/cmdline must hold"),
    "notes": F("str"),
}

SPEC = {
    "profile_version": F("int", required=True, enum=[PROFILE_VERSION]),
    "device": T({
        "name": F("str", required=True),
        "vendor": F("str", required=True),
        "model": F("str", required=True),
        "id": F("str", required=True, pattern=SLUG),
        "dt_model": F("str", doc="/proc/device-tree/model under Kiln's kernel"),
        "dt_compatible": L(F("str")),
        "notes": F("str"),
    }, required=True),
    "soc": T({
        "name": F("str", required=True),
        "arch": F("str", required=True, enum=ARCHES),
        "endianness": F("str", required=True, enum=["little", "big"]),
        "cores": F("int"),
        "ram_mb": F("int", required=True),
        "ram_variants_mb": L(F("int")),
        "compatible": L(F("str")),
        "cpu_flags": L(F("str"), doc="CPU features (fpu, nan2008, neon, ...)"),
        "cflags": F("str", doc="Compiler flags the toolchain ends up with"),
        "toolchain": T({
            "libc": F("str", enum=["glibc", "musl", "uclibc"]),
            "kernel_headers": F("str"),
            "br2": L(F("str", pattern=r"^(# )?BR2_[A-Za-z0-9_]+(=.*| is not set)$"),
                     doc="Buildroot arch/toolchain lines for the defconfig"),
        }),
        "notes": F("str"),
    }, required=True),
    "storage": T({
        "type": F("str", required=True, enum=["emmc", "nand", "sd", "spi-nor", "usb"]),
        "device": F("str"),
        "table": F("str", enum=["gpt", "mbr", "mtd", "fixed", "none"]),
        "reserved_head": F("size", doc="Raw area before the first partition (boot loader)"),
        "size_bytes": F("int"),
        "partitions": L(T({
            "number": F("int"),
            "name": F("str", required=True),
            "label": F("str"),
            "size": F("size", required=True),
            "start_lba": F("int"),
            "role": F("str", required=True, enum=PART_ROLES),
            "fs": F("str"),
            "mount": F("str"),
            "notes": F("str"),
        }), required=True),
        "notes": F("str"),
    }, required=True),
    "boot": T({
        "bootloader": F("str", required=True, enum=["u-boot", "vendor-u-boot", "vendor", "other"]),
        "bootloader_version": F("str"),
        "kiln_bootloader": F("str", enum=["none", "opt-in", "default"]),
        "kernel_start": F("str", required=True, enum=["own-u-boot", "chainload", "vendor-kernel"]),
        "slot_select": F("str"),
        "fallback": F("str"),
        "console": F("str"),
        "vendor_kernel": T({
            "release": F("str"),
            "image_format": F("str"),
            "cmdline": F("str"),
            "notes": F("str"),
        }),
        "kernel": T(KERNEL_FIELDS, required=True),
        "extra_kernels": L(T(KERNEL_FIELDS)),
        "notes": F("str"),
    }, required=True),
    "mcus": L(T({
        "name": F("str", required=True),
        "klipper_name": F("str", pattern=r"^mcu( [a-z0-9_]+)?$",
                          doc="Klipper section/object name: mcu or 'mcu NAME'"),
        "chip": F("str", required=True),
        "klipper_mcu": F("str", doc="MCU constant Klipper reports (mcu_constants.MCU)"),
        "connection": F("str", required=True, enum=["serial", "usb", "can"]),
        "bus": F("str", enum=["uart", "rs485", "rs232", "usb", "can", "i2c", "spi"]),
        "path": F("str"),
        "baud": F("int"),
        "canbus_uuid": F("str"),
        "firmware": F("str", required=True, enum=["klipper", "vendor"]),
        "firmware_options": L(F("str", enum=["klipper", "vendor"])),
        "flash_method": F("str", enum=["rom-bootloader", "vendor-bootloader", "katapult",
                                       "dfu", "swd", "sd-card", "none", "other"]),
        "flash_tool": F("str"),
        "required": F("bool", doc="Klipper needs it connected (default true)"),
        "notes": F("str"),
    })),
    "display": T({
        "present": F("bool", required=True),
        "resolution": F("str", pattern=r"^[0-9]+x[0-9]+$"),
        "bpp": F("int", enum=[16, 24, 32]),
        "interface": F("str"),
        "panel": F("str"),
        "api": F("str", enum=["fbdev", "drm", "none"]),
        "fb_device": F("str"),
        "drm_device": F("str"),
        "touch_controller": F("str"),
        "touch_name": F("str", doc="Input device name in /proc/bus/input/devices"),
        "touch_device": F("str"),
        "rotation": F("int", enum=[0, 90, 180, 270]),
        "ui_process": F("str", doc="Process name of the screen UI"),
        "notes": F("str"),
    }, required=True),
    "klipper": T({
        "stock_config": F("str"),
        "stock_config_dir": F("str"),
        "stock_host": F("str"),
        "config_dir": F("str"),
        "kiln_config": F("str"),
        "kinematics": F("str", required=True, enum=KINEMATICS),
        "host": F("str", enum=["klippy", "kiln-host"]),
        "notes": F("str"),
    }, required=True),
    "features": T({
        "mmu": F("str", enum=["none", "ifs", "afc", "happy-hare", "other"]),
        "mmu_slots": F("int"),
        "camera": F(("str", "bool")),
        "nfc": F(("str", "bool")),
        "power_relay": F(("str", "bool")),
        "sound": F(("str", "bool")),
        "load_cell": F(("str", "bool")),
        "filament_sensor": F(("str", "bool")),
        "wifi": F(("str", "bool")),
        "ethernet": F(("str", "bool")),
        "chamber_light": F(("str", "bool")),
        "notes": F("str"),
    }, open=True),
    "updates": T({
        "ab_slots": F("bool", required=True),
        "main_slot": F("str", enum=["a", "b"]),
        "recovery_location": F("str", enum=["slot_a", "slot_b", "partition", "none"]),
        "boot_flag": F("str"),
        "rootfs_format": F("str"),
        "rootfs_max": F("size"),
        "update_agent": L(F("str"), doc="Process names of the update agent"),
        "update_format": F("str"),
        "notes": F("str"),
    }, required=True),
    "kiln": T({
        "helixscreen": F("bool", required=True),
        "recovery": F("bool", required=True),
        "ab_updates": F("bool", required=True),
        "kiln_host": F("bool", required=True),
        "plugins": F("bool"),
        "plugin_object": F("str"),
        "plugin_api_min": F("str", pattern=r"^[0-9]+\.[0-9]+$"),
        "web_ui": L(F("str", enum=["fluidd", "mainsail"])),
        "status": T({s: F("str", enum=STAGE_STATES) for s in STAGES}, required=True),
        "notes": F("str"),
    }, required=True),
}

_SIZE_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([KMGT]?)(i?B)?\s*$", re.IGNORECASE)
_UNITS = {"": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3, "T": 1024 ** 4}


def parse_size(v):
    """Bytes from an int, a string like '8MiB', '100M', '1G', or None for
    'rest' (the partition takes what is left). ValueError otherwise."""
    if isinstance(v, bool):
        raise ValueError("not a size")  # noqa: TRY004 - callers catch ValueError
    if isinstance(v, int):
        if v < 0:
            raise ValueError("negative size")
        return v
    if isinstance(v, str):
        if v.strip().lower() == "rest":
            return None
        m = _SIZE_RE.match(v)
        if m:
            n = float(m.group(1)) * _UNITS[m.group(2).upper()]
            if n == int(n):
                return int(n)
    raise ValueError(f"not a size: {v!r} (use bytes, '8MiB', '1GiB' or 'rest')")


def format_size(n):
    if n is None:
        return "rest"
    for unit, mul in (("GiB", 1024 ** 3), ("MiB", 1024 ** 2), ("KiB", 1024)):
        if n >= mul and n % mul == 0:
            return f"{n // mul}{unit}"
    return str(n)


def is_todo(v):
    return isinstance(v, str) and v.lstrip().upper().startswith("TODO")


@dataclass
class Issue:
    level: str      # "error" or "warning"
    path: str
    message: str

    def __str__(self):
        return f"{self.level}: {self.path or '(top)'}: {self.message}"


def _tname(v):
    return {bool: "boolean", int: "integer", float: "number", str: "string",
            list: "list", dict: "table"}.get(type(v), type(v).__name__)


def _check(value, spec, path, out, todos):
    types = spec.type if isinstance(spec.type, tuple) else (spec.type,)
    if is_todo(value) and not set(types) & {"table", "list"}:
        todos.append(path)
        out.append(Issue("warning", path, f"placeholder: {value}"))
        return
    ok = False
    for t in types:
        if t == "str" and isinstance(value, str) or t == "int" and isinstance(value, int) and not isinstance(value, bool) or t == "float" and isinstance(value, (int, float)) and not isinstance(value, bool) or t == "bool" and isinstance(value, bool) or t == "table" and isinstance(value, dict) or t == "list" and isinstance(value, list):
            ok = True
        elif t == "size":
            try:
                parse_size(value)
                ok = True
            except ValueError as e:
                out.append(Issue("error", path, str(e)))
                return
    if not ok:
        want = " or ".join({"str": "a string", "int": "an integer", "float": "a number",
                            "bool": "true or false", "table": "a table", "list": "a list",
                            "size": "a size"}[t] for t in types)
        out.append(Issue("error", path, f"expected {want}, got {_tname(value)} {value!r}"))
        return
    if spec.enum is not None and value not in spec.enum:
        out.append(Issue("error", path, f"{value!r} is not one of: "
                         + ", ".join(repr(e) for e in spec.enum)))
    if spec.pattern and isinstance(value, str) and not re.search(spec.pattern, value):
        out.append(Issue("error", path, f"{value!r} does not match {spec.pattern}"))
    if isinstance(value, dict) and spec.fields is not None:
        _check_table(value, spec, path, out, todos)
    if isinstance(value, list) and spec.items is not None:
        for i, item in enumerate(value):
            _check(item, spec.items, f"{path}[{i}]", out, todos)


def _check_table(value, spec, path, out, todos):
    for key, fspec in spec.fields.items():
        sub = f"{path}.{key}" if path else key
        if key not in value:
            if fspec.required:
                out.append(Issue("error", sub, "missing (required)"))
            continue
        _check(value[key], fspec, sub, out, todos)
    for key in value:
        if key not in spec.fields:
            sub = f"{path}.{key}" if path else key
            if spec.open:
                out.append(Issue("warning", sub, "not a known key (kept)"))
            else:
                out.append(Issue("error", sub, "unknown key (typo?) - known: "
                                 + ", ".join(spec.fields)))


def _cross_checks(p, out):
    def err(path, msg):
        out.append(Issue("error", path, msg))

    def warn(path, msg):
        out.append(Issue("warning", path, msg))

    def real(v):
        return v is not None and not is_todo(v)

    storage = p.get("storage") if isinstance(p.get("storage"), dict) else {}
    parts = storage.get("partitions") if isinstance(storage.get("partitions"), list) else []
    parts = [x for x in parts if isinstance(x, dict)]
    roles = {}
    names = set()
    numbers = set()
    for i, part in enumerate(parts):
        where = f"storage.partitions[{i}]"
        name = part.get("name")
        if name in names and not is_todo(name):
            err(where + ".name", f"duplicate partition name {name!r}")
        names.add(name)
        num = part.get("number")
        if isinstance(num, int) and not isinstance(num, bool):
            if num in numbers:
                err(where + ".number", f"duplicate partition number {num}")
            numbers.add(num)
        role = part.get("role")
        if role in SINGLE_ROLES and role in roles:
            err(where + ".role", f"role {role!r} already used by {roles[role]!r}")
        roles.setdefault(role, name)
        try:
            size = parse_size(part.get("size", 0))
        except ValueError:
            size = 0
        if size is None and i != len(parts) - 1:
            err(where + ".size", "'rest' is only allowed on the last partition")
    # start_lba order and overlap
    prev_end, prev_name = None, None
    for i, part in enumerate(parts):
        lba = part.get("start_lba")
        if not isinstance(lba, int) or isinstance(lba, bool):
            prev_end = None
            continue
        if prev_end is not None and lba < prev_end:
            err(f"storage.partitions[{i}].start_lba",
                f"starts at LBA {lba:#x}, inside {prev_name!r} (ends at {prev_end:#x})")
        try:
            size = parse_size(part.get("size", 0))
        except ValueError:
            size = None
        prev_end = lba + size // 512 if isinstance(size, int) else None
        prev_name = part.get("name")

    kiln = p.get("kiln") if isinstance(p.get("kiln"), dict) else {}
    upd = p.get("updates") if isinstance(p.get("updates"), dict) else {}
    boot = p.get("boot") if isinstance(p.get("boot"), dict) else {}
    if kiln.get("ab_updates") is True:
        if upd.get("ab_slots") is False:
            err("updates.ab_slots", "kiln.ab_updates is true but updates.ab_slots is false")
        for r in ("rootfs_a", "rootfs_b"):
            if r not in roles:
                err("storage.partitions", f"kiln.ab_updates needs a partition with role {r!r}")
        if boot.get("kernel_start") != "own-u-boot":
            for r in ("kernel_a", "kernel_b"):
                if r not in roles:
                    warn("storage.partitions", f"A/B updates usually need role {r!r} "
                         "(unless the kernel is read from the root file system)")
        if "boot_flag" not in roles and upd.get("boot_flag") is None:
            warn("updates.boot_flag", "A/B updates: say how the boot loader picks a slot "
                 "(boot_flag partition or updates.boot_flag)")
    if kiln.get("recovery") is True:
        loc = upd.get("recovery_location")
        if is_todo(loc):
            pass
        elif loc is None or loc == "none":
            err("updates.recovery_location", "kiln.recovery is true: say where the "
                "recovery OS lives (slot_a, slot_b or partition)")
        elif loc == "partition" and "recovery" not in roles:
            err("storage.partitions", "recovery_location is 'partition' but no "
                "partition has role 'recovery'")
        elif loc in ("slot_a", "slot_b"):
            want = "rootfs_" + loc[-1]
            if want not in roles:
                err("storage.partitions", f"recovery_location is {loc!r} but no "
                    f"partition has role {want!r}")
            main = upd.get("main_slot")
            if real(main) and main == loc[-1]:
                err("updates.main_slot", f"the main OS and the recovery OS can't both "
                    f"use slot {main.upper()}")
    if kiln.get("ab_updates") is True and "data" not in roles:
        warn("storage.partitions", "no partition with role 'data': Kiln keeps config, "
             "logs and plugins on a data partition")

    disp = p.get("display") if isinstance(p.get("display"), dict) else {}
    if disp.get("present") is True:
        if "resolution" not in disp:
            err("display.resolution", "missing (required when display.present is true)")
    elif disp.get("present") is False and kiln.get("helixscreen") is True:
        err("kiln.helixscreen", "HelixScreen needs a display (display.present is false)")

    mcus = p.get("mcus") if isinstance(p.get("mcus"), list) else []
    seen, kseen = set(), set()
    for i, m in enumerate(mcus):
        if not isinstance(m, dict):
            continue
        where = f"mcus[{i}]"
        n = m.get("name")
        if n in seen and not is_todo(n):
            err(where + ".name", f"duplicate MCU name {n!r}")
        seen.add(n)
        kn = m.get("klipper_name")
        if real(kn):
            if kn in kseen:
                err(where + ".klipper_name", f"duplicate Klipper name {kn!r}")
            kseen.add(kn)
        fw = [m.get("firmware")] + list(m.get("firmware_options") or [])
        if "klipper" in fw and not real(kn) and not is_todo(kn):
            err(where + ".klipper_name", "needed when the MCU runs (or can run) Klipper "
                "firmware: 'mcu' or 'mcu NAME'")
        if m.get("connection") == "serial":
            if "path" not in m:
                err(where + ".path", "needed for a serial MCU")
            if m.get("firmware") == "klipper" and "baud" not in m:
                err(where + ".baud", "needed for a serial Klipper MCU")
        if m.get("connection") == "can" and m.get("firmware") == "klipper" \
                and "canbus_uuid" not in m:
            warn(where + ".canbus_uuid", "a CAN Klipper MCU is found by its canbus_uuid")
    if mcus and not any(isinstance(m, dict) and m.get("klipper_name") == "mcu" for m in mcus):
        warn("mcus", "no MCU is Klipper's main 'mcu'")

    soc = p.get("soc") if isinstance(p.get("soc"), dict) else {}
    ram = soc.get("ram_mb")
    if isinstance(ram, int) and not isinstance(ram, bool) and ram < 256:
        warn("soc.ram_mb", f"{ram} MiB: Kiln OS is made to run in 256 MiB")

    status = kiln.get("status") if isinstance(kiln.get("status"), dict) else {}
    for s in STAGES:
        if s not in status:
            err(f"kiln.status.{s}", "missing (one entry per stage: " + ", ".join(STAGES) + ")")
    if kiln.get("plugins") is True and not real(kiln.get("plugin_object")):
        warn("kiln.plugin_object", "kiln.plugins is true: name the Klipper object "
             "(Kiln: ad5x_plugins)")


def validate(profile):
    """Issues found in a loaded profile (dict). Errors first."""
    out, todos = [], []
    if not isinstance(profile, dict):
        return [Issue("error", "", "a profile is a TOML table")]
    _check_table(profile, T(SPEC), "", out, todos)
    _cross_checks(profile, out)
    out.sort(key=lambda i: i.level != "error")
    return out


def load(path):
    """Read a profile file; raises ValueError with a readable message."""
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        raise ValueError(f"{path}: not valid TOML: {e}") from None
    except OSError as e:
        raise ValueError(f"{path}: {e.strerror}") from None

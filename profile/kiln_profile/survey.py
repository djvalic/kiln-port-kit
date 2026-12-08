"""Build a first device profile from kiln-survey output.

Reads survey.json (schema 1), on its own or inside the survey's .tar.gz
(the archive is read in memory, never unpacked). What a survey can't know
(vendor, kinematics, how Kiln will boot, flash methods, ...) becomes a
"TODO(port): ..." value, which `kiln-profile validate` reports.
"""

import json
import re
import tarfile

from . import PROFILE_VERSION
from .schema import STAGES

MAX_JSON = 32 * 1024 * 1024

ROLE_GUESSES = [
    (r"^(kernel|boot)_?a$|^kernel1?$", "kernel_a"),
    (r"^(kernel|boot)_?b$|^kernel2$", "kernel_b"),
    (r"^(rootfs|system|root)_?a$|^rootfs1?$|^system$", "rootfs_a"),
    (r"^(rootfs|system|root)_?b$|^rootfs2$", "rootfs_b"),
    (r"^(ota|misc|bootflag|slot)$", "boot_flag"),
    (r"^(userdata|data|user)$", "data"),
    (r"^recovery$", "recovery"),
    (r"^(boot|bootfs)$", "boot"),
    (r"^(u-?boot|spl|bootloader|xboot|loader)$", "bootloader"),
    (r"^(usershare|vendor|factory|persist|env|config)$", "vendor"),
]

ARCH_MAP = {
    "mips": "mips", "mipsel": "mips", "mips32": "mips",
    "arm": "arm", "armv7l": "arm", "armv7": "arm", "armv6l": "arm", "armhf": "arm",
    "aarch64": "aarch64", "arm64": "aarch64",
    "riscv64": "riscv", "riscv32": "riscv", "riscv": "riscv",
}


def todo(what=""):
    return f"TODO(port): {what}" if what else "TODO(port)"


def read_survey(path):
    """The survey dict from survey.json or a .tar.gz holding one."""
    if tarfile.is_tarfile(path):
        with tarfile.open(path, "r:*") as tf:
            members = [m for m in tf.getmembers()
                       if m.isfile() and m.name.rsplit("/", 1)[-1] == "survey.json"]
            if not members:
                raise ValueError(f"{path}: no survey.json in the archive")
            members.sort(key=lambda m: m.name.count("/"))
            m = members[0]
            if m.size > MAX_JSON:
                raise ValueError(f"{path}: {m.name} is too large ({m.size} bytes)")
            data = tf.extractfile(m).read()
    else:
        with open(path, "rb") as f:
            data = f.read(MAX_JSON + 1)
        if len(data) > MAX_JSON:
            raise ValueError(f"{path}: too large for a survey.json")
    try:
        survey = json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError(f"{path}: not valid JSON: {e}") from None
    if not isinstance(survey, dict):
        raise ValueError(f"{path}: survey.json must hold a JSON object")  # noqa: TRY004
    schema = survey.get("schema", 1)
    if schema != 1:
        raise ValueError(f"{path}: survey schema {schema!r}, this tool reads schema 1")
    return survey


def _d(v):
    return v if isinstance(v, dict) else {}


def _l(v):
    return v if isinstance(v, list) else []


def slugify(s):
    s = re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-")
    return s or "todo-printer"


def guess_role(name):
    n = (name or "").lower()
    for pat, role in ROLE_GUESSES:
        if re.search(pat, n):
            return role
    return None


def ram_from_kb(kb):
    """Board RAM in MiB: MemTotal rounded up to a power of two (the kernel
    keeps some memory for itself and reserved regions)."""
    mib = kb / 1024
    p = 32
    while p < mib:
        p *= 2
    return p


def _pick_storage(storage):
    devs = [d for d in _l(storage) if isinstance(d, dict)]
    devs = [d for d in devs if _l(d.get("partitions"))] or devs
    if not devs:
        return {}
    order = {"emmc": 0, "nand": 1, "sd": 2}
    devs.sort(key=lambda d: (order.get(str(d.get("type", "")).lower(), 9),
                             -int(d.get("size_bytes") or 0)))
    return devs[0]


def _touch_name(touch):
    if isinstance(touch, str):
        return touch
    if isinstance(touch, dict):
        return touch.get("name") or touch.get("device")
    if isinstance(touch, list) and touch:
        return _touch_name(touch[0])
    return None


def _touch_device(touch):
    if isinstance(touch, dict):
        return touch.get("device") or touch.get("path")
    if isinstance(touch, list) and touch:
        return _touch_device(touch[0])
    return None


def from_survey(s):
    """A profile dict filled from a survey dict."""
    soc = _d(s.get("soc"))
    kern = _d(s.get("kernel"))
    disp = _d(s.get("display"))
    kl = _d(s.get("klipper"))

    dt_model = kern.get("dt_model")
    dt_compat = [c for c in _l(kern.get("dt_compatible")) if isinstance(c, str)]
    name = dt_model or todo("printer name")
    dev = {
        "name": name,
        "vendor": todo("vendor"),
        "model": todo("model"),
        "id": slugify(dt_model) if dt_model else "todo-printer",
        "dt_model": todo(f"Kiln's own device tree model (stock reports {dt_model!r})")
        if dt_model else todo(),
    }
    if dt_compat:
        dev["dt_compatible"] = dt_compat

    arch_raw = str(soc.get("arch") or "").lower()
    arch = ARCH_MAP.get(arch_raw)
    endian = "little" if arch in ("aarch64", "riscv", "arm") else todo("little or big")
    if arch_raw == "mipsel":
        endian = "little"
    socd = {
        "name": soc.get("model") or soc.get("cpu_model") or todo("SoC name"),
        "arch": arch or todo(f"mips | arm | aarch64 | riscv (survey: {arch_raw or '?'})"),
        "endianness": endian,
    }
    if isinstance(soc.get("cores"), int):
        socd["cores"] = soc["cores"]
    mem = s.get("memory_kb")
    socd["ram_mb"] = ram_from_kb(mem) if isinstance(mem, (int, float)) and mem > 0 \
        else todo("RAM in MiB")
    compat = [c for c in _l(soc.get("compatible")) if isinstance(c, str)]
    if compat:
        socd["compatible"] = compat
    socd["cflags"] = todo("compiler flags for this CPU")
    socd["toolchain"] = {
        "libc": "glibc",
        "kernel_headers": todo(f"oldest kernel to run on (stock: {kern.get('release', '?')})"),
        "br2": [],
    }
    if soc.get("cpu_model"):
        socd["notes"] = f"cpu model (survey): {soc['cpu_model']}"

    sdev = _pick_storage(s.get("storage"))
    stype = str(sdev.get("type", "")).lower()
    storage = {
        "type": stype if stype in ("emmc", "nand", "sd", "spi-nor", "usb") else todo("emmc | nand | sd"),
        "device": sdev.get("device") or todo("disk device"),
        "table": todo("gpt | mbr | mtd | fixed"),
    }
    if isinstance(sdev.get("size_bytes"), int):
        storage["size_bytes"] = sdev["size_bytes"]
    parts = []
    for i, p in enumerate(_l(sdev.get("partitions"))):
        if not isinstance(p, dict):
            continue
        label = p.get("label") or ""
        pname = label or p.get("name") or f"part{i + 1}"
        role = guess_role(label) or guess_role(p.get("name"))
        m = re.search(r"(?:p|[a-z])(\d+)$", str(p.get("name") or ""))
        part = {"number": int(m.group(1)) if m else i + 1, "name": pname}
        if label:
            part["label"] = label
        size = p.get("size_bytes")
        part["size"] = size if isinstance(size, int) and size >= 0 else todo("size")
        part["role"] = role or "other"
        if p.get("fs"):
            part["fs"] = p["fs"]
        if p.get("mount"):
            part["mount"] = p["mount"]
        part["notes"] = (todo("check the role (guessed from the name)") if role
                         else todo("what is this partition for?"))
        if p.get("name") and p.get("name") != pname:
            part["notes"] += f"; device {p['name']}"
        parts.append(part)
    if not parts:
        parts.append({"name": todo(), "size": todo(), "role": "other"})
    storage["partitions"] = parts

    cmdline = kern.get("cmdline") or ""
    m = re.search(r"(?:^|\s)console=(\S+)", cmdline)
    boot = {
        "bootloader": todo("u-boot | vendor-u-boot | vendor | other"),
        "kiln_bootloader": "none",
        "kernel_start": todo("own-u-boot | chainload | vendor-kernel"),
        "slot_select": todo("how the boot loader picks a slot"),
        "fallback": todo("what happens when a slot fails"),
        "console": m.group(1) if m else todo("serial console"),
        "vendor_kernel": {
            "release": kern.get("release") or todo(),
            "image_format": todo(),
            "cmdline": cmdline or todo(),
        },
        "kernel": {
            "release": todo("Kiln's kernel release"),
            "source": todo("kernel source"),
            "defconfig": todo(),
            "dts": todo(),
            "image_format": todo(),
            "cmdline_expect": [],
        },
    }

    mcus = []
    for i, mc in enumerate(_l(kl.get("mcus"))):
        if not isinstance(mc, dict):
            continue
        kname = str(mc.get("name") or ("mcu" if i == 0 else f"mcu mcu{i}"))
        if kname != "mcu" and not kname.startswith("mcu "):
            kname = "mcu " + kname
        short = "mainboard" if kname == "mcu" else kname[4:]
        serial = mc.get("serial") or ""
        if "can" in str(mc.get("connection", "")).lower() or mc.get("canbus_uuid"):
            conn = "can"
        elif re.search(r"ttyACM|ttyUSB|/serial/by-", serial):
            conn = "usb"
        else:
            conn = "serial"
        entry = {
            "name": short,
            "klipper_name": kname if re.match(r"^mcu( [a-z0-9_]+)?$", kname) else todo(kname),
            "chip": todo("MCU chip"),
            "connection": conn,
        }
        if serial:
            entry["path"] = serial
        elif conn != "can":
            entry["path"] = todo("serial device")
        baud = mc.get("baud")
        if isinstance(baud, int):
            entry["baud"] = baud
        elif isinstance(baud, str) and baud.isdigit():
            entry["baud"] = int(baud)
        elif conn == "serial":
            entry["baud"] = todo("baud rate")
        if mc.get("canbus_uuid"):
            entry["canbus_uuid"] = str(mc["canbus_uuid"])
        entry["firmware"] = "klipper"
        entry["flash_method"] = todo("how this board is flashed")
        entry["required"] = True
        entry["notes"] = todo("stock runs vendor Klipper firmware here: check it can run mainline")
        mcus.append(entry)
    known = {m.get("path") for m in mcus}
    for sp in _l(s.get("serial_ports")):
        if isinstance(sp, dict) and sp.get("used_by_klipper") and sp.get("path") not in known:
            mcus.append({
                "name": slugify(str(sp.get("path", "port")).rsplit("/", 1)[-1]),
                "chip": todo(),
                "connection": "serial",
                "path": sp.get("path") or todo(),
                "firmware": "vendor",
                "required": False,
                "notes": todo("Klipper opens this port but no [mcu] names it: an extra board?"),
            })

    fbs = [f for f in _l(disp.get("framebuffers")) if isinstance(f, dict)]
    fb = fbs[0] if fbs else {}
    drm = disp.get("drm")
    touch = disp.get("touch")
    display = {"present": bool(fbs or drm)}
    if display["present"]:
        res = str(fb.get("resolution") or "").replace(",", "x")
        display["resolution"] = res if re.match(r"^[0-9]+x[0-9]+$", res) else todo("WxH")
        if fb.get("bpp") in (16, 24, 32):
            display["bpp"] = fb["bpp"]
        display["interface"] = todo("lvds | mipi-dsi | rgb | spi | hdmi")
        display["api"] = "drm" if drm else "fbdev"
        if fb.get("name"):
            display["fb_device"] = "/dev/" + fb["name"] if not str(fb["name"]).startswith("/") \
                else fb["name"]
        tn = _touch_name(touch)
        display["touch_controller"] = todo("touch chip")
        display["touch_name"] = tn or todo("input device name")
        td = _touch_device(touch)
        if td:
            display["touch_device"] = td
        display["rotation"] = 0
        display["ui_process"] = "helix-screen"
    else:
        display["notes"] = todo("the survey found no framebuffer or DRM device")

    cdir = kl.get("config_dir")
    files = [f for f in _l(kl.get("files")) if isinstance(f, str)]
    klipper = {
        "stock_config": (cdir.rstrip("/") + "/printer.cfg")
        if cdir and any(f.rsplit("/", 1)[-1] == "printer.cfg" for f in files)
        else todo("stock printer.cfg"),
        "stock_config_dir": cdir or todo(),
        "stock_host": f"Klipper {kl['version']}" if kl.get("version") else todo(),
        "config_dir": "/home/klipper/printer_data/config",
        "kiln_config": todo(f"klipper/{dev['id']}.cfg"),
        "kinematics": kl.get("kinematics") or todo("cartesian | corexy | ..."),
        "host": "klippy",
    }

    net = _d(s.get("network"))
    ifaces = net.get("interfaces")
    names = []
    if isinstance(ifaces, list):
        names = [i.get("name") if isinstance(i, dict) else i for i in ifaces]
    elif isinstance(ifaces, dict):
        names = list(ifaces)
    names = [str(n) for n in names if n]
    features = {
        "mmu": todo("none | ifs | afc | ..."),
        "camera": todo(),
        "nfc": todo(),
        "power_relay": todo(),
        "sound": todo(),
        "filament_sensor": todo(),
        "wifi": True if any(n.startswith("wl") for n in names) else todo(),
        "ethernet": True if any(n.startswith(("eth", "en")) for n in names) else todo(),
    }

    updates = {
        "ab_slots": todo("true when the disk has two kernel/rootfs slots") if not
        ({"rootfs_a", "rootfs_b"} <= {p["role"] for p in parts}) else True,
        "main_slot": "b",
        "recovery_location": todo("slot_a | slot_b | partition | none"),
        "boot_flag": todo(),
        "rootfs_format": "squashfs",
        "rootfs_max": todo(),
        "update_agent": ["S68ad5x-update-agent", "kiln-agent"],
    }
    has_ab = {"rootfs_a", "rootfs_b"} <= {p["role"] for p in parts}
    kiln = {
        "helixscreen": display["present"],
        "recovery": True,
        "ab_updates": True if has_ab else todo("true once the disk has rootfs_a/rootfs_b slots"),
        "kiln_host": False,
        "plugins": True,
        "plugin_object": "ad5x_plugins",
        "web_ui": ["fluidd", "mainsail"],
        "status": {st: ("done" if st == "survey" else "todo") for st in STAGES},
    }
    out = {
        "profile_version": PROFILE_VERSION,
        "device": dev,
        "soc": socd,
        "storage": storage,
        "boot": boot,
    }
    if mcus:
        out["mcus"] = mcus
    out.update({"display": display, "klipper": klipper, "features": features,
                "updates": updates, "kiln": kiln})
    return out


HEADER = """Kiln OS device profile, made by `kiln-profile init` from a kiln-survey
file. Every "TODO(port)" value is something the survey could not know:
fill it in (devices/template.toml explains each field), then run
`kiln-profile validate --strict` on this file."""

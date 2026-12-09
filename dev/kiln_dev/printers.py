"""The printers a Kiln OS checkout can build: buildroot/configs/*_defconfig.

A NAME_defconfig is a printer's main image; NAME_recovery_defconfig, when
there, is its recovery OS (built first: the main image carries it). No
device-file format is needed for this list.
"""

import glob
import os
import re


def printers(repo):
    """[{name, defconfig, recovery (defconfig or None), board}] sorted"""
    configs = {}
    for path in glob.glob(repo.p("buildroot", "configs", "*_defconfig")):
        configs[os.path.basename(path)[:-len("_defconfig")]] = path
    out = []
    for name in sorted(configs):
        if name.endswith("_recovery"):
            continue
        rec = name + "_recovery"
        out.append({
            "name": name,
            "defconfig": name + "_defconfig",
            "recovery": rec + "_defconfig" if rec in configs else None,
            "board": board_of(configs[name]),
        })
    return out


def board_of(defconfig_path):
    """The board folder the defconfig names (BR2_ROOTFS_OVERLAY or the
    post-build script's folder), for the listing only"""
    try:
        text = open(defconfig_path).read()
    except OSError:
        return None
    m = re.search(r"board/([A-Za-z0-9_.-]+)/", text)
    return m.group(1) if m else None


def find(repo, name):
    for p in printers(repo):
        if p["name"] == name:
            return p
    names = ", ".join(p["name"] for p in printers(repo)) or "none"
    raise KeyError("no printer '%s' in buildroot/configs (there: %s)" % (name, names))


# The boards' firmware (kiln-dev build PRINTER --mcu): the checkout's
# tools/build_mcu.sh --printer NAME, with ARGS added, built with
# TOOLCHAIN: "system" (the image's Debian gcc-arm-none-eabi 14.2 with
# newlib and libstdc++) or a pinned Arm GNU toolchain from ARM_TOOLCHAINS
# (fetched into /work/toolchains once, sha256 checked). A checkout can
# name its own in tools/arm_toolchain.version (one line: a key of
# ARM_TOOLCHAINS or "system"); --arm-toolchain overrides both.
MCU = {
    "ad5x": {"args": [], "toolchain": "system"},
    "creator5": {"args": [], "toolchain": "system"},
}

ARM_TOOLCHAINS = {
    "10.3-2021.10": {
        "url": "https://developer.arm.com/-/media/Files/downloads/gnu-rm/10.3-2021.10/"
               "gcc-arm-none-eabi-10.3-2021.10-x86_64-linux.tar.bz2",
        "sha256": "97dbb4f019ad1650b732faffcc881689cedc14e2b7ee863d390e0a41ef16c9a3",
        "dir": "gcc-arm-none-eabi-10.3-2021.10",
    },
}


def mcu_info(repo, name):
    """{args, toolchain} for PRINTER's board firmware, or None when the
    checkout builds none for it (no tools/build_mcu.sh, or a printer
    build_mcu.sh doesn't take)"""
    script = repo.p("tools", "build_mcu.sh")
    if not os.path.isfile(script) or name not in MCU:
        return None
    info = dict(MCU[name], printer_arg=True)
    with open(script, errors="replace") as f:
        if "--printer" not in f.read():
            # an older build_mcu.sh (Kiln OS v1.2.1 and the public export):
            # the AD5X's boards only, without --printer
            if name != "ad5x":
                return None
            info["printer_arg"] = False
    try:
        with open(repo.p("tools", "arm_toolchain.version")) as f:
            v = f.read().strip()
        if v:
            info["toolchain"] = v
    except OSError:
        pass
    return info

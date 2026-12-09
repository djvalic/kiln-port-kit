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

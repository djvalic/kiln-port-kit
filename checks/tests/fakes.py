"""Fake SSH and Moonraker layers for the kiln-checks tests.

The default answers describe a healthy AD5X-like printer on Kiln OS
(made-up versions, no real printer output).
"""

import copy
import fnmatch

from kiln_checks.transport import HttpError, SshError, assert_read_only

UEVENTS = "\n".join(
    f"/sys/class/block/mmcblk0p{n}/uevent:{line}"
    for n, name in enumerate(["kernel", "rootfs", "kernel2", "rootfs2", "ota", "usershare",
                              "userdata"], 1)
    for line in ("MAJOR=179", f"MINOR={n}", f"DEVNAME=mmcblk0p{n}", "DEVTYPE=partition",
                 f"PARTN={n}", f"PARTNAME={name}")
) + "\n/sys/class/block/mmcblk0/uevent:DEVNAME=mmcblk0\n"

CMDLINE = ("console=ttyS0,115200n8 init=/linuxrc rootwait rootfstype=squashfs ro "
           "root=/dev/mmcblk0p4 ad5x.kernel=own panic=10 ad5x.ram=256 ad5x.memmode=standard\n")

PS = """  PID USER       VSZ STAT COMMAND
    1 root      2000 S    init
  100 root      3000 S    /bin/sh /etc/init.d/S68ad5x-update-agent run
  200 klipper  50000 S    /usr/bin/python3 /usr/lib/klipper/klippy/klippy.py printer.cfg
  300 root     40000 S    /usr/lib/helixscreen/bin/helix-screen --moonraker ws://127.0.0.1:7125
"""

INPUT = """I: Bus=0018 Vendor=0000 Product=0000 Version=0000
N: Name="TSC2007 Touchscreen"
H: Handlers=mouse0 event0

I: Bus=0019 Vendor=0001 Product=0001 Version=0100
N: Name="gpio-keys"
H: Handlers=event1
"""


def ssh_answers():
    return {
        "uname -r": (0, "6.6.18-rt23-ad5x\n"),
        "cat /proc/cmdline": (0, CMDLINE),
        "cat /proc/device-tree/model 2>/dev/null": (0, "Flashforge Adventurer 5X\x00"),
        "cat /etc/kiln-version 2>/dev/null": (0, "VERSION=v9.9.9\nCOMMIT=abc\nDATE=2026-01-01\n"),
        "grep -H '' /sys/class/block/*/uevent 2>/dev/null": (0, UEVENTS),
        "ps w 2>/dev/null || ps": (0, PS),
        "cat /sys/class/graphics/fb0/modes 2>/dev/null": (0, "U:800x480p-60\n"),
        "cat /sys/class/graphics/fb0/virtual_size 2>/dev/null": (0, "800,1440\n"),
        "cat /sys/class/graphics/fb0/bits_per_pixel 2>/dev/null": (0, "32\n"),
        "cat /proc/bus/input/devices 2>/dev/null": (0, INPUT),
        "head -c 16 /dev/mmcblk0p5 | tr -d '\\000\\n'": (0, "ota:kernel2"),
        "head -c 4 /dev/mmcblk0p2": (0, "hsqs"),
    }


class FakeSsh:
    user = "root"

    def __init__(self, answers=None, down=None):
        self.answers = ssh_answers() if answers is None else answers
        self.down = down
        self.commands = []

    def run(self, cmd):
        assert_read_only(cmd)          # every command a check sends must pass
        self.commands.append(cmd)
        if self.down:
            raise SshError(self.down)
        for pat, ans in self.answers.items():
            if pat == cmd or fnmatch.fnmatchcase(cmd, pat):
                return ans
        return 1, ""


def mcu(version="v0.13.0-1-gabc", baud=230400, chip="stm32f103xe"):
    return {"mcu_version": version, "mcu_constants": {"MCU": chip, "SERIAL_BAUD": baud}}


def http_answers():
    return {
        "/server/info": {"klippy_connected": True, "klippy_state": "ready",
                         "moonraker_version": "v0.11.0-1-gabc", "api_version_string": "1.5.0",
                         "failed_components": [], "warnings": []},
        "/printer/info": {"state": "ready", "state_message": "Printer is ready",
                          "python_path": "/usr/bin/python3"},
        "/printer/objects/list": {"objects": ["gcode", "webhooks", "configfile", "mcu",
                                              "mcu eboard", "ifs", "ad5x_plugins"]},
        "/printer/objects/query?configfile=warnings": {"status": {"configfile": {"warnings": []}}},
        "/printer/objects/query?mcu&mcu%20eboard": {"status": {"mcu": mcu(), "mcu eboard": mcu()}},
        "/printer/objects/query?ad5x_plugins=api_version%2Cenabled%2Cwarnings%2Ccatalog_info%2Ccatalog": {
            "status": {"ad5x_plugins": {
                "api_version": "1.19", "enabled": ["a", "b"], "warnings": [],
                "catalog_info": {"source": "download", "serial": 1,
                                 "url": "https://example.invalid/list.json"},
                "catalog": {"x": {}, "y": {}}}}},
        "/machine/kiln_os/info": {"os_version": "v9.9.9", "api_version": "1.19",
                                  "features": ["plugins", "updates"], "update_channel": "stable"},
        "/machine/kiln_os/kernel": {"running": "6.6.18-rt23-ad5x", "stock": False,
                                    "ours_failed": False, "unfinished": 0,
                                    "mainline_failed": False},
        "/machine/update/status": {"version_info": {"Kiln OS": {
            "version": "v9.9.9", "remote_version": "v9.9.9", "channel": "stable"}}},
        "https://example.invalid/list.json": {"plugins": {}},
    }


class FakeHttp:
    """GET only, like the real client. Answers are keyed by path plus query
    string; an HttpError value is raised."""

    def __init__(self, answers=None, down=None):
        self.answers = http_answers() if answers is None else answers
        self.down = down
        self.urls = []

    def _key(self, path, params):
        if not params:
            return path
        from urllib.parse import quote
        return path + "?" + "&".join(quote(k) + ("=" + quote(str(v)) if v is not None else "")
                                     for k, v in params)

    def _answer(self, key):
        self.urls.append(key)
        if self.down:
            raise HttpError(self.down)
        if key not in self.answers:
            raise HttpError(f"HTTP 404 from {key}", 404)
        v = self.answers[key]
        if isinstance(v, HttpError):
            raise v
        return copy.deepcopy(v)

    def get(self, path, params=None):
        return self._answer(self._key(path, params))

    def get_url(self, url):
        return self._answer(url)

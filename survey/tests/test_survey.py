"""Tests for survey/kiln-survey.

Run from the repo root:  python3 -m unittest discover -s survey/tests
"""

import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "kiln-survey")

# Shells to run the script under: plain sh plus busybox when installed.
SHELLS = [["sh"]]
if shutil.which("busybox"):
    SHELLS.append(["busybox", "sh"])
if shutil.which("dash"):
    SHELLS.append(["dash"])

# Values planted in the samples and the fake root that must never come out.
SECRETS = [
    "192.0.2.42", "198.51.100.40", "203.0.113.9",
    "a4:5e:60:12:34:56", "A4-5E-60-AB-CD-EF", "00:1a:7d:da:71:13",
    "fe80::1ff:fe23:4567:890a", "2001:db8:85a3::8a2e:370:7334",
    "0000000012345678",             # CPU serial
    "3A0035001851303439363932",     # USB / MCU serial
    "1b2c3d4e5f60",                 # CAN uuid
    "d41d8cd98f00b204e9800998ecf8427e",  # api key (32 hex)
    "hunter2", "s3cr3tPass", "MyHomeWifi", "tok_ABCDEF123",
    "ABC123SERIAL", "SERNO-77", "myprinterbox",
    "0d6a7e5c-1b2a-4c3d-9e8f-001122334455",
    "eyJhbGciOiJIUzI1NiJ9", "07.11.42", "SN2024XYZ",
]


def redact(text, host=""):
    args = ["sh", SCRIPT, "--redact"]
    if host:
        args += ["--host", host]
    return subprocess.run(args, input=text, capture_output=True, text=True,
                          check=True).stdout


class RedactionTest(unittest.TestCase):
    SAMPLE = """\
inet 192.0.2.42/24 brd 192.0.2.255 scope global wlan0
link/ether a4:5e:60:12:34:56 brd ff:ff:ff:ff:ff:ff
HWaddr A4-5E-60-AB-CD-EF
inet6 fe80::1ff:fe23:4567:890a/64 and 2001:db8:85a3::8a2e:370:7334
Serial\t\t: 0000000012345678
usb 1-1: SerialNumber: 3A0035001851303439363932
usb 2-1.2: SerialNumber: 07.11.42
usb 2-1.4: SerialNumber=SN2024XYZ, Product=2
iSerial                 3 3A0035001851303439363932
serial: /dev/serial/by-id/usb-Klipper_stm32f103xe_3A0035001851303439363932-if00
canbus_uuid: 1b2c3d4e5f60
api_key = d41d8cd98f00b204e9800998ecf8427e
password=hunter2 keep=this
  "password": "s3cr3tPass",
ssid="MyHomeWifi"
wpa: SSID: MyHomeWifi
console=ttyS2,115200 androidboot.serialno=ABC123SERIAL sn=SERNO-77 root=/dev/mmcblk0p7
python3 /opt/app/cloud.py --token tok_ABCDEF123 --verbose
https://admin:hunter2@example.com/path
Authorization: Bearer eyJhbGciOiJIUzI1NiJ9
UUID=0d6a7e5c-1b2a-4c3d-9e8f-001122334455 /data ext4 defaults 0 0
U: Uniq=00:1a:7d:da:71:13
myprinterbox login: and http://myprinterbox.local/
trusted_clients:
    198.51.100.40/24
    203.0.113.9
"""

    def setUp(self):
        self.out = redact(self.SAMPLE, host="myprinterbox")

    def test_secrets_removed(self):
        for s in SECRETS:
            self.assertNotIn(s.lower(), self.out.lower(), s)

    def test_no_ip_or_mac_patterns_left(self):
        self.assertIsNone(re.search(r"\b(?!127\.)(\d{1,3}\.){3}\d{1,3}\b", self.out))
        self.assertIsNone(re.search(r"\b([0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b", self.out, re.I))

    def test_useful_text_kept(self):
        for keep in ["serial: /dev/serial/by-id/usb-Klipper_stm32f103xe_<serial>-if00",
                     "keep=this", "root=/dev/mmcblk0p7", "console=ttyS2,115200",
                     "/data ext4 defaults 0 0", "scope global wlan0"]:
            self.assertIn(keep, self.out)

    def test_harmless_text_unchanged(self):
        text = ("serial: /dev/ttyS1\n"
                "10030000.serial: ttyS0 at MMIO 0x10030000 (irq = 51) is a 16550A\n"
                "Linux version 5.10.186 (gcc 12.3.0) v0.12.0-123-gabcdef12\n"
                "[    1.234567] time 12:34:56 std::string 127.0.0.1 0.0.0.0\n"
                "    SET_GCODE_VARIABLE MACRO=x VARIABLE=y VALUE=1\n"
                "\tG1 X10  Y10 F3000\n"
                "[mcu]\nbaud: 250000\nrestart_method: command\n"
                "i2c_address: 0x40\n"
                "MCU 'mcu' config: MCU=stm32f103xe RESERVE_PINS_serial=PA10,PA9 SERIAL_BAUD=250000\n"
                "usb 1-1: New USB device strings: Mfr=1, Product=2, SerialNumber=3\n"
                "B: KEY=1000 0 0 0 0\n"
                "    SAVE_ZMOD_DATA KEY=USE_TRASH VALUE=1\n")
        self.assertEqual(redact(text), text)

    def test_common_hostname_not_redacted_by_default(self):
        self.assertEqual(redact("ad5x login:\n"), "ad5x login:\n")


def w(root, rel, data, mode="w"):
    p = os.path.join(root, rel.lstrip("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, mode) as f:
        f.write(data)


def ln(root, rel, target):
    p = os.path.join(root, rel.lstrip("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    os.symlink(target, p)


def build_fake_root(r):
    """A small MIPS printer: eMMC, one UART MCU, one CAN MCU, fb, touch."""
    w(r, "/proc/cpuinfo", "system type\t\t: X2600\nmachine\t\t\t: Flashforge AD5X\n"
      "processor\t\t: 0\ncpu model\t\t: Ingenic XBurst2 V0.0  FPU V1.0\n"
      "processor\t\t: 1\ncpu model\t\t: Ingenic XBurst2 V0.0  FPU V1.0\n"
      "Serial\t\t\t: 0000000012345678\n")
    w(r, "/proc/meminfo", "MemTotal:         124000 kB\nMemFree:  1000 kB\n")
    w(r, "/proc/version", "Linux version 5.10.186 (builder@buildhost) #1\n")
    w(r, "/proc/sys/kernel/osrelease", "5.10.186\n")
    w(r, "/proc/sys/kernel/version", "#1 PREEMPT Mon Jan 1 00:00:00 UTC 2024\n")
    w(r, "/proc/sys/kernel/hostname", "myprinterbox\n")
    w(r, "/proc/cmdline", "console=ttyS2,115200 root=/dev/mmcblk0p2 rw "
      "androidboot.serialno=ABC123SERIAL ip=192.0.2.42 ethaddr=a4:5e:60:12:34:56\n")
    w(r, "/proc/device-tree/model", "Flashforge AD5X\0")
    w(r, "/proc/device-tree/compatible", "flashforge,ad5x\0ingenic,x2600\0")
    w(r, "/proc/device-tree/serial-number", "0000000012345678\0")
    w(r, "/proc/device-tree/soc/serial@10030000/compatible", "ingenic,x2600-uart\0")
    w(r, "/proc/device-tree/soc/serial@10030000/status", "okay\0")
    w(r, "/proc/modules", "8189fs 1000000 0 - Live 0x0\ngoodix 20000 0 - Live 0x0\n")
    w(r, "/proc/mounts", "/dev/root / ext4 ro 0 0\n/dev/mmcblk0p8 /data ext4 rw 0 0\n"
      "tmpfs /tmp tmpfs rw 0 0\n//192.0.2.42/share /mnt/nas cifs rw 0 0\n")
    w(r, "/proc/partitions", "major minor  #blocks  name\n 179 0 7634944 mmcblk0\n")
    w(r, "/proc/1/comm", "linuxrc\n")
    w(r, "/etc/inittab", "::sysinit:/etc/init.d/rcS\n")
    for n in ["rcS", "S01syslogd", "S50klipper", "S60moonraker", "S90vendorapp"]:
        w(r, "/etc/init.d/" + n, "#!/bin/sh\n")
    w(r, "/etc/fstab", "UUID=0d6a7e5c-1b2a-4c3d-9e8f-001122334455 /data ext4 defaults 0 0\n")
    w(r, "/etc/shadow", "root:$6$hunter2hash:19000::::::\n")
    w(r, "/etc/wpa_supplicant.conf", 'network={\n ssid="MyHomeWifi"\n psk="hunter2"\n}\n')
    w(r, "/etc/os-release", 'NAME="Vendor Linux"\nVERSION_ID=1.0\n')
    # klippy process
    w(r, "/proc/123/cmdline", "/usr/bin/python3\0/home/klipper/klipper/klippy/klippy.py\0"
      "/home/klipper/printer_data/config/printer.cfg\0-l\0"
      "/home/klipper/printer_data/logs/klippy.log\0-a\0/tmp/klippy_uds\0")
    w(r, "/proc/123/comm", "python3\n")
    ln(r, "/proc/123/cwd", "/home/klipper")
    ln(r, "/proc/123/fd/7", "/dev/ttyS1")
    w(r, "/proc/200/cmdline", "/opt/vendor/bin/ffstartup-mips\0--cloud-token\0tok_ABCDEF123\0")
    w(r, "/proc/200/comm", "ffstartup-mips\n")
    w(r, "/proc/300/cmdline", "")   # kernel thread
    w(r, "/proc/300/comm", "kworker/0:1\n")
    w(r, "/proc/bus/input/devices",
      'I: Bus=0018 Vendor=0416 Product=038f Version=0100\nN: Name="goodix-ts"\n'
      "P: Phys=input/ts\nU: Uniq=00:1a:7d:da:71:13\nH: Handlers=kbd event0\n"
      "B: EV=b\nB: ABS=2658000 3\n\n"
      'I: Bus=0019 Vendor=0001 Product=0001 Version=0100\nN: Name="gpio-keys"\n'
      "H: Handlers=kbd event1\nB: EV=3\n")
    w(r, "/proc/asound/cards", " 0 [Audio          ]: x2600-audio - X2600 Audio\n"
      "                      X2600 Audio\n")
    # block devices
    w(r, "/sys/block/mmcblk0/size", "15269888\n")
    w(r, "/sys/block/mmcblk0/device/type", "MMC\n")
    w(r, "/sys/block/mmcblk0/device/name", "8GTF4R\n")
    w(r, "/sys/block/mmcblk0/device/serial", "0x3a00350a\n")
    w(r, "/sys/block/mmcblk0/device/cid", "150100384754463452023a00350a6d00\n")
    w(r, "/sys/block/mmcblk0/.table", "gpt\n")
    for i, (lab, size) in enumerate([("uboot", "8192"), ("rootfs", "1048576"),
                                     ("data", "4194304")], start=1):
        n = "mmcblk0p%d" % (i if i < 3 else 8)
        w(r, "/sys/block/mmcblk0/%s/partition" % n, "%d\n" % i)
        w(r, "/sys/block/mmcblk0/%s/size" % n, size + "\n")
        w(r, "/sys/block/mmcblk0/%s/uevent" % n, "DEVNAME=%s\nPARTNAME=%s\n" % (n, lab))
    w(r, "/sys/class/block/mmcblk0p1/.fs", "vfat\n")
    w(r, "/sys/block/loop0/size", "0\n")
    w(r, "/proc/mtd", 'dev:    size   erasesize  name\nmtd0: 00100000 00010000 "spl"\n')
    # serial
    for n in ["ttyS0", "ttyS1", "ttyS3", "ttyGS0", "tty1"]:
        w(r, "/dev/" + n, "")
    os.makedirs(os.path.join(r, "sys/class/tty/ttyS1/device"), exist_ok=True)
    ln(r, "/sys/class/tty/ttyS1/device/driver", "../../../bus/platform/drivers/ingenic-uart")
    os.makedirs(os.path.join(r, "sys/class/tty/ttyS0/device"), exist_ok=True)
    ln(r, "/sys/class/tty/ttyS0/device/driver", "../../../bus/platform/drivers/ingenic-uart")
    os.makedirs(os.path.join(r, "sys/class/tty/ttyS3/device"), exist_ok=True)
    w(r, "/sys/class/tty/ttyS3/type", "0\n")   # placeholder port, skipped
    os.makedirs(os.path.join(r, "sys/class/tty/ttyGS0"), exist_ok=True)  # no device: skipped
    ln(r, "/dev/serial/by-id/usb-Klipper_stm32f103xe_3A0035001851303439363932-if00",
       "../../ttyACM0")
    # usb
    w(r, "/sys/bus/usb/devices/1-1/idVendor", "1d50\n")
    w(r, "/sys/bus/usb/devices/1-1/idProduct", "614e\n")
    w(r, "/sys/bus/usb/devices/1-1/manufacturer", "Klipper\n")
    w(r, "/sys/bus/usb/devices/1-1/product", "stm32f103xe\n")
    w(r, "/sys/bus/usb/devices/1-1/serial", "3A0035001851303439363932\n")
    ln(r, "/sys/bus/usb/devices/1-1/1-1:1.0/driver", "../../../../bus/usb/drivers/cdc_acm")
    # display
    w(r, "/sys/class/graphics/fb0/name", "jz-fb\n")
    w(r, "/sys/class/graphics/fb0/modes", "U:800x480p-60\n")
    w(r, "/sys/class/graphics/fb0/virtual_size", "800,960\n")
    w(r, "/sys/class/graphics/fb0/bits_per_pixel", "32\n")
    w(r, "/sys/class/graphics/fbcon/rotate", "0\n")
    w(r, "/sys/class/backlight/backlight/brightness", "80\n")
    w(r, "/sys/class/backlight/backlight/max_brightness", "100\n")
    w(r, "/dev/video0", "")
    w(r, "/sys/class/video4linux/video0/name", "USB Camera\n")
    # buses
    w(r, "/sys/class/i2c-adapter/i2c-1/name", "ingenic-i2c.1\n")
    w(r, "/sys/bus/i2c/devices/1-005d/name", "goodix\n")
    w(r, "/sys/bus/spi/devices/spi0.0/uevent", "OF_COMPATIBLE_0=rohm,dh2228fv\n")
    w(r, "/dev/spidev0.0", "")
    w(r, "/sys/class/gpio/gpiochip0/label", "GPIO A\n")
    w(r, "/sys/class/gpio/gpiochip0/base", "0\n")
    w(r, "/sys/class/gpio/gpiochip0/ngpio", "32\n")
    # network
    os.makedirs(os.path.join(r, "sys/class/net/wlan0/wireless"), exist_ok=True)
    os.makedirs(os.path.join(r, "sys/class/net/eth0/device"), exist_ok=True)
    ln(r, "/sys/class/net/eth0/device/driver", "../../../bus/platform/drivers/dwc-eth")
    w(r, "/sys/class/net/wlan0/address", "a4:5e:60:12:34:56\n")
    os.makedirs(os.path.join(r, "sys/class/net/lo"), exist_ok=True)
    # Klipper
    cfg = "/home/klipper/printer_data/config"
    w(r, cfg + "/printer.cfg",
      "[include extra.cfg]\n[include /opt/vendor/vendor.cfg]\n\n"
      "[mcu]\nserial: /dev/serial/by-id/usb-Klipper_stm32f103xe_3A0035001851303439363932-if00\n"
      "baud: 250000\nrestart_method: command\n\n"
      "[mcu eboard]\nserial: /dev/ttyS1\nbaud: 230400\n\n"
      "[mcu toolhead]\ncanbus_uuid: 1b2c3d4e5f60\n\n"
      "[printer]\nkinematics: corexy\n")
    w(r, cfg + "/extra.cfg", "[gcode_macro HELLO]\ngcode:\n    RESPOND MSG=hi\n")
    w(r, cfg + "/macros/start.cfg", "[gcode_macro START]\ngcode:\n  G28\n")
    w(r, cfg + "/printer-20240101_120000.cfg", "[old backup]\n")
    w(r, cfg + "/moonraker.conf",
      "[server]\nhost: 0.0.0.0\n[authorization]\ntrusted_clients:\n    198.51.100.40/24\n"
      "    203.0.113.9\n[octoprint_compat]\n[notifier]\napi_key: d41d8cd98f00b204e9800998ecf8427e\n"
      "password: s3cr3tPass\n")
    w(r, cfg + "/moonraker.secrets", "[mqtt]\npassword: hunter2\n")
    w(r, cfg + "/.git/remote.conf", "url = https://user:hunter2@example.com/cfg.git\n")
    w(r, "/opt/vendor/vendor.cfg", "[include more.cfg]\n[vendor_thing]\nfoo: 1\n")
    w(r, "/opt/vendor/more.cfg", "[mcu ifs]\nserial: /dev/ttyS4\nbaud: 115200\n")
    w(r, "/run/moonraker/moonraker.conf", "[server]\nhost: 0.0.0.0\n[mqtt]\npassword: hunter2\n")
    w(r, "/proc/400/cmdline", "/usr/bin/python3\0/opt/moonraker/moonraker/moonraker.py\0-c\0"
      "/run/moonraker/moonraker.conf\0")
    w(r, "/proc/400/comm", "python3\n")
    w(r, "/home/klipper/printer_data/logs/klippy.log",
      "Starting Klippy...\nArgs: ['/home/klipper/klipper/klippy/klippy.py']\n"
      "Git version: 'v0.12.0-123-gabcdef12'\nCPU: 2 core ?\nPython: '3.11.4'\n"
      "Stats 100.0: gcodein=0\n"
      "Loaded MCU 'mcu' 106 commands (v0.12.0-50-g1234567 / gcc: (GCC) 10.3.1)\n"
      "MCU 'mcu' config: ADC_MAX=4095 CLOCK_FREQ=72000000 MCU=stm32f103xe SERIAL_BAUD=250000\n"
      "Loaded MCU 'eboard' 90 commands (v0.12.0-50-g1234567 / gcc)\n"
      "MCU 'eboard' config: CLOCK_FREQ=48000000 MCU=n32g455\n"
      "webhooks client 1234: New connection from 192.0.2.42\n")
    kx = "/home/klipper/klipper/klippy"
    w(r, kx + "/klippy.py", "")
    for n in ["__init__.py", "gcode_macro.py", "bed_mesh.py", "vendor_thing.py", "ifs.py"]:
        w(r, kx + "/extras/" + n, "")
    os.makedirs(os.path.join(r, kx.lstrip("/"), "extras/display"), exist_ok=True)
    os.makedirs(os.path.join(r, kx.lstrip("/"), "extras/__pycache__"), exist_ok=True)
    for n in ["corexy.py", "vendor_kin.py"]:
        w(r, kx + "/kinematics/" + n, "")
    # command outputs
    w(r, "/.cmd/uname-m", "mips\n")
    w(r, "/.cmd/uname", "Linux myprinterbox 5.10.186 #1 PREEMPT mips GNU/Linux\n")
    w(r, "/.cmd/dmesg", "[    0.000000] Linux version 5.10.186\n"
      "[    0.000000] Machine model: Flashforge AD5X\n"
      "[    1.000000] usb 1-1: SerialNumber: 3A0035001851303439363932\n"
      "[    2.000000] wlan0: associated with a4:5e:60:12:34:56 ssid=MyHomeWifi\n")
    w(r, "/.cmd/fw_printenv", "bootcmd=run boot_emmc\nethaddr=a4:5e:60:12:34:56\n"
      "serial#=ABC123SERIAL\nipaddr=192.0.2.42\nbootdelay=1\n")
    w(r, "/.cmd/boot-strings", "mmcblk0boot0: U-Boot SPL 2013.07 (Jan 01 2024 - 00:00:00)\n")
    w(r, "/.cmd/df-k", "Filesystem 1K-blocks Used Available Use% Mounted on\n"
      "/dev/root 1000 500 500 50% /\n/dev/mmcblk0p8 4000 1000 3000 25% /data\n"
      "proc 0 0 0 0% /proc\n")
    w(r, "/.cmd/python3", "Python 3.11.4\n")
    w(r, "/.cmd/lsusb", "Bus 001 Device 002: ID 1d50:614e\n")


def run_survey(shell, root, outdir):
    env = dict(os.environ, KILN_SURVEY_ROOT=root)
    p = subprocess.run(shell + [SCRIPT, "-o", outdir], env=env, capture_output=True,
                       text=True, timeout=300)
    if p.returncode != 0:
        raise AssertionError("survey failed (%s):\n%s\n%s" % (shell, p.stdout, p.stderr))
    m = re.search(r"^RESULT: (.*)$", p.stdout, re.M)
    if not m:
        raise AssertionError("no RESULT line:\n" + p.stdout + p.stderr)
    return m.group(1), p.stderr


class FakeRootTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="kiln-survey-test.")
        cls.root = os.path.join(cls.tmp, "root")
        build_fake_root(cls.root)
        cls.results = {}
        for sh in SHELLS:
            out = os.path.join(cls.tmp, "out-" + sh[0])
            ext = os.path.join(cls.tmp, "x-" + sh[0])
            os.makedirs(out)
            tgz, err = run_survey(sh, cls.root, out)
            with tarfile.open(tgz) as t:
                names = t.getnames()
                t.extractall(ext)
            top = names[0].split("/")[0]
            files = {}
            for dp, _, fns in os.walk(os.path.join(ext, top)):
                for fn in fns:
                    p = os.path.join(dp, fn)
                    with open(p, encoding="utf-8", errors="replace") as f:
                        files[os.path.relpath(p, os.path.join(ext, top))] = f.read()
            cls.results[sh[0]] = dict(tgz=tgz, names=names, files=files, out=out,
                                      json=json.loads(files["survey.json"]))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def each(self):
        return list(self.results.values())

    def test_archive_layout(self):
        for r in self.each():
            top = r["names"][0].split("/")[0]
            self.assertRegex(top, r"^kiln-survey-\d{8}-\d{6}$")
            self.assertIn(top + "/survey.json", r["names"])
            self.assertTrue(any(n.startswith(top + "/raw/") for n in r["names"]))
            self.assertNotIn(".work", " ".join(r["names"]))
            # only the tarball is left in the output folder
            self.assertEqual(os.listdir(r["out"]), [os.path.basename(r["tgz"])])

    def test_nothing_secret_anywhere(self):
        for r in self.each():
            for name, text in r["files"].items():
                for s in SECRETS:
                    self.assertNotIn(s.lower(), text.lower(), "%s in %s" % (s, name))
                self.assertIsNone(re.search(r"\b([0-9a-f]{2}:){5}[0-9a-f]{2}\b", text, re.I), name)
                self.assertIsNone(re.search(r"\b(?!127\.|0\.0\.0\.0)(\d{1,3}\.){3}\d{1,3}\b", text), name)

    def test_forbidden_files_not_copied(self):
        for r in self.each():
            joined = " ".join(r["files"])
            for bad in ["shadow", "wpa_supplicant", "secrets", "printer-20240101", ".git"]:
                self.assertNotIn(bad, joined)

    def test_values(self):
        for r in self.each():
            j = r["json"]
            self.assertEqual(j["soc"]["model"], "X2600")
            self.assertEqual(j["soc"]["cores"], 2)
            self.assertEqual(j["soc"]["arch"], "mips")
            self.assertEqual(j["soc"]["compatible"], ["flashforge,ad5x", "ingenic,x2600"])
            self.assertIn("XBurst2", j["soc"]["cpu_model"])
            self.assertEqual(j["memory_kb"], 124000)
            self.assertEqual(j["kernel"]["release"], "5.10.186")
            self.assertEqual(j["kernel"]["dt_model"], "Flashforge AD5X")
            self.assertIn("root=/dev/mmcblk0p2", j["kernel"]["cmdline"])
            self.assertEqual(j["kernel"]["modules"], ["8189fs", "goodix"])
            self.assertEqual(j["bootloader"], {"type": "u-boot", "env_available": True})
            self.assertEqual(j["init"]["type"], "busybox-init")
            self.assertIn("S90vendorapp", j["init"]["services"])
            self.assertNotIn("rcS", j["init"]["services"])
            emmc = [s for s in j["storage"] if s["device"] == "/dev/mmcblk0"][0]
            self.assertEqual(emmc["type"], "emmc")
            self.assertEqual(emmc["size_bytes"], 15269888 * 512)
            parts = {p["name"]: p for p in emmc["partitions"]}
            self.assertEqual(parts["mmcblk0p2"]["mount"], "/")
            self.assertEqual(parts["mmcblk0p2"]["label"], "rootfs")
            self.assertEqual(parts["mmcblk0p8"]["fs"], "ext4")
            self.assertEqual(parts["mmcblk0p1"]["fs"], "vfat")
            self.assertFalse(any(s["device"] == "/dev/loop0" for s in j["storage"]))
            mtd = [s for s in j["storage"] if s["type"] == "mtd"][0]
            self.assertEqual(mtd["partitions"][0]["label"], "spl")
            self.assertEqual(mtd["partitions"][0]["size_bytes"], 1048576)
            ports = {p["path"]: p for p in j["serial_ports"]}
            self.assertEqual(set(ports), {"/dev/ttyS0", "/dev/ttyS1"})
            self.assertTrue(ports["/dev/ttyS1"]["used_by_klipper"])
            self.assertFalse(ports["/dev/ttyS0"]["used_by_klipper"])
            self.assertEqual(ports["/dev/ttyS1"]["driver"], "ingenic-uart")
            self.assertEqual(j["usb"], [{"id": "1d50:614e", "name": "Klipper stm32f103xe",
                                         "driver": "cdc_acm"}])
            self.assertEqual(j["display"]["framebuffers"],
                             [{"name": "fb0", "id": "jz-fb", "resolution": "800x480", "bpp": 32}])
            self.assertEqual(j["display"]["touch"], ["goodix-ts (event0)"])
            self.assertEqual(j["cameras"], [{"device": "/dev/video0", "name": "USB Camera"}])
            self.assertEqual(j["buses"]["i2c"][0]["devices"], ["1-005d goodix"])
            self.assertEqual(j["buses"]["gpiochips"][0]["ngpio"], 32)
            self.assertEqual(j["buses"]["spi"][0]["modalias"], "rohm,dh2228fv")
            nets = {n["name"]: n for n in j["network"]["interfaces"]}
            self.assertTrue(nets["wlan0"]["wireless"])
            self.assertEqual(nets["eth0"]["driver"], "dwc-eth")
            k = j["klipper"]
            self.assertEqual(k["config_dir"], "/home/klipper/printer_data/config")
            self.assertEqual(k["files"][0], "raw/klipper/printer.cfg")
            for f in ["raw/klipper/extra.cfg", "raw/klipper/macros/start.cfg",
                      "raw/klipper/moonraker.conf", "raw/klipper/outside/_opt_vendor_vendor.cfg",
                      "raw/klipper/outside/_opt_vendor_more.cfg",
                      "raw/klipper/moonraker-running.conf"]:
                self.assertIn(f, k["files"])
            for f in k["files"]:
                self.assertIn(f, r["files"])
            self.assertEqual(k["version"], "v0.12.0-123-gabcdef12")
            mcus = {m["name"]: m for m in k["mcus"]}
            self.assertEqual(mcus["mcu"]["serial"],
                             "/dev/serial/by-id/usb-Klipper_stm32f103xe_<serial>-if00")
            self.assertEqual(mcus["mcu"]["baud"], 250000)
            self.assertEqual(mcus["mcu"]["chip"], "stm32f103xe")
            self.assertEqual(mcus["eboard"]["chip"], "n32g455")
            self.assertEqual(mcus["mcu"]["firmware"], "v0.12.0-50-g1234567")
            self.assertEqual(mcus["ifs"]["serial"], "/dev/ttyS4")
            self.assertTrue(mcus["toolhead"]["canbus_uuid_redacted"])
            self.assertIsNone(mcus["toolhead"]["serial"])
            self.assertEqual(sorted(k["non_upstream_extras"]),
                             ["ifs.py", "kinematics/vendor_kin.py", "vendor_thing.py"])
            self.assertEqual(j["python"], "3.11.4")
            self.assertIn("ffstartup-mips", j["vendor_processes"])
            self.assertEqual(j["free_space"], [{"mount": "/", "free_bytes": 512000},
                                               {"mount": "/data", "free_bytes": 3072000}])

    def test_raw_files_redacted_but_useful(self):
        for r in self.each():
            f = r["files"]
            self.assertIn("raw/klipper/printer.cfg", f)
            self.assertIn("canbus_uuid: <redacted>", f["raw/klipper/printer.cfg"])
            self.assertIn("serial: /dev/ttyS1", f["raw/klipper/printer.cfg"])
            self.assertIn("api_key: <redacted>", f["raw/klipper/moonraker.conf"])
            self.assertIn("<ip>/24", f["raw/klipper/moonraker.conf"])
            self.assertIn("ethaddr= <redacted>", f["raw/bootloader/fw_printenv.txt"])
            self.assertIn("bootcmd=run boot_emmc", f["raw/bootloader/fw_printenv.txt"])
            self.assertIn("Serial\t\t\t: <redacted>", f["raw/system/cpuinfo.txt"])
            self.assertIn("--cloud-token <redacted>", f["raw/processes.txt"])
            self.assertIn("MCU=stm32f103xe", f["raw/klipper/klippy-log-startup.txt"])
            self.assertNotIn("Stats ", f["raw/klipper/klippy-log-startup.txt"])
            self.assertIn("serial@10030000", f["raw/system/device-tree.txt"])
            self.assertNotIn("serial-number", " ".join(f))
            self.assertIn("<hostname>", f["raw/system/uname.txt"])


# Expected shape of survey.json, schema 1. A type, a dict (object with these
# keys) or a one-item list (list of that shape). Extra keys are allowed.
S, I, B, N = str, int, bool, type(None)
SCHEMA = {
    "schema": I, "tool": S, "version": S, "collected": S,
    "soc": {"model": (S, N), "compatible": [S], "cpu_model": (S, N), "cores": (I, N),
            "arch": (S, N)},
    "memory_kb": (I, N),
    "storage": [{"device": S, "type": S, "size_bytes": (I, N),
                 "partitions": [{"name": S, "label": (S, N), "size_bytes": (I, N),
                                 "fs": (S, N), "mount": (S, N)}]}],
    "kernel": {"release": (S, N), "version": (S, N), "cmdline": (S, N),
               "dt_model": (S, N), "dt_compatible": [S], "modules": [S]},
    "bootloader": {"type": (S, N), "env_available": B},
    "init": {"type": (S, N), "services": [S]},
    "serial_ports": [{"path": S, "driver": (S, N), "used_by_klipper": B}],
    "usb": [{"id": S, "name": (S, N)}],
    "display": {"framebuffers": [{"name": S, "resolution": (S, N), "bpp": (I, N)}],
                "drm": [dict], "touch": [S]},
    "cameras": [dict],
    "buses": {"i2c": [dict], "spi": [dict], "gpiochips": [dict]},
    "network": {"interfaces": [{"name": S, "driver": (S, N), "wireless": B}]},
    "klipper": {"config_dir": (S, N), "files": [S], "version": (S, N),
                "mcus": [{"name": S, "serial": (S, N), "canbus_uuid_redacted": B,
                          "baud": (I, N)}],
                "non_upstream_extras": [S]},
    "python": (S, N),
    "free_space": [{"mount": S, "free_bytes": (I, N)}],
    "notes": [S],
}


def check_shape(tc, value, shape, path="$"):
    if isinstance(shape, dict):
        tc.assertIsInstance(value, dict, path)
        for k, sub in shape.items():
            tc.assertIn(k, value, "%s.%s missing" % (path, k))
            check_shape(tc, value[k], sub, path + "." + k)
    elif isinstance(shape, list):
        tc.assertIsInstance(value, list, path)
        for i, v in enumerate(value):
            check_shape(tc, v, shape[0], "%s[%d]" % (path, i))
    else:
        types = shape if isinstance(shape, tuple) else (shape,)
        ok = isinstance(value, types) and not (isinstance(value, bool) and bool not in types)
        tc.assertTrue(ok, "%s: %r is not %s" % (path, value, types))


class JsonShapeTest:  # methods attached to FakeRootTest below
    def test_shape(self):
        for r in self.each():
            check_shape(self, r["json"], SCHEMA)
            self.assertEqual(r["json"]["schema"], 1)
            self.assertEqual(r["json"]["tool"], "kiln-survey")
            self.assertRegex(r["json"]["collected"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_empty_root(self):
        """Nothing to read at all: still a valid survey.json with nulls and []."""
        empty = os.path.join(self.tmp, "empty")
        out = os.path.join(self.tmp, "out-empty")
        os.makedirs(empty)
        os.makedirs(out)
        tgz, _ = run_survey(["sh"], empty, out)
        with tarfile.open(tgz) as t:
            m = [n for n in t.getnames() if n.endswith("survey.json")][0]
            j = json.load(t.extractfile(m))
        check_shape(self, j, SCHEMA)
        self.assertIsNone(j["soc"]["model"])
        self.assertEqual(j["storage"], [])
        self.assertIsNone(j["klipper"]["config_dir"])
        self.assertTrue(j["notes"])


# the shape checks reuse the fake-root results of FakeRootTest
FakeRootTest.test_shape = JsonShapeTest.test_shape
FakeRootTest.test_empty_root = JsonShapeTest.test_empty_root


class ShellLintTest(unittest.TestCase):
    def test_sh_n(self):
        for sh in SHELLS:
            subprocess.run(sh + ["-n", SCRIPT], check=True)

    @unittest.skipUnless(shutil.which("shellcheck"), "shellcheck not installed")
    def test_shellcheck(self):
        p = subprocess.run(["shellcheck", "-s", "sh", SCRIPT], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout)

    def test_no_bashisms(self):
        with open(SCRIPT) as f:
            src = f.read()
        self.assertTrue(src.startswith("#!/bin/sh\n"))
        for pat in [r"\[\[ ", r"\$\{[A-Za-z_]+//", r"^\s*local ", r"<<<"]:
            self.assertIsNone(re.search(pat, src, re.M), pat)


if __name__ == "__main__":
    unittest.main()

# kiln-survey

`kiln-survey` collects what a Kiln OS port needs to know about a printer:
the SoC, memory, storage layout, kernel, boot loader, init system, serial
ports, USB devices, display and touch, cameras, buses, network hardware and
the whole Klipper setup (configs, MCUs, non-upstream modules).

Run it **once on the stock printer**, before you change anything. It works on
any Klipper-based printer with a Linux shell: Flashforge AD5X and AD5M,
Creality K1 and K2, Sovol, Elegoo, Qidi, Anycubic and others.

The result is one small archive (about 50-100 KB) that you can keep as a
record of the stock system and share with other porters.

## What it does not do

- It changes nothing. It only reads `/proc`, `/sys`, `/etc`, `/dev`, the
  Klipper and Moonraker files, and runs listing commands (`uname`, `dmesg`,
  `df`, `lsusb`, `blkid`, `fdisk -l`, `fw_printenv`, `systemctl list-units`).
  It reads the first 8 MB of the boot media (eMMC boot areas, eMMC, MTD) to
  find boot loader version strings. It does not mount, install, start, stop
  or write anything.
- The only thing it writes is its own folder: `kiln-survey.XXXXXX` under
  `/tmp` (or under the folder you give with `-o`). When it is done, only the
  archive is left.
- It needs only POSIX `sh` and the usual tools (busybox is enough). If a
  tool or file is missing, that part is left empty and a note says so.
- No network access. Nothing is sent anywhere.

## Usage

### On the printer

Copy the script to the printer (USB stick, `scp -O`, or paste it) and run
it as root:

```sh
sh kiln-survey
```

It prints the path of the result at the end:

```
RESULT: /tmp/kiln-survey-20261208-124016.tar.gz
```

Small `/tmp`: some printers have a tiny `/tmp` (the AD5X has 24 MB). The
survey needs about 1 MB while it runs, refuses to start with less than 4 MB
free, and shrinks its size budget to a third of the free space. To use
another disk instead:

```sh
sh kiln-survey -o /mnt/usb
```

Run it as root if you can. As another user it still works, but dmesg, the
boot media and some `/proc` files may be missing (a note says so).

### From a laptop over SSH

```sh
survey/kiln-survey --ssh root@<printer-ip>
```

This pipes the script to `sh` on the printer (nothing is installed there),
copies the archive back into the current folder and removes the survey's
folder on the printer. Options:

| Option | Meaning |
|---|---|
| `-o DIR` | local folder for the archive (default: current folder) |
| `--remote-dir DIR` | folder on the printer to work in (default `/tmp`) |
| `--ssh-opt OPT` | extra `-o OPT` for ssh and scp, e.g. `--ssh-opt Port=2222` (repeatable) |
| `--max-kb N` | size budget for the collected files (default 6144) |

Copying back tries `scp -O` first (the legacy protocol, which dropbear
servers without an sftp-server need), then plain `scp`, then `ssh cat`. One
SSH connection is shared for all steps, so you type the password once.

### Redacting another file

The same filter that cleans the survey is available on its own, for a log or
config you want to share:

```sh
sh kiln-survey --redact < klippy.log > klippy-clean.log
sh kiln-survey --redact --host myprinter < moonraker.log > moonraker-clean.log
```

## What is in the archive

```
kiln-survey-<date>/
  survey.json        summary (see below)
  raw/               copied files and command output, all redacted
```

| raw/ path | Source |
|---|---|
| `system/cpuinfo.txt`, `meminfo.txt`, `version.txt`, `uname.txt` | `/proc/cpuinfo`, `/proc/meminfo`, `/proc/version`, `uname -a` |
| `system/os-release.txt`, `release-files.txt` | `/etc/os-release` and vendor version files |
| `system/interrupts.txt`, `iomem.txt`, `devices.txt`, `filesystems.txt` | the same files in `/proc` |
| `system/device-tree.txt` | every device tree node with a `compatible`, plus its `status` |
| `kernel/cmdline.txt`, `config.txt`, `lsmod.txt` | `/proc/cmdline`, `/proc/config.gz` (unpacked), `lsmod` |
| `kernel/dmesg-head.txt`, `dmesg-hardware.txt` | first 300 dmesg lines; hardware-related lines (SoC, MMC, UART, USB, display, touch, I2C, SPI, Wi-Fi...) |
| `bootloader/fw_printenv.txt` | U-Boot environment, if `fw_printenv` is installed |
| `bootloader/boot-media-strings.txt` | U-Boot / barebox version strings and `bootcmd=`, `bootargs=` lines found in the first 8 MB of the boot media |
| `storage/` | `/proc/partitions`, `/proc/mounts`, `/etc/fstab`, `/proc/mtd`, `df -k`, `fdisk -l`, `blkid`, `lsblk`, UBI volumes, eMMC model/manufacturer (not its serial or CID) |
| `init/` | `/etc/inittab`, service names (init.d, systemd, supervisor, runit) |
| `processes.txt` | name and command line of each running program (no PIDs, no kernel threads) |
| `serial/ports.txt` | `/dev/serial/by-id` and `by-path` links, `/proc/tty/drivers`, `/proc/tty/driver/serial` |
| `usb/devices.txt` | `lsusb`, plus vendor:product id, name and driver for each USB device from sysfs |
| `display/` | framebuffer modes and depth, DRM connectors, backlight, `/proc/bus/input/devices` |
| `video/devices.txt` | `/dev/video*` with names |
| `buses/` | I2C adapters and their devices, SPI devices, GPIO chips, `gpiodetect`, and debugfs GPIO/pinctrl lists if debugfs is already mounted |
| `audio/cards.txt` | `/proc/asound/cards` |
| `network/interfaces.txt` | interface name, driver, wireless or not (no addresses) |
| `klipper/printer.cfg` and the rest | every `*.cfg` and `*.conf` in the config folder (3 levels), plus `[include]` files outside it under `klipper/outside/` |
| `klipper/moonraker-running.conf` | the config Moonraker was started with, if it is not the one in the config folder |
| `klipper/klippy-log-startup.txt` | only the start-up lines of `klippy.log`: versions, `Args:`, MCU identities (`Loaded MCU`, `MCU ... config:`), errors; no statistics |
| `klipper/extras-listing.txt`, `kinematics-listing.txt`, `klipper-dir-listing.txt` | file lists of the Klipper source |

Every file is capped at 256 KB (the kernel config at 512 KB), and the whole
`raw/` folder at 6 MB; anything cut is marked in the file and in `notes`.

### survey.json

Schema version 1. Every key is always present: a missing value is `null` or
`[]`, never left out. Other kit tools read these names.

```
{
  "schema": 1, "tool": "kiln-survey", "version": "0.1.0",
  "collected": "2026-12-08T12:40:16Z",               UTC
  "soc": {"model", "compatible": [], "cpu_model", "cores", "arch"},
  "memory_kb": 498812,
  "storage": [{"device", "type", "size_bytes", "table",
               "partitions": [{"name", "label", "size_bytes", "fs", "mount"}]}],
  "kernel": {"release", "version", "cmdline", "dt_model", "dt_compatible": [], "modules": []},
  "bootloader": {"type", "env_available": bool},
  "init": {"type", "services": []},
  "serial_ports": [{"path", "driver", "used_by_klipper": bool}],
  "usb": [{"id", "name", "driver"}],
  "display": {"framebuffers": [{"name", "id", "resolution", "bpp"}],
              "drm": [{"name", "status", "mode", "driver"}],
              "touch": ["TSC2007 Touchscreen (event0)"]},
  "cameras": [{"device", "name"}],
  "buses": {"i2c": [{"bus", "name", "devices": []}],
            "spi": [{"device", "modalias", "driver"}],
            "gpiochips": [{"name", "label", "base", "ngpio"}]},
  "audio": ["card name"],
  "network": {"interfaces": [{"name", "driver", "wireless": bool}]},
  "klipper": {"config_dir", "files": ["raw/klipper/printer.cfg", ...], "version",
              "mcus": [{"name", "serial", "canbus_uuid_redacted": bool, "baud",
                        "chip", "firmware"}],
              "non_upstream_extras": []},
  "python": "3.11.4",
  "vendor_processes": [],
  "free_space": [{"mount", "free_bytes"}],
  "notes": []
}
```

Notes on some fields:

- `soc.model`: the `Hardware`/`system type` line of `/proc/cpuinfo`, or
  else the last device tree `compatible` entry.
- `storage[].type`: `emmc`, `sd`, `mmc-boot` (eMMC boot areas), `nvme`,
  `usb`, `scsi`, `mtd` (one entry for all raw flash partitions from
  `/proc/mtd`) or `other`. `table` is `gpt`, `mbr` or `null`.
- `bootloader.type`: `u-boot`, `barebox` or `null` when unknown.
- `init.type`: `systemd`, `busybox-init`, `sysvinit`, `procd`, `openrc`,
  `runit`, `s6` or `unknown`.
- `serial_ports[].used_by_klipper`: the port is an MCU `serial:` in the
  config (by-id links resolved) or the Klipper host has it open right now.
- `klipper.mcus[].chip` and `firmware` come from the `klippy.log` start-up
  lines (`MCU=...` and the `Loaded MCU` version).
- `klipper.non_upstream_extras`: files in `klippy/extras` (and
  `klippy/kinematics`, prefixed `kinematics/`) whose names were never in
  upstream Klipper up to 2026-11-10. These are the vendor modules a port has
  to replace or carry. A module added to upstream after that date shows up
  here too.
- `vendor_processes`: running programs that are not part of a plain Linux
  plus Klipper stack (init, shells, network daemons, nginx, Moonraker,
  KlipperScreen and so on are left out). Python programs are listed as
  `python:<script>`.
- The Klipper host is found from the running `klippy.py` process (or any
  program started with a `printer.cfg` argument). If none runs, the usual
  folders are searched (`/home/*/printer_data`, `/usr/data`, `/opt/config`,
  `/mnt/UDISK`, ...) and a note says the paths were guessed.

## Privacy: what is redacted

The archive is meant to be shareable in public, so every file in `raw/` and
every value in `survey.json` passes through a redaction filter. These are
replaced with a marker:

| What | Replaced by | Examples |
|---|---|---|
| IPv4 addresses (except `127.x`, `0.0.0.0`, `255.255.255.x`) | `<ip>` | addresses in configs, logs, mounts, the kernel command line |
| IPv6 addresses (except `::1`) | `<ipv6>` | |
| MAC addresses (`aa:bb:..`, `aa-bb-..`), including `enx`/`wlx` interface names | `<mac>`, `<if-mac>` | dmesg, U-Boot `ethaddr`, input device `Uniq=` |
| USB serial numbers in `/dev/serial/by-id` names | `<serial>` | `usb-Klipper_stm32f103xe_<serial>-if00` (vendor and chip are kept) |
| Serial numbers after `Serial:`, `SerialNumber:`, `iSerial`, `serialno=`, `serial#=`, `sn=` | `<redacted>` | CPU serial in `/proc/cpuinfo`, USB serials in dmesg, `androidboot.serialno` |
| UUIDs and 32-character hex strings | `<uuid>`, `<hex32>` | filesystem UUIDs, Moonraker API keys, eMMC CID |
| The host name (whole word) | `<hostname>` | left alone when it is a stock default such as `ad5x`, `k1`, `mainsailos`, `raspberrypi` (a note says so) |
| Values of keys that hold secrets or identities | `<redacted>` | any `key: value`, `key = value` or `key=value` whose name contains `pass`, `psk`, `secret`, `token`, `auth`, `cookie`, `credential`, `private`, `session`, `api_key`/`apikey`, `license`, `signature`, or ends in `key`; and `ssid`, `hostname`, `username`, `user`, `login`, `email`, `uuid` (e.g. `canbus_uuid`), `uniq`, `mac`, `ethaddr`, `wifi_*` |
| Command line options with secrets | `<redacted>` | `--token X`, `--password X`, `--api-key X` |
| Logins in URLs, bearer tokens | `<url-with-login>@`, `Bearer <redacted>` | `https://user:pass@host/` |
| Wi-Fi network names | `<redacted>` | `SSID: name`, `ssid="name"`, `ESSID:"name"` |

Klipper `serial: /dev/ttyS1` style paths are kept (only the serial number
inside by-id names is removed), so the MCU wiring stays readable. The
redaction errs on the side of removing too much: private-network ranges in
Moonraker's `trusted_clients` become `<ip>/16`, for example.

These files are **never copied**: `/etc/shadow`, `/etc/passwd`, SSH keys and
host keys, `wpa_supplicant` and NetworkManager connection files, Moonraker's
`*.secrets` files, any config file whose name contains `secret`, `password`
or `token`, `*.env` files, hidden files and folders in the config folder
(such as `.git` or `.moonraker_database`), `SAVE_CONFIG` backups
(`printer-<date>.cfg`), the device tree `serial-number` property, the eMMC
`cid` and `serial` files, and USB `serial` files. Network addresses are not
read at all.

## Sharing the result

1. Look through it first. Unpack it and read `survey.json` and the files
   under `raw/klipper/` (these are the ones most likely to hold something
   personal, like a comment with your name or a webhook URL in a macro):

   ```sh
   tar xzf kiln-survey-*.tar.gz
   cd kiln-survey-*/
   grep -rnE '([0-9]{1,3}\.){3}[0-9]{1,3}' .           # should only show 127.x / 0.0.0.0
   grep -rniE '([0-9a-f]{2}:){5}[0-9a-f]{2}' .         # should show nothing
   grep -rni 'your-wifi-name\|your-name\|your-city' .  # anything you know is private
   ```

2. If something private is left, delete or edit that file and pack it again
   (`tar czf kiln-survey-fixed.tar.gz kiln-survey-*/`), and please report
   the pattern so the filter can learn it.

3. Attach the archive to the port's GitHub issue or discussion, or keep it
   with your own notes. It is the stock reference other kit tools
   (`kiln-cfgdiff`, `kiln-profile`) start from.

## Tests

From the repo root:

```sh
python3 -m unittest discover -s survey/tests
```

The tests feed sample text through the redaction filter, build a fake
printer root (a small MIPS board with eMMC, UART and CAN MCUs, framebuffer,
touch, vendor modules and planted secrets) and run the survey against it with
`KILN_SURVEY_ROOT=<fake root>` under `sh` and `busybox sh` (and `dash` if
installed), then check the JSON shape, the values and that no planted secret
appears anywhere. They also run `sh -n` and, if installed, `shellcheck`.

With `KILN_SURVEY_ROOT` set, the script reads `/proc`, `/sys`, `/etc`, `/dev`
and all other paths below that folder and runs no system commands; their
output comes from `<root>/.cmd/<name>` files (`uname-m`, `dmesg`,
`fw_printenv`, `df-k`, `python3`, `lsusb`, `boot-strings`, ...).

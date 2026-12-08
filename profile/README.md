# profile: device profiles and board skeletons

A device profile (`device.toml`) describes one printer model in the terms a
Kiln OS port needs: the SoC and toolchain, the disk layout and which
partition does what, how the boot loader starts Kiln's kernel, the MCU
boards, the display, the Klipper side, the extra hardware, which parts of
Kiln OS apply, and how far the port has come.

`kiln-profile` checks profiles, makes a first one from a `kiln-survey`
file, and generates a Buildroot board skeleton from one.

Python 3.11 or newer, standard library only.

## Files

| Path | What |
|---|---|
| `kiln-profile` | The tool |
| `kiln_profile/schema.py` | The format (`SPEC`) and the validator |
| `kiln_profile/survey.py` | `init`: profile from survey output |
| `kiln_profile/board.py` | `board`: the Buildroot skeleton |
| `kiln_profile/tomlw.py` | A small TOML writer (Python only reads TOML) |
| `devices/ad5x.toml` | The Flashforge AD5X, complete: the reference example |
| `devices/template.toml` | Every field, with comments |
| `tests/` | Tests (`python3 -m unittest discover -s profile/tests`) |

## Commands

```sh
# Check a profile. Placeholders ("TODO..." values) are warnings;
# --strict makes them errors, for a finished profile.
./kiln-profile validate devices/ad5x.toml
./kiln-profile validate --strict devices/myprinter.toml

# First profile from the survey of the stock printer (survey.json or the
# survey's .tar.gz). What a survey can't know is left as TODO(port).
./kiln-profile init --from kiln-survey-myprinter.tar.gz -o devices/myprinter.toml

# Buildroot BR2_EXTERNAL board skeleton (refuses to overwrite files)
./kiln-profile board devices/myprinter.toml -o ../myprinter-board

# Summary
./kiln-profile show devices/ad5x.toml
```

Exit codes: 0 fine, 1 invalid profile, 2 a file can't be read or written.

## The format

TOML, `profile_version = 1`. `devices/template.toml` explains each field;
`devices/ad5x.toml` shows them filled in, with the Kiln OS document each
value comes from.

| Table | Holds |
|---|---|
| `[device]` | name, vendor, model, `id` (slug for file names), device tree model and compatible |
| `[soc]` | SoC name, `arch` (mips, arm, aarch64, riscv), endianness, cores, RAM, CPU flags, `cflags`; `[soc.toolchain]`: libc, kernel headers, Buildroot `br2` lines |
| `[storage]` | disk type (emmc, nand, sd, ...), device, partition table, raw head; `[[storage.partitions]]` with name, GPT label, size, start sector, `role` |
| `[boot]` | boot loader, Kiln boot loader (none, opt-in, default), `kernel_start` (own-u-boot, chainload, vendor-kernel), slot selection, fallback, console; `[boot.vendor_kernel]`, `[boot.kernel]` (release, source, defconfig, fragment, dts, image format, load address, `cmdline_expect`), `[[boot.extra_kernels]]` |
| `[[mcus]]` | one per board: name, Klipper name (`mcu`, `mcu NAME`), chip, connection (serial, usb, can), bus, path, baud, firmware (klipper, vendor), flash method and tool, required |
| `[display]` | present, resolution, bpp, interface, panel, fbdev/drm, touch controller and input name, rotation, UI process |
| `[klipper]` | stock config path, stock host, Kiln config, kinematics, host (klippy, kiln-host) |
| `[features]` | MMU (ifs, afc, ...), camera, NFC, power relay, sound, load cell, sensors, Wi-Fi, Ethernet, light; unknown keys are kept |
| `[updates]` | A/B slots, main slot, where the recovery OS lives, boot flag, root file system format and size, update agent processes |
| `[kiln]` | which Kiln parts apply (helixscreen, recovery, ab_updates, kiln_host, plugins), plugin object and minimum API; `[kiln.status]`: one entry per stage (survey, kernel, klipper, screen, updates, plugins): todo, in-progress, done, n/a |

Partition roles: `bootloader`, `boot`, `kernel`, `kernel_a`, `kernel_b`,
`rootfs`, `rootfs_a`, `rootfs_b`, `boot_flag`, `data`, `recovery`,
`recovery_kernel`, `vendor`, `other`. Sizes are bytes, a string with a unit
(`"8MiB"`, `"1GiB"`) or `"rest"` (last partition only).

Besides types, the validator checks what spans several fields: partition
names, numbers and single roles are unique; partitions don't overlap;
A/B updates have both root slots; the recovery OS has a place and doesn't
share the main slot; HelixScreen has a display; every Klipper MCU has a
Klipper name, and a serial one a path and baud; every stage has a status.
Unknown keys are errors (typos), except in `[features]`.

## The board skeleton

`board` writes a BR2_EXTERNAL tree laid out like Kiln OS's own AD5X tree
(`kiln-os/buildroot`):

```
external.desc  external.mk  Config.in  README.md
configs/<id>_defconfig
board/<id>/post-build.sh  post-image.sh  genimage.cfg  device.toml
board/<id>/linux/<id>.config  <id>.dts
board/<id>/rootfs-overlay/  patches/
package/
```

- The defconfig has the architecture and toolchain lines from
  `[soc.toolchain]`, the system settings Kiln OS uses (BusyBox init, eudev,
  read-only squashfs root, serial getty from `boot.console`), the kernel and
  U-Boot settings commented out with the profile's values, and the Kiln
  packages. It is built together with Kiln OS's own external tree, which
  holds those packages: `BR2_EXTERNAL=kiln-os/buildroot:this-tree`.
- `genimage.cfg` is the whole disk from `[storage]`, with offsets from the
  start sectors and an image per role.
- `post-build.sh` puts the profile into the image as
  `/usr/share/kiln/device.toml`.
- Every placeholder is marked `TODO(port)`; the generated README lists them
  with file and line, and the TODO values still in the profile.

The skeleton is a starting point, not a port: the AD5X's system scripts
(package `ad5x-system`) and kernel package are specific to that printer.

# Map of AD5X-specific places in Kiln OS

Every place in the Kiln OS source that assumes the Flashforge AD5X, by
layer: what is AD5X-specific there, and how a board layer would make it
general. Paths are relative to the root of the
[kiln-os repository](https://github.com/djvalic/kiln-os). Read with the
[porting guide](porting-guide.md).

Based on the v1.2.2 development tree (December 2026). Line-level details
change between releases; the places don't move much.

## Summary

About 740 files in the Kiln OS tree belong to the layers below (tests,
docs and maintainer tools not counted). About 450 of them name AD5X
hardware, Flashforge or the Ingenic SoC (a grep for serial ports,
`mmcblk`, X2600, N32G455, eboard, IFS, 800x480, `fb0`, the partition names,
Flashforge, stock paths and first-MiB offsets). Most of those hits are in
the kernel and boot loader patches, where they are expected. The tables
below group them into 155 places.

| Layer | Files | With AD5X refs | Places (E / M / H) | Hard parts |
|---|---|---|---|---|
| Boot loader | 74 | 65 | 7 (1 / 3 / 3) | X2600 SPL and U-Boot, first-MiB layout, USB boot tool |
| Kernel | 149 | 126 | 10 (0 / 5 / 5) | X2600 SoC support (6.6 SDK, 88 mainline patches), AD5X device trees, panel, `chainload.ko` |
| Buildroot configs and board files | 50 | 16 | 15 (10 / 5 / 0) | none: defconfig values, vendor file lists |
| Buildroot packages | 83 | 14 | 10 (7 / 3 / 0) | none: install paths, HelixScreen build flags |
| Init scripts | 30 | 23 | 24 (11 / 12 / 1) | `S00ad5x-kernel` (chainload, memory map) |
| System tools | 42 | 25 | 25 (10 / 12 / 3) | `lib/slot.sh`, `lib/bootloader.sh`, `ad5x-mcu` |
| Klipper | 81 | 48 | 25 (15 / 10 / 0) | none hard, but the IFS and the printer config are large |
| Moonraker | 20 | 4 | 3 (1 / 2 / 0) | none: IFS and memory parts of `kiln_os` |
| HelixScreen | 113 | 70 | 7 groups (3 / 4 / 0) | none hard; many patches to sort |
| Recovery OS | 67 | 36 | 15 (7 / 5 / 3) | `recovery.sh`, `ad5x-bootloader-install`, `ad5x-return-stock` |
| Install and rescue | 11 | 10 | 10 (5 / 2 / 3) | installer from stock, Flashforge USB hook, eMMC rescue kit |
| Plugins | 17 | 10 | 4 (2 / 2 / 0) | none: a `devices` field is missing |
| **Total** | **737** | **447** | **155 (72 / 65 / 18)** | |

"Files" counts every file in the layer's folders (the kernel and U-Boot
patch series are most of it); "places" are the rows below, some of which
cover a group of files. The plugin files are inside `klipper/` and are
counted in both rows. Rows marked generic are listed so you know they
need no change.

Effort column:

- **E (easy)**: a fixed value (path, device, pin, size) that can become a key
  in the device profile, read at build time or from a generated file such as
  `/usr/lib/kiln/board.conf`.
- **M (medium)**: logic that differs per board; becomes a board hook script
  (for example `board/<name>/hooks/<step>`) or an optional Buildroot package.
- **H (hard)**: written for the Ingenic X2600, the AD5X partition layout or
  Flashforge's hardware; a new printer needs new code, not a setting.

What helps already:

- Partitions are found by their **GPT name** (`part()` in
  `lib/slot.sh`, `find_part` in `S05ad5x-data`), not by `mmcblk0pN`. A
  printer with the same names needs no change there.
- Many scripts take **test overrides**: `AD5X_DEV`, `AD5X_SYS`,
  `AD5X_DATA`, `AD5X_RUN`, `AD5X_ROOT` (for example `ad5x-mcu`,
  `ad5x-vendor`, `S06ad5x-early-pins`). These are natural seams for board
  values.
- Some Klipper extras already read their device from the config
  (`ad5x_weight` `serial:`, `ad5x_envelope` `x_max:`/`y_max:`).
- HelixScreen upstream already supports many printers; most of Kiln's
  HelixScreen patches are Kiln features, not AD5X hardware.

Names that stay: commands (`ad5x-*`), paths (`/data/ad5x`,
`/usr/lib/ad5x`, `/usr/share/ad5x`), Klipper modules (`ad5x_*`), status
objects (`printer.ad5x_plugins`) and the hostname are public names that
plugins and installed printers use. A board layer keeps them on every
printer. They are not counted as AD5X-specific below unless the thing
behind the name is AD5X hardware.

## Hardware facts the tree assumes

| Fact | AD5X value | Where it shows up |
|---|---|---|
| SoC | Ingenic X2600 (XBurst2 MIPS32r5, FP64, NaN2008; X2600H 512 MiB or X2600E 256 MiB) | toolchain, kernels, U-Boot, memory scripts, About screen |
| Flash | eMMC `mmcblk0`, boot loader in the first MiB of the user area (SPL at 0x4400-0xA3FF, U-Boot proper at 0xA400) | `lib/bootloader.sh`, `lib/slot.sh`, recovery tools, U-Boot, rescue kit |
| Partitions (GPT names) | p1 `kernel`, p2 `rootfs`, p3 `kernel2`, p4 `rootfs2`, p5 `ota`, p6 `usershare`, p7 `userdata` | slot helpers, installer, recovery, SWUpdate, U-Boot |
| Slot sizes | kernel 8 MiB, rootfs 100 MiB (squashfs, LZO) | build size budget, `make_swu.sh`, installer checks |
| Boot flag | text `ota:kernel` / `ota:kernel2` at the start of `ota`; Kiln U-Boot state at `ota`+0x90000, records at +0x90200 | `lib/slot.sh`, `lib/uboot.sh`, `S01ad5x-tryboot`, `S99ad5x-booted`, U-Boot patches |
| Kernel format | legacy uImage, load = entry = 0x80f00000; stock 5.10.186 has no kexec, no loop, no cgroups | chainload, `S00ad5x-kernel`, `lib/slot.sh` (`Linux-5.10*`, `Linux-6.6-ad5x*` names) |
| Memory map | stock `mem=236M@0x0`, 16 MiB `rmem` at 0x0ec00000; Kiln uses `mem=252M@0x0`; ramoops at 0x0fbc0000; RISC-V core RAM at 0x0fc00000 | `S00ad5x-kernel` (`kiln_mem`), `lib/memory.sh`, device trees, U-Boot 0031 |
| Serial ports | ttyS0 console, ttyS2 mainboard MCU, ttyS4 IFS (RS-485), ttyS5 eboard, ttyS7 weighing board (9600) | defconfig, `ad5x-mcu`, `S61klipper`, Klipper configs and extras, flash tools, DTs |
| MCUs | Nations N32G455 on mainboard (flash at 0x08000000), eboard and IFS (0x08010000, behind a bootloader; IFS flag page at 0x0800D000) | `klipper/mcu-*`, `tools/build_mcu.sh`, flash tools, `ad5x-mcu` |
| MCU reset | mainboard BOOT0 = host GPIO 50, NRST = GPIO 49 | `tools/flash_n32.py` |
| GPIO | PC11 heartbeat, PC12 speaker (PWM 13 of `pwmchip0`), PB0-PB3 free on J19 | `S07ad5x-board`, `S35ad5x-sound`, recovery `S06ad5x-early-pins` |
| Screen | KX070 LVDS panel 800x480, `/dev/fb0`, `backlight_gpio0`, tsc2007 touch | `S07ad5x-board`, `ad5x-fb-show`, `ad5x-touch-units`, `recovery-ui`, HelixScreen |
| Factory data | `usershare`: `/MAC`, saved Wi-Fi, calibration settings file, stock programs | network scripts, `ad5x_unit_cfg.py`, `ad5x_usershare.py`, return to stock |
| Recovery path | boot ROM USB mode on header J28 (K4 pads to force it) | own boot loader install, rescue kit, U-Boot USB boot |
| Stock install hook | stock runs `flashforge_init.sh` from a FAT USB stick as root | `tools/install/`, USB test stick |

## Boot loader (u-boot/)

| Path | AD5X-specific | Board layer | Effort |
|---|---|---|---|
| `u-boot/patches/` (52 patches) | 29 add the X2600 to U-Boot (SPL clock and DDR3 setup, SDHCI driver, cache ops, watchdog reset, boot ROM SRAM window, USB boot, Ethernet glue); 23 are the AD5X board (`ad5x-*`: slots, `ota` environment and records, boot rules 7.3/6.6/recovery/stock, netconsole, memory windows, network rescue) | SoC patches stay per SoC; board rules (slot names, kernel order, memory window) become values in the board's U-Boot env or a small per-board file | H |
| `u-boot/build.sh`, `u-boot/Containerfile` | builds the `ad5x` defconfig, SPL size limits for the X2600 boot ROM | target and limits from the profile | M |
| `u-boot/tools/ad5x_spl_image.py`, `check_first_mib.py`, `spl_stack.py`, `spl_uimage_cli.c` | first-MiB layout of the AD5X (SPL header at sector 34, offsets 0x4400/0xA400), DDR table names (`X2600H-DDR3L`...) | layout in the profile; per-SoC image tool | H |
| `u-boot/tools/ad5x_usbboot.py` | X2600 boot ROM USB protocol, J28 | per-SoC USB boot tool (or an existing one: sunxi-fel, rkdeveloptool, uuu) | H |
| `u-boot/tools/bootlogic_cli.c`, `ad5x_start_cli.c` | host builds of the AD5X boot rules for tests | follows the board rules | M |
| `u-boot/README.md`, `USB-BOOT.md` | AD5X boot rules, J28 wiring | per-board docs | E |
| `buildroot/package/ad5x-bootloader/` | ships the AD5X SPL and U-Boot to `/usr/share/ad5x/bootloader` | optional package per board | M |

## Kernel

| Path | AD5X-specific | Board layer | Effort |
|---|---|---|---|
| `kernel-ingenic66/ad5x.dts` | AD5X board on Ingenic's `x2600.dtsi`: UART aliases ttyS0/2/3/4/5/7, eMMC, pins, RS-485 enable GPIO | per-board device tree (the profile names it) | H |
| `kernel-ingenic66/ad5x-display.dtsi`, `panel-kx070.c` | KX070 LVDS panel, 800x480 timings | per-board panel driver or `panel-simple` entry | H |
| `kernel-ingenic66/ad5x.config` | config fragment on `x2600_halley7_linux_defconfig` (tsc2007, rtw88 8821CU, gpio backlight) | per-board fragment | M |
| `kernel-ingenic66/patches/0001-0008` | X2600 display driver (cold start), RS-485 for the IFS UART, PDMA | SoC patches; only for X2600 boards | H |
| `kernel-ingenic66/patches/0009-0019` | Ethernet MAC, rtw88 Wi-Fi backports, watchdog hand-off | partly generic (Wi-Fi, watchdog); keep as shared patches | M |
| `kernel-ingenic66/build.sh` | Ingenic SDK pin (`buildroot/PINS`), release string `6.6.18-rt23-ad5x`, uImage at 0x80f00000, 8 MiB slot check | SDK, load address, release name and slot size from the profile | M |
| `kernel-ingenic66/chainload/` (`chainload.c`, `tramp.S`, `setup.sh`) | loads a kernel from the stock 5.10 kernel (no kexec); MIPS trampoline; built against linux-5.10.186 | per-SoC or kexec where the stock kernel has it | H |
| `kernel-mainline/patches/` (88 patches) | about 62 add the X2600 SoC to mainline (clocks, OST timer, SMP, pinctrl, DMA, MMC, USB, MAC, DPU display, PWM, watchdog, eFuse, L2 DMA workaround); 26 are the AD5X board (DT nodes for the IFS port, MCUs, eMMC, display, touch, speaker, weighing board, ramoops; `ad5x` defconfig) | SoC part shared by X2600 boards; board DT and defconfig per board | H |
| `kernel-mainline/kiln.config`, `build.sh`, `check.sh` | AD5X config and image layout | per-board config | M |
| `buildroot/package/ad5x-kernel66/`, `ad5x-kernel-mainline/` | install to `/usr/lib/ad5x/kernel66`, `/usr/lib/ad5x/kernel-mainline`; need the Ingenic SDK and a 5.10 tree | kernel package chosen by the profile | M |

## Buildroot configs and board files

| Path | AD5X-specific | Board layer | Effort |
|---|---|---|---|
| `buildroot/external.desc` | external tree named `AD5X`; every file uses `BR2_EXTERNAL_AD5X_PATH` | keep the name (renaming touches every package); add boards under it | E |
| `buildroot/Config.in` | menu "AD5X", `BR2_AD5X_BUNDLE_VENDOR` (Flashforge/Ingenic files for private builds) | board-neutral menu plus a per-board vendor list | E |
| `buildroot/configs/ad5x_defconfig` | `BR2_mipsel`, `mips_32r5`, FP64, NaN2008, kernel headers 5.10, hostname `ad5x`, getty `ttyS0`, rootfs squashfs LZO, ext2 label `AD5XROOT`, `board/ad5x/*` scripts | generated per board (`kiln-profile board`) | E |
| `buildroot/configs/ad5x_recovery_defconfig` | same for the recovery OS | generated per board | E |
| `buildroot/PINS` | Ingenic SDK commit | per-board kernel source pin | E |
| `buildroot/board/ad5x/post-build.sh` | trims to fit the 100 MiB slot; removes Buildroot scripts stock replaced; puts the recovery image in | slot size from the profile; generic trims shared | M |
| `buildroot/board/ad5x/post-image.sh` | copies stock kernels (`xImage-stock`, `-sdnand`) in private builds | per-board vendor hook | M |
| `buildroot/board/ad5x/bundle-stock.sh` | list of Flashforge/Ingenic files (`/module_driver`, `cmd_gpio`, `cmd_fb`, `cmd_jpeg_display`, `libhardware2`...) for private builds | per-board vendor file list | M |
| `buildroot/board/ad5x/usb/genimage.cfg`, `usb/flashforge_init.sh` | USB test stick for the stock USB hook (label `AD5XUSB`) | per-board test boot (or none) | M |
| `buildroot/board/ad5x/rootfs-overlay/etc/udev/rules.d/80-net-name-slot.rules` | keeps `eth0`/`wlan0` names | generic; keep | E |
| `buildroot/board/ad5x/rootfs-overlay/etc/init.d/rcS` | boot trace copied to `mmcblk0p5` (`ota`) | trace target from the profile | E |
| `buildroot/board/ad5x/rootfs-overlay/home/klipper/printer_data` | default config tree | generic | E |
| `buildroot/board/ad5x/network-nm.sh`, `root-default.sh`, `users.table`, `busybox.fragment`, `web-trim.py`, `etc/nginx`, `etc/sysctl.d` | generic | move to a common board dir | E |
| `buildroot/board/ad5x/patches/python-serial/0001-*` | custom baud rates on Linux MIPS | generic for MIPS | E |
| `buildroot/board/ad5x-recovery/` | recovery overlay, `60-persistent-storage.rules`, recovery logo, `package-override.mk` | per-board recovery overlay | M |

## Buildroot packages

| Path | AD5X-specific | Board layer | Effort |
|---|---|---|---|
| `buildroot/package/ad5x-system/ad5x-system.mk` | installs `tools/boot_eboard.py`, `flash_iap.py`, `flash_n32.py`, `mcu_version.py`, `ad5x_unit_cfg.py`, MCU firmware from `klipper/mcu-firmware/` | MCU tools as an optional per-board package | M |
| `buildroot/package/klipper/klipper.mk` | installs `ad5x.cfg`, `ifs.cfg`, `generic-flashforge-ifs.cfg` to `/usr/share/ad5x/config`; version suffix `-ad5x` | printer config from the board; IFS files optional | E |
| `buildroot/package/klipper/0001-*` | half-duplex RS-485 in the host (for the IFS) | keep; harmless elsewhere | E |
| `buildroot/package/klipper/0002`, `0010` | homing drip buffer 300 ms, multi-MCU homing timeout 50 ms as stock | profile values (slow host) | E |
| `buildroot/package/helixscreen/helixscreen.mk` | `PLATFORM_TARGET=mips`, `-DHELIX_KILN_AD5X`, keeps only the AD5X and generic printer pictures, only the `ad5x_ifs` AMS picture | target, define and picture list from the profile | E |
| `buildroot/package/ad5x-lvgl/`, `ad5x-recovery-ui/` | LVGL for the recovery UI (800x480) | resolution from the profile | E |
| `buildroot/package/ad5x-memtest/` (`S05ad5x-memtest`) | memory test for the X2600 RAM variants | per-SoC, optional | M |
| `buildroot/package/kiln-host/`, `kiln-rust/`, `kiln-rust-bin/` | Rust target `mipsel-kiln` (MIPS32r5, FP64, NaN2008); covers AD5X hardware only | optional; off in ports | M |
| `buildroot/package/moonraker/0001-0013` | none AD5X-specific (Kiln features) | generic | E |
| `buildroot/package/fluidd/`, `mainsail/`, `kiln-agent/`, `kiln-metadata/`, `python-*` | generic | generic | E |

## Init scripts (buildroot/package/ad5x-system/init.d/)

30 scripts in the main OS. Shared helpers are in `lib/`.

| Script | AD5X-specific | Board layer | Effort |
|---|---|---|---|
| `S00ad5x-kernel` | chainload of 6.6/7.3 from stock 5.10; `kiln_mem` memory rewrite (0x0ec00000, 0x0fbc0000, 0x0fc00000, `mem=252M`); `ingenic,x2600` check; stock kernel name | per-board kernel start hook; memory values from the profile | H |
| `S01ad5x-tryboot` | `ota` text flag; Kiln U-Boot state at `ota`+0x90000 | flag format and offsets from a board slot backend | M |
| `S02ad5x-logo` | logo into `/dev/fb0`, 800x480 | framebuffer and size from the profile | E |
| `S04ad5x-memory` | thresholds for 256/512 MiB X2600 variants (300000 kB), zram, tmpfs sizes | thresholds from the profile; tmpfs caps generic | E |
| `S05ad5x-data` | GPT names `userdata` and `usershare`, stock `/usr/data` and `/usr/prog` layout | partition names from the profile | E |
| `S05ad5x-watchdog` | `/dev/watchdog` timeout, stock kernel exception | timeout from the profile | E |
| `S06ad5x-early-hooks` | none beyond "not on Flashforge's 5.10" | generic | E |
| `S06ad5x-modules` | loads Flashforge's out-of-tree modules (`/module_driver`) on the stock kernel, touch parameters | per-board vendor-module hook (only on vendor kernels) | M |
| `S07ad5x-board` | PC11 heartbeat (GPIO label `GPC`), `backlight_gpio0`, `fb0`, 800x480 logo, stock `cmd_*` tools on 5.10 | board hook; pins and devices from the profile | M |
| `S35ad5x-sound` | piezo on PC12, PWM channel 13 of `pwmchip0` | PWM chip and channel from the profile | E |
| `S40ad5x-network` | MAC and saved Wi-Fi from `usershare` | factory-data hook | M |
| `S41ad5x-eth` | MAC from `usershare` `/MAC` or stock `/usr/prog/MAC` | factory-data hook | M |
| `S42ad5x-wifi`, `S46ad5x-wifi-log` | `wlan0` (generic) | generic | E |
| `S51ad5x-clock` | no RTC on the AD5X | profile key `rtc` | E |
| `S60ad5x-eboard` | runs `ad5x-mcu boot` (flash boards, start the eboard) | per-board MCU hook | M |
| `S61klipper` | probes the IFS on `/dev/ttyS4` (115200) before Klipper starts | optional IFS package | M |
| `S61ad5x-web`, `S62moonraker`, `S63nginx`, `S64ad5x-camera`, `S66ad5x-fluidd-defaults`, `S69ad5x-plugin-boot` | generic (Fluidd macro groups include IFS) | generic; IFS group optional | E |
| `S65ad5x-screen` | `ad5x-fbstream` on `/dev/fb0` | framebuffer from the profile | E |
| `S68ad5x-update-agent` | IFS firmware switch; slot and kernel actions; stock-related actions | IFS part optional; slots through the slot backend | M |
| `S70helixscreen` | waits for `/dev/fb0` (800x480) | from the profile | E |
| `S99ad5x-booted` | flag back to this slot; first-MiB offsets (0x4400, 0xA400) to tell whose boot loader runs; Kiln U-Boot records (+0x90000, +0x90200); eboard flash record | slot backend; boot loader check per board | M |
| `S99ad5x-install-recovery` | finishes a first install from stock (slot A recovery image) | per-board installer | M |
| `S99ad5x-stock-copy` | copy of the stock system on `usershare` (64 MiB free rule) | per-board "return to stock" package | M |
| `S99ad5x-update-recovery` | rewrites slot A (`kernel`, `rootfs`) with the bundled recovery OS | slot backend | M |

## System tools (bin/, lib/, src/, tools/*.py)

| Path | AD5X-specific | Board layer | Effort |
|---|---|---|---|
| `buildroot/package/ad5x-system/lib/slot.sh` | A/B over GPT names `kernel`/`kernel2`/`rootfs`/`rootfs2`, `ota:kernel2` flag, uImage checks, kernel names `Linux-5.10*`/`Linux-6.6-ad5x*`, U-Boot at 0x80100000, SPL range 0x4400-0xA3FF | board slot backend (names, flag format, image checks) | H |
| `lib/uboot.sh` | Kiln U-Boot state and records in `ota` (+0x90000, +0x90200) | follows the boot loader | M |
| `lib/bootloader.sh` | reads and writes the AD5X first MiB (SPL 0x4400-0xA3FF, U-Boot 0xA400, DDR table, `X2600H`/`X2600E`, 0x30000000) | per-board, only with an own boot loader | H |
| `lib/kernel.sh` | `KERNEL=stock` means Flashforge 5.10 with vendor modules | kernel kinds from the profile | E |
| `lib/memory.sh` | X2600 memory modes (standard 252 MiB, extended), 0x30000000 window | per-SoC values | M |
| `lib/vendor-tool` | wraps stock `cmd_gpio`, `cmd_fb`, `cmd_jpeg_display` | per-board vendor tools list | M |
| `lib/watchdog.conf` | marks that this system's kernels keep the boot loader's watchdog | generic | E |
| `lib/network.sh`, `ad5x_network.py`, `network-event`, `apps.sh`, `logs.sh`, `plugin-root.sh`, `rootpw.sh`, `webui.sh` | generic | generic | E |
| `bin/ad5x-mcu` | mainboard `ttyS2`, eboard `ttyS5`, IFS `ttyS4`; N32G455 ROM bootloader and eboard/IFS bootloaders; IFS F37 entry and flag page; stack-pointer check 0x2FFE0000; stock `ifs.hex` | per-board MCU list in the profile (port, chip, flasher, offset); flasher per chip | H |
| `bin/ad5x-kernel` | 6.6/7.3/stock kernel switch, U-Boot records | kernel list from the profile | M |
| `bin/ad5x-memory` | X2600 extended memory mode | per-SoC, optional | M |
| `bin/ad5x-vendor` | Flashforge/Ingenic modules and tools, sources: slot, saved stock squashfs, older image | per-board vendor file list | M |
| `bin/ad5x-stock-copy`, `bin/ad5x-restore-stock` | stock copy on `usershare`, first-MiB range, eboard back to stock | per-board "return to stock" package | M |
| `bin/ad5x-update`, `bin/ad5x-boot-recovery` | slot A/B, `mmcblk0p2`, stock `/usr/prog` | slot backend | M |
| `bin/ad5x-bootloader-notice` | notice about Kiln's AD5X boot loader (X2600, first MiB) | only with an own boot loader | M |
| `bin/ad5x-fb-show`, `bin/ad5x-fb-progress` | `/dev/fb0`, 800x480 | from the profile | E |
| `bin/ad5x-touch-units` | maps the touch controller's units to 800x480 and flips Y (stock module parameters) | panel size and touch range from the profile | E |
| `bin/ad5x-sound` | piezo PWM | PWM from the profile | E |
| `bin/ad5x-clock` | no RTC | profile key | E |
| `bin/ad5x-bootlog`, `ad5x-config-templates`, `ad5x-moonraker-migrate`, `ad5x-passwd`, `ad5x-umask`, `ad5x-webui`, `passwd` | generic | generic | E |
| `src/ad5x-fbstream.c` | `/dev/fb0` (or DRM on 7.3); reads the pixel format from the device | device from the profile | E |
| `tools/flash_n32.py` | N32G455 ISP over `ttyS2`, BOOT0 = GPIO 50, NRST = GPIO 49, flash at 0x08000000 | pins and port from the profile; keep the N32 protocol | M |
| `tools/flash_iap.py` | eboard (`ttyS5`) and IFS (`ttyS4`) bootloader protocol, F37 entry, flag page 0x0800D000 | Flashforge bootloader tool; optional | M |
| `tools/boot_eboard.py`, `tools/mcu_version.py` | default ports `ttyS5`, `ttyS2`; stock eboard start handshake | ports from the profile | E |
| `tools/ad5x_unit_cfg.py` | reads the stock settings file's calibration into `unit.cfg` | per-board calibration import hook | M |

## Klipper configs and extras (klipper/)

| Path | AD5X-specific | Board layer | Effort |
|---|---|---|---|
| `klipper/ad5x.cfg` | the AD5X factory config: `[mcu]` `ttyS2`, `[mcu eboard]` `ttyS5`, weighing board `ttyS7`, all pins, steppers, TMC2209, CoreXY, heaters, purge box and cutter positions, eboard PB7 hotend power | per-board printer config (the profile names it) | M |
| `klipper/printer.cfg` | includes `/usr/share/ad5x/config/ad5x.cfg`, `unit.cfg`, `local.cfg` | keep the split; include the board's config | E |
| `klipper/unit.cfg` | per-printer calibration from the stock settings file | per-board import | E |
| `klipper/ifs.cfg`, `klipper/generic-flashforge-ifs.cfg` | IFS on `ttyS4`, pins, purge settings | optional IFS package | M |
| `klipper/setup.cfg` | setup wizard: IFS, weighing board | per-board wizard steps | M |
| `klipper/local.cfg`, `plugins.cfg` | owner's overrides, plugin list | generic | E |
| `klipper/plugin-catalog.json`, `catalog-key.json` | catalog entries have no printer field; AD5X-only plugins listed for everyone | add a `devices` field; per-port catalog or shared signed list | M |
| `klipper/extras/ifs.py` (4344 lines) | Flashforge IFS protocol driver, `ttyS4` | optional IFS package | M |
| `klipper/extras/ad5x_weight.py`, `ad5x_zestimate.py` | AD5X bed weighing board (load cells) on `ttyS7`, 9600 | optional package | M |
| `klipper/extras/ad5x_setup.py` | wizard steps with IFS, load cells, purge box coordinates (for example X60 Y-3), test patch spots | wizard frame generic; steps per board | M |
| `klipper/extras/ad5x_envelope.py` | safe area 0..220 in X and Y by default | defaults from the printer config (already config options) | E |
| `klipper/extras/ad5x_plugins.py` (3551 lines) | IFS ownership (`owns_ifs`), IFS MCU pins link; otherwise generic | IFS hooks optional | M |
| `klipper/extras/ad5x_resume.py` | power-loss resume restores the IFS slot | IFS part optional | E |
| `klipper/extras/ad5x_sound.py` | runs `/usr/bin/ad5x-sound`; IFS events | generic | E |
| `klipper/extras/adc_filament_sensor.py` | AD5X toolhead analog runout sensor | generic module; used by the board config | E |
| `klipper/extras/pcb_fan_watch.py` | board fan on PA5 cools the TMC2209s | pin from the config | E |
| `klipper/extras/ad5x_config.py`, `ad5x_log.py`, `ad5x_mlock.py`, `ad5x_nozzle.py`, `ad5x_soak.py` | generic (some purge/IFS mentions) | generic | E |
| `klipper/macros/print_start.cfg`, `prime_line.cfg`, `ifs_templates.cfg`, `quick_actions.cfg`, `system.cfg` | purge box, brush, cutter and park positions; IFS swaps; AD5X bed size | coordinates as macro variables in the board config; IFS macros optional | M |
| `klipper/mcu-configs/*.config` (5) | N32G455 builds: mainboard flash start 0x0000, eboard and IFS 0x10000, 12 MHz crystal, USART1, IFS RS-485 DE on PA11 | per-board MCU list | E |
| `klipper/mcu-patches/0001-0007` | Flashforge eboard bootloader bypass and request, N32G455 128 KiB RAM, RS-485, IFS bootloader and F37 | per-board MCU patch set | M |
| `klipper/mcu-firmware/`, `klipper/mcu-dicts/` | prebuilt AD5X MCU images and data dictionaries; `FLASHED`, `FLASHED_IFS` | per-board firmware set | E |
| `klipper/sounds/` | generic | generic | E |
| `klipper/plugins/nozzle-guard/` | needs the weighing board | mark AD5X-only | E |
| `klipper/plugins/zmod-compat/`, `bambufy-compat/`, `nopoop/`, `recommend/` | zMod and bambufy G-code for the AD5X | mark AD5X-only | E |
| `tools/build_mcu.sh` | builds mainboard and eboard firmware for the N32G455 | MCU list from the profile | E |

## Moonraker components (moonraker/)

| Path | AD5X-specific | Board layer | Effort |
|---|---|---|---|
| `moonraker/components/kiln_os.py` (2587 lines) | updates through slot A, kernel switch (6.6/7.3/stock), recovery, IFS firmware switch, X2600 memory mode, release repo `djvalic/kiln-os` | board features as flags from the profile; IFS and memory parts optional; release repo per port | M |
| `moonraker/components/kiln_lanes.py` | IFS slots into Moonraker's `lane_data` | optional IFS package | M |
| `moonraker/moonraker.conf`, `moonraker-updates.conf` | `/data/ad5x` paths, Kiln update channel, IFS entries | generic; repo per port | E |

## HelixScreen patches (buildroot/package/helixscreen/)

108 patches: 66 with `ad5x` in the name (2 of them `kiln-ad5x-*`), 33 more named `kiln-*`, 9 others. 14 are about
the IFS. 23 test the `HELIX_KILN_AD5X` define. 13 call Kiln's `ad5x-*`
tools or `/data/ad5x` paths.

| Patches | AD5X-specific | Board layer | Effort |
|---|---|---|---|
| IFS: `0004`, `0010`, `0028`, `0036-0039`, `0052`, `0054`, `0066`, `0076`, `0077`, `0087`, `0096`, `0102`, `0110` | IFS slots, refill, firmware switch, live activity, toolhead sensor | optional, behind a profile flag | M |
| Wizard: `0001`, `0006`, `0012`, `0015`, `0084`, `0085`, `0088` | AD5X setup steps (purge box, soak, IFS) | per-board wizard steps | M |
| AD5X hardware screens: `0008`, `0009`, `0011`, `0018`, `0031`, `0035`, `0040`, `0041`, `0064`, `0089-0091`, `0093`, `0098`, `0099`, `0114`, `0115` | nozzle size, home layout, toolhead, no aux fan preset, chamber light, touch hold and calibration range, Z buttons, aux fan role | per-board defaults; most become settings | M |
| About screen: `0078`, `0079`, `0081`, `0082` | reads `mmcblk0` for eMMC info, X2600 processor name, `ttyS0` | values from the board file | E |
| System actions: `0055`, `0071`, `0072`, `0074`, `0094`, `0103`, `0116`, `0117` | boot into recovery, reboot through the agent, return to Flashforge, extended memory, boot loader notice, Kiln OS firmware page | features as flags (no "return to Flashforge" on other printers) | M |
| Kiln features: plugins, translations, Wi-Fi, lists, advanced settings, web interface (the rest) | generic | generic | E |
| `helixscreen.mk` | see Buildroot packages | | E |

## Recovery OS

| Path | AD5X-specific | Board layer | Effort |
|---|---|---|---|
| `buildroot/package/ad5x-recovery/lib/recovery.sh` | slots `kernel2`/`rootfs2`, `mmcblk0`, first MiB 0x4400-0xA3FF, `usershare` | slot backend | H |
| `buildroot/package/ad5x-recovery/swupdate/ad5x-slot-b.sh`, `mk-sw-description.sh`, `swupdate.config`, `swupdate-signed.config` | writes `rootfs2` and `kernel2` | slot names from the profile | M |
| `bin/ad5x-backup`, `bin/ad5x-restore` | partitions by GPT name, J28 hint | names from the profile | E |
| `bin/ad5x-bootloader-install` (1197 lines) | installs Kiln's SPL and U-Boot into the AD5X first MiB; fingerprint of the stock boot loader; X2600 variants; J28 | per-board, only with an own boot loader | H |
| `bin/ad5x-return-stock` (1610 lines) | puts Flashforge's system back: slots, `usershare`, stock `/usr/data`, IFS and eboard back to stock firmware, first MiB | per-board "return to stock" package | H |
| `bin/ad5x-restore-stock`, `bin/ad5x-boot-main`, `bin/ad5x-status` | slot names, stock system | slot backend | M |
| `bin/ad5x-usb-rescue` | writes slot B from a stick, `usershare` | slot backend | M |
| `bin/ad5x-recovery-auto` | boot-time actions incl. IFS and stock | mostly generic | E |
| `bin/ad5x-swu-apply`, `ad5x-usb`, `ad5x-zip-to-swu`, `ad5x-bootlog` | generic (`bootlog` writes `mmcblk0p5`) | trace target from the profile | E |
| `src/ad5x-ff-decrypt.c` | decrypts Flashforge update files for the way back to stock | per-vendor, optional | M |
| `init.d/S05ad5x-data` | `userdata`, `usershare` | names from the profile | E |
| `init.d/S06ad5x-early-pins` | PB0-PB3 on header J19 only, GPIO chip labels `GPB`/`GPIOB` | allowed pins from the profile | E |
| `init.d/S07ad5x-board` | PC11 heartbeat, `fb0`, 800x480 | board hook | M |
| `init.d/S01ad5x-recovery`, `S70swupdate`, `S80ad5x-recovery-ui`, `S85ad5x-auto`, `S99ad5x-recovery-ready` | slot names in `S01`; rest generic | slot backend | E |
| `recovery-ui/src/main.c`, `touch_cal.c`, `commands.c`, `lv_conf.h` | `#define W 800`, `H 480`, `TOUCH_W/H`, XRGB8888, `/dev/fb0` | screen size and format from the profile at build time | E |

## Install and rescue tools

| Path | AD5X-specific | Board layer | Effort |
|---|---|---|---|
| `tools/install/ad5x-install.sh` (653 lines) | first install from Flashforge stock or zMod: checks `ingenic,x2600` and `MACHINE=AD5X`, the GPT layout, the `ota` flag; saves stock to `/usr/data/ad5x/stock`; writes the idle slot | per-board installer; often the hardest part of a port | H |
| `tools/install/flashforge_init.sh` | runs from Flashforge's stock USB hook, shows progress on the panel | per-vendor entry point | H |
| `tools/make_install_stick.sh` | install bundle layout, screens at 800x480 | screens per resolution | M |
| `tools/make_swu.sh` | `.swu` for slot B, 100 MiB check | slot names and sizes from the profile | E |
| `tools/make_rescue_kit.sh`, `tools/ad5x_emmc_repair.py` (1650 lines), `tools/ad5x_emmc_image.py` | AD5X eMMC repair over the X2600 USB boot mode; first MiB; full-eMMC images for USBCloner | per-SoC rescue; the layout from the profile | H |
| `tools/ad5x_usershare.py` | factory partition: MAC, serial number | per-board factory data | M |
| `tools/check_vendor_free.sh` | list of Flashforge/Ingenic files that must not ship | per-board vendor list | E |
| `tools/qemu_stock.sh` | runs stock AD5X MIPS programs under qemu-user | per-arch, optional | E |
| `tools/ad5x_netconsole.py` | Kiln U-Boot netconsole | generic with the own boot loader | E |
| `tools/check_plugin.py`, `tools/new_plugin.sh`, `tools/plugin-template/` | generic | generic | E |

## Plugins

| Item | AD5X-specific | Board layer | Effort |
|---|---|---|---|
| Plugin API (`docs/plugin-api.md`, `ad5x_plugins.py`) | `requires_os` only; no printer or hardware field; public names `printer.ad5x_plugins`, `/data/ad5x/plugins-root` | add `devices` (or `requires_hw`: `ifs`, `load_cells`...) to `plugin.json`; keep names | M |
| Shipped plugins (`klipper/plugins/`) | all five are AD5X-flavoured (zMod, bambufy, weighing board) | mark per device | E |
| Catalog plugins (`klipper/plugin-catalog.json`) | IFS-bound: `spoolman` (spool per IFS slot), `happy-hare`, `afc`, `lanetag_klipper`/`ff_nfc`; AD5X pins or headers: `power-relay`, `aux-fan`; AD5X tuning: `edge`; print sequences show IFS slots: `sequences`, `macro-pack`; generic: `notify`, `timelapse`, `microspool`, `webslicer`, `tailscale`, `diehard-pushraker`, `obico` | per-device entries in the catalog | M |
| Plugin root hooks (`docs/plugin-root-hooks.md`) | early pins PB0-PB3 (J19) | allowed pins from the profile | E |

## Biggest blockers for a board layer

1. **The SoC.** The kernels, U-Boot, `chainload.ko`, the memory map and
   the memory modes are all Ingenic X2600 work. A new SoC means a new
   kernel (vendor or mainline) and no own boot loader at first.
2. **The slot layout.** The GPT names, the `ota` text flag, the 8/100 MiB
   slot sizes and the "recovery in slot A, main OS in slot B" rule are in
   `lib/slot.sh`, the recovery tools, SWUpdate, the installer, the update
   agent and U-Boot. This needs one slot backend with the names and the
   flag format from the profile.
3. **Board firmware.** `ad5x-mcu`, the flash tools and the MCU patches
   know three N32G455 boards on fixed ports, offsets and GPIOs. A board
   layer needs an MCU list in the profile (port, chip, flasher, flash
   offset, reset pins) and one flasher per chip family.
4. **The IFS everywhere.** The filament changer reaches Klipper extras,
   macros, the plugin manager, `S61klipper`, the update agent, Moonraker
   (`kiln_os`, `kiln_lanes`) and 14 HelixScreen patches. It should become
   one optional package with hooks.
5. **Install from stock and return to stock.** Both depend on Flashforge's
   USB hook, the stock layout, the stock settings file and Flashforge's
   update format. Every vendor needs its own; no setting covers it.
6. **The screen size.** 800x480 is fixed in the recovery UI, the logo and
   progress tools, touch scaling, install screens and HelixScreen's
   defaults. Mostly easy, but in many files.
7. **Vendor files on the stock kernel.** `ad5x-vendor`,
   `S06ad5x-modules`, `S07ad5x-board` and `bundle-stock.sh` carry a list
   of Flashforge/Ingenic files. Only needed while a port runs on its
   vendor kernel; becomes a per-board list.
8. **Public names.** `ad5x_*` modules and `/data/ad5x` paths are plugin
   API. They stay on every printer; a board layer must not rename them.

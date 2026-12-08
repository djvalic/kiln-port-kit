# Porting Kiln OS to another printer

This guide is for people who want Kiln OS on a Klipper-style printer other
than the Flashforge Adventurer 5X (AD5X). It explains what Kiln OS is made
of, how to judge whether a printer is a good candidate, and the stages of a
port, each with a checklist and the matching `kiln-checks` stage.

Be honest with yourself about the work. The AD5X port took months of
evenings: reverse engineering the boot path, a kernel port, board firmware
for three MCUs, a recovery system and many small fixes. A new printer with
a different SoC is the same amount of work again. A printer with the same
SoC (an Ingenic X2600) is much less.

You should be comfortable with:

- Linux on embedded boards: boot loaders, device trees, kernel configs,
  serial consoles;
- Buildroot (or at least cross-compiling);
- Klipper configs and MCU firmware;
- reading shell scripts and Python.

You also need a printer you are ready to open, and a way back when a write
goes wrong (see stage 0).

## Status: Kiln OS assumes the AD5X

Kiln OS today is an AD5X system. Paths, device names, partition names,
GPIO pins, the screen size and the IFS filament changer are written
straight into scripts, configs and patches.
[ad5x-specific-map.md](ad5x-specific-map.md) lists every such place.

A **board layer** (one device profile that the build, the boot scripts and
the tools read) is planned after Kiln OS v1.2.2 is stable. Until then, a
port is a **fork** of Kiln OS that follows the map: you change the AD5X
places for your printer, and keep the rest. Use `kiln-profile` to write the
device profile now anyway. It is the format the board layer will read, and
it keeps your port's facts in one file you can share.

## What Kiln OS is made of

Each layer has its own section in the
[architecture page](https://github.com/djvalic/kiln-os/blob/main/docs/architecture.md).

| Layer | What it is | Where in kiln-os | Carries over to a new printer? |
|---|---|---|---|
| Boot loader | The SoC's boot ROM loads an SPL, which starts a kernel from one of two slots. Kiln uses the vendor's boot loader by default and has its own SPL and U-Boot as an opt-in. | `u-boot/`, `buildroot/package/ad5x-bootloader/` | Only with the same SoC. Otherwise new work, or keep the vendor's boot loader. |
| Kernel | Kiln's 6.6 kernel (Ingenic SDK based, default) started from the stock 5.10 kernel by `chainload.ko`; mainline 7.3 as an opt-in. | `kernel-ingenic66/`, `kernel-mainline/`, `buildroot/package/ad5x-kernel66/`, `ad5x-kernel-mainline/` | Patches for the X2600 only. Other SoCs need their own kernel. |
| Root file system | Buildroot external tree: a read-only squashfs root, glibc, BusyBox init, Python, nginx. | `buildroot/` (defconfigs, `board/ad5x/`, packages) | Mostly yes. Toolchain flags, board scripts and size limits change. |
| Init scripts | BusyBox `rcS` runs `S00`..`S99`: kernel chainload, try-once boot flag, `/data`, memory, network, board firmware, services. | `buildroot/package/ad5x-system/init.d/` | The structure yes; about half the scripts have AD5X details. |
| System tools | `ad5x-update`, `ad5x-kernel`, `ad5x-mcu`, `ad5x-vendor` and helpers. | `buildroot/package/ad5x-system/bin/`, `lib/`, `src/`, some `tools/*.py` | Some as they are, some per board (MCU flashing, slots). |
| Klipper | Mainline Klipper with a few host patches, Kiln's extras (setup wizard, plugins, power-loss resume, sound, logs) and macros. | `klipper/`, `buildroot/package/klipper/` | Extras and macros mostly yes; the printer config and the IFS are AD5X-only. |
| Moonraker | Upstream Moonraker with patches, and Kiln's components `kiln_os` (updates, kernel, recovery) and `kiln_lanes` (IFS slots). | `moonraker/`, `buildroot/package/moonraker/` | `kiln_os` yes with path changes; `kiln_lanes` only with an IFS-like changer. |
| Screen | HelixScreen (upstream) with about 110 Kiln patches; a small LVGL touch UI in the recovery OS. | `buildroot/package/helixscreen/`, `recovery-ui/` | HelixScreen runs on many printers; Kiln's patches assume the AD5X in many places. |
| Updates, A/B, recovery | Updates go through a recovery OS in slot A that writes the main OS into slot B; "try once" boot flag; USB rescue; return to stock. | `buildroot/package/ad5x-recovery/`, `buildroot/board/ad5x-recovery/`, `tools/make_swu.sh` | The idea yes; the slot layout and flag format are the AD5X's. |
| Plugins | Optional bundles of Klipper config, Python and Moonraker components; a signed catalog. | `klipper/extras/ad5x_plugins.py`, `klipper/plugins/` | Yes. Some plugins are AD5X-only. |
| kiln-host (optional) | A Rust port of the Klipper host, opt-in; Python klippy stays as the fallback. | `buildroot/package/kiln-host/` | Leave it off in a port. It covers the AD5X's hardware only. |

## Is your printer a good candidate?

Answer these before you buy tools or open the printer. `kiln-survey`
answers most of them from a running stock printer.

| Question | Good | Hard | Stop |
|---|---|---|---|
| Is there a Linux host inside? | An ARM or MIPS SoC running Linux (Klipper host, or a vendor app) | The vendor app runs on an RTOS next to Linux | No Linux SoC (MCU-only printers): Kiln OS is a Linux system |
| RAM | 256 MiB or more | 128 MiB (Python klippy, Moonraker and a screen will be tight) | Less than 128 MiB |
| Flash | eMMC, 4 GB or more, with room for two root slots of 100 MiB+ | Raw NAND or SPI-NOR (other file systems, other update tools) | Less than about 512 MiB |
| MCUs | Klipper already supports the chips (STM32, GD32, N32G455, RP2040...) | A chip close to a supported one (needs MCU patches) | Unknown chips with no documentation |
| MCU flashing | ROM bootloader reachable from the host (BOOT0/reset on GPIO), or a bootloader with a known protocol | Only SWD (open the printer for every flash) | Read-protected chips you can't erase |
| Recovery when a flash fails | A SoC USB boot mode (Ingenic, Rockchip, Allwinner FEL, i.MX) or an SD card boot | A serial console plus a boot loader prompt only | Nothing: one bad write and the board is lost. **Do not port.** |
| Screen | Framebuffer or DRM panel with a Linux touch driver | A panel driven by a separate MCU over serial (needs its own UI firmware) | |
| Vendor kernel source | Released (GPL), or the SoC has a vendor SDK on the net | Only binaries: you need your own kernel from day one | |
| Root access on stock | SSH or a USB hook that runs a script | Only through a vendor update file you must rebuild | |

The recovery question decides. The AD5X became workable when its boot
ROM's USB mode was found on an internal header (J28): from then on even a
bad boot loader write could be undone from a PC.

## The stages

Each stage ends with a check you can run. `kiln-checks` runs the read-only
checks of one stage over SSH and Moonraker and prints what passed, what
failed and what it could not tell. Its README lists the options. The usual
call looks like this:

```
checks/kiln-checks --host <printer-ip> --profile device.toml --stage kernel
```

Live hardware tests (heaters, fans, motors) are not part of `kiln-checks`.
Run those by hand, about 10 seconds each, with the heater or motor switched
off automatically at the end.

### Stage 0: safety first

Nothing gets written to the printer before you have a full backup and a
proven way back.

Checklist:

- [ ] Root shell on the stock printer (vendor SSH, a USB stick hook, or a
      serial console).
- [ ] Partition table read and saved (`/proc/partitions`, the GPT names,
      `/proc/cmdline`, `/proc/mtd` on NAND).
- [ ] Full image of the whole flash copied to your PC, with a checksum
      checked after the copy. On eMMC: the user area **and** the boot
      areas (`mmcblk0boot0/1`).
- [ ] Each partition's checksum written down, so you can tell later which
      one changed.
- [ ] Factory data found and kept separately (MAC address, serial number,
      calibration). No release can give it back.
- [ ] A recovery path that works **without** anything on the flash: SoC
      USB boot mode, SD card boot, or a boot loader console. Proven on
      your printer: put the board into that mode and read the flash back
      through it once.
- [ ] Written down: the button, pads or header for that mode, the cable,
      the PC tool and its settings.

How Kiln did it on the AD5X:

1. The stock firmware runs a script from a USB stick at boot as root. Kiln
   used that hook to get a shell without writing anything ("USB test
   mode"), and later to run its own userspace from the stick on the stock
   kernel before it ever touched a slot.
2. The whole eMMC was copied over SSH with `dd if=/dev/mmcblk0 bs=1M`
   piped to the laptop and compressed there. Every partition got its own
   checksum. The boot areas turned out to be empty: the boot loader lives
   in the first MiB of the user area. See
   [emmc-backup.md](https://github.com/djvalic/kiln-os/blob/main/docs/emmc-backup.md).
3. The boot path was read before anything was written. The stock SPL picks
   a slot from a text flag in a small partition and has **no fallback**:
   a slot that doesn't start stays broken. Kiln added "try once" in its
   own init scripts for that reason. See
   [boot-slots.md](https://github.com/djvalic/kiln-os/blob/main/docs/boot-slots.md).
4. The way back was found by a community member: the X2600 boot ROM's
   USB mode on the internal J28 header, used with Ingenic's USB cloner to
   write a whole eMMC image back to a printer that no longer started. Kiln
   then built its own tools for it (a rescue kit that starts Kiln's U-Boot
   over USB and shows the eMMC to a PC as a disk). See
   [emmc-repair.md](https://github.com/djvalic/kiln-os/blob/main/docs/emmc-repair.md).
5. Kiln never writes the boot loader or the kernel partitions by default.
   Its own boot loader is a separate opt-in, offered only on boards whose
   stock boot loader matches a known fingerprint. See
   [own-boot-loader.md](https://github.com/djvalic/kiln-os/blob/main/docs/own-boot-loader.md).

Check: none. No tool can prove your recovery path: only you can, by
using it once before you write anything.

### Stage 1: survey

Find out what the printer has, without changing it.

Tools:

- **`survey/kiln-survey`** runs once on the stock printer. Read-only. Run
  it on the printer itself, or from your PC:

  ```
  survey/kiln-survey --ssh root@<printer-ip>
  ```

  It writes a `.tar.gz` with `survey.json` (the facts: SoC, RAM, flash
  and partitions, kernel and command line, serial ports, USB devices,
  framebuffer and input devices, running services, Klipper and Moonraker
  if present) and `raw/` (the command outputs it read them from). Keep
  the archive with your backup.

- **`unpack/kiln-unpack`** unpacks a vendor update or flash image:

  ```
  unpack/kiln-unpack <vendor-update-file> -o unpacked/
  unpack/kiln-unpack <encrypted-update> -o unpacked/ --password-file <file>   # some vendors encrypt updates
  ```

  It writes `unpack.json` (what it found: partitions, root file systems,
  kernels, MCU firmware, configs) and the unpacked tree. Use it to find
  the stock Klipper config, the MCU firmware files and the vendor's own
  modules. Do not publish what it unpacks: those are the vendor's files.

- **`cfgdiff/kiln-cfgdiff`** compares the stock Klipper config with Kiln's
  AD5X config (`klipper/ad5x.cfg`), section by section: pins, steppers,
  heaters, probes, and sections Kiln has no counterpart for (vendor-only
  modules).

  ```
  cfgdiff/kiln-cfgdiff <survey.tar.gz or stock printer.cfg> --kiln <kiln-os checkout>
  cfgdiff/kiln-cfgdiff <survey.tar.gz> --kiln <kiln-os checkout> --markdown -o cfgdiff.md
  cfgdiff/kiln-cfgdiff <survey.tar.gz> --kiln <kiln-os checkout> --brief   # fits a Discord message
  ```

  `--json` gives the same for scripts.

Checklist:

- [ ] Survey archive made and kept.
- [ ] SoC, CPU type (ARM, MIPS; float ABI, NaN mode on MIPS), RAM size
      and RAM variants (the same AD5X model ships with 256 or 512 MiB).
- [ ] Flash layout: slots, the boot flag (if any), the data partition,
      factory data.
- [ ] Kernel version, how it is loaded (uImage, FIT, zImage), whether it
      has kexec, loop devices, cgroups.
- [ ] Every serial port and what is on it (each MCU, sensors, debug
      console).
- [ ] Every MCU: chip, bootloader, flash offset, how the host resets it.
- [ ] Screen: resolution, framebuffer or DRM, touch controller.
- [ ] Vendor-only Klipper modules or vendor daemons the printer relies on
      (from `kiln-cfgdiff` and the survey's process list).

Check: `kiln-checks --stage survey`.

### Stage 2: device profile

Write the facts into a device profile, `device.toml`. The format and every
key are in `profile/README.md`; `profile/devices/ad5x.toml` is the full
reference for the AD5X.

```
profile/kiln-profile init --from <survey.tar.gz>     # a first device.toml
profile/kiln-profile validate device.toml
```

`init` fills what the survey knows and leaves the rest marked as missing.
`validate` tells you which keys are missing or don't fit together.

Checklist:

- [ ] SoC, architecture and toolchain flags.
- [ ] Flash device, partitions by name, slot scheme, boot flag.
- [ ] Serial ports per MCU, MCU chips and flashing method.
- [ ] Screen size and input device.
- [ ] GPIOs Kiln uses (heartbeat LED, MCU reset/boot pins, speaker).
- [ ] Recovery facts: the USB boot or SD boot method, the header.
- [ ] `kiln-profile validate` passes.

Check: `kiln-checks --stage survey --survey <survey.tar.gz> --profile device.toml`
(it compares the profile with what the survey found: SoC and partitions).

### Stage 3: build and boot your own kernel and root file system

Get a Kiln-style system running, first from RAM or a USB stick, then from
a slot.

```
profile/kiln-profile board device.toml -o board-out/
```

`board` generates a Buildroot BR2_EXTERNAL board skeleton from the profile:
a defconfig, `board/<name>/` with the post-build and post-image scripts and
a root overlay, and placeholders where Kiln's AD5X scripts have
board-specific parts. Merge it into your Kiln OS fork next to
`buildroot/board/ad5x/` (see "Buildroot" in the map).

Toolchain. Match the stock userspace's ABI at first, so the vendor's
modules and tools still run on the stock kernel if you need them. Kiln's
AD5X build uses glibc and GCC 14 with `-march=mips32r5 -mfp64
-mnan=2008`, because the stock userspace is hard float with a 64-bit FPU
and NaN2008; kernel headers stay at the stock kernel's version (5.10) so
the image runs on it.

Kernel: chainload first, own boot loader later. This is what Kiln did:

1. **Stock kernel, own userspace.** The first Kiln images ran on the
   printer's own 5.10 kernel with the vendor's driver modules, copied from
   the printer at install time (never shipped). Nothing in the boot path
   changed.
2. **Own kernel, started from the stock kernel.** The stock kernel has no
   kexec, so Kiln wrote `chainload.ko`, a module that copies a kernel into
   RAM and jumps to it (`kernel-ingenic66/chainload/`). The first init
   script loads it, so the kernel partitions keep the stock kernel. A start
   that fails falls back to the stock kernel at the next boot. Kiln's 6.6
   came from Ingenic's SDK, which had drivers for every block in the stock
   device tree: weeks of work, not months.
3. **Mainline kernel.** A community port of mainline 7.3 for the X2600
   (88 patches) came later, as an opt-in.
4. **Own boot loader.** Kiln's own SPL and mainline U-Boot came last, as
   an opt-in, after the USB recovery path was proven and after cold start
   and fallback tests on the bench.

If your printer's vendor kernel has kexec, use it instead of a chainload
module. If its boot loader can boot from USB or SD, test there first.

Checklist:

- [ ] Buildroot builds your defconfig with the matching toolchain.
- [ ] Root file system starts on the stock kernel (from a stick or RAM)
      without writing to the flash.
- [ ] Serial console or network log works, so you see a failed start.
- [ ] Own kernel boots (chainload, kexec, or from a test slot).
- [ ] Every device works on it: storage, network, USB, serial ports,
      display, touch, watchdog.
- [ ] A failed start falls back by itself (to the stock kernel, or the
      other slot).
- [ ] Cold start tested (power off, wait, power on), not only reboots.

Check: `kiln-checks --stage kernel`.

### Stage 4: Klipper on the stock MCUs

Checklist:

- [ ] Printer config from the stock one (`kiln-cfgdiff` shows the
      sections), with Kiln's includes: `klipper/printer.cfg` includes the
      factory config, `unit.cfg` (per-printer calibration) and `local.cfg`
      (the owner's changes). Keep that split. See
      [config-layout.md](https://github.com/djvalic/kiln-os/blob/main/docs/config-layout.md).
- [ ] Klipper firmware built for each MCU (`tools/build_mcu.sh` and
      `klipper/mcu-configs/` are the AD5X example). Note the flash offset
      the vendor's bootloader expects.
- [ ] MCU patches written where mainline doesn't fit (the AD5X needed
      seven: a bootloader bypass and request for the toolhead board, the
      N32G455's RAM size, half-duplex RS-485 for the filament unit).
- [ ] A flashing path from the host that needs no opening of the printer
      (the AD5X mainboard: ROM bootloader through BOOT0 and reset on two
      host GPIOs; the toolhead board: its own bootloader).
- [ ] A way back to the stock MCU firmware written down and tested
      (see [mcu-flashing.md](https://github.com/djvalic/kiln-os/blob/main/docs/mcu-flashing.md)).
- [ ] Vendor-only modules replaced: list each one, what it did, and what
      replaces it (a Klipper extra, a plugin, or nothing).
- [ ] Each heater, fan, motor and endstop checked live, 10 seconds each,
      with automatic off.
- [ ] First homing, first probe, first print.

Check: `kiln-checks --stage klipper` (Klipper ready, every MCU connected,
versions match, no config warnings, temperatures plausible).

### Stage 5: screen

HelixScreen runs on many Klipper printers and talks only to Moonraker, so
it is usually the easiest part. Kiln builds it from upstream with about 110
patches; most of them are Kiln's own screens (setup wizard, IFS, plugins,
updates), not AD5X hardware. See
[helixscreen-integration.md](https://github.com/djvalic/kiln-os/blob/main/docs/helixscreen-integration.md).

Checklist:

- [ ] Framebuffer or DRM device found; resolution known.
- [ ] Touch input works and is calibrated (Kiln's `ad5x-touch-units`
      handles a touch controller whose range doesn't match the panel).
- [ ] Upstream HelixScreen runs first, without Kiln's patches.
- [ ] Kiln patches added one group at a time; drop the AD5X-only ones
      (IFS, purge box, AD5X picture) or put them behind a flag.
- [ ] Boot logo and recovery UI at your resolution (the recovery UI is
      800x480 fixed today).
- [ ] Cold start shows a picture (the AD5X panel stayed dark after a cold
      boot until five display driver fixes).

Check: `kiln-checks --stage screen`.

### Stage 6: updates and recovery

Checklist:

- [ ] Slot scheme decided: two root slots plus a recovery OS (Kiln's
      way), or a vendor A/B scheme you reuse.
- [ ] Boot flag written and read from userspace; "try once": the first
      init script points the flag at the known-good slot, the last one
      (after SSH is up) points it back.
- [ ] Recovery OS builds from your tree and starts on its own.
- [ ] An update installs from Moonraker (Fluidd's update button), through
      the recovery OS, and a broken update comes back on the other slot.
- [ ] Return to stock works and is tested.
- [ ] A rescue path for a printer that doesn't start at all, documented
      for owners (the AD5X rescue kit: USB boot mode plus a PC tool).

See [updates.md](https://github.com/djvalic/kiln-os/blob/main/docs/updates.md),
[recovery-os.md](https://github.com/djvalic/kiln-os/blob/main/docs/recovery-os.md),
[boot-order.md](https://github.com/djvalic/kiln-os/blob/main/docs/boot-order.md).

Check: `kiln-checks --stage updates`.

### Stage 7: plugins and Kiln extras

Most of Kiln's Klipper extras work on any printer: the plugin manager,
power-loss resume, logs, sound (with another speaker pin), nozzle size,
bed soak. Some are AD5X-only:

| AD5X-only | Why | In a port |
|---|---|---|
| IFS (`klipper/extras/ifs.py`, `klipper/ifs.cfg`, IFS macros, `kiln_lanes`, HelixScreen IFS patches) | Flashforge's 4-slot filament changer and its protocol | Leave out, or replace with your printer's changer |
| Bed weighing board (`ad5x_weight.py`, `ad5x_zestimate.py`) | AD5X load cells on their own UART | Leave out unless your printer has the same board |
| Setup wizard steps (`ad5x_setup.py`) | Purge box, IFS and load cell steps | Keep the frame, rewrite the steps |
| Purge box, brush, cutter positions in the macros | AD5X mechanics | Your printer's coordinates |
| zMod and bambufy compatibility plugins | G-code made for AD5X zMod | Only if your printer has a similar community firmware |

Plugins declare the plugin API they need (`requires_os`), not a printer.
A port should add its printer to its catalog entries so owners don't
install AD5X-only plugins. See
[plugins.md](https://github.com/djvalic/kiln-os/blob/main/docs/plugins.md)
and [plugin-api.md](https://github.com/djvalic/kiln-os/blob/main/docs/plugin-api.md).

Keep the public names (`printer.ad5x_plugins`, `/data/ad5x/...`, the
`ad5x-*` commands) as they are in your fork. Plugins and installed
printers rely on them; renaming them breaks plugins.

Checklist:

- [ ] Plugin manager works (`LIST_PLUGINS`), a plugin installs and runs.
- [ ] AD5X-only extras switched off or replaced.
- [ ] Shipped plugins checked for your printer.

Check: `kiln-checks --stage plugins`.

### Stage 8: sharing the port

- Talk early. Say what printer you are porting in the Kiln OS Discord,
  channel **#dev-chat**, before you are deep in. Someone may have the same
  SoC or board.
- Bugs and feature requests for Kiln OS go to GitHub issues on
  [djvalic/kiln-os](https://github.com/djvalic/kiln-os/issues). Changes
  that help every port (a hard-coded path made a setting, a hook point)
  are welcome as pull requests there.
- Share your device profile and your survey's `survey.json` (check it
  first for serial numbers, MAC addresses and IP addresses). Never share
  vendor files: no firmware, kernels, modules or configs copied from the
  printer.
- Keep a list of everything you changed from stock and from Kiln OS. The
  AD5X keeps one
  ([deviations-from-stock.md](https://github.com/djvalic/kiln-os/blob/main/docs/deviations-from-stock.md)).
- Write the recovery steps for owners before you call the port usable.

## Lessons from the AD5X

Real problems the AD5X port ran into. Expect the same kind on your printer.

- **The boot loader has no fallback.** The stock SPL boots whatever slot
  the flag names. Kiln's "try once" (the first init script points the flag
  at the other slot, the last one points it back after SSH is up) gives a
  fallback without touching the boot loader.
- **No kexec in the stock kernel.** Starting Kiln's own kernel needed a
  chainload module built against the stock kernel's headers. It also needs
  the memory map right: Kiln's kernels take the stock `mem=` window and
  drop the RAM the stock media drivers reserved, while the co-processor's
  RAM and the crash log area stay reserved.
- **Display dark after a cold boot.** Kiln's 6.6 kernel showed a picture
  after a reboot from stock but not after power-on. Five patches to the
  vendor display driver fixed it (clock before registers, no rotator setup
  without rotation, no DMA start before setup...). Always test cold starts.
- **Cache flushes.** The mainline kernel's decompressor jumped to the
  kernel without writing back the L1 data cache. No hang was ever traced
  to it, but without the flush the end of the kernel's init code depends
  on what the cache happened to evict, so the fix stays. A real SoC bug
  came next: with the L2 prefetcher on, DMA reads could return stale data
  (about 1 in 500 Wi-Fi register reads) until an uncached load was added
  before the L2 invalidate. It looked like a random driver bug at first.
- **Old TLB code paths.** The X2600 reports an "invalidate the whole MMU"
  feature the kernel treated as missing; the fallback path hung at start.
- **CPU feature tables written for an older core.** Ingenic's overrides
  for an older XBurst core made every thread-local access trap on the
  X2600 (559 ns instead of 2.8 ns). Check what the kernel thinks your CPU
  has.
- **Interrupt routing.** On the mainline kernel all peripheral interrupts
  go to CPU 0, so one core does all interrupt work. Kiln deferred the fix
  (per-IRQ affinity). Measure where interrupts land on a multi-core SoC.
- **Small RAM folders.** Buildroot mounts `/tmp`, `/run` and `/dev/shm`
  without a size, so each could take half the RAM. Kiln caps `/tmp` at
  24 MiB; uploads and update files go to the data partition, not `/tmp`.
- **256 vs 512 MiB of RAM on the same model.** Some AD5X units have a
  different chip variant with half the RAM. Kiln adds zram swap and other
  settings on the small one. Don't assume every unit of a model is the
  same; the boot loader's DDR settings differ too.
- **Read-only root.** Python can't write bytecode caches on a squashfs
  root, so Klipper and Moonraker are compiled at build time. When you test
  a changed `.py` file by bind-mounting it, replace its `__pycache__` too,
  or the old bytecode runs.
- **Slot size.** The AD5X root slots are 100 MiB. Kiln trims Python,
  HelixScreen's printer pictures and unused programs at build time to
  stay inside.
- **Board firmware quirks.** The nozzle heater didn't heat until a second
  "hotend power enable" pin was set. The toolhead board stays in its
  bootloader after a reset unless told to start. The filament unit talks
  half-duplex RS-485, which needed kernel, Klipper host and MCU patches.
- **A slow host.** The multi-MCU homing timeout had to match stock's
  (50 ms), and the homing step buffer was raised to 300 ms, because the
  host is a slow MIPS core. Klipper runs at a higher priority, as stock's
  app did.
- **No battery clock.** Every start begins in 1970 until NTP answers. Kiln
  saves the last known time to the data partition.
- **Watchdog hand-off.** A watchdog the boot loader starts must be kept and
  fed by the kernel until userspace opens it, or the printer resets during
  a long start.
- **Vendor files stay on the printer.** Releases contain no vendor files.
  The installer copies the stock modules and tools from the printer itself
  to the data partition, and `tools/check_vendor_free.sh` checks every
  release file. Plan this from the start: it shapes the installer.
- **Wi-Fi drivers.** The USB Wi-Fi adapter needed nine driver fixes
  (most of them backports from later kernels) before it stayed connected
  through a large upload.

# kiln-port-kit docs

| Page | What it is for |
|---|---|
| [porting-guide.md](porting-guide.md) | Start here. What Kiln OS is made of, whether your printer is a good candidate, and the stages of a port (safety, survey, device profile, kernel and root file system, Klipper, screen, updates and recovery, plugins, sharing), each with a checklist and its `kiln-checks` stage. Ends with lessons from the AD5X. |
| [maintaining-a-printer.md](maintaining-a-printer.md) | For a printer's maintainer: the job, the status levels (official, community, experimental), the checklist, and what to run before each release candidate. |
| [builder.md](builder.md) | `kiln-dev build`: building Kiln OS images from your own checkout in a container, the steps, the output, qemu-mipsel, Mac and Windows notes. |
| [emulator.md](emulator.md) | `kiln-dev sim`: the emulator layers (L1 Klipper, L2 Moonraker and web UI, L3 HelixScreen), what each catches and what it can't. |
| [updates-plugins-screens.md](updates-plugins-screens.md) | Outline: updates only for the right printer, plugins that ask for features, screens that follow features. |
| [ad5x-specific-map.md](ad5x-specific-map.md) | Every place in the Kiln OS source that assumes the Flashforge AD5X, by layer, with how a board layer would make it general and how hard that is. Use it as the to-do list for a fork. |

## The tools

Each tool has a README in its folder with the full options.

| Tool | Stage | What it does |
|---|---|---|
| [`survey/kiln-survey`](../survey/) | 1 | Read-only survey of the stock printer, on the printer or with `--ssh root@<printer-ip>`. Writes a `.tar.gz` with `survey.json` and `raw/`. |
| [`unpack/kiln-unpack`](../unpack/) | 1 | Unpacks a vendor update or flash image. Writes `unpack.json` and the unpacked tree. |
| [`cfgdiff/kiln-cfgdiff`](../cfgdiff/) | 1, 4 | Compares the stock Klipper config with Kiln's AD5X config. Text, `--json` or `--markdown`. |
| [`profile/kiln-profile`](../profile/) | 2, 3 | The `device.toml` format: `validate`, `init --from` a survey, and `board -o DIR` for a Buildroot BR2_EXTERNAL board skeleton. `profile/devices/ad5x.toml` is the reference. |
| [`kiln-dev`](../dev/) | all | Container builder and emulator: `setup`, `build PRINTER`, `export`, `sim l1 FILE.gcode`, `sim up`/`check`/`shot`. |
| [`checks/kiln-checks`](../checks/) | all | Read-only bring-up checks over SSH and Moonraker, per stage: `survey`, `kernel`, `klipper`, `screen`, `updates`, `plugins`. |

## Kiln OS documentation

The pages in the Kiln OS repository that a port needs most:

- [architecture.md](https://github.com/djvalic/kiln-os/blob/main/docs/architecture.md): how the system fits together
- [boot-order.md](https://github.com/djvalic/kiln-os/blob/main/docs/boot-order.md): every init script, in order
- [boot-slots.md](https://github.com/djvalic/kiln-os/blob/main/docs/boot-slots.md): the AD5X A/B slots, the boot flag, J28
- [own-boot-loader.md](https://github.com/djvalic/kiln-os/blob/main/docs/own-boot-loader.md): Kiln's SPL and U-Boot
- [emmc-backup.md](https://github.com/djvalic/kiln-os/blob/main/docs/emmc-backup.md) and [emmc-repair.md](https://github.com/djvalic/kiln-os/blob/main/docs/emmc-repair.md): backup and USB rescue
- [install.md](https://github.com/djvalic/kiln-os/blob/main/docs/install.md): the first install from stock, vendor files, return to stock
- [recovery-os.md](https://github.com/djvalic/kiln-os/blob/main/docs/recovery-os.md) and [updates.md](https://github.com/djvalic/kiln-os/blob/main/docs/updates.md): recovery OS and updates
- [data-layout.md](https://github.com/djvalic/kiln-os/blob/main/docs/data-layout.md) and [config-layout.md](https://github.com/djvalic/kiln-os/blob/main/docs/config-layout.md): files on `/data` and the Klipper config split
- [mcu-flashing.md](https://github.com/djvalic/kiln-os/blob/main/docs/mcu-flashing.md): board firmware, flashing and the way back
- [memory.md](https://github.com/djvalic/kiln-os/blob/main/docs/memory.md): RAM variants, zram, tmpfs limits
- [helixscreen-integration.md](https://github.com/djvalic/kiln-os/blob/main/docs/helixscreen-integration.md): HelixScreen and Kiln's patches
- [api.md](https://github.com/djvalic/kiln-os/blob/main/docs/api.md), [plugins.md](https://github.com/djvalic/kiln-os/blob/main/docs/plugins.md), [plugin-api.md](https://github.com/djvalic/kiln-os/blob/main/docs/plugin-api.md): Moonraker endpoints and the plugin interface
- [deviations-from-stock.md](https://github.com/djvalic/kiln-os/blob/main/docs/deviations-from-stock.md): what Kiln changes from stock, as an example list
- [pinout-ad5x.md](https://github.com/djvalic/kiln-os/blob/main/docs/pinout-ad5x.md): the AD5X board headers

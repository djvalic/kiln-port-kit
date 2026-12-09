# kiln-port-kit

Tools and a guide for porting Kiln OS to other printers. Kiln OS runs on the
Flashforge Adventurer 5X (AD5X) today; this kit helps you find out what
another printer has, what of Kiln carries over, and how to bring it up step
by step.

| Folder | Tool | What it does |
|---|---|---|
| `survey/` | `kiln-survey` | Runs once on the stock printer (read-only) and collects the hardware and software facts a port needs |
| `unpack/` | `kiln-unpack` | Unpacks a vendor update file: partitions, root filesystem, MCU firmware, configs |
| `cfgdiff/` | `kiln-cfgdiff` | Compares a stock Klipper config with Kiln's AD5X config |
| `profile/` | `kiln-profile` | Device profile format and a Buildroot board skeleton generated from it |
| `checks/` | `kiln-checks` | Bring-up checks for each porting stage |
| `kiln-dev`, `dev/` | `kiln-dev` | Builds Kiln OS images from your checkout in a container and runs Kiln OS in an emulator (Klipper, Moonraker, Fluidd/Mainsail, HelixScreen in a browser) |
| `docs/` | | The porting guide |

Start with `docs/porting-guide.md`. Printer maintainers: `dev/README.md`
and `docs/maintaining-a-printer.md`. Where Kiln is heading with more than
one printer (draft, not final): `ROADMAP.md`.

No vendor files are included or ever committed here: the tools work on
files from your own printer. `tools/check-public.sh` checks each commit
for vendor files and private data.

License: GPL-3.0 (same as Kiln OS).

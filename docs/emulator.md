# The Kiln OS emulator

`kiln-dev sim` runs Kiln OS's software on your computer, in layers. Each
layer runs Kiln's real code from your checkout and replaces only the
hardware. This page says what each layer catches and what it can't, so
you know when a printer test is still needed.

| Layer | Command | Runs | Instead of the hardware |
|---|---|---|---|
| L1 macro | `sim l1 FILE --mode macro` | Kiln's Jinja macros over a G-code file, through the macro simulator from Kiln's own tests (`tools/test_print_start.py`) | A printer state in Python |
| L1 batch | `sim l1 FILE --mode batch` | Real Klipper at Kiln's commit with Kiln's patches and extras, on the AD5X config as after the first boot, with the G-code file as input | The MCUs write their commands to a file; fake IFS and weighing board |
| L2 | `sim up --layers 1,2` | L1 live, plus Moonraker at Kiln's commit with Kiln's patches, `kiln_os` and `kiln_lanes`, Fluidd and Mainsail, nginx, and Kiln's root agent | Shims for the boot flag, kernel, memory, MCU flashing, reboot |
| L3 | `sim up` | L2 plus HelixScreen built from Kiln's patched source, on an 800x480 virtual screen in your browser | SDL on X11 instead of the panel |

A real Kiln OS image under QEMU (L4) and a simulated MCU (simulavr) are
not part of this version.

## L1: a G-code file through Kiln

```sh
./kiln-dev sim l1 ~/prints/part.gcode                  # both modes
./kiln-dev sim l1 part.gcode --mode batch --no-soak    # skip the real-time heat soak
./kiln-dev sim l1 part.gcode --json                    # for scripts
./kiln-dev sim l1 part.gcode --mode batch --keep l1-part   # keep klippy.log and the streams
```

The report ends with what went wrong, if anything: refusals (a macro that
said no, such as "the toolhead still has filament"), errors, commands
Klipper didn't know and the line where Klipper stopped. The exit code is 1
when there was an error.

**Macro mode** takes about a second for a 70,000-line file. It lists the
print start's steps as the screen would show them, the macros run, heater
targets, moves, Z height, filament length, bed meshes and the commands it
passed over.

**Batch mode** runs Klipper itself:
- Klipper's config is checked as on the printer: every option of every
  section, the plugins' config, the macros.
- G-code goes through the real G-code parser, the macros, Kiln's extras
  (IFS, soak, setup, nozzle guard...) and the motion planner, with the
  real kinematics and limits.
- The report counts the commands sent to each MCU, the steps per stepper
  and the homing moves. These are decoded from the stream with Klipper's
  `parsedump.py` against the dictionaries in `klipper/mcu-dicts`.
- The IFS is Kiln's `tools/fake_ifs.py` on a pty at `/dev/ttyS4`. The
  weighing board is `tools/pty_logger.py` at `/dev/ttyS7`. The toolhead
  filament sensor follows the fake IFS.

What batch mode can't see:
- Nothing answers from the MCUs. Temperatures stay at 0, heater waits
  pass at once, endstops trigger at once, probing returns a fixed height.
  A file that heats and prints runs end to end, but nothing about real
  timing, thermal behaviour or step timing on the MCU is tested.
- Waits that count real time still wait. The heat soak is the long one;
  `--no-soak` turns it off for the run.
- The fake IFS moves each lane's strand, but the toolhead's extruder
  doesn't pull it. A load works. The first colour change stops the run
  with an IFS error the printer wouldn't give, such as `unload channel 1:
  filament still in the toolhead`. Everything up to that line is real: the
  print start, the first load, the mesh, the first layers. Single-colour
  files run to the end.
- One run takes about 30 to 90 seconds plus the file's own waits.

Another printer's config can be checked the same way. This is how the
Creator 5 port's config was first checked:

```sh
./kiln-dev sim l1 test.gcode --mode batch \
    --config $HOME/c5/printer.cfg --extras klipper/creator5 \
    -d $HOME/c5/dicts/mainboard.dict -d eboard=$HOME/c5/dicts/eboard.dict \
    -d eheaterboard=$HOME/c5/dicts/heaterboard.dict
```

- `--config FILE` runs that config as it is. Its folder is mounted, so
  its includes are found. There is no first-boot layout and no fake IFS.
- `-d [NAME=]FILE` gives the data dictionary of each MCU. Klipper needs
  the dictionary of the firmware that will really run on each board. For
  a stock board that is the vendor's dictionary from your own printer:
  keep it outside the checkout and never commit it.
- `--extras DIR` copies `DIR/*.py` into `klippy/extras` (a path in the
  checkout).
- Files on your computer are mounted read-only. Other paths are read
  from the checkout.

## L2: Moonraker, the web UI and the root agent

```sh
./kiln-dev sim up --layers 1,2
./kiln-dev sim check
./kiln-dev sim logs          # the supervisor; service logs are in /work/sim/logs
./kiln-dev sim down
```

What runs:
- Klipper as in L1, but live: G-code from Moonraker's API socket.
- Moonraker at `moonraker.mk`'s commit with Kiln's patches, `kiln_os` and
  `kiln_lanes` from the checkout, and the image's `moonraker.conf` and
  `moonraker-updates.conf`. The top config is written as `S62moonraker`
  writes it. Moonraker runs as user `klipper`.
- Fluidd and Mainsail from the release zips pinned in the checkout, with
  their checksums checked. They are set up by the checkout's
  `S61ad5x-web`, and nginx uses Kiln's `nginx.conf`.
- The checkout's root agent (`S68ad5x-update-agent`) handles kiln_os's
  requests once a second.
- `/etc/kiln-version`, `/data/ad5x`, and `/etc/kiln/device.json` when the
  checkout has one.

What `sim check` shows: the web UI on port 80, Moonraker's components,
kiln_os's info, the update manager entries, Klipper's objects through
Moonraker, a G28 through Moonraker, and a switch from Fluidd to Mainsail
and back through the root agent.

What L2 catches: Moonraker components that fail to load, broken
`moonraker.conf` sections, kiln_os endpoints and their answers, the update
manager config, the web UI switch, nginx config errors, plugin Moonraker
parts listed in `plugins.cfg`, and anything Fluidd or Mainsail show from
Klipper's objects.

What it can't:
- Nothing is installed. The shims for `ad5x-update`, `ad5x-kernel`,
  `ad5x-boot-recovery`, `ad5x-memory`, `ad5x-mcu`, `ad5x-passwd`,
  `reboot` and `poweroff` log the call to `/work/sim/logs/shims.log` and
  answer as the real tools do when they succeed. An update test here ends
  at "staged"; the recovery OS, slots and boot flag need a printer (or
  L4, later).
- No camera, Wi-Fi or NetworkManager, sound, power relay or USB.
- kiln_os's update check asks GitHub for the newest release, as the
  printer does. Without internet it says so.
- Klipper runs as root here because the fake boards' ptys belong to root.

## L3: the touch screen

```sh
./kiln-dev sim up                 # all layers; the first start builds HelixScreen (15 to 30 min)
./kiln-dev sim up --helix-mock    # HelixScreen with its own mock printer instead of Moonraker
./kiln-dev sim shot screen.png    # a screenshot, saved in /work/sim/
```

Open http://127.0.0.1:6080/vnc.html and use the mouse as a finger.

The source is made the way the image makes it: Buildroot's extract and
patch steps for the `helixscreen` package, with Kiln's patches, from the
same download as the image. The build uses upstream's desktop target
(SDL) with Kiln's AD5X define (`-DHELIX_KILN_AD5X`) and the language packs
from the patched translations. The binary is rebuilt only when the
patches or the package files change.

What L3 catches: screens and texts from Kiln's patches, the setup wizard's
flow against the emulated Klipper, panels that break with Kiln's objects,
translation keys, and layout at 800x480.

What it can't: the framebuffer or DRM path, rotation, touch calibration,
backlight, sound, memory limits, and speed on the printer's CPU. These are
the screen checks in the maintainer checklist
([maintaining-a-printer.md](maintaining-a-printer.md)).

## Where things are

| Path in `/work` | What |
|---|---|
| `cache/` | Klipper and Moonraker trees with Kiln's patches, Moonraker's venv, the Fluidd and Mainsail zips |
| `sim/logs/` | Service logs and `shims.log` |
| `sim/status.json` | What the emulator started, with versions |
| `sim/helixscreen/` | HelixScreen's patched source and build |
| `dl/` | Buildroot downloads, shared with `kiln-dev build` |

Inside the emulator container (`kiln-dev sim shell`) the printer's files
are where the image has them: `/home/klipper/printer_data`, `/usr/lib/klipper`,
`/usr/lib/moonraker`, `/data/ad5x`, `/usr/share/ad5x`.

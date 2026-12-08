# kiln-cfgdiff

Compares a printer's stock Klipper config with Kiln OS's AD5X config and
shows how much of Kiln carries over: what can be reused as is, what needs
this printer's values, and what needs new code.

Python 3 standard library only. Nothing is written except the report (and
only where you ask with `-o`).

## Usage

```
kiln-cfgdiff STOCK [--kiln PATH] [--json | --markdown] [options]
```

`STOCK` is the printer's stock config, any of:

- a `printer.cfg` (its `[include]`s are followed)
- a config directory (its `printer.cfg` is used; without one, every `.cfg`
  in name order)
- a `kiln-survey` archive (`.tar.gz`): `survey.json` lists the config
  files under `"klipper": {"files": [...]}`; the archive is read in
  memory, never extracted
- an extracted survey directory (with `survey.json`)
- a `kiln-unpack` output directory: `unpack.json` lists them under
  `"found": {"klipper": {"config_files": [...]}}`

Kiln's config comes from a kiln-os checkout (or its `klipper/` folder):
`--kiln PATH`, or the `KILN_OS` environment variable. The tool reads
`klipper/printer.cfg` and everything it includes, the way the printer
does: the installed paths (`/usr/share/ad5x/config/...`, the config
folder's `macros/*.cfg`, the plugins enabled in `plugins.cfg`) are mapped
back into the checkout.

Options:

| Option | What it does |
|---|---|
| `--json` | Full report as JSON (every list complete) |
| `--markdown` | Markdown tables, for a GitHub issue or a Discord post |
| `--brief` | Only the summary, the "needs new code" list and kinematics (fits one Discord message with `--markdown`) |
| `--limit N` | Longest list in text/Markdown output (default 15, 0 = all) |
| `--gcode FILE` | Slicer G-code file or slicer profile (`.ini`, `.json`) to check; repeatable |
| `--no-auto-slicer` | Don't look for slicer profiles next to the stock config |
| `--klipper PATH` | A Klipper checkout whose `klippy/extras` modules count as upstream too |
| `-o FILE` | Write the report to a file |

Examples:

```
export KILN_OS=~/src/kiln-os
kiln-cfgdiff ~/backup/printer_data/config
kiln-cfgdiff kiln-survey-myprinter.tar.gz --markdown --brief
kiln-cfgdiff ./unpacked --gcode benchy.gcode --json -o report.json
```

## Reading Klipper config

The reader follows Klipper's own rules (`klippy/configfile.py`):

- everything after `#` is a comment, also inside G-code; `;` starts a
  comment at the start of a line or after a space
- an option goes on over the lines below it that are indented more (G-code
  blocks); blank lines inside stay, comment-only lines are dropped
- option names are case-insensitive
- `[include path]` is read where it stands, relative to the including file;
  globs are expanded and sorted; a glob that matches nothing is fine, a
  missing plain file is reported
- a section seen again merges: the later option wins, other options stay
  (so a later `gcode:` replaces a whole macro body)
- the `SAVE_CONFIG` block (`#*#` lines) of the main file is read last, and
  its options that the regular config already sets are ignored, as in
  Klipper
- an absolute include from the printer (`/opt/config/base.cfg`) that
  doesn't exist on your computer is looked up by its path ending among the
  input's files

## What it reports

- **Inputs**: files read, warnings (missing includes, lines outside a
  section), survey/unpack files that nothing includes.
- **Carry-over summary**, four counts:
  - *reuse as is*: Kiln sections of upstream software types
    (`virtual_sdcard`, `pause_resume`, ...), Kiln's generic modules, and
    Kiln macros that need no Kiln module and name no AD5X-only part
  - *take from stock*: the stock hardware and machine sections; a port's
    pins, currents and sizes come from these
  - *needs new values*: Kiln hardware/machine sections whose values differ
    from stock, Kiln hardware with no stock counterpart, Kiln macros that
    name AD5X parts the stock config doesn't have
  - *needs new code*: Kiln modules tied to AD5X hardware (IFS, weighing
    board, speaker, ...), stock sections that need a vendor module,
    commands the slicer G-code or the stock macros call that nobody
    defines
- **Kinematics and travel**: `[printer]` values and each stepper's
  `position_min..position_max`.
- **MCUs**: serial or CAN UUID, Linux host MCU, and what each one drives
  (steppers by their step pin, heaters, accelerometer, probe).
- **Steppers**: step/dir/enable pins, microsteps, rotation distance, TMC
  driver and current, endstop, travel; `*` marks a difference.
- **Heaters, fans, sensors**: heater and sensor pins, thermistor types,
  probe type (also load-cell and other non-upstream probes), filament
  sensors, accelerometers, temperature sensors.
- **Sections** in both, stock only, Kiln only, grouped as *hardware*
  (pins), *machine* (frame and bed values: bed mesh, input shaper, Z tilt,
  ...), *software*, *vendor* (a type upstream Klipper doesn't have: the
  module `klippy/extras/<type>.py` it needs is named) and *kiln* (a Kiln
  module). Stock sections that exist only in `SAVE_CONFIG` are listed as
  calibration to redo.
- **Macros**: stock macros Kiln doesn't define (slicer entry points
  first), Kiln macros the stock config lacks, macros Kiln has only in an
  opt-in plugin, commands the stock macros call that neither upstream
  Klipper nor Kiln has, and every command the slicer G-code calls with
  where Kiln has it (macro, plugin, Kiln module command, Klipper command)
  or that it's missing.
- **Pins**: for each section and option in both configs, same / different
  / only the `!` `^` `~` prefixes differ. Prefixes, `mcu:` prefixes
  (`mcu:PA1` = `PA1`), `[board_pins]` aliases and letter case are
  normalised before comparing.

Slicer G-code is found with `--gcode`, or automatically: `.ini`/`.json`
profiles with start/end G-code keys and `.gcode` files next to the stock
config (or inside a survey archive or unpack directory).

## Example

Made-up printer, text output, shortened:

```
Carry-over summary
------------------
                    count  what
  ----------------  -----  ---------------------------------------------------------------
  reuse as is       83     Kiln sections and macros with no AD5X hardware in them
  take from stock   14     hardware and machine sections: the port's values come from here
  needs new values  30     Kiln sections/macros whose AD5X values must change
  needs new code    10     modules or commands nobody has for this printer yet

Needs new code
--------------
  - kiln module `ifs`: Flashforge IFS 4-channel filament switcher [hardware]
  - vendor module `vendor_magic`: stock section type not in upstream Klipper: needs klippy/extras/vendor_magic.py (or a replacement)
  - slicer command `VENDOR_PURGE`: slicer G-code calls it, Kiln has no macro or command of that name

Steppers (* = differs)
----------------------
  stepper    side   step/dir/enable     usteps  rot.dist  driver current  endstop  range
  ---------  -----  ------------------  ------  --------  --------------  -------  -------
  stepper_x  stock  PA1 / PA2 / !PA3*   32*     40        - *             ^PB1*    0..300*
  stepper_x  kiln   PB1 / PB2 / !PB3*   16*     40        tmc2209 0.9*    !PC1*    -5..200*

Pins (same section and option): 2 same, 14 different, 1 inversion/pull-up only
```

## Limits

- Values inside macros (park positions, purge spots) are not compared;
  "portable" macros can still hold AD5X coordinates.
- Commands are found from the first word of each G-code line; Jinja text
  in lower case is skipped, so a macro that runs lower-case commands is
  under-counted.
- The list of upstream section types and commands is built in (from
  upstream Klipper's `klippy/extras` and registered commands); pass
  `--klipper` to add the modules of a newer checkout.
- Kiln module notes (generic / machine / hardware) are a built-in table in
  `kiln_cfgdiff/analyze.py`; a new Kiln module shows as "unknown" until it
  is added there.

## Tests

From the repo root:

```
python3 -m unittest discover -s cfgdiff/tests
```

The tests use synthetic configs only: written by the tests, plus a small
made-up kiln-os tree in `tests/fixtures/kiln-os/`.

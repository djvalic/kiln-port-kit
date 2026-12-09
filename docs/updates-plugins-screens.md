# Updates, plugins and screens across printers (outline)

This page is an outline. The rules below are agreed. The field names and
file formats come from the device file format, which is still a draft, so
the examples are left out until it is settled.

## 1. Updates reach only the right printer

Rules:
- Every update package carries the id of the printer it is for, plus the
  printer family it belongs to.
- The update tools on the printer accept only an exact id match, never a
  family match. A package for another printer is refused before anything
  is staged, with a message that names both printers. This applies to the
  `.zip` path, the `.swu` path and the recovery OS's auto-install.
- A package with no id counts as an AD5X package, so existing AD5X
  updates keep working.
- The `.swu` puts the image under a board section named for the printer,
  so SWUpdate checks the board name as well as the revision.
- File names: `kiln-os-VERSION-PRINTER-update.swu|zip`. The AD5X keeps
  today's names until a second printer ships.
- Each printer has a test that its update tools refuse another printer's
  package.

To write: where the id lives in the image and the package, and the
messages.

## 2. Plugins ask for features, not for printers

Rules:
- A plugin lists the hardware features it needs (`requires`), any one of
  a set (`requires_any`), and features it can use but doesn't need
  (`uses`, shown as "works better with").
- Plugins that don't fit a printer are shown greyed out with the reason,
  not hidden, because hardware can be added later.
- A plugin may name printers outright. That is the exception, for
  plugins that really only fit one model.
- Plugins without these fields are treated as AD5X-only.
- A plugin's Klipper config is loaded, and its web page gets a Mainsail or
  Fluidd menu entry, only when its `requires` hold.
- One plugin owns the tool commands (`T0`, `T1`...) and the lane data on
  a printer. A second plugin that wants them is refused with the reason.
- The plugin list (kiln-catalog) carries the same fields.

To write: the field names, the feature names list, examples for a lane
plugin, a probe plugin and a stage plugin.

## 3. Screens follow features

Rules:
- The touch screen, the setup wizard and the web pages decide what to
  show from the printer's features, never from the printer's name.
- The screen's settings (rotation, touch calibration, backlight, sensor
  and fan mapping) are generated from the device file at build time,
  never copied by hand.
- A HelixScreen patch is shared only if it is true on every printer.
  Mixed patches are split into a shared part and a per-printer part. The
  shared part alone must apply, build and pass its tests.
- Wizard steps come from one list, each with what it needs and what must
  run before it. Each printer picks its steps. A step that can't run yet
  is greyed out with "Complete these first".
- Texts name only hardware the printer has, in every language Kiln ships
  (English and Russian today).
- Screens smaller than 800x480 logical pixels are not supported for
  community or official status yet.

To write: the feature gate inside HelixScreen, the generated files, the
wizard step registry, the macro groups in Fluidd and Mainsail, and how to
test all of it with `kiln-dev sim` ([emulator.md](emulator.md)).

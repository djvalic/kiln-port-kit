# Maintaining a printer in Kiln OS

This page is for the person who keeps one printer model working in Kiln
OS: its maintainer. It covers what the job is, what the status levels
mean, and what to run before each release. The porting guide
([porting-guide.md](porting-guide.md)) covers how a printer gets this far.

## The job

A maintainer:

- owns the printer's folders in the Kiln OS tree (its defconfig, board
  files, Klipper config, device macros) and reviews changes to them;
- builds each release candidate for the printer, runs the checks below and
  reports the results before the release goes out;
- tests on a real printer what the emulator can't test (the list at the
  end of [emulator.md](emulator.md));
- answers the printer's bug reports, or passes them to the right person;
- keeps the printer's deviations from stock written down, with the
  reasons;
- says early when they can't keep doing it. A printer without a
  maintainer drops one status level.

Changes that touch every printer (shared macros, Moonraker components,
HelixScreen patches, the update path) are not the maintainer's alone to
decide. They must not change how other printers behave. The AD5X is the
reference and must not change because of another printer's needs.

## Status levels

| Status | Means | Built by the builder | In the plugin list | Updates |
|---|---|---|---|---|
| **official** | Passes the checklist below. Kiln OS's owner makes the releases | every release | yes | stable and test channel |
| **community** | Passes the checklist. Its maintainer keeps it working | on request | yes | test channel |
| **experimental** | Being brought up | by hand | no | none |

A printer starts as experimental. It moves up when the checklist passes
and the owner agrees.

## Checklist for community and official status

Run with the porting kit and on the printer:

- [ ] `kiln-checks` passes every stage: survey, kernel, klipper, screen,
      updates, plugins ([checks/](../checks/))
- [ ] Install from stock works, and so does return to stock
- [ ] Updates work on both slots (A/B), and the recovery OS works
- [ ] An update file made for another printer is refused
- [ ] Wi-Fi, camera, and a full multi-hour print
- [ ] **Stock parity**: what stock supports, Kiln supports too (motion,
      heaters, fans, filament lanes, tools, chamber, doors, camera, screen,
      Wi-Fi, power-loss recovery, lights). Every gap is listed on the
      printer's page with the reason
- [ ] **Web and slicer**: HelixScreen detects the right model and display
      backend. Mainsail and Fluidd show the expected panels and tool
      buttons. The slicer's lane sync shows the right colours
- [ ] **Screen**: rotation and touch are right at all four corners, the
      hold-to-recalibrate gesture works, the backlight sleeps, HelixScreen's
      memory use is measured, the setup wizard runs end to end, and there are
      no texts for hardware the printer doesn't have (in English and in
      Russian, the languages Kiln ships)
- [ ] The screen is at least 800x480 logical pixels

## Before each release candidate

1. Update your Kiln OS checkout to the release branch. Then run
   `kiln-dev setup --kiln PATH` again, which only rebuilds when Kiln's
   builder changed.
2. `kiln-dev build PRINTER`. All tests must pass. Stock-file tests are
   skipped unless you have the stock files. Keep `summary.txt`.
3. Emulator smoke test:
   - `kiln-dev sim l1` on two or three real G-code files from the slicer
     profiles people use for this printer (single colour, multi-colour,
     one with a filament change). No refusals or errors that the printer
     wouldn't give.
   - `kiln-dev sim up` and `kiln-dev sim check`: 0 failed.
   - Open the screen page, step through the setup wizard and the main
     panels, and take a screenshot of anything that looks wrong.
4. On the printer: install the update from the test channel, then do one
   print, a rollback to the other slot, and a boot into the recovery OS.
5. Post the results on the release candidate's issue: the summary, the
   emulator check output and the printer results. Name what you didn't
   test.

## Updates and test channel

Fixes go to testers first as a release candidate on the test channel. They
reach stable only after testers confirm. Updates for a printer must reach
only that printer (see
[updates-plugins-screens.md](updates-plugins-screens.md)).

## Rules that apply to every printer

- No vendor files in the Kiln OS tree, the images or this kit: firmware,
  dictionaries, stock update files, passwords. The install reads them
  from the user's own printer.
- No home addresses, host names, tokens or e-mail addresses in public
  text. Use `<printer-ip>` in examples. `tools/check-public.sh` checks this
  kit.
- Names follow Klipper and the wider ecosystem first. zMod-style names
  come from the zmod-compat plugin, which works on every printer.

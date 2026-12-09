# Kiln OS on more than one printer: roadmap

> ## ⚠️ Draft, not final
> **This is a working draft for discussion.** Names, formats, order and status can all change, and parts may be dropped. Nothing here is a promise or a release date. Don't build plugins or ports against it yet: wait until a section says it's agreed.

Kiln OS started on the Flashforge AD5X. The Creator 5 and Creator 5 Pro port is under way (thanks to Jolting), and other Klipper printers may follow. This page says how Kiln will make room for them. It is a plan, not a promise: nothing here is built yet unless it says so, and dates depend on testing.

**For AD5X users:** nothing changes for you until each step has been tested. The AD5X image is compared file by file before and after every step.

## Goals

- **One Kiln, many printers.** No forks per printer. Shared code stays shared, and only what really differs is kept per printer.
- **Every part reads the same printer description.** The OS, the touch screen, the web pages, the setup wizard and plugins all know what hardware the printer has.
- **Plugins only offered where they fit.** A plugin that needs an IFS isn't offered on a printer without one.
- **Standard names.** Kiln follows Klipper and community naming (fans, tools, lanes, probes). zMod-style names move into the optional `zmod-compat` plugin, so every printer can use it.
- **Easy to port and maintain.** Tools and guides so someone with another printer can add it without knowing all of Kiln's history.

## The pieces

| Piece | What it is | Status |
|---|---|---|
| Printer description | One file per printer listing its hardware: filament system, tool changer, probe, chamber, screen, and so on. The build turns it into a file the running printer reads | Design, being agreed with the Creator 5 port |
| Shared vs per-printer files | Patches, configs and start scripts split into "every printer" and "this printer only" | Started (Creator 5 port, PR #118) |
| Updates go to the right printer | An update says which printer it is for. Another printer's update is refused | Built and tested, not released |
| Plugins ask for hardware | A plugin lists what it needs; the plugin list hides what doesn't fit | Design |
| Touch screen and web pages by feature | Screens, wizard steps and menu entries show only when the printer has the hardware | Design |
| Shared print start with printer hooks | One print start for all printers; each printer fills in its own steps (cleaning, purging, probing). Plugins can add steps | Design |
| Porting kit | [kiln-port-kit](https://github.com/djvalic/kiln-port-kit): a read-only survey of a stock printer, config compare, firmware unpack, checks and a porting guide | Released (0.1.0) |
| kiln-dev | A build container to build an image on your own machine, guides for adding and maintaining a printer, and an emulator to try macros, the web pages and the touch screen without a printer | In progress |

## Order

1. **v1.2.2 stable first.** No restructuring lands before it.
2. **Agree the printer description** with the Creator 5 port.
3. **Update guard,** before any Creator 5 image exists.
4. **Shared vs per-printer split and the printer description,** with the Creator 5 port (PR #118). AD5X image compared file by file.
5. **Plugins tagged with what they need,** and the plugin list filtering by printer.
6. **Shared print start and hooks,** one group at a time.
7. **Standard names:** zMod names move to `zmod-compat`, the AD5X fans get standard names, in one release with the touch screen updated at the same time.
8. **Creator 5 moves from experimental to supported** once it passes the checklist.

kiln-dev runs alongside: the parts that don't depend on the printer description first, the "add a printer" walkthrough once the description is agreed.

## Printer status levels

| Level | Meaning | Updates |
|---|---|---|
| Official | Passes the port checklist; tested on real hardware every release | Stable and test channel |
| Community | Passes the checklist; kept up by a named maintainer | Test channel |
| Experimental | Being brought up; may break | None yet |

The checklist covers installing from stock and going back, updates and recovery, Wi-Fi, camera, a full print, the touch screen (rotation, touch at all four corners) and that the printer does everything its stock firmware does.

The AD5X is official. The Creator 5 starts as experimental, with Jolting as its maintainer.

## How to help

- **Own another Klipper printer?** Run `kiln-survey` from the porting kit on the stock printer and share the archive (it removes addresses and serial numbers). That tells us how close your printer is to what Kiln already supports.
- **Have you ported firmware before?** Tell us what tools or docs you would have wanted.
- **Plugin authors:** tell us what hardware your plugin needs, so the plugin list can say so.

Discussion: #dev-chat on the Kiln OS Discord, or open an issue on GitHub.

# Changelog

## 0.2.0 (2026-12-09)

- **kiln-dev** (new): a build container and launcher (Docker or Podman) on Kiln OS's own builder image.
  - `kiln-dev build <printer>`: build an image from your own Kiln OS checkout, run Kiln's tests and get the files with `SHA256SUMS`.
  - `kiln-dev sim`: try a printer without the printer. Macro and Klipper batch runs of a G-code file with a short report; Moonraker with Fluidd and Mainsail; the HelixScreen touch screen in the browser.
- **Guides:** maintaining a printer, the builder (with Mac and Windows notes), the emulator, and an outline for updates, plugins and screens.
- **ROADMAP.md:** Kiln OS on more than one printer (draft, not final).
- `tools/check-public.sh`: checks a commit for vendor files and private data.
- The survey, unpack, cfgdiff, profile and checks tools are unchanged (still 0.1.0).

## 0.1.0 (2026-12-08)

- First release: `kiln-survey`, `kiln-unpack`, `kiln-cfgdiff`, `kiln-profile` (device profile and board skeleton), `kiln-checks`, the porting guide and the AD5X map.

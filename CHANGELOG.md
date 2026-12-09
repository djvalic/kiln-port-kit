# Changelog

## 0.2.1 (2026-12-09)

Fixes found building the Creator 5 (pull request #118 on Kiln OS) with `kiln-dev build creator5`.

- **Public checkouts:** `kiln-dev setup` works with the public Kiln OS export, which has no `tools/builder/` or `tools/autobuild.sh`. The base image then comes from the kit's pinned copy of Kiln's builder image (`dev/builder/Dockerfile`, from Kiln OS v1.2.1, GPL-3.0-or-later), and qemu-mipsel from the kit's copy of `binfmt.sh`. The autobuild step check is skipped with the reason. Steps of the fixed test list whose scripts aren't in the checkout are skipped and named instead of failing.
- **No update file is not a failure:** a printer whose `tools/make_swu.sh` refuses it (no update format yet) gets "no update file for this printer" with the reason, and the build goes on. `--tests-only` doesn't run `make_swu.sh` when the checkout has `tools/test_printer.sh`.
- **`--work DIR`:** a host folder as `/work` instead of the named volume, with `setup` (kept) or with any one command.
- **From inside a container:** the paths given to Docker are the host's, read from the container's own mounts or from `KILN_DEV_HOST_PATHS`; a path outside the mounts stops `kiln-dev` early and names it. `kiln-dev host-path PATH` shows the mapping.
- **Tests as a user:** Kiln's tests run as a user with your uid and gid (made in the container when needed), root only for the steps that need it (`ROOT_STEPS`); `--tests-as-root` for the old way. Several of Kiln's tests refuse root.
- **Image:** `bsdextrautils` (`hexdump`), `gcc-arm-none-eabi`, `libnewlib-arm-none-eabi` and `libstdc++-arm-none-eabi-newlib` in the kiln-dev image. An optional pinned Arm GNU toolchain (10.3-2021.10, downloaded once into `/work/toolchains`, sha256 checked), chosen by the printer (kiln-dev's table or the checkout's `tools/arm_toolchain.version`) or with `--arm-toolchain`.
- **Version without tags:** tags are fetched into the build copy when it has a remote; otherwise a warning and `v0.0.0+dev.gSHA`.
- **`--mcu`:** `kiln-dev build PRINTER --mcu` runs the checkout's `tools/build_mcu.sh --printer PRINTER` (more arguments with `--mcu-args`) before the tests and puts the `.bin`, `.hex`, `.dict` and `.elf` files in the output's `mcu/` folder, in `SHA256SUMS`. An older `build_mcu.sh` without `--printer` (Kiln OS v1.2.1, the public export) builds the AD5X's boards with `--mcu`.
- The summary ends with one line per step and the test counts from `tools/test_printer.sh`.
- **`kiln-dev export`** into a folder the engine has to make (for example on a read-only mount in a container): the copy runs as root and gives the files to you; a failed copy now fails the export, and the checksums are checked in the container.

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

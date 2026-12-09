# kiln-dev: tools for Kiln OS printer maintainers

`kiln-dev` builds Kiln OS images from your own checkout and runs Kiln OS
in an emulator on your computer: Klipper with Kiln's config, Moonraker
with Kiln's components, Fluidd and Mainsail, and the HelixScreen touch
screen in a browser. Everything runs in a container. Nothing is installed
on your computer except Docker or Podman.

| Command | What it does |
|---|---|
| `kiln-dev setup --kiln PATH [--work DIR]` | Builds the container images from the Kiln OS checkout at `PATH` (the private tree or the public export) and creates the `/work` volume, or uses the host folder `DIR` as `/work`. About 3 to 4 minutes the first time, under a minute after that |
| `kiln-dev printers` | The printers the checkout can build (`buildroot/configs/*_defconfig`) |
| `kiln-dev info` | The checkout's pins: Buildroot, Klipper, Moonraker, HelixScreen, Fluidd, Mainsail, MCU dictionaries |
| `kiln-dev build PRINTER` | Builds the images and the update file for `PRINTER`, then runs Kiln's tests ([builder.md](../docs/builder.md)); `--mcu` builds the boards' firmware too |
| `kiln-dev export RUN DIR` | Copies a build's output to `DIR` and checks `SHA256SUMS` |
| `kiln-dev tests` | The test list `build` runs, and which tests need stock files |
| `kiln-dev sim l1 FILE.gcode` | Runs a G-code file through Kiln's macros and through real Klipper, then prints a report ([emulator.md](../docs/emulator.md)) |
| `kiln-dev sim up` / `down` / `logs` | Starts or stops the emulator: Klipper, Moonraker, web UI, screen |
| `kiln-dev sim check` | Checks that the running emulator answers: web UI, Moonraker, kiln_os, the switch between web UIs, the screen |
| `kiln-dev sim shot [FILE]` | Saves a screenshot of the emulated touch screen |
| `kiln-dev shell` | A shell in the build container |
| `kiln-dev status` | Settings, images, volume, emulator |

## Quick start

```sh
git clone https://github.com/djvalic/kiln-os
git clone https://github.com/djvalic/kiln-port-kit
cd kiln-port-kit
./kiln-dev setup --kiln ../kiln-os
./kiln-dev printers
./kiln-dev sim l1 ~/prints/benchy.gcode       # a G-code file through Kiln
./kiln-dev sim up                              # then open the pages below
./kiln-dev sim check
./kiln-dev build ad5x                          # about 85 minutes the first time
```

While the emulator runs:

| Page | Address |
|---|---|
| Fluidd or Mainsail (whichever is chosen, as on the printer) | http://127.0.0.1:8080/ |
| Moonraker API | http://127.0.0.1:7125/ |
| The touch screen (noVNC) | http://127.0.0.1:6080/vnc.html |

## How it fits together

- `kiln-dev` (bash) finds Docker or Podman. It builds the images and starts
  the containers with three mounts: your checkout read-only at `/kiln`,
  this kit read-only at `/opt/kiln-dev`, and the volume at `/work`.
- The images are layered:

  | Image | Built from | Adds |
  |---|---|---|
  | `localhost/kiln-builder:<hash>` | the checkout's `tools/builder/Dockerfile`, unchanged; for a checkout without one (the public export) this kit's pinned copy, `dev/builder/Dockerfile` | Kiln's own builder: the toolchain dependencies, Python, qemu-mipsel |
  | `localhost/kiln-dev:<hash>` | this kit's `dev/Dockerfile`, target `kiln-dev` | the kit; `hexdump`, Debian's Arm compiler (GCC 14.2) with newlib and the C++ library |
  | `localhost/kiln-sim:<hash>` | target `kiln-sim` | nginx, Xvfb, x11vnc, noVNC, libsodium |

  Each tag is a hash of the files the image is built from. When Kiln
  changes its builder, `setup` builds a new image.
- `--work DIR` (with `setup`, kept; or with any one command) puts `/work`
  in a host folder instead of the volume, for example on a disk with more
  room. Use a Linux file system there (not a Mac or Windows folder).
- The `/work` volume holds everything that is slow to make again:
  downloads (`/work/dl`), Buildroot, the Ingenic SDK, ccache, the copy of
  your checkout that builds use (`/work/kiln-src`), the emulator's
  downloads and builds (`/work/cache`, `/work/sim`), and each build's
  logs and output (`/work/runs`). Remove it with
  `docker volume rm kiln-dev-work` to start over.
- The emulator reads its versions from your checkout: Klipper and Moonraker
  from `klipper.mk` and `moonraker.mk` with the patches in their package
  folders, Fluidd and Mainsail from their `.mk` and `.hash` files, and
  HelixScreen through Buildroot's own patch step.

## Running kiln-dev from inside a container

When `kiln-dev` itself runs in a container that has the host's Docker
socket mounted, the paths it hands to Docker must be the host's, because
Docker runs on the host. `kiln-dev` finds them by inspecting its own
container's mounts (`docker inspect` of the container named in
`/etc/hostname`, or `KILN_DEV_CONTAINER=NAME`). Set them by hand with
`KILN_DEV_HOST_PATHS="/home/me=/srv/me-home;/data=/mnt/data"` (pairs of
container folder and host folder). A path outside every mounted folder
(the checkout, this kit, `--work`, an `export` folder) stops `kiln-dev`
before anything runs, with the path named. `kiln-dev host-path PATH`
prints the host path it would use.

## Rules this kit keeps

- `kiln-dev build` never resets, cleans or commits in your checkout. It
  copies the checkout to `/work/kiln-src` and builds the copy. It warns
  when the checkout has uncommitted changes, which are built as they are.
- No vendor files are in this kit or in the images. Tests that need stock
  files (`firmware/`) are skipped and named. Copy the stock files into your
  checkout yourself and add `--with-stock-files` to run them.
- `tools/check-public.sh` runs before each commit to this repo. It looks
  for private addresses, tokens, e-mail addresses and vendor files, plus
  the strings in your own local `~/.config/kiln-dev/private-patterns`.

## Tests

```sh
python3 -m unittest discover -s dev/tests
KILN_DEV_KILN=../kiln-os python3 -m unittest discover -s dev/tests
```

The second form also checks `kiln-dev build` against the checkout's
`tools/autobuild.sh`: the same build steps in the same order, the same
Buildroot config lines, the same update-file arguments and the same test
list. The public export has no `autobuild.sh` yet, so with it those
checks are skipped and say why.

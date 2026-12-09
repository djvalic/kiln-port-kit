# Building Kiln OS with kiln-dev

`kiln-dev build PRINTER` builds Kiln OS for one printer from your local
checkout, in the same steps as Kiln's own builder (`tools/autobuild.sh`).
It then runs Kiln's tests and lists the output with checksums.

## What you need

| | |
|---|---|
| Engine | Docker 24+ or Podman 4+ |
| CPU | x86-64. On Apple Silicon a build runs under emulation and is very slow; the emulator layers work |
| Disk | About 60 GB for the `/work` volume (downloads, Buildroot outputs, ccache, the Ingenic SDK) |
| Memory | 8 GB or more; 16 GB for `-j` on many cores |
| Time | First run about 85 minutes on a 16-core machine: about 62 for the downloads, the toolchain and both images, about 22 for the tests. Later builds are faster thanks to ccache |
| Checkout | Kiln OS's private tree or the public export (`github.com/djvalic/kiln-os`). The public export has no `tools/builder/` yet: `setup` then builds the base image from this kit's pinned copy (`dev/builder/Dockerfile`, the same Debian and packages as Kiln OS v1.2.1's builder) |

## Steps

```sh
./kiln-dev setup --kiln ../kiln-os     # once, and after Kiln changes its builder
./kiln-dev printers                    # ad5x (recovery: ad5x_recovery)
./kiln-dev build ad5x
./kiln-dev export latest ~/kiln-images
```

What `build` does, in order:

1. Copies your checkout to `/work/kiln-src` with rsync. Build outputs,
   downloads and stock files are left out. It warns about uncommitted
   changes. The version is `vX.Y.Z+N.gSHA` from `git describe` (as Kiln's
   `post-build.sh` writes it), or the one given with `--version`. When no
   `v*` tag is reachable, the copy's remotes are asked for tags (over
   HTTPS; an SSH remote needs keys the container doesn't have). Still
   none: the version is `v0.0.0+dev.gSHA`, and the summary says so.
2. Fetches Buildroot at the version and commit in `buildroot/PINS`, and
   the Ingenic SDK at its pinned commit. Both are fetched only once.
3. Configures both outputs as autobuild does: the defconfig, then ccache
   and per-package directories, then `olddefconfig`.
4. Builds the toolchain and the 5.10 tree that `chainload.ko` needs (only
   the first time), then the recovery image, then the main image, which
   carries the recovery image. It sets `AD5X_VENDOR_FREE=1`, so no vendor
   file goes into an image, and checks that with `tools/check_vendor_free.sh`.
5. Makes the update file with `tools/make_swu.sh --both` (`.swu` and
   `.zip`). A printer that has no update format yet (`make_swu.sh` refuses
   its image, as for the Creator 5) gets none: the summary says "no update
   file for this printer" with `make_swu.sh`'s reason, and the build goes
   on. `--tests-only` doesn't make one when the checkout has
   `tools/test_printer.sh` (its tests don't use it).
6. With `--mcu`: builds the boards' firmware with the checkout's
   `tools/build_mcu.sh --printer PRINTER` (`--mcu-args='--stage-b --bench'`
   adds arguments). The compiler is the image's (Debian's
   `gcc-arm-none-eabi` 14.2 with newlib and the C++ library), or a pinned
   Arm GNU toolchain when the printer asks for one: kiln-dev's table
   (`dev/kiln_dev/printers.py`, `MCU`), the checkout's
   `tools/arm_toolchain.version` (one line, for example `10.3-2021.10`), or
   `--arm-toolchain NAME`. A pinned toolchain is downloaded into
   `/work/toolchains` once and its sha256 checked. The tests then use the
   same compiler.
7. Runs the tests. When the checkout has `tools/test_printer.sh`, that
   script is used. Otherwise `build` runs the fixed list from autobuild's
   `test_all` (`kiln-dev tests` shows it), several at a time, with
   HelixScreen's own tests last. Tests that need stock files, and steps
   whose scripts aren't in the checkout (the public export has few of
   Kiln's tests yet), are skipped and named in the summary. The tests run
   as a user with your uid and gid (made in the container as `kiln` when
   the uid has no name there, home `/work/home`), because several of
   Kiln's tests refuse root. Steps that need root (bwrap sandboxes,
   qemu-mipsel in a copy of the image, writes into Buildroot's outputs:
   `ROOT_STEPS` in `dev/kiln_dev/tests.py`) run as root.
   `--tests-as-root` runs them all as root, as Kiln's own builder does.
8. Writes `/work/runs/PRINTER-STAMP/output/` with
   `PRINTER-VERSION-rootfs.squashfs`, `-recovery-rootfs.squashfs`,
   `-update.swu`, `-update.zip`, with `--mcu` the boards' files in
   `mcu/VERSION/` (`.bin`, `.hex`, `.dict`, `.elf`), and `SHA256SUMS` over
   all of them, plus `summary.txt` and one log per step. The summary ends
   with one line per step (images, update file, board firmware, tests).

Options: `--no-tests`, `--tests-only` (on the last build's outputs),
`--only NAME...` (some tests), `--test-jobs N`, `--version V`,
`--keep-output`, `--with-stock-files`, `--mcu`, `--mcu-args ARGS`,
`--arm-toolchain NAME`, `--tests-as-root`, and `--work DIR` (any
command). `kiln-dev build --help` lists them all.

`dev/tests/test_autobuild_steps.py` compares these steps with the
checkout's `tools/autobuild.sh`. When Kiln's builder changes, the test
fails and names the step that moved. The public export has no
`autobuild.sh`; there the test is skipped.

## A host folder for /work

`kiln-dev setup --kiln ../kiln-os --work /srv/kiln-work` keeps `/work` in
that folder instead of the named volume; `--work DIR` on one command uses
it for that command only. The folder needs about 60 GB and a Linux file
system (Buildroot needs case-sensitive names and Unix permissions). Run
from inside a container, `DIR` must be in a folder mounted from the host
(see [dev/README.md](../dev/README.md), "Running kiln-dev from inside a
container").

## Privileged container, qemu-mipsel

`kiln-dev build` runs its container with `--privileged`, as Kiln's own
builder does. Some tests run in bwrap sandboxes, and some run MIPS
programs under qemu-mipsel, which needs an entry in the kernel's
binfmt_misc. Before the tests, `build` runs Kiln's
`tools/builder/binfmt.sh` (for the public export, this kit's copy,
`dev/builder/binfmt.sh`). That script registers the entry when it is
missing. An entry that is already there with the same magic, mask and
flag F is left as it is, whichever qemu it names. The entry is host-wide and stays until the next reboot. If you'd
rather register it yourself, install your distribution's
`qemu-user-static` with its binfmt entries, and check with:

```sh
cat /proc/sys/fs/binfmt_misc/qemu-mipsel     # flags: F
```

`KILN_DEV_PRIVILEGED=0 ./kiln-dev build ...` runs without `--privileged`.
The images still build. The sandboxed tests and the MIPS tests then fail
(about a dozen steps, among them image, recovery, moonraker, mcu and
wizard).

## Mac and Windows (Docker Desktop)

| Topic | What to do |
|---|---|
| Apple Silicon | The images are x86-64 and run under emulation. Builds work but are very slow; the emulator (`sim`) is usable |
| `/work` | Keep the named volume (the default). A folder from macOS or Windows is slow, and macOS is case-insensitive, which breaks Buildroot |
| Disk | Raise Docker Desktop's disk limit; the default is often 64 GB |
| qemu-mipsel | Docker Desktop's own binfmt set has no 32-bit mipsel. `kiln-dev build` registers it in Docker's VM (privileged container); after Docker Desktop restarts, the next build does it again |
| Windows | Use the WSL2 backend. Clone Kiln OS and this kit inside WSL, not on `C:`, because CRLF line endings break the scripts. Run `kiln-dev` from a WSL shell |
| Ports | The emulator's pages are on 127.0.0.1 as on Linux |

## When something fails

- `summary.txt` in the run folder names the failing step and its log.
  `kiln-dev shell` opens a shell with the volume at `/work`.
- A build that fails in the middle can be started again. Downloads,
  Buildroot, the SDK and ccache are kept. The outputs are rebuilt unless
  `--keep-output` is given.
- To start from nothing: `docker volume rm kiln-dev-work`, then
  `kiln-dev setup` again.

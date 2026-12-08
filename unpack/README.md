# kiln-unpack

Unpacks a vendor update file or flash image from a Klipper-based printer and
reports what is inside: kernel, device trees, root filesystem, Klipper and
its extras, MCU firmware, printer configs, the vendor's screen app, and the
init and update scripts. It is the first step of a port: you learn what the
vendor runs before you touch the printer.

Python 3 standard library only. External tools are used when they are
installed and reported when they would have helped.

## Usage

```
unpack/kiln-unpack INPUT [-o OUTDIR] [options]
```

| Option | Meaning |
|---|---|
| `-o, --output DIR` | Output directory. Must be new or empty. Default `./INPUT.unpacked` |
| `--password-file FILE` | Password for an OpenSSL-encrypted update (`Salted__` header) |
| `--max-depth N` | How deep to open archives inside archives (default 6) |
| `--max-bytes SIZE` | Total output size limit, e.g. `500M`, `16G` (default 16G) |
| `--max-file-bytes SIZE` | Single file size limit (default 8G) |
| `--max-files N` | Total file count limit (default 500000) |
| `--recurse-all` | Also open small archives found inside a root filesystem |
| `--builtin-only` | Use no external tools at all (also turns off decryption) |
| `--json-only` | Print `unpack.json` instead of the summary |
| `-q, --quiet` | No progress lines |

Exit codes: 0 done, 1 a limit stopped the run (partial output), 2 bad
arguments.

Example:

```
unpack/kiln-unpack ~/printer-backup/update.tgz -o /tmp/update-unpacked
less /tmp/update-unpacked/unpack.json
```

Encrypted update packages (some vendors wrap a tar in `openssl enc`) need the
vendor's password, which this kit does not ship. Put it in a file and pass
`--password-file`; kiln-unpack tries the usual OpenSSL ciphers and key
derivations and keeps the one that gives a known format.

## Formats

| Format | How |
|---|---|
| tar (ustar, GNU, v7), zip, cpio (newc, odc) | built in |
| SWUpdate `.swu` (cpio with `sw-description`) | built in; images, devices and version read from `sw-description` |
| gzip, xz, lzma, bzip2 | built in, concatenated members handled |
| zstd | built in on Python 3.14+, else the `zstd` tool |
| lz4 | the `lz4` tool |
| OpenSSL `Salted__` | the `openssl` tool with `--password-file` |
| squashfs 4.x (gzip, xz, lzma, lzo, zstd) | built in; lz4 and old or big-endian squashfs need `unsquashfs` |
| ext2/3/4 | `debugfs` (e2fsprogs), else `7z` |
| cramfs | built in |
| FAT12/16/32 | built in, long file names included |
| jffs2 | `jefferson` |
| UBI / UBIFS | `ubireader_extract_files` (ubi_reader) |
| ISO 9660, 7z | `7z` |
| Disk images with GPT or MBR (logical partitions too) | built in: partitions listed and written out as `pN-NAME.img`; the area before the first partition is saved as `boot-area.bin` |
| Android sparse images | built in |
| U-Boot legacy uImage (single and multi-file) | built in: payload decompressed, kernel scanned |
| U-Boot FIT (`.itb`) | built in: every image written out, configurations listed |
| Android boot images (header v0 to v4) | built in: kernel, ramdisk, second stage, dtb |
| Kernel images (zImage, arm64/riscv Image, bzImage, vmlinux, self-extracting kernels) | built in: version string, inner compressed kernel, embedded device trees, built-in `.config` (IKCONFIG) |
| Rockchip RKFW/RKAF, Allwinner IMAGEWTY | detected only; split them with the vendor tools first |

Anything kiln-unpack does not know is left alone. If the top-level input is
unknown and `binwalk` is installed, its signature list goes into
`unpack.json`.

Each container is identified by its content, never by its name, and opened
into a sibling directory named after it with `.d` added. Containers inside
containers are opened in turn, up to `--max-depth`. Inside a root
filesystem only image-like files (file systems, disk and boot images,
kernels) and archives of 1 MiB or more are opened, so the hundreds of small
`.gz` files a rootfs carries stay closed (`--recurse-all` opens them too).

## Output

```
OUTDIR/
  unpack.json
  INPUT.d/                     the first layer
    some/file.tar
    some/file.tar.d/           the layer inside it
    rootfs.squashfs.d/         a file system
    rootfs.squashfs.d.symlinks.tsv   its symlinks: path<TAB>target
```

`unpack.json` (schema 1):

```
{
  "schema": 1, "tool": "kiln-unpack", "version": "0.1.0",
  "input": {"name", "size_bytes", "sha256"},
  "output": "...", "tools_used": [...], "limits": {...},
  "layers": [{"path", "type", "size_bytes", "sha256", "extracted_to",
              "info": {...}, "error": "...", "children": [...]}],
  "found": {
    "kernels":      [{"path", "format", "arch", "version", "decompressed", "config"}],
    "dtbs":         [{"path", "model", "compatible": []}],
    "rootfs":       [{"path", "fs", "os_release", "arch", "hostname", "looks_like_root"}],
    "mcu_firmware": [{"path", "kind": "hex|bin|elf|uf2", "size_bytes", "guess"}],
    "klipper": {"config_files": [], "klippy_dirs": [], "version", "extras": [],
                "non_upstream_extras": [], "modified_upstream": [], "loose_modules": []},
    "moonraker": {"present", "version", "dirs": []},
    "screen_app": [{"path", "kind", "markers", "arch"}],
    "init_scripts": [], "update_scripts": []
  },
  "notes": []
}
```

All paths in `found` and `layers` are relative to the output directory.
`notes` lists what could not be done and why: missing tools, encrypted
files, partitions that lie outside the file, limits reached.

What the `found` entries mean:

- `kernels`: every kernel image found, with the `Linux version` string.
  Self-extracting kernels (as many MIPS and ARM vendor kernels are) are
  decompressed into `kernel.decompressed` next to them.
- `dtbs`: standalone `.dtb` files, device trees carved out of kernels and
  FIT images, and `.dts` sources, with the root `model` and `compatible`.
- `rootfs`: each file system layer, with `/etc/os-release` (symlinks
  followed inside the image) and the CPU of `/bin/busybox` or `/bin/sh`.
- `mcu_firmware`: Intel HEX, UF2, bare-metal ELF and raw images with a
  Cortex-M vector table. `guess` gives the load address range, the stack
  and reset vectors, the flash family, and, for Klipper MCU builds, the
  Klipper version and MCU type read from the firmware's data dictionary.
- `klipper`: `klippy` directories (version from `.version` or the git
  metadata), printer config files (any `.cfg` with `[printer]`, `[mcu]`,
  `[stepper_*]` and similar sections), the extras modules,
  `non_upstream_extras` (names upstream Klipper never had), and
  `modified_upstream` (files with an upstream name whose content matches no
  upstream version). `loose_modules` are Klipper modules shipped outside a
  `klippy` directory, as some update packages do with patched extras.
- `screen_app`: executables that link a UI toolkit (Qt, LVGL, MiniGUI,
  DirectFB, SDL, GTK) or drive the framebuffer and touch input, plus
  KlipperScreen and similar.
- `init_scripts`: `/etc/init.d`, `inittab`, `rc.local` and the relevant
  systemd units of each root filesystem.
- `update_scripts`: shell scripts in the update package itself, and
  update/OTA/flash/recovery scripts inside root filesystems.

The upstream Klipper file names and content hashes used for the extras
comparison are in `kilnunpack/data/` (names and hashes only, no Klipper
code). Regenerate them from a Klipper checkout with:

```
unpack/tools/gen_upstream_lists.py /path/to/klipper [REF]
```

## Safety

- Nothing from the input is ever run. External tools only read the input.
- Archive member names with `..` are refused; absolute names are made
  relative. No write goes through a symlink, and symlinks from the input
  are recorded in `*.symlinks.tsv`, never created. Device nodes, fifos and
  sockets are skipped. setuid and setgid bits are dropped.
- ext images are read file by file through `debugfs` into names
  kiln-unpack picks, so a crafted image can't make it write through a
  symlink. When a tool writes a tree itself (`unsquashfs`, `7z`,
  `jefferson`, `ubireader`), its output is cleaned afterwards (symlinks and
  special files removed, permissions fixed); those tools are trusted to keep
  their writes inside the directory they are given.
- Total size, single file size, file count and nesting depth are limited.
  Decompression is streamed, so a small compressed bomb stops at the limit.
- The output directory must be new or empty, and the input may not be
  inside it. No root is needed.

## Limits

- Only the formats listed above. Encrypted SWUpdate images and vendor
  encryption other than OpenSSL `enc` are reported, not opened.
- The built-in squashfs reader handles squashfs 4.x only; its LZO decoder is
  pure Python and slower than `unsquashfs`, but fine for printer root
  filesystems.
- Partitions that lie beyond the end of a partial image (for example a
  1 MiB dump of the start of an eMMC) are listed, not extracted.
- Klipper's own installation often lives on a data partition rather than in
  the update package; if `klippy_dirs` is empty, unpack a full disk image
  or a backup of that partition.

## Tests

```
python3 -m unittest discover -s unpack/tests
```

Run from the repo root. All test inputs are synthetic and built at test
time. Tests for squashfs, ext4 and cramfs use `mksquashfs`, `mke2fs` and
`mkfs.cramfs` when installed and are skipped otherwise.

## Legal note

Use kiln-unpack only on files from your own printer, or files the vendor
publishes for it. Vendor firmware is copyrighted: don't redistribute vendor
files or anything extracted from them, and never commit them to this
repository. Write down facts (versions, file names, addresses, config
values) instead of copying files.

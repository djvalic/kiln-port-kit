# checks: bring-up checks per porting stage

`kiln-checks` runs from your computer against a printer that runs (a port
of) Kiln OS, over SSH and Moonraker's HTTP API, and says for each stage of
the port what works. With a device profile (`../profile/`) it compares the
printer with what the profile says.

**Read-only.** It never writes a file, sends G-code, moves, heats or
restarts anything:

- SSH commands are plain reads (`cat`, `head -c`, `grep`, `ps`, `ls`,
  `uname`); every command passes a guard that refuses redirections, command
  substitution, init scripts and commands that change something (`rm`,
  `dd`, `echo`, `reboot`, `kill`, `mount`, `sync`, ...), before it is sent.
- Moonraker is only asked with GET. The client has no other method.
- The plugin list URL the printer reports is fetched from your computer
  (`--offline` skips that).

Python 3.11 or newer, standard library only, and an `ssh` client with key
login to the printer (`ssh root@<printer-ip>` must work without a
password prompt: `BatchMode=yes`).

## Use

```sh
./kiln-checks --host <printer-ip> --profile ../profile/devices/ad5x.toml
./kiln-checks --host <printer-ip> --profile device.toml --stage screen
./kiln-checks --host <printer-ip> --json > checks.json
./kiln-checks --stage survey --survey kiln-survey.tar.gz --profile device.toml
```

| Option | |
|---|---|
| `--host HOST` | Printer address, for SSH and Moonraker (needed for every stage but `survey`) |
| `--profile FILE` | Device profile with the expectations; without one the checks report what they find |
| `--stage NAME` | `survey`, `kernel`, `klipper`, `screen`, `updates`, `plugins` or `all` (default) |
| `--survey FILE` | `survey.json` or the survey's `.tar.gz`, for the `survey` stage |
| `--json` | JSON: `host`, `profile`, `stages`, `results` (`stage`, `name`, `status`, `reason`), `summary` |
| `--port N` | Moonraker port (7125) |
| `--ssh-user`, `--ssh-port`, `-i KEY`, `--ssh-option OPT` | SSH settings (root, 22) |
| `--no-ssh` | Moonraker checks only |
| `--offline` | Don't fetch the plugin list |
| `--timeout S` | Seconds per request (15) |

Each check prints `PASS`, `FAIL` or `SKIP` with a one-line reason. The exit
code is 1 when any check failed, 0 otherwise, 2 for a usage error.

## Stages

The stage names are the ones the porting guide (`../docs/`) and the
profile's `[kiln.status]` use.

| Stage | Check | What it looks at |
|---|---|---|
| survey | `survey.file`, `survey.schema`, `survey.profile` | The survey file reads, has schema 1 and its main keys; its SoC and partition labels match the profile |
| kernel | `kernel.ssh` | SSH login works |
| | `kernel.release` | `uname -r` is the profile's `boot.kernel.release` (or an extra kernel's); the vendor kernel means Kiln's kernel didn't start |
| | `kernel.cmdline` | `/proc/cmdline` has every word in `cmdline_expect` (AD5X: `ad5x.kernel=own`) |
| | `kernel.dt_model` | `/proc/device-tree/model` is `device.dt_model` |
| | `kernel.kiln_version` | `/etc/kiln-version` has a `VERSION` |
| | `kernel.rootfs_slot` | `root=` is a partition of the profile, in the main slot (`updates.main_slot`), not the recovery slot |
| | `kernel.fallback` | `GET /machine/kiln_os/kernel`: no kernel fallback recorded |
| klipper | `klipper.moonraker` | `GET /server/info` answers |
| | `klipper.klippy_state` | Klippy is `ready` (and which host runs: klippy or kiln-host) |
| | `klipper.mcu.<name>` | Each Klipper MCU of the profile is connected (`printer.objects.list`, `mcu_version`); its `mcu_constants` MCU and baud match; optional boards that aren't configured are skipped |
| | `klipper.mcu.extra` | MCUs Klipper has that the profile doesn't list |
| | `klipper.config_warnings` | `configfile.warnings` is empty |
| | `klipper.moonraker_warnings` | Moonraker has no warnings and no failed components |
| screen | `screen.ui_process` | The screen UI runs (`display.ui_process`, default `helix-screen`) |
| | `screen.framebuffer` | The framebuffer's mode (sysfs `modes`, else `virtual_size`) and bpp match `display.resolution` and `bpp` (rotation 90/270 swaps) |
| | `screen.touch` | An input device named `display.touch_name` exists (`/proc/bus/input/devices`) |
| | `screen.touch_device`, `screen.drm` | Only when the profile names a touch device or uses DRM |
| updates | `updates.kiln_os` | `GET /machine/kiln_os/info`: the OS version, and feature `updates` |
| | `updates.slots` | Every slot partition of the profile (kernel/rootfs A and B, boot flag) exists, by GPT name |
| | `updates.boot_flag` | The boot flag's first bytes; AD5X-style `ota:kernel2` is read as the slot the next boot starts, which must be the running one |
| | `updates.agent` | An update agent process runs (`updates.update_agent`) |
| | `updates.recovery` | The recovery partition (slot A on the AD5X) holds a squashfs |
| | `updates.update_manager` | `GET /machine/update/status` lists `Kiln OS` |
| plugins | `plugins.object` | The plugin manager object exists (`kiln.plugin_object`, `ad5x_plugins`) |
| | `plugins.api_version` | Its `api_version` agrees with `/machine/kiln_os/info` and is at least `kiln.plugin_api_min` |
| | `plugins.warnings` | No plugin was skipped at the last Klipper start |
| | `plugins.catalog` | The plugin list URL in `catalog_info` answers with JSON |

## Files

| Path | What |
|---|---|
| `kiln-checks` | The tool |
| `kiln_checks/transport.py` | SSH (with the read-only guard) and the GET-only HTTP client |
| `kiln_checks/stages.py` | The stages and their checks |
| `kiln_checks/cli.py` | Options and output |
| `tests/` | Tests against fake SSH and Moonraker layers (`python3 -m unittest discover -s checks/tests`) |

The tests use `../profile/devices/ad5x.toml` and the survey sample in
`../profile/tests/data/`.

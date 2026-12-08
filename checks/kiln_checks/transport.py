"""How kiln-checks talks to the printer: SSH commands and HTTP GETs.

Both are read-only by construction:
- every SSH command goes through assert_read_only(), which refuses
  anything that could write, start, stop or reboot;
- the HTTP client only has get(): no POST, no G-code.
Tests swap these classes for fakes (same methods).
"""

import json
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request

# Command words that change something. A command holding any of them as a
# word is refused before it is sent.
_WRITE_WORDS = {
    "rm", "rmdir", "mv", "cp", "dd", "tee", "touch", "mkdir", "ln", "chmod", "chown",
    "truncate", "mount", "umount", "reboot", "poweroff", "halt", "shutdown", "kill",
    "killall", "pkill", "insmod", "rmmod", "modprobe", "sync", "sed", "awk", "echo",
    "printf", "flash_erase", "nandwrite", "mkfs", "fdisk", "parted", "sgdisk", "wget",
    "curl", "opkg", "apt", "systemctl", "service", "start-stop-daemon", "nmcli",
    "ifconfig", "ip", "iw", "passwd", "crontab", "sh", "bash", "python", "python3",
    "fw_setenv", "ad5x-update", "ad5x-kernel", "ad5x-mcu", "ad5x-memory",
}
_INIT_SCRIPT = re.compile(r"/etc/init\.d/")
# Redirections other than "2>/dev/null" (and ">&2"-free reads) are writes.
_REDIRECT = re.compile(r"(?<![0-9&])>|[0-9]>(?!/dev/null)|>>")


class ReadOnlyViolation(ValueError):
    pass


def assert_read_only(cmd):
    """Raise ReadOnlyViolation unless cmd only reads."""
    stripped = cmd.replace("2>/dev/null", "")
    if _REDIRECT.search(stripped):
        raise ReadOnlyViolation(f"refusing a command with an output redirection: {cmd!r}")
    if _INIT_SCRIPT.search(cmd):
        raise ReadOnlyViolation(f"refusing to run an init script: {cmd!r}")
    if "`" in cmd or "$(" in cmd:
        raise ReadOnlyViolation(f"refusing command substitution: {cmd!r}")
    for word in re.split(r"[\s;|&()]+", stripped):
        base = word.rsplit("/", 1)[-1]
        if base in _WRITE_WORDS:
            raise ReadOnlyViolation(f"refusing {base!r} in a read-only check: {cmd!r}")
    return cmd


class SshError(Exception):
    pass


class Ssh:
    """Runs read-only commands as USER@HOST over ssh (BatchMode: no
    password prompts). Dropbear and BusyBox on the printer: plain POSIX
    shell commands only."""

    def __init__(self, host, user="root", port=22, timeout=15, options=None, identity=None):
        self.host, self.user, self.port, self.timeout = host, user, port, timeout
        self.options = list(options or [])
        self.identity = identity

    def argv(self, cmd):
        a = ["ssh", "-o", "BatchMode=yes", "-o", f"ConnectTimeout={min(self.timeout, 10)}",
             "-p", str(self.port)]
        if self.identity:
            a += ["-i", self.identity]
        for o in self.options:
            a += ["-o", o]
        return a + [f"{self.user}@{self.host}", cmd]

    def run(self, cmd):
        """(exit code, stdout) of a read-only command. SshError when ssh
        itself fails (exit 255, timeout, no ssh)."""
        assert_read_only(cmd)
        try:
            r = subprocess.run(self.argv(cmd), capture_output=True, timeout=self.timeout,
                               check=False)
        except FileNotFoundError:
            raise SshError("no ssh client on this computer") from None
        except subprocess.TimeoutExpired:
            raise SshError(f"ssh timed out after {self.timeout} s") from None
        if r.returncode == 255:
            msg = r.stderr.decode("utf-8", "replace").strip().splitlines()
            raise SshError(msg[-1] if msg else "ssh failed (exit 255)")
        return r.returncode, r.stdout.decode("utf-8", "replace")


class HttpError(Exception):
    def __init__(self, msg, status=None):
        super().__init__(msg)
        self.status = status


class Http:
    """GET-only HTTP client for Moonraker (and the plugin list URL)."""

    def __init__(self, host, port=7125, timeout=15):
        self.base = f"http://{host}:{port}"
        self.timeout = timeout

    def get_url(self, url, max_bytes=8 * 1024 * 1024):
        req = urllib.request.Request(url, method="GET",
                                     headers={"User-Agent": "kiln-checks"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = r.read(max_bytes + 1)
        except urllib.error.HTTPError as e:
            raise HttpError(f"HTTP {e.code} from {url}", e.code) from None
        except (urllib.error.URLError, OSError) as e:
            reason = getattr(e, "reason", e)
            raise HttpError(f"{url}: {reason}") from None
        if len(data) > max_bytes:
            raise HttpError(f"{url}: reply larger than {max_bytes} bytes")
        try:
            return json.loads(data)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise HttpError(f"{url}: reply is not JSON") from None

    def get(self, path, params=None):
        """Moonraker GET: the reply's "result" (or the whole reply)."""
        url = self.base + path
        if params:
            url += "?" + "&".join(
                urllib.parse.quote(k) + ("=" + urllib.parse.quote(str(v)) if v is not None else "")
                for k, v in params)
        reply = self.get_url(url)
        if isinstance(reply, dict) and "result" in reply:
            return reply["result"]
        return reply

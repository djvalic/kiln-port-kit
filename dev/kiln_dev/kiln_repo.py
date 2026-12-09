"""Reading a Kiln OS checkout: pins, patches, printers, git state.

Everything here reads the checkout the user mounted (read-only); nothing is
copied into the kit. The pins are the ones the checkout's own build uses:
buildroot/PINS, the packages' NAME.mk and NAME.hash files.
"""

import glob
import hashlib
import os
import re
import subprocess


class KilnRepoError(Exception):
    pass


class KilnRepo:
    def __init__(self, path):
        self.path = os.path.abspath(path)
        if not os.path.isfile(self.p("buildroot", "PINS")):
            raise KilnRepoError(
                "%s is not a Kiln OS checkout (no buildroot/PINS)" % self.path)

    def p(self, *parts):
        return os.path.join(self.path, *parts)

    # --- pins --------------------------------------------------------------
    def pins(self):
        """buildroot/PINS as a dict (KEY=VALUE lines)"""
        out = {}
        with open(self.p("buildroot", "PINS")) as f:
            for line in f:
                m = re.match(r"^([A-Z0-9_]+)=(\S*)\s*$", line)
                if m:
                    out[m.group(1)] = m.group(2)
        return out

    def mk_var(self, pkg, var):
        """VAR = VALUE from buildroot/package/PKG/PKG.mk"""
        path = self.p("buildroot", "package", pkg, pkg + ".mk")
        with open(path) as f:
            for line in f:
                m = re.match(r"^%s\s*[:?]?=\s*(.*?)\s*$" % re.escape(var), line)
                if m:
                    return m.group(1)
        raise KilnRepoError("%s not set in %s" % (var, path))

    def hash_of(self, pkg, filename):
        """sha256 of FILENAME in buildroot/package/PKG/PKG.hash, or None"""
        path = self.p("buildroot", "package", pkg, pkg + ".hash")
        try:
            with open(path) as f:
                for line in f:
                    w = line.split()
                    if len(w) == 3 and w[0] == "sha256" and w[2] == filename:
                        return w[1]
        except OSError:
            pass
        return None

    def patches(self, pkg):
        """The package's patches in Buildroot's order (by name)"""
        return sorted(glob.glob(self.p("buildroot", "package", pkg, "*.patch")))

    def patches_digest(self, pkg, extra=()):
        h = hashlib.sha256()
        for f in list(self.patches(pkg)) + list(extra):
            h.update(os.path.basename(f).encode() + b"\0")
            with open(f, "rb") as fh:
                h.update(fh.read())
        return h.hexdigest()[:12]

    def upstream(self, pkg):
        """(version, describe, sha256 of the GitHub archive) of a package
        pinned by commit (klipper, moonraker)"""
        ver = self.mk_var(pkg, pkg.upper() + "_VERSION")
        try:
            desc = self.mk_var(pkg, pkg.upper() + "_DESCRIBE")
        except KilnRepoError:
            desc = ver[:12]
        return ver, desc, self.hash_of(pkg, "%s-%s.tar.gz" % (pkg, ver))

    def web_ui(self, name):
        """(version, url, sha256) of fluidd or mainsail's release zip"""
        ver = self.mk_var(name, name.upper() + "_VERSION")
        site = self.mk_var(name, name.upper() + "_SITE").replace(
            "$(%s_VERSION)" % name.upper(), ver)
        src = self.mk_var(name, name.upper() + "_SOURCE")
        return ver, site + "/" + src, self.hash_of(name, src)

    # --- the printer's files ------------------------------------------------
    def mcu_dicts(self):
        """{mcu name: dictionary path} of the boards' flashed firmware
        (klipper/mcu-dicts/FLASHED, FLASHED_IFS), as tools/test_image.sh"""
        base = self.p("klipper", "mcu-dicts")
        out = {}

        def flashed(name):
            try:
                with open(os.path.join(base, name)) as f:
                    return f.read().strip()
            except OSError:
                return None
        main = flashed("FLASHED")
        if main:
            for mcu, fn in (("mcu", "mainboard.dict"), ("eboard", "eboard.dict")):
                p = os.path.join(base, main, fn)
                if os.path.isfile(p):
                    out[mcu] = p
        ifs = flashed("FLASHED_IFS")
        if ifs and os.path.isfile(os.path.join(base, ifs, "ifs.dict")):
            out["ifs"] = os.path.join(base, ifs, "ifs.dict")
        return out

    def device_json(self):
        """The device file when the checkout has one (device-layout work),
        else None"""
        for cand in (self.p("buildroot", "board", "ad5x", "device.json"),
                     self.p("device", "ad5x", "device.json")):
            if os.path.isfile(cand):
                return cand
        return None

    # --- git ---------------------------------------------------------------
    def git(self, *args):
        try:
            r = subprocess.run(["git", "-C", self.path] + list(args),
                               capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return r.stdout.strip() if r.returncode == 0 else None

    def git_state(self):
        """{commit, describe, dirty: [paths], branch}"""
        st = self.git("status", "--porcelain", "--untracked-files=no")
        return {
            "commit": self.git("rev-parse", "HEAD") or "unknown",
            "describe": self.git("describe", "--tags", "--long", "--match",
                                 "v[0-9]*") or "",
            "branch": self.git("rev-parse", "--abbrev-ref", "HEAD") or "",
            "dirty": [ln[3:] for ln in (st or "").splitlines() if ln.strip()],
        }

    def kiln_version(self):
        """The version post-build.sh would write without AD5X_VERSION"""
        d = self.git_state()["describe"]
        m = re.match(r"^(.*)-(\d+)-g([0-9a-f]+)$", d)
        if m:
            return "%s+%s.g%s" % m.groups()
        c = self.git_state()["commit"]
        return "v0.0.0+dev.g" + c[:7]


def default_repo():
    path = os.environ.get("KILN_DEV_KILN", "/kiln")
    return KilnRepo(path)

#!/usr/bin/env python3
"""Regenerate kilnunpack/data/upstream_*.txt from an upstream Klipper git checkout.

usage: gen_upstream_lists.py /path/to/klipper [REF]

Writes three lists (file names and git blob ids only, no Klipper code):
  upstream_extras.txt  every path ever added under klippy/extras/
  upstream_klippy.txt  every .py path ever added under klippy/ outside extras/
  upstream_blobs.txt   first 16 hex digits of the git blob id of every version
                       of every klippy/**/*.py file
"""

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(os.path.dirname(HERE), "kilnunpack", "data")


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], check=True, stdout=subprocess.PIPE,
                          text=True).stdout


def main():
    if len(sys.argv) < 2:
        print(__doc__.strip())
        return 2
    repo = sys.argv[1]
    ref = sys.argv[2] if len(sys.argv) > 2 else "HEAD"
    desc = git(repo, "describe", "--tags", "--always", ref).strip()
    date = git(repo, "log", "-1", "--format=%cs", ref).strip()
    added = git(repo, "log", ref, "--no-renames", "--name-only", "--format=",
                "--diff-filter=A", "--", "klippy").split()
    extras = sorted({p[len("klippy/extras/"):] for p in added if p.startswith("klippy/extras/")})
    core = sorted({p[len("klippy/"):] for p in added
                   if p.endswith(".py") and not p.startswith("klippy/extras/")})
    raw = git(repo, "log", ref, "--no-renames", "--format=", "--raw", "--no-abbrev", "--", "klippy")
    blobs = set()
    for ln in raw.splitlines():
        parts = ln.split()
        if len(parts) >= 6 and parts[-1].endswith(".py"):
            b = parts[3]
            if set(b) != {"0"}:
                blobs.add(b[:16])
    head = "# Generated from upstream Klipper (Klipper3d/klipper) git history up to %s (%s)\n" \
           "# by unpack/tools/gen_upstream_lists.py. Names and hashes only.\n" % (desc, date)
    lists = {
        "upstream_extras.txt": ("# Every path ever added under klippy/extras/.\n", extras),
        "upstream_klippy.txt": ("# Every .py path ever added under klippy/ outside extras/.\n",
                                core),
        "upstream_blobs.txt": ("# Git blob ids (first 16 hex digits) of every version of "
                               "every klippy/**/*.py file.\n", sorted(blobs)),
    }
    for name, (what, items) in lists.items():
        with open(os.path.join(DATA, name), "w", encoding="utf-8") as f:
            f.write(what + head)
            for it in items:
                f.write(it + "\n")
        print("%s: %d entries" % (name, len(items)))
    return 0


if __name__ == "__main__":
    sys.exit(main())

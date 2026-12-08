"""Shared test helpers: import path, temp config trees."""

import os
import shutil
import sys
import tempfile
import textwrap

HERE = os.path.dirname(os.path.abspath(__file__))
CFGDIFF = os.path.dirname(HERE)
FIXTURES = os.path.join(HERE, "fixtures")
KILN_FIXTURE = os.path.join(FIXTURES, "kiln-os")

if CFGDIFF not in sys.path:
    sys.path.insert(0, CFGDIFF)


class TempTree:
    """A temp directory filled from {relative path: text}."""

    def __init__(self, files=None):
        self.path = tempfile.mkdtemp(prefix="cfgdiff-test-")
        for rel, text in (files or {}).items():
            self.write(rel, text)

    def write(self, rel, text):
        p = os.path.join(self.path, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(textwrap.dedent(text).lstrip("\n"))
        return p

    def join(self, *parts):
        return os.path.join(self.path, *parts)

    def cleanup(self):
        shutil.rmtree(self.path, ignore_errors=True)

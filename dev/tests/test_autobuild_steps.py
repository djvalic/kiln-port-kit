"""kiln-dev build against the checkout's own tools/autobuild.sh: the same
build steps in the same order, the same Buildroot config additions, the same
update-file arguments and the same test list. Kiln's builder is the
reference; when it changes, this test says what kiln-dev must follow.

Needs a Kiln OS checkout with tools/autobuild.sh: KILN_DEV_KILN=/path/to/kiln-os
(skipped without, and for the public export, which has no autobuild.sh yet).
Run from the repo root:  python3 -m unittest discover -s dev/tests
"""

import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from kiln_dev import build, tests  # noqa: E402

KILN = os.environ.get("KILN_DEV_KILN", "")
AUTOBUILD = os.path.join(KILN, "tools", "autobuild.sh")


def function_body(text, name):
    """A shell function's body: from 'name() {' to the first line '}'"""
    m = re.search(r"^%s\(\)\s*\{[^\n]*\n(.*?)^\}" % re.escape(name), text, re.S | re.M)
    if not m:
        raise AssertionError("no %s() in autobuild.sh" % name)
    return m.group(1)


@unittest.skipUnless(os.path.isfile(AUTOBUILD),
                     "no tools/autobuild.sh: set KILN_DEV_KILN to a private Kiln OS checkout "
                     "(the public export has no autobuild.sh)" if KILN else
                     "set KILN_DEV_KILN to a Kiln OS checkout")
class AutobuildSteps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(AUTOBUILD) as f:
            cls.text = f.read()

    def test_build_steps_in_order(self):
        body = function_body(self.text, "build_all")
        last = -1
        for name, marker in build.AUTOBUILD_MARKERS:
            pos = body.find(marker)
            self.assertGreaterEqual(pos, 0, "step %r: %r is no longer in build_all()" % (name, marker))
            self.assertGreater(pos, last, "step %r is out of order in build_all()" % name)
            last = pos

    def test_build_environment(self):
        body = function_body(self.text, "build_all")
        self.assertIn("AD5X_VENDOR_FREE=1", body)
        self.assertIn("AD5X_VERSION=", body)

    def test_config_additions(self):
        body = function_body(self.text, "configure")
        m = re.search(r"printf '([^']*)'", body)
        self.assertTrue(m, "configure() no longer adds config lines with printf")
        self.assertEqual(m.group(1).replace("\\n", "\n"), build.CONFIG_EXTRA)
        self.assertIn("olddefconfig", body)

    def test_update_file_arguments(self):
        body = function_body(self.text, "swu_job")
        line = " ".join(ln.strip().rstrip("\\") for ln in body.splitlines()
                        if "make_swu" in ln or "-o" in ln)
        for a in build.SWU_ARGS:
            self.assertIn(a, line.split(), "make_swu.sh argument %r" % a)

    def test_same_test_steps(self):
        body = function_body(self.text, "test_all")
        found = []
        for line in body.splitlines():
            words = line.split()
            if not words or words[0] not in ("step", "job"):
                continue
            i = 1
            while i < len(words) and words[i].startswith("--"):
                # sched.sh's options: --long MIN and --after NAME take a value
                i += 2 if words[i] in ("--long", "--after") else 1
            found.append(words[i])
        self.assertGreater(len(found), 30)
        ours = tests.step_names()
        missing = [n for n in found if n not in ours]
        extra = [n for n in ours if n not in found]
        self.assertEqual(missing, [], "steps in test_all that kiln-dev does not run")
        self.assertEqual(extra, [], "kiln-dev steps no longer in test_all")

    def test_stock_file_tests(self):
        body = function_body(self.text, "install_job")
        for d in tests.STOCK_FILES["install"]:
            self.assertIn(d, body)


if __name__ == "__main__":
    unittest.main()

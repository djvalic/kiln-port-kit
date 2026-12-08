"""Tests for kiln-checks: python3 -m unittest discover -s checks/tests

They run against fake SSH and Moonraker layers (fakes.py), never a printer.
"""

import contextlib
import http.server
import io
import json
import os
import sys
import tarfile
import tempfile
import threading
import tomllib
import unittest
from typing import ClassVar

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from fakes import FakeHttp, FakeSsh, http_answers, mcu, ssh_answers
from kiln_checks import cli, stages
from kiln_checks.transport import Http, HttpError, ReadOnlyViolation, assert_read_only

PROFILE_PATH = os.path.join(os.path.dirname(ROOT), "profile", "devices", "ad5x.toml")
SURVEY_PATH = os.path.join(os.path.dirname(ROOT), "profile", "tests", "data",
                           "survey-stock.json")


def profile():
    with open(PROFILE_PATH, "rb") as f:
        return tomllib.load(f)


def run(stage_names=None, ssh=None, http=None, prof="ad5x", **kw):
    ctx = stages.Context(ssh=ssh if ssh is not None else FakeSsh(),
                         http=http if http is not None else FakeHttp(),
                         profile=profile() if prof == "ad5x" else prof, **kw)
    return {r.name: r for r in stages.run(ctx, stage_names or stages.STAGES)}


class TestHealthyPrinter(unittest.TestCase):
    def test_all_pass(self):
        res = run()
        bad = {n: (r.status, r.reason) for n, r in res.items()
               if r.status == "FAIL"}
        self.assertEqual(bad, {})
        self.assertEqual(res["survey.file"].status, "SKIP")
        self.assertEqual(res["klipper.mcu.weighing"].status, "SKIP")
        self.assertEqual(res["klipper.mcu.ifs"].status, "SKIP")      # optional, not configured
        self.assertIn("slot B", res["kernel.rootfs_slot"].reason)
        self.assertIn("ota:kernel2", res["updates.boot_flag"].reason)

    def test_every_ssh_command_is_read_only(self):
        ssh = FakeSsh()
        run(ssh=ssh)                        # FakeSsh.run asserts each one
        self.assertTrue(ssh.commands)

    def test_http_is_get_only(self):
        self.assertFalse(hasattr(Http("h"), "post"))
        self.assertFalse(hasattr(FakeHttp(), "post"))

    def test_without_profile(self):
        res = run(prof=None)
        self.assertEqual(res["kernel.release"].status, "PASS")
        self.assertIn("no profile", res["kernel.release"].reason)
        self.assertEqual(res["klipper.mcus"].status, "PASS")
        self.assertIn("mcu eboard", res["klipper.mcus"].reason)
        self.assertEqual(res["updates.recovery"].status, "PASS")


class TestKernel(unittest.TestCase):
    def test_vendor_kernel(self):
        a = ssh_answers()
        a["uname -r"] = (0, "5.10.186+\n")
        a["cat /proc/cmdline"] = (0, "console=ttyS0 root=/dev/mmcblk0p4 rootfstype=squashfs\n")
        h = http_answers()
        h["/machine/kiln_os/kernel"].update(stock=True, ours_failed=True,
                                            failed="6.6.18-rt23-ad5x", failed_why="2 in a row")
        res = run(["kernel"], ssh=FakeSsh(a), http=FakeHttp(h))
        self.assertEqual(res["kernel.release"].status, "FAIL")
        self.assertIn("vendor kernel", res["kernel.release"].reason)
        self.assertEqual(res["kernel.cmdline"].status, "FAIL")
        self.assertIn("ad5x.kernel=own", res["kernel.cmdline"].reason)
        self.assertEqual(res["kernel.fallback"].status, "FAIL")
        self.assertIn("2 in a row", res["kernel.fallback"].reason)

    def test_extra_kernel(self):
        a = ssh_answers()
        a["uname -r"] = (0, "7.3.4-ad5x\n")
        res = run(["kernel"], ssh=FakeSsh(a))
        self.assertEqual(res["kernel.release"].status, "PASS")
        self.assertIn("mainline", res["kernel.release"].reason)

    def test_unknown_kernel_and_model(self):
        a = ssh_answers()
        a["uname -r"] = (0, "6.1.0\n")
        a["cat /proc/device-tree/model 2>/dev/null"] = (0, "Some board\x00")
        res = run(["kernel"], ssh=FakeSsh(a))
        self.assertEqual(res["kernel.release"].status, "FAIL")
        self.assertEqual(res["kernel.dt_model"].status, "FAIL")
        self.assertIn("expected 'Flashforge Adventurer 5X'", res["kernel.dt_model"].reason)

    def test_recovery_slot(self):
        a = ssh_answers()
        a["cat /proc/cmdline"] = (0, "root=/dev/mmcblk0p2 ad5x.kernel=own rootfstype=squashfs\n")
        res = run(["kernel", "updates"], ssh=FakeSsh(a))
        self.assertEqual(res["kernel.rootfs_slot"].status, "FAIL")
        self.assertIn("recovery slot", res["kernel.rootfs_slot"].reason)
        self.assertEqual(res["updates.boot_flag"].status, "FAIL")     # flag says B, runs A

    def test_partlabel_root(self):
        a = ssh_answers()
        a["cat /proc/cmdline"] = (0, "root=PARTLABEL=rootfs2 ad5x.kernel=own rootfstype=squashfs\n")
        res = run(["kernel"], ssh=FakeSsh(a))
        self.assertEqual(res["kernel.rootfs_slot"].status, "PASS")

    def test_no_kiln_version(self):
        a = ssh_answers()
        a["cat /etc/kiln-version 2>/dev/null"] = (1, "")
        res = run(["kernel"], ssh=FakeSsh(a))
        self.assertEqual(res["kernel.kiln_version"].status, "FAIL")

    def test_ssh_down(self):
        res = run(ssh=FakeSsh(down="Connection refused"))
        self.assertEqual(res["kernel.ssh"].status, "FAIL")
        self.assertIn("Connection refused", res["kernel.ssh"].reason)
        for n in ("kernel.release", "screen.ui_process", "updates.slots", "updates.agent",
                  "updates.recovery"):
            self.assertEqual(res[n].status, "SKIP", n)
            self.assertIn("no SSH", res[n].reason)
        # HTTP checks still run
        self.assertEqual(res["klipper.klippy_state"].status, "PASS")
        self.assertEqual(res["plugins.api_version"].status, "PASS")

    def test_old_os_without_kernel_endpoint(self):
        h = http_answers()
        del h["/machine/kiln_os/kernel"]
        res = run(["kernel"], http=FakeHttp(h))
        self.assertEqual(res["kernel.fallback"].status, "SKIP")


class TestKlipper(unittest.TestCase):
    def test_moonraker_down(self):
        res = run(["klipper"], http=FakeHttp(down="connection refused"))
        self.assertEqual(res["klipper.moonraker"].status, "FAIL")
        self.assertEqual(res["klipper.klippy_state"].status, "SKIP")

    def test_klippy_shutdown(self):
        h = http_answers()
        h["/server/info"]["klippy_state"] = "shutdown"
        h["/printer/info"].update(state="shutdown", state_message="MCU 'mcu' shutdown: Timer too close\nmore")
        res = run(["klipper"], http=FakeHttp(h))
        self.assertEqual(res["klipper.klippy_state"].status, "FAIL")
        self.assertEqual(res["klipper.klippy_state"].reason,
                         "shutdown: MCU 'mcu' shutdown: Timer too close")

    def test_kiln_host_reported(self):
        h = http_answers()
        h["/printer/info"]["python_path"] = "/usr/bin/kiln-host"
        res = run(["klipper"], http=FakeHttp(h))
        self.assertIn("kiln-host", res["klipper.klippy_state"].reason)

    def test_required_mcu_missing(self):
        h = http_answers()
        h["/printer/objects/list"]["objects"].remove("mcu eboard")
        h["/printer/objects/query?mcu"] = {"status": {"mcu": mcu()}}
        res = run(["klipper"], http=FakeHttp(h))
        self.assertEqual(res["klipper.mcu.eboard"].status, "FAIL")
        self.assertEqual(res["klipper.mcu.mainboard"].status, "PASS")

    def test_optional_mcu_connected(self):
        h = http_answers()
        h["/printer/objects/list"]["objects"].append("mcu ifs")
        h["/printer/objects/query?mcu&mcu%20eboard&mcu%20ifs"] = {
            "status": {"mcu": mcu(), "mcu eboard": mcu(), "mcu ifs": mcu(baud=115200)}}
        res = run(["klipper"], http=FakeHttp(h))
        self.assertEqual(res["klipper.mcu.ifs"].status, "PASS")
        self.assertIn("optional", res["klipper.mcu.ifs"].reason)

    def test_mcu_mismatch_and_extra(self):
        h = http_answers()
        h["/printer/objects/list"]["objects"].append("mcu toolhead")
        h["/printer/objects/query?mcu&mcu%20eboard&mcu%20toolhead"] = {
            "status": {"mcu": mcu(baud=250000), "mcu eboard": mcu(chip="rp2040"),
                       "mcu toolhead": mcu()}}
        res = run(["klipper"], http=FakeHttp(h))
        self.assertEqual(res["klipper.mcu.mainboard"].status, "FAIL")
        self.assertIn("baud 250000", res["klipper.mcu.mainboard"].reason)
        self.assertIn("rp2040", res["klipper.mcu.eboard"].reason)
        self.assertEqual(res["klipper.mcu.extra"].status, "FAIL")

    def test_warnings(self):
        h = http_answers()
        h["/printer/objects/query?configfile=warnings"] = {"status": {"configfile": {
            "warnings": [{"type": "deprecated_option", "message": "Option 'x' is deprecated"}]}}}
        h["/server/info"]["warnings"] = ["something odd"]
        h["/server/info"]["failed_components"] = ["foo"]
        res = run(["klipper"], http=FakeHttp(h))
        self.assertEqual(res["klipper.config_warnings"].status, "FAIL")
        self.assertIn("deprecated", res["klipper.config_warnings"].reason)
        self.assertEqual(res["klipper.moonraker_warnings"].status, "FAIL")
        self.assertIn("failed components: foo", res["klipper.moonraker_warnings"].reason)


class TestScreen(unittest.TestCase):
    def test_no_ui(self):
        a = ssh_answers()
        a["ps w 2>/dev/null || ps"] = (0, "  1 root init\n")
        res = run(["screen"], ssh=FakeSsh(a))
        self.assertEqual(res["screen.ui_process"].status, "FAIL")

    def test_wrong_resolution_and_bpp(self):
        a = ssh_answers()
        a["cat /sys/class/graphics/fb0/modes 2>/dev/null"] = (0, "U:1024x600p-60\n")
        a["cat /sys/class/graphics/fb0/bits_per_pixel 2>/dev/null"] = (0, "16\n")
        res = run(["screen"], ssh=FakeSsh(a))
        r = res["screen.framebuffer"]
        self.assertEqual(r.status, "FAIL")
        self.assertIn("expected 800x480", r.reason)
        self.assertIn("expected 32 bpp", r.reason)

    def test_rotation_swaps(self):
        a = ssh_answers()
        a["cat /sys/class/graphics/fb0/modes 2>/dev/null"] = (0, "U:480x800p-60\n")
        p = profile()
        p["display"]["rotation"] = 90
        res = run(["screen"], ssh=FakeSsh(a), prof=p)
        self.assertEqual(res["screen.framebuffer"].status, "PASS")

    def test_virtual_size_fallback(self):
        a = ssh_answers()
        a["cat /sys/class/graphics/fb0/modes 2>/dev/null"] = (1, "")
        a["cat /sys/class/graphics/fb0/virtual_size 2>/dev/null"] = (0, "800,480\n")
        res = run(["screen"], ssh=FakeSsh(a))
        self.assertEqual(res["screen.framebuffer"].status, "PASS")

    def test_touch_missing(self):
        a = ssh_answers()
        a["cat /proc/bus/input/devices 2>/dev/null"] = (0, 'N: Name="gpio-keys"\n')
        res = run(["screen"], ssh=FakeSsh(a))
        self.assertEqual(res["screen.touch"].status, "FAIL")
        self.assertIn("gpio-keys", res["screen.touch"].reason)

    def test_drm_and_no_display(self):
        p = profile()
        p["display"]["api"] = "drm"
        res = run(["screen"], prof=p)
        self.assertEqual(res["screen.drm"].status, "FAIL")
        p["display"] = {"present": False}
        res = run(["screen"], prof=p)
        self.assertEqual(res["screen.display"].status, "SKIP")


class TestUpdates(unittest.TestCase):
    def test_no_kiln_os_entry(self):
        h = http_answers()
        h["/machine/update/status"] = {"version_info": {"klipper": {}}}
        res = run(["updates"], http=FakeHttp(h))
        self.assertEqual(res["updates.update_manager"].status, "FAIL")
        self.assertIn("klipper", res["updates.update_manager"].reason)

    def test_missing_slot_and_recovery(self):
        a = ssh_answers()
        a["grep -H '' /sys/class/block/*/uevent 2>/dev/null"] = (
            0, ("/sys/class/block/mmcblk0p4/uevent:DEVNAME=mmcblk0p4\n"
                "/sys/class/block/mmcblk0p4/uevent:PARTNAME=rootfs2\n"))
        res = run(["updates"], ssh=FakeSsh(a))
        self.assertEqual(res["updates.slots"].status, "FAIL")
        self.assertIn("kernel2 (kernel_b)", res["updates.slots"].reason)
        self.assertEqual(res["updates.recovery"].status, "FAIL")
        self.assertEqual(res["updates.boot_flag"].status, "FAIL")

    def test_recovery_not_squashfs(self):
        a = ssh_answers()
        a["head -c 4 /dev/mmcblk0p2"] = (0, "\x27\x05\x19\x56")
        res = run(["updates"], ssh=FakeSsh(a))
        self.assertEqual(res["updates.recovery"].status, "FAIL")

    def test_no_agent(self):
        a = ssh_answers()
        a["ps w 2>/dev/null || ps"] = (0, "1 init\n")
        res = run(["updates"], ssh=FakeSsh(a))
        self.assertEqual(res["updates.agent"].status, "FAIL")

    def test_uninterpreted_flag(self):
        a = ssh_answers()
        a["head -c 16 /dev/mmcblk0p5 | tr -d '\\000\\n'"] = (0, "boot_b")
        res = run(["updates"], ssh=FakeSsh(a))
        self.assertEqual(res["updates.boot_flag"].status, "PASS")
        self.assertIn("not interpreted", res["updates.boot_flag"].reason)

    def test_feature_missing(self):
        h = http_answers()
        h["/machine/kiln_os/info"]["features"] = []
        res = run(["updates"], http=FakeHttp(h))
        self.assertEqual(res["updates.kiln_os"].status, "FAIL")


class TestPlugins(unittest.TestCase):
    Q = "/printer/objects/query?ad5x_plugins=api_version%2Cenabled%2Cwarnings%2Ccatalog_info%2Ccatalog"

    def test_object_missing(self):
        h = http_answers()
        h["/printer/objects/list"]["objects"].remove("ad5x_plugins")
        res = run(["plugins"], http=FakeHttp(h))
        self.assertEqual(res["plugins.object"].status, "FAIL")
        self.assertEqual(res["plugins.catalog"].status, "SKIP")

    def test_api_mismatch_and_min(self):
        h = http_answers()
        h["/machine/kiln_os/info"]["api_version"] = "1.18"
        p = profile()
        p["kiln"]["plugin_api_min"] = "2.0"
        res = run(["plugins"], http=FakeHttp(h), prof=p)
        r = res["plugins.api_version"]
        self.assertEqual(r.status, "FAIL")
        self.assertIn("1.18", r.reason)
        self.assertIn("older than", r.reason)

    def test_warnings_and_catalog_down(self):
        h = http_answers()
        h[self.Q]["status"]["ad5x_plugins"]["warnings"] = ["x skipped: needs OS 9"]
        h["https://example.invalid/list.json"] = HttpError("HTTP 404", 404)
        res = run(["plugins"], http=FakeHttp(h))
        self.assertEqual(res["plugins.warnings"].status, "FAIL")
        self.assertEqual(res["plugins.catalog"].status, "FAIL")

    def test_offline(self):
        http = FakeHttp()
        res = run(["plugins"], http=http, offline=True)
        self.assertEqual(res["plugins.catalog"].status, "SKIP")
        self.assertNotIn("https://example.invalid/list.json", http.urls)


class TestSurvey(unittest.TestCase):
    def test_json_and_profile(self):
        res = run(["survey"], survey_path=SURVEY_PATH)
        self.assertEqual([r.status for r in res.values()], ["PASS", "PASS", "PASS"])

    def test_targz(self):
        with open(SURVEY_PATH, "rb") as f:
            data = f.read()
        with tempfile.TemporaryDirectory() as d:
            tgz = os.path.join(d, "s.tar.gz")
            with tarfile.open(tgz, "w:gz") as tf:
                info = tarfile.TarInfo("out/survey.json")
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
            res = run(["survey"], survey_path=tgz)
            self.assertEqual(res["survey.schema"].status, "PASS")

    def test_bad(self):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "s.json")
            with open(f, "w") as fh:
                json.dump({"schema": 1, "soc": {"model": "Rockchip RK3328"}, "storage": {}}, fh)
            res = run(["survey"], survey_path=f)
            self.assertEqual(res["survey.schema"].status, "FAIL")
            self.assertIn("missing memory_kb", res["survey.schema"].reason)
            self.assertIn("storage has the wrong type", res["survey.schema"].reason)
            self.assertEqual(res["survey.profile"].status, "FAIL")
            with open(f, "w") as fh:
                fh.write("{")
            res = run(["survey"], survey_path=f)
            self.assertEqual(res["survey.file"].status, "FAIL")
        res = run(["survey"], survey_path="/nonexistent/survey.json")
        self.assertIn("not found", res["survey.file"].reason)


class TestReadOnlyGuard(unittest.TestCase):
    def test_refuses_writes(self):
        for cmd in ("rm -rf /data", "echo ota:kernel > /dev/mmcblk0p5",
                    "dd if=/dev/zero of=/dev/mmcblk0p5", "cat x >> y",
                    "/etc/init.d/S61klipper restart", "reboot", "busybox reboot",
                    "cat /proc/cmdline; sync", "ls $(rm x)", "cat `id`", "sed -i s/a/b/ f",
                    "head -c 4 /dev/mmcblk0p2 1>/tmp/x", "/sbin/poweroff", "touch /data/x",
                    "kill 1", "ad5x-update install x"):
            with self.assertRaises(ReadOnlyViolation, msg=cmd):
                assert_read_only(cmd)

    def test_allows_reads(self):
        for cmd in ssh_answers():
            self.assertEqual(assert_read_only(cmd), cmd)


class _Handler(http.server.BaseHTTPRequestHandler):
    seen: ClassVar[list] = []

    def do_GET(self):
        self.seen.append(("GET", self.path))
        body = json.dumps({"result": {"klippy_state": "ready"}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class TestHttpClient(unittest.TestCase):
    def test_get_and_errors(self):
        srv = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            c = Http("127.0.0.1", srv.server_address[1], timeout=5)
            self.assertEqual(c.get("/server/info"), {"klippy_state": "ready"})
            c.get("/printer/objects/query", [("mcu eboard", None), ("x", "a,b")])
            self.assertEqual(_Handler.seen[-1],
                             ("GET", "/printer/objects/query?mcu%20eboard&x=a%2Cb"))
        finally:
            srv.shutdown()
            srv.server_close()
        with self.assertRaises(HttpError):
            Http("127.0.0.1", srv.server_address[1], timeout=2).get("/server/info")


class TestCli(unittest.TestCase):
    def main(self, *argv, ssh=None, http=None):
        out = io.StringIO()
        rc = cli.main(list(argv), ssh=ssh or FakeSsh(), http=http or FakeHttp(), out=out)
        return rc, out.getvalue()

    def test_text_and_exit_codes(self):
        rc, text = self.main("--host", "printer.invalid", "--profile", PROFILE_PATH)
        self.assertEqual(rc, 0, text)
        self.assertIn("profile ad5x", text)
        self.assertIn("  PASS  kernel.release", text)
        self.assertRegex(text, r"\d+ passed, 0 failed, \d+ skipped")
        h = http_answers()
        h["/server/info"]["klippy_state"] = "error"
        rc, text = self.main("--host", "printer.invalid", "--profile", PROFILE_PATH,
                             "--stage", "klipper", http=FakeHttp(h))
        self.assertEqual(rc, 1)
        self.assertNotIn("[kernel]", text)

    def test_json(self):
        rc, text = self.main("--host", "printer.invalid", "--profile", PROFILE_PATH,
                             "--stage", "screen", "--json")
        self.assertEqual(rc, 0)
        d = json.loads(text)
        self.assertEqual(d["profile"], "ad5x")
        self.assertEqual(d["stages"], ["screen"])
        self.assertEqual(d["summary"]["fail"], 0)
        self.assertEqual({r["stage"] for r in d["results"]}, {"screen"})
        self.assertEqual(set(d["results"][0]), {"stage", "name", "status", "reason"})

    def test_no_ssh(self):
        rc, text = self.main("--host", "printer.invalid", "--no-ssh", "--stage", "kernel")
        self.assertEqual(rc, 1)
        self.assertIn("SKIP  kernel.release", text)
        self.assertIn("FAIL  kernel.ssh", text)

    def test_host_required(self):
        with self.assertRaises(SystemExit) as e, contextlib.redirect_stderr(io.StringIO()):
            cli.main(["--stage", "kernel"], out=io.StringIO())
        self.assertEqual(e.exception.code, 2)
        rc, _text = self.main("--stage", "survey", "--survey", SURVEY_PATH)
        self.assertEqual(rc, 0)

    def test_bad_profile(self):
        with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as f:
            f.write("[x\n")
        try:
            with self.assertRaises(SystemExit) as e:
                cli.main(["--host", "h", "--profile", f.name], ssh=FakeSsh(), http=FakeHttp(),
                         out=io.StringIO())
            self.assertIn("not valid TOML", str(e.exception.code))
        finally:
            os.unlink(f.name)


if __name__ == "__main__":
    unittest.main()

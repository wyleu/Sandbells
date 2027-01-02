import io
import json
import subprocess
import tempfile
from pathlib import Path
from unittest import mock

from django.test import RequestFactory, SimpleTestCase

from bells import pico_build as B
from bells.status_schema import from_serial_heartbeat
from . import constants as C
from . import serialingest as S
from .tests_serial import UID, line

OTHER_UID = "0F8A68C934D3A61C"
HOME = "http://192.168.0.81/status"


def conc(doc):
    return [s for s in doc["sections"] if s["id"] == "concentrator"][0]["items"]


class PicoBuildTests(SimpleTestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = Path(d.name)
        self.repo = self.tmp / "sandswing"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("commit", "-q", "--allow-empty", "-m", "first")
        self.first = self.git("rev-parse", "--short=7", "HEAD")
        self.git("commit", "-q", "--allow-empty", "-m", "second")
        self.second = self.git("rev-parse", "--short=7", "HEAD")
        p = mock.patch.object(B, "SANDSWING_ROOT", self.repo)
        p.start()
        self.addCleanup(p.stop)
        B._cache.clear()
        self.addCleanup(B._cache.clear)
        self.path = self.tmp / "serial.json"
        import os
        env = mock.patch.dict(os.environ, {C.SERIAL_STATUS_ENV: str(self.path)})
        env.start()
        self.addCleanup(env.stop)

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t",
                               "-c", "user.email=t@t", "-c", "commit.gpgsign=false"] + list(args),
                              capture_output=True, text=True, check=True).stdout.strip()

    def serial(self, uid=UID, **body):
        st = S.SerialStatus(str(self.path))
        st.line(line(uid=uid, **body).strip())
        st.serial["port"] = "/dev/ttyACM1"
        st.maybe_write(None, force=True)
        return S.latest()

    def fetch(self, uid=UID, wifi=None, family="sandswing"):
        from bells import views
        entry = {"id": "s", "family": family, "uid": uid, "status_url": HOME}
        views._LAST_GOOD.clear()
        with mock.patch.object(views, "load_farm_instances", return_value=[entry]),                 mock.patch.object(views, "urlopen",
                                  side_effect=lambda *a, **k: io.BytesIO(json.dumps(wifi).encode())):
            r = views.farm_device_status(RequestFactory().get("/", {"url": HOME}))
        return json.loads(r.content)

    def test_serial_page_shows_running_build(self):
        self.serial(build=self.second, built="2027-01-02T02:28:49Z")
        doc = self.fetch()
        self.assertEqual(doc["via"], "usb serial")
        self.assertEqual(conc(doc)[0]["label"], "Code")
        self.assertEqual(conc(doc)[0]["value"], self.second + " (built 2027-01-02 02:28) (latest)")

    def test_old_and_dirty_builds_are_marked(self):
        self.serial(build=self.first, built="2027-07-02T02:28:49Z")
        it = conc(self.fetch())[0]
        self.assertEqual(it["value"], self.first + " (built 2027-07-02 03:28) (older than repo %s)" % self.second)
        self.assertEqual(it["level"], "warn")
        self.assertEqual(B.code_item(self.second + "+")["level"], "warn")
        self.assertIn("differs from repo", B.code_item("0000000")["value"])

    def test_two_picos_do_not_share_a_build(self):
        self.serial(uid=OTHER_UID, build=self.second, built="2027-01-02T02:28:49Z")
        wifi = {"schema": "sand.status/v1", "sections": [
            {"id": "concentrator", "title": "Concentrator", "items": [
                {"key": "uptime", "label": "Up", "value": "1 s"},
                {"key": "build", "label": "Build", "value": self.first}]}]}
        a = conc(self.fetch(uid=OTHER_UID, wifi=wifi))
        b = conc(self.fetch(uid=UID, wifi=wifi))
        self.assertTrue(a[0]["value"].startswith(self.second))
        self.assertEqual(b[0]["key"], "code")
        self.assertTrue(b[0]["value"].startswith(self.first))
        self.assertEqual(b[1]["key"], "uptime")

    def test_wifi_delta_held_and_other_devices(self):
        delta = {"delta": True, "sections": []}
        owner = {"family": "sandswing"}
        self.assertEqual(B.wifi_document(delta, owner)["sections"], [])
        held = {"held": "ringing"}
        self.assertEqual(B.wifi_document(held, owner), held)
        other = {"schema": "sand.status/v1", "sections": [
            {"id": "concentrator", "items": [{"key": "build", "label": "Build", "value": self.first}]}]}
        self.assertEqual(B.wifi_document(other, {"family": "sandmon"}), other)
        delta["sections"] = other["sections"]
        self.assertEqual(conc(B.wifi_document(delta, owner))[0]["label"], "Code")

    def test_old_heartbeat_and_missing_repo(self):
        latest = self.serial()
        self.assertEqual(conc(from_serial_heartbeat(latest))[0]["value"], "unknown (not reported)")
        with mock.patch.object(B, "SANDSWING_ROOT", self.tmp / "absent"):
            it = B.code_item("640c22f", "2027-01-02T02:28:49Z")
            self.assertEqual(it["value"], "640c22f (built 2027-01-02 02:28)")
        with mock.patch.object(B, "_git", side_effect=OSError("no git")):
            self.assertEqual(B.code_item("640c22f")["value"], "640c22f")

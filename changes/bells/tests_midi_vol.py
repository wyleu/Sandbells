"""The Zynthian Sound bar on /chimes/bells/: mute and volume through the Pico."""

import json
import os
import tempfile
import time
from unittest import mock

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from bells import midi_vol as MV
from events import constants as C
from events import serialheads
from events.ingeststatus import write_json_atomic

NOT_LOCAL = "8.8.8.8"


class CheckCommandTests(SimpleTestCase):
    def line(self, doc):
        return json.loads(serialheads.check_command(doc).decode("utf-8"))

    def test_volume_mute_or_both(self):
        self.assertEqual(self.line({"cmd": "midi_vol", "volume": 0}), {"cmd": "midi_vol", "volume": 0})
        self.assertEqual(self.line({"cmd": "midi_vol", "volume": 127}), {"cmd": "midi_vol", "volume": 127})
        self.assertEqual(self.line({"cmd": "midi_vol", "mute": True}), {"cmd": "midi_vol", "mute": True})
        self.assertEqual(self.line({"cmd": "midi_vol", "volume": 64, "mute": False}),
                         {"cmd": "midi_vol", "volume": 64, "mute": False})

    def test_bad_commands_are_refused(self):
        for doc in ({"cmd": "midi_vol"},
                    {"cmd": "midi_vol", "volume": -1},
                    {"cmd": "midi_vol", "volume": 128},
                    {"cmd": "midi_vol", "volume": True},
                    {"cmd": "midi_vol", "volume": 50.0},
                    {"cmd": "midi_vol", "volume": "50"},
                    {"cmd": "midi_vol", "mute": 1},
                    {"cmd": "midi_vol", "mute": "yes"},
                    {"cmd": "midi_vol", "mute": None},
                    {"cmd": "midi_vol", "volume": 5, "ch": 1}):
            with self.assertRaises(ValueError, msg=doc):
                serialheads.check_command(doc)

    def test_align_and_bellmap_still_checked(self):
        self.assertEqual(self.line({"cmd": "align", "ch": 1, "thr": 1}), {"cmd": "align", "ch": 1, "thr": 1})
        with self.assertRaises(ValueError):
            serialheads.check_command({"cmd": "other"})


class PercentTests(SimpleTestCase):
    def test_percent_midi_round_trip(self):
        self.assertEqual(MV.percent_to_midi(0), 0)
        self.assertEqual(MV.percent_to_midi(100), 127)
        self.assertEqual(MV.percent_to_midi(50), 64)
        self.assertEqual(MV.midi_to_percent(127), 100)
        self.assertEqual(MV.midi_to_percent(0), 0)
        for p in range(0, 101):
            self.assertEqual(MV.midi_to_percent(MV.percent_to_midi(p)), p)

    def test_request_mapping(self):
        self.assertEqual(MV.command_from_request({"percent": 50}), {"cmd": "midi_vol", "volume": 64})
        self.assertEqual(MV.command_from_request({"mute": True}), {"cmd": "midi_vol", "mute": True})
        for bad in ({}, [], {"percent": 101}, {"percent": -1}, {"percent": True}, {"percent": 3.5},
                    {"mute": 1}, {"percent": 5, "volume": 5}, {"x": 1}):
            with self.assertRaises(ValueError, msg=bad):
                MV.command_from_request(bad)


class SoundEndpointTests(TestCase):
    def setUp(self):
        self.url = reverse("chime_bells_sound")
        self.td = tempfile.TemporaryDirectory()
        self.sock = os.path.join(self.td.name, "cmd.sock")
        self.status = os.path.join(self.td.name, "serial_status.json")
        self.patches = [
            mock.patch.object(serialheads, "cmd_sock_path", lambda: self.sock),
            mock.patch.object(C, "SERIAL_STATUS_PATH", self.status, create=True),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.td.cleanup()

    def post(self, doc, **extra):
        return self.client.post(self.url, json.dumps(doc), content_type="application/json", **extra)

    def heartbeat(self, body, age_ms=1000):
        now = int(time.time() * 1000)
        write_json_atomic(self.status, {
            "state": "running",
            "heartbeat": {"schema": "sand.panel/v1", "type": "heartbeat", "body": body},
            "heartbeat_ms": now - age_ms,
            "serial": {"connected": True},
        })

    def test_post_volume_and_mute_reach_ingest_serial(self):
        inbox = serialheads.CommandInbox(self.sock).open()
        try:
            r = self.post({"percent": 50})
            self.assertEqual(r.status_code, 200, r.content)
            self.assertTrue(r.json()["ok"])
            r = self.post({"mute": True})
            self.assertEqual(r.status_code, 200)
            r = self.post({"mute": False, "percent": 100})
            self.assertEqual(r.status_code, 200)
            lines = [json.loads(l) for l in inbox.take()]
        finally:
            inbox.close()
        self.assertEqual(lines, [{"cmd": "midi_vol", "volume": 64},
                                 {"cmd": "midi_vol", "mute": True},
                                 {"cmd": "midi_vol", "volume": 127, "mute": False}])

    def test_bad_post_is_refused_and_nothing_sent(self):
        inbox = serialheads.CommandInbox(self.sock).open()
        try:
            for doc in ({}, {"percent": 101}, {"percent": "5"}, {"mute": 1}, {"percent": True},
                        {"cmd": "align"}):
                r = self.post(doc)
                self.assertEqual(r.status_code, 400, doc)
                self.assertFalse(r.json()["ok"])
            r = self.client.post(self.url, b"not json", content_type="application/json")
            self.assertEqual(r.status_code, 400)
            self.assertEqual(inbox.take(), [])
        finally:
            inbox.close()

    def test_post_from_outside_the_lan_is_refused(self):
        inbox = serialheads.CommandInbox(self.sock).open()
        try:
            r = self.post({"mute": True}, REMOTE_ADDR=NOT_LOCAL)
            self.assertEqual(r.status_code, 403)
            self.assertEqual(inbox.take(), [])
        finally:
            inbox.close()

    def test_ingest_serial_not_listening_is_503(self):
        r = self.post({"mute": True})
        self.assertEqual(r.status_code, 503)
        self.assertFalse(r.json()["ok"])

    def test_other_methods_refused(self):
        self.assertEqual(self.client.put(self.url).status_code, 405)

    def test_get_reads_pico_state_from_heartbeat(self):
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["available"])
        self.heartbeat({"mv": 64, "mm": True})
        d = self.client.get(self.url).json()
        self.assertTrue(d["available"])
        self.assertEqual((d["volume"], d["percent"], d["mute"]), (64, 50, True))

    def test_heartbeat_without_mv_mm_or_bad_values(self):
        self.heartbeat({"bm": [1, 2, 3, 4, 5, 6, 7, 8]})
        self.assertFalse(self.client.get(self.url).json()["available"])
        self.heartbeat({"mv": 200, "mm": False})
        self.assertFalse(self.client.get(self.url).json()["available"])
        self.heartbeat({"mv": 10, "mm": 1})
        self.assertFalse(self.client.get(self.url).json()["available"])

    def test_bells_page_shows_the_sound_bar(self):
        self.heartbeat({"mv": 127, "mm": True})
        body = self.client.get(reverse("chime_bells")).content.decode("utf-8")
        self.assertIn("Zynthian sound", body)
        self.assertIn('id="sound-mute"', body)
        self.assertIn(">Unmute</button>", body)
        self.assertIn('id="sound-range"', body)
        self.assertIn('id="sound-pct"', body)
        self.assertIn("100 %", body)
        self.assertIn("js/midi_vol.js", body)
        self.assertLess(body.index("Zynthian sound"), body.index("Which bell is on which channel"))

    def test_bells_page_without_heartbeat_shows_mute_and_default(self):
        body = self.client.get(reverse("chime_bells")).content.decode("utf-8")
        self.assertIn(">Mute</button>", body)
        self.assertIn("Pico sound: no serial heartbeat yet", body)

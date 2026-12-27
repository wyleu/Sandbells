"""The Zynthian Sound control: canonical state, /chimes/bells/sound/, and ingest_serial re-assertion."""

import json
import os
import tempfile
import threading
import time
from unittest import mock

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from bells import midi_vol as MV
from events import constants as C
from events import serialheads, serialingest, soundstate
from events.ingeststatus import write_json_atomic

NOT_LOCAL = "8.8.8.8"


class CheckCommandTests(SimpleTestCase):
    def line(self, doc):
        return json.loads(serialheads.check_command(doc).decode("utf-8"))

    def test_volume_mute_force_or_both(self):
        self.assertEqual(self.line({"cmd": "midi_vol", "volume": 0}), {"cmd": "midi_vol", "volume": 0})
        self.assertEqual(self.line({"cmd": "midi_vol", "volume": 127}), {"cmd": "midi_vol", "volume": 127})
        self.assertEqual(self.line({"cmd": "midi_vol", "mute": True}), {"cmd": "midi_vol", "mute": True})
        self.assertEqual(self.line({"cmd": "midi_vol", "volume": 64, "mute": False}),
                         {"cmd": "midi_vol", "volume": 64, "mute": False})
        self.assertEqual(self.line({"cmd": "midi_vol", "volume": 64, "mute": True, "force": True}),
                         {"cmd": "midi_vol", "volume": 64, "mute": True, "force": True})
        self.assertEqual(self.line({"cmd": "midi_vol", "mute": False, "force": False}),
                         {"cmd": "midi_vol", "mute": False, "force": False})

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
                    {"cmd": "midi_vol", "mute": True, "force": 1},
                    {"cmd": "midi_vol", "mute": True, "force": "true"},
                    {"cmd": "midi_vol", "mute": True, "force": None},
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


class CanonicalStoreTests(SimpleTestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.state_path = os.path.join(self.td.name, "sound_state.json")

    def tearDown(self):
        self.td.cleanup()

    def test_missing_and_corrupt_return_none(self):
        self.assertIsNone(soundstate.load_canonical(self.state_path))
        with open(self.state_path, "w", encoding="utf-8") as f:
            f.write("{not json")
        self.assertIsNone(soundstate.load_canonical(self.state_path))
        write_json_atomic(self.state_path, {"volume": 200, "mute": True})
        self.assertIsNone(soundstate.load_canonical(self.state_path))
        write_json_atomic(self.state_path, {"volume": 50, "mute": "yes"})
        self.assertIsNone(soundstate.load_canonical(self.state_path))

    def test_save_and_load_atomic_round_trip(self):
        saved = soundstate.save_canonical(64, True, path=self.state_path, wall=lambda: 1700000000.0)
        self.assertEqual(saved, {"volume": 64, "mute": True, "updated_ms": 1700000000000})
        loaded = soundstate.load_canonical(self.state_path)
        self.assertEqual(loaded, saved)
        line = json.loads(soundstate.build_reassert_line(loaded).decode("utf-8"))
        self.assertEqual(line, {"cmd": "midi_vol", "volume": 64, "mute": True, "force": True})

    def test_save_rejects_bad_values(self):
        for vol, mute in ((-1, False), (128, False), (True, False), (50, 1), (50, None)):
            with self.assertRaises(ValueError):
                soundstate.save_canonical(vol, mute, path=self.state_path)
        self.assertFalse(os.path.exists(self.state_path))


class SoundEndpointTests(TestCase):
    def setUp(self):
        self.url = reverse("chime_bells_sound")
        self.td = tempfile.TemporaryDirectory()
        self.sock = os.path.join(self.td.name, "cmd.sock")
        self.status = os.path.join(self.td.name, "serial_status.json")
        self.state_path = os.path.join(self.td.name, "sound_state.json")
        self.patches = [
            mock.patch.object(serialheads, "cmd_sock_path", lambda: self.sock),
            mock.patch.object(C, "SERIAL_STATUS_PATH", self.status, create=True),
            mock.patch.dict(os.environ, {
                C.SERIAL_STATUS_ENV: self.status,
                C.SOUND_STATE_ENV: self.state_path,
            }),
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

    def test_post_volume_and_mute_persist_canonical_and_send_force(self):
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
        self.assertEqual(lines, [
            {"cmd": "midi_vol", "volume": 64, "mute": False, "force": True},
            {"cmd": "midi_vol", "volume": 64, "mute": True, "force": True},
            {"cmd": "midi_vol", "volume": 127, "mute": False, "force": True},
        ])
        saved = soundstate.load_canonical(self.state_path)
        self.assertEqual((saved["volume"], saved["mute"]), (127, False))

    def test_single_field_post_seeds_other_field_from_pico_heartbeat(self):
        self.heartbeat({"mv": 72, "mm": False})
        inbox = serialheads.CommandInbox(self.sock).open()
        try:
            r = self.post({"mute": True})
            self.assertEqual(r.status_code, 200)
            lines = [json.loads(l) for l in inbox.take()]
        finally:
            inbox.close()
        self.assertEqual(lines, [{"cmd": "midi_vol", "volume": 72, "mute": True, "force": True}])
        saved = soundstate.load_canonical(self.state_path)
        self.assertEqual((saved["volume"], saved["mute"]), (72, True))

    def test_get_prefers_canonical_even_when_pico_disagrees_or_missing(self):
        soundstate.save_canonical(64, True, path=self.state_path)
        # No heartbeat yet: canonical is still available and not stale
        d = self.client.get(self.url).json()
        self.assertTrue(d["available"])
        self.assertFalse(d["stale"])
        self.assertTrue(d["canonical"])
        self.assertEqual((d["volume"], d["percent"], d["mute"]), (64, 50, True))
        self.assertFalse(d["pico_available"])
        self.assertFalse(d["in_sync"])

        # Pico reports different state (e.g. after reboot): canonical wins, in_sync False
        self.heartbeat({"mv": 100, "mm": False})
        d = self.client.get(self.url).json()
        self.assertTrue(d["canonical"])
        self.assertEqual((d["volume"], d["mute"]), (64, True))
        self.assertEqual((d["pico_volume"], d["pico_mute"]), (100, False))
        self.assertFalse(d["in_sync"])

        # Pico catches up: in_sync True
        self.heartbeat({"mv": 64, "mm": True})
        d = self.client.get(self.url).json()
        self.assertTrue(d["in_sync"])

    def test_bad_post_is_refused_and_nothing_sent_or_saved(self):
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
            self.assertIsNone(soundstate.load_canonical(self.state_path))
        finally:
            inbox.close()

    def test_post_from_outside_the_lan_is_refused(self):
        inbox = serialheads.CommandInbox(self.sock).open()
        try:
            r = self.post({"mute": True}, REMOTE_ADDR=NOT_LOCAL)
            self.assertEqual(r.status_code, 403)
            self.assertEqual(inbox.take(), [])
            self.assertIsNone(soundstate.load_canonical(self.state_path))
        finally:
            inbox.close()

    def test_ingest_serial_not_listening_is_503(self):
        r = self.post({"mute": True})
        self.assertEqual(r.status_code, 503)
        self.assertFalse(r.json()["ok"])
        # Canonical intent is still persisted so ingest_serial asserts it on reconnect
        saved = soundstate.load_canonical(self.state_path)
        self.assertTrue(saved["mute"])

    def test_other_methods_refused(self):
        self.assertEqual(self.client.put(self.url).status_code, 405)

    def test_get_reads_pico_state_from_heartbeat_before_canonical_saved(self):
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["available"])
        self.assertFalse(r.json()["canonical"])
        self.heartbeat({"mv": 64, "mm": True})
        d = self.client.get(self.url).json()
        self.assertTrue(d["available"])
        self.assertFalse(d["canonical"])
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


class SoundReasserterTests(SimpleTestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.state_path = os.path.join(self.td.name, "sound_state.json")

    def tearDown(self):
        self.td.cleanup()

    def _hb(self, mv, mm):
        return {"schema": "sand.panel/v1", "type": "heartbeat", "body": {"mv": mv, "mm": mm}}

    def test_does_nothing_without_canonical_file(self):
        ra = serialingest.SoundReasserter(state_path=self.state_path)
        self.assertIsNone(ra.step(10.0, heartbeat=self._hb(100, False)))
        self.assertEqual(ra.sent, 0)

    def test_periodic_and_mismatch_reassert_with_cooldown(self):
        soundstate.save_canonical(64, True, path=self.state_path)
        ra = serialingest.SoundReasserter(
            interval_s=C.SOUND_REASSERT_INTERVAL_S,
            mismatch_cooldown_s=C.SOUND_MISMATCH_COOLDOWN_S,
            state_path=self.state_path,
        )
        # Initial connect assertion
        line = ra.step(100.0)
        self.assertEqual(json.loads(line.decode("utf-8")),
                         {"cmd": "midi_vol", "volume": 64, "mute": True, "force": True})
        self.assertEqual(ra.sent, 1)

        # Matching heartbeat before interval: nothing sent
        self.assertIsNone(ra.step(105.0, heartbeat=self._hb(64, True)))
        self.assertIsNone(ra.step(114.9, heartbeat=self._hb(64, True)))

        # Periodic interval (15.0 s) triggers forced re-assert even when matching
        line = ra.step(115.0, heartbeat=self._hb(64, True))
        self.assertIsNotNone(line)
        self.assertEqual(ra.sent, 2)

        # Mismatch inside cooldown (3.0 s): suppressed to avoid flooding
        self.assertIsNone(ra.step(117.0, heartbeat=self._hb(100, False)))

        # Mismatch at/after cooldown (3.0 s): re-asserts immediately
        line = ra.step(118.0, heartbeat=self._hb(100, False))
        self.assertEqual(json.loads(line.decode("utf-8")),
                         {"cmd": "midi_vol", "volume": 64, "mute": True, "force": True})
        self.assertEqual(ra.sent, 3)

    def test_serve_writes_reassert_over_serial_outbox(self):
        soundstate.save_canonical(80, True, path=self.state_path)
        status_path = os.path.join(self.td.name, "serial_status.json")
        heads_path = os.path.join(self.td.name, "serial_heads.json")
        st = serialingest.SerialStatus(status_path, heads_path=heads_path)
        stop = threading.Event()
        now = [100.0]

        hb_mismatch = json.dumps({
            "schema": "sand.panel/v1", "type": "heartbeat", "seq": 1,
            "body": {"mv": 100, "mm": False, "period_s": 10},
        }).encode("utf-8") + b"\n"

        class FakeSource:
            device = self.state_path  # exists on disk for os.path.exists check
            label = "fake-tty"

            def __init__(self):
                self.reads = [hb_mismatch, b""]
                self.written = bytearray()

            def read(self):
                return self.reads.pop(0) if self.reads else b""

            def write(self, data):
                self.written.extend(data)
                return len(data)

        src = FakeSource()
        step_i = [0]

        def selector(r, w, x, timeout):
            step_i[0] += 1
            if step_i[0] == 1:
                # Connect tick: initial re-assert at t=100
                return ([], [], [])
            if step_i[0] == 2:
                # Mismatch heartbeat arrives at t=104 (> 3 s cooldown)
                now[0] = 104.0
                return ([src], [], [])
            if step_i[0] == 3:
                # Periodic tick at t=119 (>= 15 s after t=104)
                now[0] = 119.0
                return ([], [], [])
            stop.set()
            return ([], [], [])

        ra = serialingest.SoundReasserter(state_path=self.state_path)
        serialingest.serve(src, stop, st, serialingest.LineSplitter(),
                           selector=selector, clock=lambda: now[0], reasserter=ra)

        sent = [json.loads(l) for l in src.written.decode("utf-8").splitlines() if l.strip()]
        expected = {"cmd": "midi_vol", "volume": 80, "mute": True, "force": True}
        self.assertEqual(sent, [expected, expected, expected])

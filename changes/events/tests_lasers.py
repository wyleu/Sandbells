"""The sandheads page's laser controls (sandswing align "lasers" / "laser" /
"drive10"): the commands Django lets through to ingest_serial, the acks
decoded from the Pico's MIDI CC, and the poll's lasers_off list."""

import json
import os
import shutil
import tempfile
from unittest import mock

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from . import constants as C
from . import serialheads
from .tests_heads import decode

# bytes from sandswing heads_cc.CcOut (src/heads_cc.py at the matching commit):
# ack(None, "lasers_off", ok, None, None, QUIET, 1000 Hz)
ACK_ALL_OFF = bytes.fromhex("bf6600bf6708bf6812bf6900bf147fbf347fbf167fbf367fbf0e00bf2e64bf6a01")
# ack(3, "laser_on", ok, None, 39321 (60 %), QUIET, 1000 Hz)
ACK_ON_3 = bytes.fromhex("bf6603bf6708bf680fbf6900bf147fbf347fbf164cbf3665bf0e00bf2e64bf6a01")
# ack(None, "lasers_on", "tower not quiet (active): ...", None, None, 0, 1000 Hz)
ACK_ALL_ON_NO = bytes.fromhex("bf6600bf6700bf6811bf6902bf147fbf347fbf167fbf367fbf0e00bf2e64bf6a01")
# ack(2, "drive10", ok, None, 52428 (80 %), QUIET, 1000 Hz)
ACK_BIG_2 = bytes.fromhex("bf6602bf6708bf680ebf6900bf147fbf347fbf1666bf3632bf0e00bf2e64bf6a01")


class LaserCommands(SimpleTestCase):
    def test_check_lets_the_laser_commands_through(self):
        ok = serialheads.check_command
        self.assertEqual(ok({"cmd": "align", "lasers": False}), b'{"cmd":"align","lasers":false}')
        self.assertEqual(ok({"cmd": "align", "lasers": True}), b'{"cmd":"align","lasers":true}')
        self.assertEqual(ok({"cmd": "align", "ch": 3, "laser": False}), b'{"cmd":"align","ch":3,"laser":false}')
        self.assertEqual(ok({"cmd": "align", "ch": 2, "drive10": -1}), b'{"cmd":"align","ch":2,"drive10":-1}')
        for bad in ({"cmd": "align", "lasers": 0}, {"cmd": "align", "lasers": "off"},
                    {"cmd": "align", "lasers": True, "ch": 1}, {"cmd": "align", "laser": True},
                    {"cmd": "align", "ch": 1, "laser": 1}, {"cmd": "align", "ch": 1, "drive10": 10},
                    {"cmd": "align", "ch": 1, "drive10": True}, {"cmd": "align", "ch": 0, "laser": False}):
            with self.assertRaises(ValueError, msg=bad):
                ok(bad)

    def test_keys_and_ack_names_match_sandswing(self):
        for k in ("drive10", "laser", "lasers"):
            self.assertIn(k, C.SERIAL_CMD_KEYS)
        self.assertEqual({C.HEADS_WHAT[n]: n for n in range(14, 19)},
                         {"drive10": 14, "laser_on": 15, "laser_off": 16, "lasers_on": 17, "lasers_off": 18})


class LaserAcks(SimpleTestCase):
    def test_acks_decode_for_the_page(self):
        d, docs = decode(ACK_ALL_OFF, ACK_ON_3, ACK_ALL_ON_NO, ACK_BIG_2)
        self.assertEqual([x["type"] for x in docs], ["align_ack"] * 4)
        a, b, c, e = (x["body"] for x in docs)
        self.assertEqual((a["what"], a["ch"], a["ok"], a["drv"]), ("lasers_off", None, True, None))
        self.assertEqual((b["what"], b["ch"], b["ok"], b["drv"]), ("laser_on", 3, True, 39320))   # 14-bit CC: 4-count steps
        self.assertEqual((c["what"], c["ok"]), ("lasers_on", False))
        self.assertTrue(c["why"].startswith("tower not quiet"))
        self.assertEqual((e["what"], e["ch"], e["drv"]), ("drive10", 2, 52430))


class LaserPoll(SimpleTestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        env = {C.SERIAL_HEADS_ENV: os.path.join(self.tmp, "s.json"),
               C.MIDI_HEADS_ENV: os.path.join(self.tmp, "m.json")}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)

    def test_poll_carries_the_heartbeats_lasers_off(self):
        hb = {"heartbeat": {"body": {"tower": "inactive", "chan": [["head_new", None]], "pt": None,
                                     "lasers_off": [2, 3]}}, "stale": False, "age_ms": 100}
        with mock.patch("events.serialingest.latest", return_value=hb):
            j = self.client.get(reverse("farm_heads_serial")).json()
        self.assertEqual(j["heartbeat"]["body"]["lasers_off"], [2, 3])
        hb["heartbeat"]["body"].pop("lasers_off")            # older firmware: none
        with mock.patch("events.serialingest.latest", return_value=hb):
            j = self.client.get(reverse("farm_heads_serial")).json()
        self.assertIsNone(j["heartbeat"]["body"]["lasers_off"])



class LaserPage(TestCase):
    def test_the_page_has_the_lasers_bar(self):
        from bells.tests_align import FARM
        with mock.patch("bells.views.load_farm_instances", return_value=FARM):
            r = self.client.get(reverse("farm_heads"))
        self.assertContains(r, 'id="align-lasers"')
        self.assertContains(r, "laser on / off")

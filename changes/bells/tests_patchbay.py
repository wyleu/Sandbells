"""The Bells page patchbay (Option A): 10 physical heads with lead colours, bell -> channel
patching, bell_map push and patch_guide flashes, guide-clear, and 3..10 LED echo lines."""

import json
import re
import os
import tempfile
from datetime import datetime, timezone as dt_timezone
from unittest import mock

from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from bells import channel_mapping as CM, patchbay
from events import constants as C
from events import serialheads, serialingest
from events.models import ChannelMap, PhysicalHead

LONG_AGO = datetime(2026, 11, 3, 12, 0, tzinfo=dt_timezone.utc)
NOT_LOCAL = "8.8.8.8"


def bell_on(ch):
    return CM.current().bells[ch]


class GuideFileMixin:
    def setUp(self):
        super().setUp()
        fd, self.gpath = tempfile.mkstemp(prefix="patch-guides-", suffix=".json")
        os.close(fd)
        os.unlink(self.gpath)
        p = mock.patch.dict(os.environ, {patchbay.GUIDES_ENV: self.gpath})
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(lambda: os.path.exists(self.gpath) and os.unlink(self.gpath))


class PhysicalHeadModelTests(TestCase):
    def test_migration_created_the_table_and_seeding_makes_ten_spare_heads(self):
        self.assertEqual(PhysicalHead.objects.count(), 0)
        self.assertEqual(PhysicalHead.ensure_seeded(), 10)
        heads = list(PhysicalHead.objects.order_by("head_number"))
        self.assertEqual([h.head_number for h in heads], list(range(1, 11)))
        self.assertEqual([h.lead_colour for h in heads],
                         ["red", "orange", "yellow", "green", "blue", "purple", "pink", "grey",
                          "black", "white"])
        self.assertTrue(all(h.bell is None for h in heads))

    def test_seeding_never_overwrites_existing_rows(self):
        PhysicalHead.objects.create(head_number=3, lead_colour="pink", bell=8, notes="tower")
        self.assertEqual(PhysicalHead.ensure_seeded(), 9)
        self.assertEqual(PhysicalHead.ensure_seeded(), 0)
        h = PhysicalHead.objects.get(head_number=3)
        self.assertEqual((h.lead_colour, h.bell, h.notes), ("pink", 8, "tower"))
        self.assertEqual(PhysicalHead.objects.count(), 10)

    def test_one_head_per_bell_but_many_spares(self):
        PhysicalHead.objects.create(head_number=1, bell=4)
        PhysicalHead.objects.create(head_number=2, bell=None)
        PhysicalHead.objects.create(head_number=3, bell=None)
        with self.assertRaises(IntegrityError), transaction.atomic():
            PhysicalHead.objects.create(head_number=4, bell=4)

    def test_registered_in_admin(self):
        from django.contrib import admin
        self.assertIn(PhysicalHead, admin.site._registry)


class PatchbayPageTests(GuideFileMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse("chime_bells")
        for ch, bell in ((1, 1), (2, 4), (3, 5), (4, 6)):
            ChannelMap.objects.create(src=CM.SRC, ch=ch, bell=bell, valid_from=LONG_AGO)
        PhysicalHead.ensure_seeded()
        for h, b, c in ((4, 1, "red"), (6, 4, "green"), (7, 5, "blue"), (5, 6, "purple"), (3, 8, "grey")):
            PhysicalHead.objects.filter(head_number=h).update(bell=b, lead_colour=c)

    def form(self, chan=None, heads=None, leads=None, version=None):
        chan = chan or {}
        heads = heads or {}
        leads = leads or {}
        state, hs, ver = patchbay.current()
        data = {"patchbay": "1", CM.VERSION_FIELD: version or ver}
        where = patchbay.channel_of_bell(state)
        on = patchbay.lead_of_bell(hs)
        for b in patchbay.BELLS:
            c = chan.get(b, where.get(b))
            data[patchbay.CHAN_FIELD % b] = "" if not c else str(c)
            h = heads.get(b, on[b].head_number if b in on else None)
            data[patchbay.HEAD_FIELD % b] = "" if not h else str(h)
        for h in hs:
            data[patchbay.LEAD_FIELD % h.head_number] = leads.get(h.head_number, h.lead_colour)
        return data

    def test_get_draws_the_patchbay(self):
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        for text in ("1:1 Default", "Save &amp; Push to Pico", "Spare heads", "5 of 10 fitted",
                     'id="pb-svg"', "js/bell_patchbay.js", 'name="patchbay"', "Head 4", "Red lead",
                     "Grey lead"):
            self.assertContains(r, text)
        body = r.content.decode()
        self.assertIn('id="pb-clear" form="pb-clear-form" hidden', body)   # no guide active
        self.assertEqual(body.count('class="pb-sock"'), 8)
        self.assertEqual(body.count('class="pb-stub"'), 8)

    def test_get_draws_each_bells_own_cable_colour_whatever_head_is_fitted(self):
        from bells import bell_map
        colours, _src = bell_map.colours()
        names = bell_map.cable_names()

        def check():
            body = self.client.get(self.url).content.decode()
            for n in patchbay.BELLS:
                row = body.split('id="pb-lead-%d">' % n)[1].split("</div>")[0].strip()
                self.assertEqual(row, '<span class="pb-sw" style="background: %s"></span>%s lead'
                                 % (colours[n], names[n].capitalize()))
        check()
        PhysicalHead.objects.update(bell=None)
        first = PhysicalHead.objects.order_by("head_number").first()
        bell_without_head = 2
        PhysicalHead.objects.filter(pk=first.pk).update(bell=bell_without_head)
        check()
        PhysicalHead.objects.update(bell=None)
        check()

    def test_get_seeds_heads_on_first_access(self):
        PhysicalHead.objects.all().delete()
        self.client.get(self.url)
        self.assertEqual(PhysicalHead.objects.count(), 10)

    def test_clear_flash_shown_when_a_guide_is_active(self):
        patchbay.guides_store({"5": [127, 140, 141]})
        body = self.client.get(self.url).content.decode()
        self.assertNotIn('id="pb-clear" form="pb-clear-form" hidden', body)
        self.assertIn("Clear flash", body)

    def post_patched(self, data):
        sent = []

        def fake_send(line, path=None):
            sent.append(json.loads(line.decode()))
            return True
        with mock.patch("events.serialheads.send_command", side_effect=fake_send):
            r = self.client.post(self.url, data)
        return r, sent

    def test_patching_bell_8_to_ch_5_saves_pushes_and_guides_in_its_lead_colour(self):
        r, sent = self.post_patched(self.form(chan={8: 5}))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(bell_on(5), 8)
        self.assertEqual(bell_on(1), 1)
        self.assertEqual(sent[0]["cmd"], "bellmap")
        self.assertEqual(sent[0]["map"], [1, 4, 5, 6, 8, 6, 7, 8])
        self.assertEqual(sent[1], {"cmd": "patch_guide", "guides": {"5": [8, 8, 8]}})   # grey, tuned for the WS2813
        self.assertEqual(patchbay.guides_load(), {"5": [127, 140, 141]})              # screen grey kept for the mimic
        self.assertEqual(ChannelMap.objects.filter(src=CM.SRC, ch=5).latest("valid_from").note,
                         patchbay.MAP_NOTE)

    def test_bell_without_a_head_guides_in_the_bell_colour(self):
        _r, sent = self.post_patched(self.form(chan={2: 6}))
        self.assertEqual(sent[1], {"cmd": "patch_guide",
                                   "guides": {"6": [48, 8, 0]}})      # bell 2 is orange: tuned

    def test_dropping_on_a_used_channel_disconnects_the_old_bell(self):
        # bell 8 takes CH 2 from bell 4; bell 4 ends unpatched, CH 2 changed -> guide for bell 8
        _r, sent = self.post_patched(self.form(chan={8: 2, 4: None}))
        self.assertEqual(bell_on(2), 8)
        self.assertEqual(sent[1]["guides"], {"2": [8, 8, 8]})

    def test_unpatching_a_channel_clears_its_guide(self):
        patchbay.guides_store({"2": [1, 2, 3]})
        _r, sent = self.post_patched(self.form(chan={4: None}))
        self.assertIsNone(bell_on(2))
        self.assertIn({"cmd": "patch_guide", "clear": [2]}, sent)
        self.assertEqual(patchbay.guides_load(), {})

    def test_moving_a_bell_guides_the_new_channel_and_clears_the_old(self):
        _r, sent = self.post_patched(self.form(chan={6: 7}))
        self.assertEqual(bell_on(7), 6)
        self.assertIsNone(bell_on(4))
        self.assertIn({"cmd": "patch_guide", "guides": {"7": [14, 0, 48]}}, sent)
        self.assertIn({"cmd": "patch_guide", "clear": [4]}, sent)

    def test_heads_move_between_bells_and_lead_colours_save(self):
        # head 3 (on bell 8) moves to bell 2; head 4 stays; lead of head 7 becomes white
        _r, sent = self.post_patched(self.form(heads={2: 3, 8: None}, leads={7: "white"}))
        self.assertEqual(PhysicalHead.objects.get(head_number=3).bell, 2)
        self.assertEqual(PhysicalHead.objects.get(head_number=7).lead_colour, "white")
        self.assertEqual([s["cmd"] for s in sent], ["bellmap"])      # no channel changed: no guide

    def test_delays_are_kept(self):
        ChannelMap.objects.filter(src=CM.SRC, ch=1).update(delay_ms=120)
        self.post_patched(self.form(chan={1: 3}))
        self.assertEqual(ChannelMap.objects.filter(src=CM.SRC, ch=3).latest("valid_from").delay_ms, 0)
        self.assertEqual(CM.current().delays[1], 120)

    def test_nothing_changed_still_pushes_the_map_and_sends_no_guide(self):
        _r, sent = self.post_patched(self.form())
        self.assertEqual([s["cmd"] for s in sent], ["bellmap"])

    def test_two_bells_on_one_channel_are_refused(self):
        r, sent = self.post_patched(self.form(chan={8: 1}))
        self.assertEqual(r.status_code, 400)
        self.assertContains(r, "Channel 1 has", status_code=400)
        self.assertEqual(sent, [])
        self.assertEqual(bell_on(1), 1)

    def test_bad_values_are_refused(self):
        for kw in ({"chan": {8: 9}}, {"heads": {2: 11}}, {"leads": {1: "puce"}}):
            r, sent = self.post_patched(self.form(**kw))
            self.assertEqual(r.status_code, 400, kw)
            self.assertEqual(sent, [])

    def test_stale_form_is_refused(self):
        r, sent = self.post_patched(self.form(chan={8: 5}, version="0000"))
        self.assertEqual(r.status_code, 409)
        self.assertEqual(sent, [])

    def test_save_from_outside_the_lan_is_refused(self):
        r = self.client.post(self.url, self.form(chan={8: 5}), REMOTE_ADDR=NOT_LOCAL)
        self.assertEqual(r.status_code, 403)
        self.assertIsNone(bell_on(5))

    def test_unreachable_concentrator_still_saves_and_warns(self):
        with mock.patch("events.serialheads.send_command", side_effect=OSError("no socket")):
            r = self.client.post(self.url, self.form(chan={8: 5}), follow=True)
        self.assertEqual(bell_on(5), 8)
        self.assertContains(r, "not sent to the concentrator")

    def test_guide_clear_endpoint(self):
        patchbay.guides_store({"5": [1, 2, 3]})
        sent = []
        with mock.patch("events.serialheads.send_command",
                        side_effect=lambda line, path=None: sent.append(json.loads(line.decode()))):
            r = self.client.post(reverse("chime_bells_guide_clear"))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["ok"])
        self.assertEqual(sent, [{"cmd": "patch_guide", "guides": {}}])
        self.assertEqual(patchbay.guides_load(), {})
        self.assertEqual(self.client.get(reverse("chime_bells_guide_clear")).status_code, 405)
        self.assertEqual(self.client.post(reverse("chime_bells_guide_clear"),
                                          REMOTE_ADDR=NOT_LOCAL).status_code, 403)

    def test_guide_clear_form_returns_to_the_page(self):
        with mock.patch("events.serialheads.send_command", return_value=True):
            r = self.client.post(reverse("chime_bells_guide_clear"), {"back": "1"})
        self.assertRedirects(r, self.url)


class PatchGuideCommandTests(TestCase):
    def check(self, doc):
        return json.loads(serialheads.check_command(doc).decode())

    def test_three_forms_pass_the_inbox_check(self):
        self.assertEqual(self.check({"cmd": "patch_guide", "guides": {"1": [255, 0, 0], "8": [0, 0, 1]}}),
                         {"cmd": "patch_guide", "guides": {"1": [255, 0, 0], "8": [0, 0, 1]}})
        self.assertEqual(self.check({"cmd": "patch_guide", "clear": [2, 3]}),
                         {"cmd": "patch_guide", "clear": [2, 3]})
        self.assertEqual(self.check({"cmd": "patch_guide", "guides": {}}),
                         {"cmd": "patch_guide", "guides": {}})

    def test_bad_guides_are_refused(self):
        bad = [
            {"cmd": "patch_guide"},
            {"cmd": "patch_guide", "guides": {}, "clear": [1]},
            {"cmd": "patch_guide", "guides": {"0": [1, 2, 3]}},
            {"cmd": "patch_guide", "guides": {"9": [1, 2, 3]}},
            {"cmd": "patch_guide", "guides": {"01": [1, 2, 3]}},
            {"cmd": "patch_guide", "guides": {"1": [1, 2]}},
            {"cmd": "patch_guide", "guides": {"1": [1, 2, 256]}},
            {"cmd": "patch_guide", "guides": {"1": [1, 2, True]}},
            {"cmd": "patch_guide", "guides": []},
            {"cmd": "patch_guide", "clear": []},
            {"cmd": "patch_guide", "clear": [0]},
            {"cmd": "patch_guide", "clear": ["1"]},
            {"cmd": "patch_guide", "guides": {}, "extra": 1},
        ]
        for doc in bad:
            with self.assertRaises(ValueError, msg=doc):
                serialheads.check_command(doc)

    def test_eight_guides_fit_one_datagram(self):
        doc = {"cmd": "patch_guide", "guides": {str(c): [255, 255, 255] for c in range(1, 9)}}
        self.assertLessEqual(len(serialheads.check_command(doc)), C.SERIAL_CMD_MAX_B)

    def test_existing_commands_unchanged(self):
        self.assertEqual(self.check({"cmd": "bellmap", "map": [1, 2, 3, 4, 5, 6, 7, 8]}),
                         {"cmd": "bellmap", "map": [1, 2, 3, 4, 5, 6, 7, 8]})


class LedEchoLengthTests(TestCase):
    def test_three_to_ten_leds_are_accepted(self):
        for n in range(3, 11):
            doc = {"t": "led", "n": 1, "p": [[1, 2, 3]] * n, "s": ["x"] * n}
            self.assertTrue(serialingest._led_line(doc), n)
        for n in (0, 2, 11, 12):
            doc = {"t": "led", "n": 1, "p": [[1, 2, 3]] * n, "s": ["x"] * n}
            self.assertFalse(serialingest._led_line(doc), n)

    def test_ten_led_line_reaches_the_leds_file(self):
        d = tempfile.mkdtemp()
        path, lpath = os.path.join(d, "s.json"), os.path.join(d, "l.json")
        st = serialingest.SerialStatus(path, leds_path=lpath)
        p = [[0, 0, 24]] + [[24, 12, 0]] * 8 + [[40, 0, 0]]
        st.line(json.dumps({"t": "led", "n": 7, "p": p, "s": ["x"] * 10}).encode())
        self.assertEqual(st.leds.doc["panel"], p)


class ChannelControlsTests(GuideFileMixin, TestCase):
    """Unplug / tick / Ring on each channel: per-channel guide-clear, ring (test_strike),
    and the three buttons in the page."""

    def setUp(self):
        super().setUp()
        self.clear_url = reverse("chime_bells_guide_clear")
        self.ring_url = reverse("chime_bells_ring")

    def post_json(self, url, doc=None, send=None, **extra):
        sent = []

        def fake_send(line, path=None):
            sent.append(json.loads(line.decode()))
            return True
        body = "" if doc is None else (doc if isinstance(doc, str) else json.dumps(doc))
        with mock.patch("events.serialheads.send_command", side_effect=send or fake_send):
            r = self.client.post(url, body, content_type="application/json", **extra)
        return r, sent

    def test_page_has_unplug_tick_and_ring_for_every_channel(self):
        body = self.client.get(reverse("chime_bells")).content.decode()
        for ch in range(1, 9):
            self.assertIn('id="pb-cunplug-%d"' % ch, body)
            self.assertIn('aria-label="Unplug channel %d"' % ch, body)
            self.assertIn('id="pb-accept-%d"' % ch, body)
            self.assertIn('aria-label="Accept channel %d"' % ch, body)
            self.assertIn('id="pb-ring-%d"' % ch, body)
            self.assertIn('aria-label="Ring channel %d"' % ch, body)
            self.assertIn('id="pb-plugq-%d"' % ch, body)
        self.assertEqual(body.count('class="pb-c-tick"'), 8)
        self.assertEqual(body.count(">&#10003;</button>"), 8)
        self.assertEqual(body.count(">Unplug</button>"), 8)
        self.assertEqual(body.count(">Ring</button>"), 8)
        self.assertIn('data-ring-url="/chimes/bells/ring/"', body)
        self.assertIn('data-guide-clear-url="/chimes/bells/guide-clear/"', body)

    def test_page_data_carries_active_guides_for_the_flash_on_load(self):
        patchbay.guides_store({"2": [214, 48, 49]})
        body = self.client.get(reverse("chime_bells")).content.decode()
        m = re.search(r'<script id="patchbay-data" type="application/json">(.*?)</script>', body, re.S)
        self.assertEqual(json.loads(m.group(1))["guides"], {"2": [214, 48, 49]})

    def test_tick_clears_only_its_channel(self):
        patchbay.guides_store({"2": [1, 2, 3], "5": [4, 5, 6]})
        r, sent = self.post_json(self.clear_url, {"channel": 2})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["ok"])
        self.assertEqual(r.json()["channel"], 2)
        self.assertEqual(sent, [{"cmd": "patch_guide", "clear": [2]}])
        self.assertEqual(patchbay.guides_load(), {"5": [4, 5, 6]})
        self.assertEqual(r.json()["guides"], {"5": [4, 5, 6]})

    def test_empty_body_or_no_channel_still_clears_every_guide(self):
        for doc in (None, {}, ""):
            patchbay.guides_store({"2": [1, 2, 3], "5": [4, 5, 6]})
            r, sent = self.post_json(self.clear_url, doc)
            self.assertEqual(r.status_code, 200, doc)
            self.assertEqual(sent, [{"cmd": "patch_guide", "guides": {}}], doc)
            self.assertEqual(patchbay.guides_load(), {}, doc)

    def test_tick_with_a_bad_channel_is_refused(self):
        patchbay.guides_store({"2": [1, 2, 3]})
        for doc in ({"channel": 0}, {"channel": 9}, {"channel": "2"}, {"channel": True},
                    {"channel": None}, [2], "{bad"):
            r, sent = self.post_json(self.clear_url, doc)
            self.assertEqual(r.status_code, 400, doc)
            self.assertEqual(sent, [], doc)
        self.assertEqual(patchbay.guides_load(), {"2": [1, 2, 3]})

    def test_tick_from_outside_the_lan_is_refused(self):
        r, sent = self.post_json(self.clear_url, {"channel": 2}, REMOTE_ADDR=NOT_LOCAL)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(sent, [])

    def test_tick_clears_here_even_if_the_concentrator_is_not_reached(self):
        patchbay.guides_store({"2": [1, 2, 3]})
        r, _ = self.post_json(self.clear_url, {"channel": 2},
                              send=mock.Mock(side_effect=OSError("no socket")))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["ok"])
        self.assertEqual(patchbay.guides_load(), {})

    def test_ring_sends_a_test_strike_on_that_channel(self):
        r, sent = self.post_json(self.ring_url, {"channel": 3})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"ok": True, "channel": 3})
        self.assertEqual(sent, [{"cmd": "test_strike", "ch": 3}])

    def test_ring_with_a_bad_channel_is_refused(self):
        for doc in ({"channel": 0}, {"channel": 9}, {"channel": "3"}, {"channel": 3.0},
                    {"channel": False}, {}, "{bad", None):
            r, sent = self.post_json(self.ring_url, doc)
            self.assertEqual(r.status_code, 400, doc)
            self.assertFalse(r.json()["ok"])
            self.assertEqual(sent, [], doc)

    def test_ring_when_the_ingest_socket_is_missing_is_503(self):
        r, _ = self.post_json(self.ring_url, {"channel": 3},
                              send=mock.Mock(side_effect=FileNotFoundError("no socket")))
        self.assertEqual(r.status_code, 503)
        self.assertFalse(r.json()["ok"])
        self.assertIn("not reached", r.json()["error"])

    def test_ring_get_is_405_and_outside_lan_is_403(self):
        self.assertEqual(self.client.get(self.ring_url).status_code, 405)
        r, sent = self.post_json(self.ring_url, {"channel": 3}, REMOTE_ADDR=NOT_LOCAL)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(sent, [])

    def test_test_strike_passes_the_inbox_check_and_bad_ones_do_not(self):
        self.assertEqual(json.loads(serialheads.check_command({"cmd": "test_strike", "ch": 8}).decode()),
                         {"cmd": "test_strike", "ch": 8})
        for doc in ({"cmd": "test_strike"}, {"cmd": "test_strike", "ch": 0},
                    {"cmd": "test_strike", "ch": 9}, {"cmd": "test_strike", "ch": "3"},
                    {"cmd": "test_strike", "ch": True}, {"cmd": "test_strike", "ch": 3, "x": 1}):
            with self.assertRaises(ValueError, msg=doc):
                serialheads.check_command(doc)


class LedGuideColourTests(GuideFileMixin, TestCase):
    """patch_guide sends WS2813 values: tuned red, orange, purple and grey; the guides
    file keeps the screen colours for the web mimic."""

    def setUp(self):
        super().setUp()
        self.url = reverse("chime_bells")
        for ch in range(1, 9):
            ChannelMap.objects.create(src=CM.SRC, ch=ch, bell=ch, valid_from=LONG_AGO)
        PhysicalHead.ensure_seeded()          # head n on no bell, lead colour n of the pack

    def post_patched(self, data):
        sent = []

        def fake_send(line, path=None):
            sent.append(json.loads(line.decode()))
            return True
        with mock.patch("events.serialheads.send_command", side_effect=fake_send):
            r = self.client.post(self.url, data)
        return r, sent

    def form(self, chan):
        state, hs, ver = patchbay.current()
        data = {"patchbay": "1", CM.VERSION_FIELD: ver}
        where = patchbay.channel_of_bell(state)
        on = patchbay.lead_of_bell(hs)
        for b in patchbay.BELLS:
            c = chan.get(b, where.get(b))
            data[patchbay.CHAN_FIELD % b] = "" if not c else str(c)
            data[patchbay.HEAD_FIELD % b] = str(on[b].head_number) if b in on else ""
        for h in hs:
            data[patchbay.LEAD_FIELD % h.head_number] = h.lead_colour
        return data

    def swap(self, a, b):
        """Swap the channels of bells a and b, with head a mounted on bell a."""
        PhysicalHead.objects.filter(head_number=a).update(bell=a)
        state, _hs, _v = patchbay.current()
        where = patchbay.channel_of_bell(state)
        return self.post_patched(self.form({a: where[b], b: where[a]}))

    def guides_sent(self, sent):
        out = {}
        for doc in sent:
            if doc.get("cmd") == "patch_guide":
                out.update(doc.get("guides", {}))
        return out

    def test_tuned_table(self):
        self.assertEqual(patchbay.TUNED_LED_RGB, {"red": [48, 0, 0], "orange": [48, 8, 0],
                                                 "purple": [14, 0, 48], "grey": [8, 8, 8]})

    def test_red_lead_is_sent_pure_red_but_remembered_as_screen_red(self):
        PhysicalHead.objects.filter(head_number=1).update(bell=1, lead_colour="red")
        _r, sent = self.swap(1, 2)
        self.assertEqual(self.guides_sent(sent)["2"], [48, 0, 0])
        self.assertEqual(patchbay.guides_load()["2"], [214, 48, 49])

    def test_orange_purple_and_grey_bells_without_a_head_are_tuned_too(self):
        for bell, other, led in ((2, 3, [48, 8, 0]), (6, 7, [14, 0, 48]), (8, 1, [8, 8, 8])):
            patchbay.guides_store({})
            ChannelMap.objects.filter(src=CM.SRC).delete()
            for ch in range(1, 9):
                ChannelMap.objects.create(src=CM.SRC, ch=ch, bell=ch, valid_from=LONG_AGO)
            state, _hs, _v = patchbay.current()
            where = patchbay.channel_of_bell(state)
            _r, sent = self.post_patched(self.form({bell: where[other], other: where[bell]}))
            self.assertEqual(self.guides_sent(sent)[str(where[other])], led, bell)
            self.assertEqual(patchbay.guides_load()[str(where[other])], patchbay.bell_rgb()[bell], bell)

    def test_other_lead_colours_are_sent_as_before(self):
        for bell, lead in ((3, "yellow"), (4, "green"), (5, "blue"), (7, "pink")):
            PhysicalHead.objects.filter(head_number=bell).update(bell=bell, lead_colour=lead)
            heads = patchbay.heads_now()
            self.assertEqual(patchbay.guide_led_rgb(bell, heads), patchbay.guide_colour(bell, heads), lead)
        for head, lead in ((9, "black"), (10, "white")):
            PhysicalHead.objects.filter(head_number=head).update(bell=6, lead_colour=lead)
            heads = patchbay.heads_now()
            self.assertEqual(patchbay.guide_led_rgb(6, heads), patchbay._hex_rgb(patchbay.LEAD_HEX[lead]))
            PhysicalHead.objects.filter(head_number=head).update(bell=None)

    def test_page_data_maps_echoed_led_values_back_to_screen_colours(self):
        body = self.client.get(self.url).content.decode()
        m = re.search(r'<script id="patchbay-data" type="application/json">(.*?)</script>', body, re.S)
        table = json.loads(m.group(1))["guideDisplay"]
        self.assertEqual(table["8,8,8"], "#7f8c8d")
        self.assertEqual(table["48,0,0"], "#d63031")
        self.assertEqual(table["48,8,0"], "#e67e22")
        self.assertEqual(table["14,0,48"], "#8e44ad")
        self.assertEqual(table["43,48,48"], "#7f8c8d")      # grey as an older save left it

    def test_saved_guides_reach_the_page_after_save_and_push(self):
        r, _sent = self.swap(1, 2)
        self.assertEqual(r.status_code, 302)
        body = self.client.get(self.url).content.decode()
        m = re.search(r'<script id="patchbay-data" type="application/json">(.*?)</script>', body, re.S)
        guides = json.loads(m.group(1))["guides"]
        self.assertEqual(sorted(guides), ["1", "2"])
        for ch in range(1, 9):
            self.assertIn('id="pb-accept-%d"' % ch, body)

class HomeClapperRingTests(GuideFileMixin, TestCase):
    """The home page's clapper circles: POST {"bell": b} rings the channel patched to bell b."""

    post_json = ChannelControlsTests.post_json

    def setUp(self):
        super().setUp()
        self.ring_url = reverse("chime_bells_ring")
        ChannelMap.objects.all().delete()

    def map(self, ch, bell, minutes=0):
        from datetime import timedelta
        ChannelMap.objects.create(src=CM.SRC, ch=ch, bell=bell,
                                  valid_from=LONG_AGO + timedelta(minutes=minutes))

    def test_bell_resolves_through_the_current_channel_map(self):
        self.map(1, 4)
        self.map(1, None, minutes=1)
        self.map(2, 4, minutes=1)
        r, sent = self.post_json(self.ring_url, {"bell": 4})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"ok": True, "bell": 4, "channel": 2})
        self.assertEqual(sent, [{"cmd": "test_strike", "ch": 2}])

    def test_a_bell_that_is_not_patched_is_a_clean_error(self):
        self.map(1, 1)
        self.map(8, 8)
        self.map(8, None, minutes=1)
        r, sent = self.post_json(self.ring_url, {"bell": 8})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json(), {"ok": False, "bell": 8, "error": "bell not patched"})
        self.assertEqual(sent, [])

    def test_empty_channel_map_uses_the_identity_map(self):
        for bell in (1, 8):
            r, sent = self.post_json(self.ring_url, {"bell": bell})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json(), {"ok": True, "bell": bell, "channel": bell})
            self.assertEqual(sent, [{"cmd": "test_strike", "ch": bell}])

    def test_bad_bells_are_refused(self):
        for bell in (0, 9, "3", 3.0, True, False, None, [1]):
            r, sent = self.post_json(self.ring_url, {"bell": bell})
            self.assertEqual(r.status_code, 400, bell)
            self.assertFalse(r.json()["ok"])
            self.assertEqual(sent, [], bell)

    def test_bell_when_the_ingest_socket_is_missing_is_503(self):
        self.map(2, 4)
        r, _ = self.post_json(self.ring_url, {"bell": 4},
                              send=mock.Mock(side_effect=FileNotFoundError("no socket")))
        self.assertEqual(r.status_code, 503)
        self.assertFalse(r.json()["ok"])
        self.assertEqual(r.json()["bell"], 4)
        self.assertIn("not reached", r.json()["error"])

    def test_bell_from_outside_the_lan_is_refused(self):
        r, sent = self.post_json(self.ring_url, {"bell": 1}, REMOTE_ADDR=NOT_LOCAL)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(sent, [])

    def test_bell_needs_the_csrf_token(self):
        from django.test import Client
        client = Client(enforce_csrf_checks=True)
        client.get(reverse("home"))
        with mock.patch("events.serialheads.send_command", return_value=True) as send:
            r = client.post(self.ring_url, json.dumps({"bell": 1}), content_type="application/json")
            self.assertEqual(r.status_code, 403)
            send.assert_not_called()
            token = client.cookies["csrftoken"].value
            r = client.post(self.ring_url, json.dumps({"bell": 1}), content_type="application/json",
                            HTTP_X_CSRFTOKEN=token)
            self.assertEqual(r.status_code, 200)
            send.assert_called_once()

    def test_home_page_exposes_the_ring_url_and_clapper_script_and_keeps_the_knob(self):
        from pathlib import Path
        body = self.client.get(reverse("home")).content.decode()
        self.assertIn('data-ring-url="%s"' % self.ring_url, body)
        self.assertEqual(len(re.findall(r'js/home_clapper\.js\?v=[0-9a-z]+"', body)), 1)
        self.assertEqual(len(re.findall(r'js/bell_motion\.js\?v=[0-9a-z]+"', body)), 1)
        self.assertIn('id="home-sound-csrf"', body)
        knob = body.split('id="home-knob"')[1].split("</button>")[0]
        self.assertIn('role="slider"', knob)
        self.assertIn('id="home-mute"', knob)
        self.assertNotIn("data-ring", knob)
        src = (Path(__file__).resolve().parent / "static" / "js" / "home_clapper.js").read_text()
        self.assertIn('"aria-label", "Ring bell " + bell', src)
        self.assertIn('hit.style.cursor = "pointer"', src)

    def test_bell_map_page_cache_busts_the_patchbay_script(self):
        body = self.client.get(reverse("chime_bells")).content.decode()
        self.assertIn("js/bell_patchbay.js?v=6", body)


class PatchbayDelayTests(GuideFileMixin, TestCase):
    CH = 2
    OTHER_CH = 1
    OTHER_BELL = 1
    BELL = 4
    NEW_BELL = 8
    SPARE_CH = 5
    INITIAL = 120
    NEW = 180
    BOTH = 250
    INDEX = CH - 1
    FINE_BUTTONS = 2                   # -10 and +10 under each channel

    def setUp(self):
        super().setUp()
        self.url = reverse("chime_bells")
        ChannelMap.objects.create(src=CM.SRC, ch=self.OTHER_CH, bell=self.OTHER_BELL,
                                  delay_ms=self.INITIAL, valid_from=LONG_AGO)
        ChannelMap.objects.create(src=CM.SRC, ch=self.CH, bell=self.BELL,
                                  delay_ms=self.INITIAL, valid_from=LONG_AGO)
        PhysicalHead.ensure_seeded()

    def post_delays(self, delays, follow=False, **changes):
        data = PatchbayPageTests.form(self, **changes)
        for ch, value in delays.items():
            data[patchbay.DELAY_FIELD % ch] = str(value)
        sent = []

        def fake_send(line, path=None):
            sent.append(json.loads(line.decode()))
            return True

        with mock.patch("events.serialheads.send_command", side_effect=fake_send):
            r = self.client.post(self.url, data, follow=follow)
        return r, sent

    def latest(self, ch):
        return ChannelMap.objects.filter(src=CM.SRC, ch=ch).order_by("-valid_from", "-id").first()

    def test_page_shows_a_delay_control_for_every_channel(self):
        r = self.client.get(self.url)
        body = r.content.decode()
        for ch in patchbay.CHANNELS:
            saved = CM.current().delays[ch]
            self.assertIn('id="pb-delayval-%d">%d ms</output>' % (ch, saved), body)
            self.assertIn('name="delay-%d" id="pb-delay-%d" value="%d"' % (ch, ch, saved), body)
            self.assertEqual(body.count('data-delay-ch="%d"' % ch), self.FINE_BUTTONS)
            column = body.split('id="pb-ctl-%d"' % ch)[1].split('id="pb-delaybox-%d"' % ch)[1]
            self.assertIn('data-delay-ch="%d"' % ch, column)      # inside the channel's own column
        for d in patchbay.DELAY_STEPS:
            if abs(d["step"]) == patchbay.DELAY_FINE_STEP_MS:
                self.assertContains(r, 'aria-label="CH %d delay %s"' % (patchbay.CHANNELS[0], d["label"]))
                self.assertContains(r, ">%s</button>" % d["short"])
        self.assertNotContains(r, 'class="pb-delays"')
        self.assertContains(r, 'id="sound-mute"')
        self.assertContains(r, 'id="sound-range"')
        self.assertEqual(r.context["pb_data"]["delayLimits"],
                         {"min": CM.DELAY_MIN_MS, "max": CM.DELAY_MAX_MS})

    def test_delay_only_change_saves_and_pushes_without_a_replug_guide(self):
        before = ChannelMap.objects.count()
        old_map = CM.wire_payload(CM.current().bells, CM.current().delays)["map"]
        r, sent = self.post_delays({self.CH: self.NEW, self.OTHER_CH: self.INITIAL}, follow=True)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Delays changed: %d." % self.CH)
        self.assertNotContains(r, "Saved. Nothing had changed.")
        self.assertEqual(ChannelMap.objects.count(), before + 1)
        row = self.latest(self.CH)
        self.assertEqual((row.bell, row.delay_ms), (self.BELL, self.NEW))
        first = ChannelMap.objects.filter(src=CM.SRC, ch=self.CH).order_by("valid_from").first()
        self.assertEqual(first.delay_ms, self.INITIAL)       # older history kept
        expected = [CM.DELAY_MIN_MS] * len(patchbay.CHANNELS)
        expected[self.OTHER_CH - 1] = self.INITIAL
        expected[self.INDEX] = self.NEW
        self.assertEqual(sent, [{"cmd": C.SERIAL_CMD_BELLMAP, "map": old_map, "delay_ms": expected}])
        self.assertContains(self.client.get(self.url),
                            'id="pb-delayval-%d">%d ms</output>' % (self.CH, self.NEW))

    def test_bell_and_delay_change_together_write_one_row(self):
        before = ChannelMap.objects.count()
        _r, sent = self.post_delays({self.CH: self.BOTH},
                                    chan={self.BELL: None, self.NEW_BELL: self.CH})
        self.assertEqual(ChannelMap.objects.count(), before + 1)
        row = self.latest(self.CH)
        self.assertEqual((row.bell, row.delay_ms), (self.NEW_BELL, self.BOTH))
        self.assertEqual(sent[0]["map"][self.INDEX], self.NEW_BELL)
        self.assertEqual(sent[0]["delay_ms"][self.INDEX], self.BOTH)

    def test_empty_channel_keeps_its_delay(self):
        _r, sent = self.post_delays({self.SPARE_CH: self.NEW})
        row = self.latest(self.SPARE_CH)
        self.assertIsNone(row.bell)
        self.assertEqual(row.delay_ms, self.NEW)
        self.assertEqual(sent[0]["delay_ms"][self.SPARE_CH - 1], self.NEW)
        self.assertEqual(len(sent), 1)

    def test_minimum_and_maximum_are_saved_and_unchanged_delays_add_no_history(self):
        _r, sent = self.post_delays({self.CH: CM.DELAY_MAX_MS, self.OTHER_CH: CM.DELAY_MIN_MS})
        self.assertEqual(CM.current().delays[self.CH], CM.DELAY_MAX_MS)
        self.assertEqual(CM.current().delays[self.OTHER_CH], CM.DELAY_MIN_MS)
        self.assertEqual(sent[0]["delay_ms"][self.INDEX], CM.DELAY_MAX_MS)
        self.assertEqual(sent[0]["delay_ms"][self.OTHER_CH - 1], CM.DELAY_MIN_MS)
        before = ChannelMap.objects.count()
        _r, sent = self.post_delays({self.CH: CM.DELAY_MAX_MS, self.OTHER_CH: CM.DELAY_MIN_MS})
        self.assertEqual(ChannelMap.objects.count(), before)
        self.assertEqual([cmd["cmd"] for cmd in sent], [C.SERIAL_CMD_BELLMAP])

    def test_invalid_delays_save_and_push_nothing(self):
        invalid = (CM.DELAY_MIN_MS - 1, CM.DELAY_MAX_MS + 1, "abc", "1.5", "")
        before = ChannelMap.objects.count()
        for bad in invalid:
            with self.subTest(bad=bad):
                r, sent = self.post_delays({self.OTHER_CH: self.NEW, self.CH: bad},
                                           chan={self.NEW_BELL: self.SPARE_CH})
                self.assertEqual(r.status_code, 400)
                self.assertEqual(sent, [])
                self.assertEqual(ChannelMap.objects.count(), before)
        self.assertEqual(CM.current().delays[self.OTHER_CH], self.INITIAL)

    def test_stale_form_cannot_overwrite_a_saved_delay(self):
        old_version = patchbay.current()[2]
        self.post_delays({self.CH: self.NEW})
        r, sent = self.post_delays({self.CH: self.BOTH}, version=old_version)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(sent, [])
        self.assertEqual(CM.current().delays[self.CH], self.NEW)

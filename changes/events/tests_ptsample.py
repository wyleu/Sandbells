"""tests_ptsample.py -- the channel 1 PT light log (PtSample): quarter-hour
recording from the serial heartbeat, the head / bell declared in channel 1,
and the 24-hour graph on the sandheads page."""

from datetime import datetime, timedelta, timezone
from unittest import mock
from zoneinfo import ZoneInfo

from django.test import TestCase
from django.utils import timezone as djtz
from django.urls import reverse

from . import constants as C
from . import ptsample
from .models import ChannelMap, PhysicalHead, PtSample

UTC = timezone.utc
LONDON = ZoneInfo("Europe/London")
UID = "7091CDAB9DBD5305"


def hb(pt):
    return {"schema": C.SERIAL_HB_SCHEMA, "type": C.SERIAL_HB_TYPE,
            "body": {"uid": UID, "tower": "inactive", "pt": pt}}


def ms(dt):
    return int(dt.timestamp() * C.MS_PER_S)


def uk(y, mo, d, h, mi, s=0):
    return datetime(y, mo, d, h, mi, s, tzinfo=LONDON)


def offline(test):
    """No network in these tests: neither time host answers unless a test says so."""
    patcher = mock.patch("events.autolocation.host_answers", return_value=False)
    probe = patcher.start()
    test.addCleanup(patcher.stop)
    return probe


class Recording(TestCase):
    def setUp(self):
        offline(self)
        PhysicalHead.ensure_seeded()
        self.lg = ptsample.QuarterLogger()

    def feed(self, dt, pt=(1, 0.42, 0.01)):
        return self.lg.heartbeat(hb(list(pt) if pt is not None else None), ms(dt))

    def test_first_heartbeat_at_or_after_each_quarter(self):
        self.assertTrue(self.feed(uk(2026, 12, 30, 10, 7)))      # first ever
        self.assertFalse(self.feed(uk(2026, 12, 30, 10, 14, 59)))
        self.assertTrue(self.feed(uk(2026, 12, 30, 10, 15)))
        self.assertFalse(self.feed(uk(2026, 12, 30, 10, 20)))
        self.assertFalse(self.feed(uk(2026, 12, 30, 10, 29, 50)))
        self.assertTrue(self.feed(uk(2026, 12, 30, 10, 31)))     # heartbeat a little late
        self.assertTrue(self.feed(uk(2026, 12, 30, 10, 45, 2)))
        self.assertTrue(self.feed(uk(2026, 12, 30, 11, 0, 1)))
        self.assertEqual(PtSample.objects.count(), 5)
        s = PtSample.objects.first()
        self.assertEqual(s.channel, C.PT_SAMPLE_CHANNEL)
        self.assertEqual(s.pt_v, 0.42)
        self.assertEqual(s.pt_span, 0.01)
        self.assertEqual(s.uid, UID)
        self.assertEqual(s.at, uk(2026, 12, 30, 10, 7))

    def test_restart_does_not_repeat_a_quarter(self):
        self.assertTrue(self.feed(uk(2026, 12, 30, 10, 1)))
        again = ptsample.QuarterLogger()                        # ingest restarted
        self.assertFalse(again.heartbeat(hb([1, 0.5, 0]), ms(uk(2026, 12, 30, 10, 9))))
        self.assertTrue(again.heartbeat(hb([1, 0.5, 0]), ms(uk(2026, 12, 30, 10, 15))))
        self.assertEqual(PtSample.objects.count(), 2)

    def test_missing_pt_or_other_channel_no_row(self):
        self.assertFalse(self.feed(uk(2026, 12, 30, 10, 1), pt=None))
        self.assertFalse(self.lg.heartbeat({"body": {}}, ms(uk(2026, 12, 30, 10, 1))))
        self.assertFalse(self.feed(uk(2026, 12, 30, 10, 1), pt=(2, 0.4, 0.0)))
        self.assertEqual(PtSample.objects.count(), 0)
        # a missing reading does not use up the quarter
        self.assertTrue(self.feed(uk(2026, 12, 30, 10, 2)))

    def test_head_not_declared_is_null(self):
        self.assertTrue(self.feed(uk(2026, 12, 30, 10, 1)))
        s = PtSample.objects.get()
        self.assertIsNone(s.head)
        self.assertIsNone(s.bell)

    def test_head_and_bell_declared_in_channel_1(self):
        ChannelMap.objects.create(src=C.DEFAULT_SRC, ch=1, bell=8)
        ChannelMap.objects.create(src=C.DEFAULT_SRC, ch=2, bell=7)
        PhysicalHead.objects.filter(head_number=5).update(bell=8)
        PhysicalHead.objects.filter(head_number=3).update(bell=7)
        self.assertTrue(self.feed(uk(2026, 12, 30, 10, 1)))
        s = PtSample.objects.get()
        self.assertEqual(s.head.head_number, 5)
        self.assertEqual(s.bell, 8)

    def test_bell_patched_but_no_head_on_it(self):
        ChannelMap.objects.create(src=C.DEFAULT_SRC, ch=1, bell=4)
        self.assertTrue(self.feed(uk(2026, 12, 30, 10, 1)))
        s = PtSample.objects.get()
        self.assertIsNone(s.head)
        self.assertEqual(s.bell, 4)

    def test_latest_map_row_wins(self):
        ChannelMap.objects.create(src=C.DEFAULT_SRC, ch=1, bell=4,
                                  valid_from=uk(2026, 12, 1, 0, 0))
        ChannelMap.objects.create(src=C.DEFAULT_SRC, ch=1, bell=6,
                                  valid_from=uk(2026, 12, 2, 0, 0))
        PhysicalHead.objects.filter(head_number=6).update(bell=6)
        self.feed(uk(2026, 12, 30, 10, 1))
        s = PtSample.objects.get()
        self.assertEqual((s.head.head_number, s.bell), (6, 6))

    def test_failed_write_never_raises_and_retries(self):
        lg = ptsample.QuarterLogger(save=mock.Mock(side_effect=RuntimeError("db")))
        self.assertFalse(lg.heartbeat(hb([1, 0.4, 0]), ms(uk(2026, 12, 30, 10, 1))))
        self.assertEqual(lg.failed, 1)
        lg.save = mock.Mock()
        self.assertTrue(lg.heartbeat(hb([1, 0.4, 0]), ms(uk(2026, 12, 30, 10, 2))))


class Graph(TestCase):
    def setUp(self):
        PhysicalHead.ensure_seeded()
        self.h5 = PhysicalHead.objects.get(head_number=5)

    def add(self, dt, v, head=None, bell=None):
        PtSample.objects.create(at=dt, channel=1, pt_v=v, head=head, bell=bell, uid=UID)

    def test_days_grouped_by_uk_date_today_last(self):
        now = uk(2026, 12, 31, 12, 0)
        self.add(uk(2026, 12, 30, 23, 30), 1.0)          # yesterday UK
        self.add(uk(2026, 12, 31, 0, 30), 1.2, self.h5, 8)
        self.add(uk(2026, 12, 31, 6, 0), 0.3, self.h5, 8)
        self.add(uk(2026, 12, 10, 6, 0), 0.9)            # older than 14 days: left out
        g = ptsample.graph(now=now)
        self.assertEqual([d["date"].day for d in g["days"]], [30, 31])
        self.assertFalse(g["days"][0]["today"])
        self.assertTrue(g["days"][1]["today"])
        self.assertEqual(g["days"][1]["who"], "head 5, bell 8")
        self.assertEqual(g["days"][0]["who"], "no head declared")
        self.assertEqual(g["count"], 3)
        # 00:30 is near the left edge, 23:30 near the right
        p_early = g["days"][1]["points"][0]["x"]
        p_late = g["days"][0]["points"][0]["x"]
        self.assertLess(p_early, p_late)
        self.assertIn("head 5, bell 8", g["days"][1]["points"][0]["title"])

    def test_gap_breaks_the_line(self):
        now = uk(2026, 12, 31, 12, 0)
        for m in (0, 15, 30):
            self.add(uk(2026, 12, 31, 8, 0) + timedelta(minutes=m), 0.5)
        for m in (0, 15):
            self.add(uk(2026, 12, 31, 11, 0) + timedelta(minutes=m), 0.6)
        g = ptsample.graph(now=now)
        self.assertEqual(len(g["days"][0]["segments"]), 2)

    def test_page_renders_graph(self):
        self.add(uk(2026, 12, 31, 6, 0), 0.3, self.h5, 8)
        r = self.client.get(reverse("farm_heads"))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('id="pt-day"', html)
        self.assertIn("Light through the day", html)
        self.assertIn("Lower = more light", html)
        self.assertIn("head 5, bell 8", html)

    def test_json(self):
        self.add(uk(2026, 12, 31, 6, 0), 0.3, self.h5, 8)
        r = self.client.get(reverse("farm_heads_pt_day"))
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual(d["samples"][-1]["head"], 5)
        self.assertEqual(d["samples"][-1]["bell"], 8)

    def test_migration_applied(self):
        from django.db import connection
        self.assertIn("events_ptsample", connection.introspection.table_names())


class Location(TestCase):
    def setUp(self):
        offline(self)
        PhysicalHead.ensure_seeded()
        self.lg = ptsample.QuarterLogger()

    def feed(self, dt, v=0.5):
        return self.lg.heartbeat(hb([1, v, 0.01]), ms(dt))

    def test_never_set_records_default_desk(self):
        self.assertEqual(ptsample.current_location(), C.PT_LOCATION_DEFAULT)
        self.assertFalse(ptsample.location_is_set())
        self.assertTrue(self.feed(uk(2026, 12, 30, 10, 1)))
        s = PtSample.objects.get()
        self.assertEqual(s.location, C.PT_LOCATION_DESK)

    def test_switching_is_kept_as_history_and_stamped_on_samples(self):
        from events.models import RigLocation
        self.assertTrue(ptsample.set_location(C.PT_LOCATION_TOWER, at=uk(2026, 12, 30, 9, 0)))
        self.assertTrue(self.feed(uk(2026, 12, 30, 10, 1)))
        self.assertFalse(ptsample.set_location(C.PT_LOCATION_TOWER))     # same: no new row
        self.assertTrue(ptsample.set_location(C.PT_LOCATION_DESK, at=uk(2026, 12, 30, 10, 10)))
        self.assertTrue(self.feed(uk(2026, 12, 30, 10, 16)))
        self.assertEqual([s.location for s in PtSample.objects.order_by("at")],
                         [C.PT_LOCATION_TOWER, C.PT_LOCATION_DESK])
        self.assertEqual(list(RigLocation.objects.values_list("location", flat=True)),
                         [C.PT_LOCATION_TOWER, C.PT_LOCATION_DESK])
        self.assertEqual(ptsample.current_location(), C.PT_LOCATION_DESK)
        with self.assertRaises(ValueError):
            ptsample.set_location("garden")

    def test_graph_filters_by_location_default_current(self):
        now = uk(2026, 12, 31, 12, 0)
        PtSample.objects.create(at=uk(2026, 12, 31, 6, 0), pt_v=0.3, location=C.PT_LOCATION_TOWER)
        PtSample.objects.create(at=uk(2026, 12, 31, 7, 0), pt_v=1.5, location=C.PT_LOCATION_DESK)
        PtSample.objects.create(at=uk(2026, 12, 30, 7, 0), pt_v=1.6, location=C.PT_LOCATION_DESK)
        ptsample.set_location(C.PT_LOCATION_TOWER)
        g = ptsample.graph(now=now)
        self.assertEqual(g["location"], C.PT_LOCATION_TOWER)
        self.assertEqual(g["count"], 1)
        g = ptsample.graph(now=now, location=C.PT_LOCATION_DESK)
        self.assertEqual(g["count"], 2)
        self.assertEqual(g["location_label"], "Desk")
        self.assertEqual(g["current"], C.PT_LOCATION_TOWER)
        g = ptsample.graph(now=now, location="nonsense")
        self.assertEqual(g["location"], C.PT_LOCATION_TOWER)

    def test_page_buttons_and_filter(self):
        PtSample.objects.create(at=djtz.now(), pt_v=0.3, location=C.PT_LOCATION_TOWER)
        r = self.client.get(reverse("farm_heads"))
        html = r.content.decode()
        self.assertIn("The rig is at:", html)
        self.assertIn("(not set yet)", html)
        self.assertIn('name="location" value="tower"', html)
        self.assertIn("Desk readings", html)
        html = self.client.get(reverse("farm_heads") + "?light=1&show=tower").content.decode()
        self.assertIn("Tower readings", html)
        r = self.client.post(reverse("farm_heads_pt_location"), {"location": "tower"})
        self.assertEqual(r.status_code, 302)
        self.assertIn("show=tower", r["Location"])
        self.assertEqual(ptsample.current_location(), C.PT_LOCATION_TOWER)
        html = self.client.get(reverse("farm_heads")).content.decode()
        self.assertIn("Tower readings", html)
        self.assertNotIn("(not set yet)", html)
        self.assertEqual(self.client.post(reverse("farm_heads_pt_location"),
                                          {"location": "garden"}).status_code, 400)
        self.assertEqual(self.client.get(reverse("farm_heads_pt_location")).status_code, 405)

    def test_json_location(self):
        PtSample.objects.create(at=djtz.now(), pt_v=0.3, location=C.PT_LOCATION_TOWER)
        PtSample.objects.create(at=djtz.now(), pt_v=1.5, location=C.PT_LOCATION_DESK)
        d = self.client.get(reverse("farm_heads_pt_day")).json()
        self.assertEqual(d["location"], C.PT_LOCATION_DESK)
        self.assertEqual([s["location"] for s in d["samples"]], [C.PT_LOCATION_DESK])
        d = self.client.get(reverse("farm_heads_pt_day") + "?location=tower").json()
        self.assertEqual([s["pt_v"] for s in d["samples"]], [0.3])
        self.assertEqual(self.client.get(reverse("farm_heads_pt_day") + "?location=x").status_code, 400)

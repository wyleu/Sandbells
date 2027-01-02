"""Automatic rig location from sandmon / sandgps3, and pt_relabel.
The host check is mocked: no test needs the network."""

from io import StringIO
import errno
import socket
import subprocess
from unittest import mock

from django.core.management import call_command, CommandError
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from . import autolocation
from . import constants as C
from . import ptsample
from .models import PtSample, RigLocation
from .tests_ptsample import hb, ms, uk

TOWER_HOST = C.LOCATION_TOWER_HOST
DESK_HOST = C.LOCATION_DESK_HOST


class AutomaticLocation(TestCase):
    def setUp(self):
        self.up = set()
        self.calls = []

        def probe(host):
            self.calls.append(host)
            return host in self.up

        patcher = mock.patch("events.autolocation.host_answers", side_effect=probe)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.lg = ptsample.QuarterLogger()

    def feed(self, minute, hour=10):
        return self.lg.heartbeat(hb([1, 0.5, 0]), ms(uk(2027, 1, 1, hour, minute)))

    def last(self):
        return PtSample.objects.order_by("-at").first().location

    def history(self):
        return list(RigLocation.objects.values_list("location", "source"))

    def page(self):
        r = self.client.get(reverse("farm_heads") + "?light=1")
        self.assertEqual(r.status_code, 200)
        return r.content.decode()

    def test_sandmon_means_tower_and_comes_first(self):
        self.up = {TOWER_HOST, DESK_HOST}
        ptsample.set_location(C.PT_LOCATION_DESK)
        self.assertTrue(self.feed(0))
        self.assertEqual(self.last(), C.PT_LOCATION_TOWER)
        self.assertEqual(self.calls, [TOWER_HOST])
        self.assertEqual(self.history(), [
            (C.PT_LOCATION_DESK, C.LOCATION_SOURCE_MANUAL),
            (C.PT_LOCATION_TOWER, TOWER_HOST)])
        self.assertIn("Tower (found sandmon)", self.page())

    def test_sandgps3_means_desk(self):
        self.up = {DESK_HOST}
        ptsample.set_location(C.PT_LOCATION_TOWER)
        self.feed(0)
        self.assertEqual(self.last(), C.PT_LOCATION_DESK)
        self.assertEqual(self.calls, [TOWER_HOST, DESK_HOST])
        self.assertEqual(self.history()[-1], (C.PT_LOCATION_DESK, DESK_HOST))
        self.assertIn("Desk (found sandgps3)", self.page())

    def test_neither_falls_back_to_manual(self):
        ptsample.set_location(C.PT_LOCATION_TOWER)
        self.feed(0)
        self.assertEqual(self.last(), C.PT_LOCATION_TOWER)
        self.assertEqual(RigLocation.objects.count(), 1)
        html = self.page()
        self.assertIn("Tower (Manual)", html)
        r = self.client.post(reverse("farm_heads_pt_location"), {"location": "desk"})
        self.assertEqual(r.status_code, 302)
        self.feed(15)
        self.assertEqual(self.last(), C.PT_LOCATION_DESK)
        self.assertIn("Desk (Manual)", self.page())

    def test_cached_for_fifteen_minute_period(self):
        self.up = {TOWER_HOST}
        self.feed(0)
        self.feed(5)
        self.feed(14)
        self.assertEqual(self.calls, [TOWER_HOST])
        self.up = {DESK_HOST}
        self.feed(15)
        self.assertEqual(self.calls, [TOWER_HOST, TOWER_HOST, DESK_HOST])
        self.assertEqual(self.last(), C.PT_LOCATION_DESK)

    def test_failed_save_retry_uses_cached_check(self):
        save = self.lg.save
        self.lg.save = mock.Mock(side_effect=RuntimeError("db"))
        self.assertFalse(self.feed(1))
        self.lg.save = save
        self.up = {TOWER_HOST}
        self.assertTrue(self.feed(2))
        self.assertEqual(self.calls, [TOWER_HOST, DESK_HOST])
        self.assertEqual(self.last(), C.PT_LOCATION_DESK)

    def test_history_only_when_location_or_source_changes(self):
        self.up = {TOWER_HOST}
        self.feed(0)
        self.feed(15)
        self.feed(30)
        self.assertEqual(self.history(), [(C.PT_LOCATION_TOWER, TOWER_HOST)])
        self.up = set()
        self.feed(45)
        self.assertEqual(self.last(), C.PT_LOCATION_TOWER)
        self.assertEqual(self.history(), [
            (C.PT_LOCATION_TOWER, TOWER_HOST),
            (C.PT_LOCATION_TOWER, C.LOCATION_SOURCE_MANUAL)])
        self.up = {TOWER_HOST}
        self.feed(0, hour=11)
        self.assertEqual(self.history()[-1], (C.PT_LOCATION_TOWER, TOWER_HOST))
        self.assertEqual(set(PtSample.objects.values_list("location", flat=True)),
                         {C.PT_LOCATION_TOWER})

    def test_automatic_check_overrides_button_at_next_reading(self):
        self.up = {TOWER_HOST}
        self.feed(0)
        self.client.post(reverse("farm_heads_pt_location"), {"location": "tower"})
        self.assertIn("Tower (Manual)", self.page())
        self.client.post(reverse("farm_heads_pt_location"), {"location": "desk"})
        self.assertEqual(ptsample.current_location(), C.PT_LOCATION_DESK)
        self.feed(15)
        self.assertEqual(self.last(), C.PT_LOCATION_TOWER)

    def test_page_does_not_probe(self):
        self.page()
        self.client.get(reverse("farm_heads_pt_day"))
        self.assertEqual(self.calls, [])


class HostCheck(SimpleTestCase):
    def setUp(self):
        run = mock.patch("events.autolocation.subprocess.run")
        sock = mock.patch("events.autolocation.socket.socket")
        self.run = run.start()
        self.sock = sock.start()
        self.addCleanup(run.stop)
        self.addCleanup(sock.stop)
        self.run.return_value = subprocess.CompletedProcess([], 0, stdout="10.42.0.1 STREAM sandmon.local\n")
        self.conn = self.sock.return_value.__enter__.return_value
        self.conn.connect_ex.return_value = 0

    def test_resolved_and_answered(self):
        self.assertTrue(autolocation.host_answers(TOWER_HOST))
        self.assertEqual(self.run.call_args.kwargs["timeout"], C.LOCATION_PROBE_TIMEOUT_S)
        self.conn.connect_ex.assert_called_once_with(("10.42.0.1", C.LOCATION_PROBE_PORT))
        self.conn.connect_ex.return_value = errno.ECONNREFUSED
        self.assertTrue(autolocation.host_answers(TOWER_HOST))

    def test_unresolved_or_silent_host(self):
        self.conn.connect_ex.return_value = errno.ETIMEDOUT
        self.assertFalse(autolocation.host_answers(TOWER_HOST))
        self.conn.connect_ex.side_effect = socket.timeout()
        self.assertFalse(autolocation.host_answers(TOWER_HOST))
        self.conn.connect_ex.reset_mock()
        self.run.return_value = subprocess.CompletedProcess([], 2, stdout="")
        self.assertFalse(autolocation.host_answers(TOWER_HOST))
        self.conn.connect_ex.assert_not_called()

    def test_timeout_or_missing_resolver(self):
        self.run.side_effect = subprocess.TimeoutExpired("getent", C.LOCATION_PROBE_TIMEOUT_S)
        self.assertFalse(autolocation.host_answers(TOWER_HOST))
        self.run.side_effect = FileNotFoundError()
        self.assertFalse(autolocation.host_answers(TOWER_HOST))


class Relabel(TestCase):
    def setUp(self):
        self.before = PtSample.objects.create(at=uk(2027, 1, 1, 17, 45), pt_v=1.0)
        self.first = PtSample.objects.create(at=uk(2027, 1, 1, 18, 0), pt_v=1.1)
        self.inside = PtSample.objects.create(at=uk(2027, 1, 2, 0, 15), pt_v=1.2)
        self.end = PtSample.objects.create(at=uk(2027, 1, 2, 0, 30), pt_v=1.3)

    def run_cmd(self, *extra, start="2027-01-01 18:00", end="2027-01-02 00:30", location="tower"):
        out = StringIO()
        call_command("pt_relabel", "--from", start, "--to", end, "--location", location,
                     *extra, stdout=out)
        return out.getvalue()

    def locations(self):
        return list(PtSample.objects.order_by("at").values_list("location", flat=True))

    def test_relabels_half_open_range_only(self):
        ptsample.set_location(C.PT_LOCATION_DESK)
        text = self.run_cmd()
        self.assertIn("Relabelled 2", text)
        desk, tower = C.PT_LOCATION_DESK, C.PT_LOCATION_TOWER
        self.assertEqual(self.locations(), [desk, tower, tower, desk])
        self.inside.refresh_from_db()
        self.assertEqual(self.inside.pt_v, 1.2)
        self.assertEqual(ptsample.current_location(), desk)
        self.assertEqual(RigLocation.objects.count(), 1)
        self.assertIn("Relabelled 0", self.run_cmd())
        self.run_cmd(location="desk")
        self.assertEqual(self.locations(), [desk, desk, desk, desk])

    def test_dry_run_changes_nothing(self):
        text = self.run_cmd("--dry-run")
        self.assertIn("Would relabel 2", text)
        self.assertIn("2027-01-01 18:00", text)
        self.assertEqual(set(self.locations()), {C.PT_LOCATION_DESK})

    def test_british_summer_time_and_whole_days(self):
        s = PtSample.objects.create(at=uk(2027, 7, 1, 0, 0), pt_v=0.5)
        t = PtSample.objects.create(at=uk(2027, 7, 2, 0, 0), pt_v=0.5)
        self.run_cmd(start="2027-07-01", end="2027-07-02")
        s.refresh_from_db()
        t.refresh_from_db()
        self.assertEqual(s.location, C.PT_LOCATION_TOWER)
        self.assertEqual(t.location, C.PT_LOCATION_DESK)

    def test_bad_arguments_change_nothing(self):
        for kw in ({"start": "yesterday"}, {"end": "2027-01-01 18:00"},
                   {"location": "garden"}, {"start": "2027-02-30"}):
            with self.assertRaises((CommandError, SystemExit)):
                self.run_cmd(**kw)
        self.assertEqual(set(self.locations()), {C.PT_LOCATION_DESK})

"""Head records (Head, HeadReading), the page, the records file and backups.

    python manage.py test heads
"""

import gzip
import io
import json
import os
import shutil
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone as dt_tz
from pathlib import Path
from unittest import mock

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from events.models import ChannelMap, HeadLevel

from . import backup, records
from . import constants as C
from .models import Head, HeadReading, label_sort_key

WHEN = datetime(2026, 12, 9, 14, 0, tzinfo=dt_tz.utc)


class BackupDirMixin:
    def setUp(self):
        super().setUp()
        self.dir = Path(tempfile.mkdtemp(prefix="sb-backup-test-"))
        self.env = mock.patch.dict(os.environ, {C.BACKUP_DIR_ENV: str(self.dir)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.dir, ignore_errors=True)
        super().tearDown()


def _rows_in_copy(path, table):
    """Rows of table in a .sqlite3.gz backup."""
    tmp = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
    with gzip.open(path, "rb") as f:
        tmp.write(f.read())
    tmp.close()
    con = sqlite3.connect(tmp.name)
    try:
        return con.execute("SELECT * FROM %s" % table).fetchall()
    finally:
        con.close()
        os.unlink(tmp.name)


class ModelTests(TestCase):
    def test_label_sort_numbers_first(self):
        labels = ["10", "b", "2", "7", "A1"]
        self.assertEqual(sorted(labels, key=label_sort_key), ["2", "7", "10", "A1", "b"])

    def test_label_must_be_plain(self):
        with self.assertRaises(ValidationError):
            Head(label="6/7").full_clean()
        Head(label="6").full_clean()

    def test_latest_reading(self):
        h = Head.objects.create(label="6")
        HeadReading.objects.create(head=h, taken_at=WHEN, laser_ma=28.3)
        r2 = HeadReading.objects.create(head=h, taken_at=WHEN + timedelta(days=1))
        self.assertEqual(h.latest, r2)

    def test_head_with_readings_cannot_be_deleted_by_accident(self):
        from django.db.models import ProtectedError
        h = Head.objects.create(label="6")
        HeadReading.objects.create(head=h)
        with self.assertRaises(ProtectedError):
            h.delete()


class PageTests(BackupDirMixin, TestCase):
    def test_empty_page_renders(self):
        r = self.client.get(reverse("heads:list"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Add a head")
        self.assertContains(r, "Back up now")
        self.assertContains(r, "No backup has been made")

    def test_add_head_then_readings(self):
        r = self.client.post(reverse("heads:add"), {
            "label": " 7 ", "laser_side": "on", "yellow_led": "on", "channel": "2"})
        self.assertRedirects(r, reverse("heads:head", args=["7"]))
        h = Head.objects.get(label="7")
        self.assertTrue(h.laser_side and h.yellow_led and not h.monitoring_side)
        self.assertEqual(h.channel, 2)

        form = self.client.get(reverse("heads:reading_add", args=["7"]))
        self.assertContains(form, "Save these readings")
        self.assertContains(form, 'value="2"')          # channel from where it is fitted
        r = self.client.post(reverse("heads:reading_add", args=["7"]), {
            "taken_at": "2026-12-09T14:30", "stage": "accept", "channel": "2",
            "boot": "head_new", "boot_ma": "23.6", "drive_pct": "100", "laser_ma": "28.9",
            "green_out": "yes", "strokes": "yes", "result": "pass", "note": "first test"})
        self.assertRedirects(r, reverse("heads:head", args=["7"]))
        rd = h.readings.get()
        self.assertEqual((rd.boot, rd.boot_ma, rd.laser_ma, rd.result), ("head_new", 23.6, 28.9, "pass"))
        self.assertEqual(rd.taken_at, datetime(2026, 12, 9, 14, 30, tzinfo=dt_tz.utc))  # UK = UTC in Dec
        page = self.client.get(reverse("heads:head", args=["7"]))
        self.assertContains(page, "28.9")
        self.assertContains(page, "first test")
        self.assertContains(self.client.get(reverse("heads:list")), "Head 7")

    def test_reading_time_is_uk_local_in_summer(self):
        Head.objects.create(label="5")
        self.client.post(reverse("heads:reading_add", args=["5"]), {
            "taken_at": "2027-06-01T10:00", "stage": "accept"})
        self.assertEqual(HeadReading.objects.get().taken_at,
                         datetime(2027, 6, 1, 9, 0, tzinfo=dt_tz.utc))   # BST

    def test_out_of_range_reading_refused(self):
        Head.objects.create(label="6")
        r = self.client.post(reverse("heads:reading_add", args=["6"]), {
            "taken_at": "2026-12-09T14:30", "stage": "accept", "channel": "9", "laser_ma": "283"})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(HeadReading.objects.exists())

    def test_duplicate_head_number_refused(self):
        Head.objects.create(label="6")
        r = self.client.post(reverse("heads:add"), {"label": "6"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Head.objects.count(), 1)

    def test_change_details(self):
        Head.objects.create(label="6")
        r = self.client.post(reverse("heads:change", args=["6"]), {
            "label": "6", "monitoring_side": "on", "channel": "3", "bell": "8"})
        self.assertRedirects(r, reverse("heads:head", args=["6"]))
        h = Head.objects.get()
        self.assertEqual((h.monitoring_side, h.channel, h.bell), (True, 3, 8))

    def test_unknown_head_404(self):
        self.assertEqual(self.client.get(reverse("heads:head", args=["99"])).status_code, 404)

    def test_sandheads_page_links_here(self):
        r = self.client.get(reverse("farm_heads"))
        self.assertContains(r, reverse("heads:list"))


class RecordsTests(TestCase):
    def _some(self):
        h = Head.objects.create(label="6", laser_side=True, note="bench")
        HeadReading.objects.create(head=h, taken_at=WHEN, laser_ma=28.3, drive_pct=100)
        ChannelMap.objects.create(ch=1, bell=8, valid_from=WHEN)
        HeadLevel.objects.create(at=WHEN, uid="U", ch=1, pt_v=1.25)

    def test_round_trip_adds_back_what_was_lost(self):
        self._some()
        data = json.loads(records.export_json())
        self.assertEqual(data["schema"], C.RECORDS_SCHEMA)
        self.assertEqual(data["tables"]["heads.HeadReading"][0]["head"], "6")
        HeadReading.objects.all().delete()
        Head.objects.all().delete()
        ChannelMap.objects.all().delete()
        HeadLevel.objects.all().delete()
        rep = records.add_from_data(data)
        self.assertEqual(rep["tables"]["heads.Head"], {"added": 1, "already": 0})
        self.assertEqual(rep["tables"]["heads.HeadReading"], {"added": 1, "already": 0})
        self.assertEqual(HeadReading.objects.get().laser_ma, 28.3)
        self.assertEqual(ChannelMap.objects.get().bell, 8)
        self.assertEqual(HeadLevel.objects.get().pt_v, 1.25)

    def test_adding_twice_adds_nothing_and_changes_nothing(self):
        self._some()
        data = json.loads(records.export_json())
        Head.objects.filter(label="6").update(note="changed here")
        rep = records.add_from_data(data)
        for n in rep["tables"].values():
            self.assertEqual(n["added"], 0)
        self.assertEqual(Head.objects.get().note, "changed here")    # not overwritten
        self.assertEqual(HeadReading.objects.count(), 1)

    def test_bad_file_adds_nothing(self):
        data = {"schema": C.RECORDS_SCHEMA, "tables": {
            "heads.Head": [{"label": "9"}],
            "heads.HeadReading": [{"head": "42", "taken_at": WHEN.isoformat()}]}}
        with self.assertRaises(records.RecordsError):
            records.add_from_data(data)
        self.assertFalse(Head.objects.exists())          # all or nothing

    def test_not_a_records_file(self):
        with self.assertRaises(records.RecordsError):
            records.add_from_bytes(b"not json")
        with self.assertRaises(records.RecordsError):
            records.add_from_data({"schema": "other"})

    def test_tables_from_the_other_branch_are_left_out(self):
        data = {"schema": C.RECORDS_SCHEMA, "tables": {"events.NoSuchTable": [{"x": 1}]}}
        self.assertEqual(records.add_from_data(data)["left_out"], ["events.NoSuchTable"])


class BackupTests(BackupDirMixin, TransactionTestCase):
    def test_backup_now_button_makes_a_dated_copy_with_the_heads_in_it(self):
        Head.objects.create(label="6")
        r = self.client.post(reverse("heads:backup_now"))
        self.assertRedirects(r, reverse("heads:list"))
        dbs = backup.db_backups()
        self.assertEqual(len(dbs), 1)
        self.assertTrue(dbs[0].name.startswith(C.DB_PREFIX + "-"))
        self.assertIn("-button", dbs[0].name)
        self.assertEqual(len(_rows_in_copy(dbs[0], "heads_head")), 1)
        rec = json.loads(backup.records_backups()[0].read_text())
        self.assertEqual(rec["tables"]["heads.Head"][0]["label"], "6")
        page = self.client.get(reverse("heads:list"))
        self.assertContains(page, "Last backup:")
        self.assertContains(page, "Download the last backup")

    def test_backup_never_overwrites(self):
        a = backup.make_backup(C.WHY_MANUAL, now=WHEN)
        b = backup.make_backup(C.WHY_MANUAL, now=WHEN)      # same second
        self.assertNotEqual(a["db"], b["db"])
        self.assertTrue(a["db"].exists() and b["db"].exists())

    def test_prune_keeps_the_newest_and_only_touches_its_own_files(self):
        other = self.dir / "my-notes.txt"
        other.write_text("keep me")
        for i in range(4):
            out = backup.make_backup(C.WHY_MANUAL, now=WHEN + timedelta(seconds=i))
            os.utime(out["db"], (1_000_000 + i, 1_000_000 + i))
            os.utime(out["records"], (1_000_000 + i, 1_000_000 + i))
        gone = backup.prune(keep=2)
        self.assertEqual(len(gone), 4)
        self.assertEqual(len(backup.db_backups()), 2)
        self.assertTrue(other.exists())

    def test_download_and_no_path_tricks(self):
        out = backup.make_backup(C.WHY_MANUAL)
        r = self.client.get(reverse("heads:backup_file", args=[out["db"].name]))
        self.assertEqual(r.status_code, 200)
        self.assertIn("attachment", r["Content-Disposition"])
        b"".join(r.streaming_content)
        self.assertEqual(self.client.get(reverse("heads:backup_file", args=["..%2Fdb.sqlite3"])).status_code, 404)
        self.assertEqual(self.client.get(reverse("heads:backup_file", args=["nope.sqlite3.gz"])).status_code, 404)

    def test_records_download(self):
        Head.objects.create(label="6")
        r = self.client.get(reverse("heads:records_download"))
        self.assertIn("attachment", r["Content-Disposition"])
        self.assertEqual(json.loads(r.content)["tables"]["heads.Head"][0]["label"], "6")

    def test_add_records_from_a_file_on_the_page(self):
        Head.objects.create(label="5")
        data = {"schema": C.RECORDS_SCHEMA, "tables": {
            "heads.Head": [{"label": "5"}, {"label": "7", "laser_side": True}]}}
        up = SimpleUploadedFile("h.json", json.dumps(data).encode(), "application/json")
        r = self.client.post(reverse("heads:records_add"), {"file": up}, follow=True)
        self.assertContains(r, "Added 1 records; 1 were already here")
        self.assertTrue(Head.objects.get(label="7").laser_side)
        self.assertEqual(len(backup.db_backups()), 1)          # a before-import copy
        self.assertIn("before-import", backup.db_backups()[0].name)

    def test_daily_command_once_a_day(self):
        out = io.StringIO()
        call_command("sandbells_backup", "--daily", stdout=out)
        call_command("sandbells_backup", "--daily", stdout=out)
        self.assertEqual(len(backup.db_backups()), 1)
        self.assertIn("already backed up today", out.getvalue())

    def test_restore_puts_the_copy_back_and_saves_the_current_db_first(self):
        Head.objects.create(label="6")
        saved = backup.make_backup(C.WHY_MANUAL)["db"]
        Head.objects.create(label="7")
        call_command("sandbells_restore_db", str(saved), "--yes", stdout=io.StringIO())
        self.assertEqual(list(Head.objects.values_list("label", flat=True)), ["6"])
        before = [p for p in backup.db_backups() if "before-restore" in p.name]
        self.assertEqual(len(before), 1)
        self.assertEqual(len(_rows_in_copy(before[0], "heads_head")), 2)

    def test_restore_refuses_a_file_that_is_not_a_database(self):
        junk = self.dir / "junk.sqlite3.gz"
        with gzip.open(junk, "wb") as f:
            f.write(b"not a database")
        Head.objects.create(label="6")
        with self.assertRaises(CommandError):
            call_command("sandbells_restore_db", str(junk), "--yes", stdout=io.StringIO())
        self.assertEqual(Head.objects.count(), 1)
        self.assertEqual(backup.db_backups(), [])

    def test_restore_asks_first(self):
        saved = backup.make_backup(C.WHY_MANUAL)["db"]
        Head.objects.create(label="7")
        with mock.patch("builtins.input", return_value="no"):
            with self.assertRaises(CommandError):
                call_command("sandbells_restore_db", str(saved), stdout=io.StringIO())
        self.assertEqual(Head.objects.count(), 1)

    def test_backup_before_migrate_still_copies_the_db(self):
        from django.db import DatabaseError
        with mock.patch("heads.records.export_json", side_effect=DatabaseError("no such table")):
            out = backup.make_backup(C.WHY_MANUAL)
        self.assertTrue(out["db"].exists())
        self.assertIsNone(out["records"])
        self.assertEqual(backup.records_backups(), [])

    def test_not_enough_space_makes_no_copy(self):
        with mock.patch("heads.backup.shutil.disk_usage",
                        return_value=mock.Mock(free=1)):
            r = self.client.post(reverse("heads:backup_now"), follow=True)
        self.assertContains(r, "Backup NOT made")
        self.assertEqual(backup.db_backups(), [])


class MainBranchTablesTests(TestCase):
    """HeadSweep / HeadChatter are on main only; on chimes this is skipped."""

    def test_sweep_and_chatter_round_trip_when_present(self):
        from django.apps import apps
        try:
            sweep = apps.get_model("events", "HeadSweep")
            chatter = apps.get_model("events", "HeadChatter")
        except LookupError:
            self.skipTest("no HeadSweep / HeadChatter on this branch")
        sweep.objects.create(at=WHEN, ch=1, label="6", points=[[65535, 28.0, 1.2, 0.01]])
        chatter.objects.create(at=WHEN, ch=1, label="6", drv=32768, trans=10, clean=10)
        data = json.loads(records.export_json())
        sweep.objects.all().delete()
        chatter.objects.all().delete()
        rep = records.add_from_data(data)
        self.assertEqual(rep["tables"]["events.HeadSweep"]["added"], 1)
        self.assertEqual(sweep.objects.get().points, [[65535, 28.0, 1.2, 0.01]])
        self.assertEqual(chatter.objects.get().clean, 10)
        self.assertEqual(rep["left_out"], [])

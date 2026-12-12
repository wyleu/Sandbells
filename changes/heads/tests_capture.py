"""Tests for the sandheads "Save readings and graph" button: which head is in a
channel, the save, the pictures on a head's page, and the backup that carries them.

    python manage.py test heads.tests_capture
"""

import base64
import json
import struct
import zlib

from django.db import connection
from django.db.models import ProtectedError
from django.test import Client, TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from . import backup, capture, records
from . import constants as C
from .models import Head, HeadImage, HeadReading, STAGE_ACCEPT, STAGE_BENCH
from .tests import BackupDirMixin, _rows_in_copy


def tiny_png(extra=0):
    """A real 1 x 1 PNG, padded with extra bytes in an ancillary chunk."""
    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)
    out = C.PNG_SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    if extra:
        out += chunk(b"tEXt", b"k\x00" + b"x" * extra)
    return out + chunk(b"IDAT", zlib.compress(b"\x00\x10\x20\x30")) + chunk(b"IEND", b"")


def data_url(png):
    return C.DATA_URL_PREFIX + base64.b64encode(png).decode()


PNG = tiny_png()


def posted(**kw):
    """What the page sends for head 7 in channel 1 (change with kw)."""
    d = {"ch": 1, "head": "7", "stage": "bench", "caption": "after the new PWM",
         "drive_pct": 30.0, "laser_ma": 7.6, "ma_old": False, "threshold": 32768,
         "pt_now": 1.7, "pt_min": 0.31, "pt_max": 2.11, "window_ms": 10000, "stopped": True,
         "image": data_url(PNG)}
    d.update(kw)
    return d


class ChannelTests(TestCase):
    def test_none(self):
        Head.objects.create(label="3", channel=2)
        self.assertEqual(capture.heads_in_channel(1), [])
        r = self.client.get(reverse("heads:channel"), {"ch": 1})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["heads"], [])
        self.assertEqual(r.json()["records_url"], reverse("heads:list"))

    def test_one_head_with_the_link_to_its_page(self):
        Head.objects.create(label="7", channel=1)
        Head.objects.create(label="3", channel=2)
        j = self.client.get(reverse("heads:channel"), {"ch": 1}).json()
        self.assertEqual(j["heads"], [{"label": "7", "url": reverse("heads:head", args=["7"])}])
        self.assertEqual(j["max_image_bytes"], C.IMAGE_MAX_BYTES)
        self.assertEqual(j["stages"][0][0], STAGE_ACCEPT)

    def test_two_heads_in_one_channel_are_both_reported(self):
        Head.objects.create(label="10", channel=1)
        Head.objects.create(label="7", channel=1)
        j = self.client.get(reverse("heads:channel"), {"ch": 1}).json()
        self.assertEqual([h["label"] for h in j["heads"]], ["10", "7"])

    def test_a_bad_channel_is_refused(self):
        for ch in ("", "x", "0", "9", "-1"):
            self.assertEqual(self.client.get(reverse("heads:channel"), {"ch": ch}).status_code, 400, ch)

    def test_get_only(self):
        self.assertEqual(self.client.post(reverse("heads:channel"), {"ch": 1}).status_code, 405)


class SaveTests(TestCase):
    def setUp(self):
        self.head = Head.objects.create(label="7", channel=1)
        self.url = reverse("heads:capture")

    def post(self, body, client=None):
        return (client or self.client).post(self.url, json.dumps(body), content_type="application/json")

    def test_one_push_saves_the_reading_and_the_picture(self):
        r = self.post(posted())
        self.assertEqual(r.status_code, 200, r.content)
        j = r.json()
        self.assertTrue(j["ok"])
        self.assertTrue(j["image_saved"])
        rd = HeadReading.objects.get()
        self.assertEqual((rd.head, rd.channel, rd.stage), (self.head, 1, STAGE_BENCH))
        self.assertEqual((rd.drive_pct, rd.laser_ma, rd.threshold), (30.0, 7.6, 32768))
        self.assertEqual((rd.pt_v_lit, rd.pt_v_dark), (0.31, 2.11))     # lowest, highest in the window
        self.assertIn("last 10 s on the graph (stopped)", rd.note)
        self.assertIn("PT lit = lowest", rd.note)
        self.assertIn("PT now 1.70 V", rd.note)
        self.assertLessEqual(len(rd.note), C.NOTE_MAX_LEN)
        im = HeadImage.objects.get()
        self.assertEqual((im.head, im.reading, im.channel, im.caption), (self.head, rd, 1, "after the new PWM"))
        self.assertEqual(bytes(im.png), PNG)
        self.assertEqual(im.size_bytes, len(PNG))
        self.assertEqual(im.taken_at, rd.taken_at)
        self.assertEqual(j["reading_url"], "%s#reading-%d" % (reverse("heads:head", args=["7"]), rd.pk))
        self.assertEqual(j["image_url"], reverse("heads:image", args=[im.pk]))
        self.assertEqual(j["head"], "7")

    def test_pushing_twice_keeps_both(self):
        self.post(posted())
        self.post(posted(pt_min=0.4))
        self.assertEqual(HeadReading.objects.count(), 2)
        self.assertEqual(self.head.images.count(), 2)

    def test_stage_defaults_to_acceptance_and_must_be_one_of_ours(self):
        self.post(posted(stage=""))
        self.assertEqual(HeadReading.objects.get().stage, STAGE_ACCEPT)
        r = self.post(posted(stage="holiday"))
        self.assertEqual(r.status_code, 400)
        self.assertEqual(HeadReading.objects.count(), 1)

    def test_no_head_in_the_channel_saves_nothing(self):
        self.head.channel = None
        self.head.save()
        r = self.post(posted())
        self.assertEqual(r.status_code, 409)
        self.assertIn("No head is recorded in channel 1", r.json()["error"])
        self.assertEqual((HeadReading.objects.count(), HeadImage.objects.count()), (0, 0))

    def test_two_heads_in_the_channel_saves_nothing_and_says_which(self):
        Head.objects.create(label="3", channel=1)
        r = self.post(posted())
        self.assertEqual(r.status_code, 409)
        self.assertIn("head 3 and head 7", r.json()["error"])
        self.assertEqual((HeadReading.objects.count(), HeadImage.objects.count()), (0, 0))

    def test_the_records_changed_since_the_page_looked(self):
        r = self.post(posted(head="3"))
        self.assertEqual(r.status_code, 409)
        self.assertIn("head 7 is in channel 1, not head 3", r.json()["error"])
        self.assertEqual(HeadReading.objects.count(), 0)

    def test_bad_numbers_save_nothing(self):
        for kw in ({"ch": 0}, {"ch": 9}, {"ch": None}, {"drive_pct": 101}, {"drive_pct": "30"},
                   {"laser_ma": -1}, {"laser_ma": C.LASER_MA_MAX + 1}, {"pt_min": 5.1},
                   {"threshold": 70000}, {"window_ms": -5}, {"pt_max": True}):
            r = self.post(posted(**kw))
            self.assertEqual(r.status_code, 400, kw)
            self.assertFalse(r.json()["ok"])
        self.assertEqual(HeadReading.objects.count(), 0)

    def test_nan_is_refused(self):
        r = self.client.post(self.url, '{"ch": 1, "head": "7", "laser_ma": NaN}',
                             content_type="application/json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(HeadReading.objects.count(), 0)

    def test_not_json_and_not_post(self):
        self.assertEqual(self.client.post(self.url, "ch=1", content_type="text/plain").status_code, 400)
        self.assertEqual(self.client.post(self.url, "[1]", content_type="application/json").status_code, 400)
        self.assertEqual(self.client.get(self.url).status_code, 405)

    def test_a_head_with_no_pt_saves_the_rest_and_says_so(self):
        self.post(posted(pt_now=None, pt_min=None, pt_max=None))
        rd = HeadReading.objects.get()
        self.assertEqual((rd.pt_v_lit, rd.pt_v_dark), (None, None))
        self.assertIn("only channel 1 has the PT wire", rd.note)

    def test_a_flat_pt_trace_is_flagged_in_the_note(self):
        self.post(posted(pt_min=1.70, pt_max=1.72))
        self.assertIn("no mirror pass in this window", HeadReading.objects.get().note)

    def test_a_laser_ma_from_before_strokes_is_flagged(self):
        self.post(posted(ma_old=True))
        self.assertIn("before strokes began", HeadReading.objects.get().note)

    def test_no_picture_still_saves_the_readings(self):
        j = self.post(posted(image="")).json()
        self.assertTrue(j["ok"])
        self.assertFalse(j["image_saved"])
        self.assertEqual((HeadReading.objects.count(), HeadImage.objects.count()), (1, 0))

    def test_a_picture_that_is_not_a_png_is_left_out_and_the_reading_kept(self):
        for bad, said in ((data_url(b"GIF89a....."), "not a PNG"),
                          (C.DATA_URL_PREFIX + "!!notbase64!!", "could not be read"),
                          ("http://x/y.png", "not a PNG")):
            j = self.post(posted(image=bad)).json()
            self.assertTrue(j["ok"])
            self.assertFalse(j["image_saved"])
            self.assertIn(said, j["image_problem"])
        self.assertEqual(HeadImage.objects.count(), 0)
        self.assertEqual(HeadReading.objects.count(), 3)

    def test_a_picture_over_the_limit_is_left_out_and_says_so(self):
        j = self.post(posted(image=data_url(tiny_png(C.IMAGE_MAX_BYTES)))).json()
        self.assertTrue(j["ok"])
        self.assertFalse(j["image_saved"])
        self.assertIn("too big", j["image_problem"])
        self.assertEqual(HeadReading.objects.count(), 1)

    def test_a_long_caption_is_cut_not_refused(self):
        self.post(posted(caption="c" * 500))
        self.assertEqual(len(HeadImage.objects.get().caption), C.IMAGE_CAPTION_MAX_LEN)

    def test_csrf_is_checked(self):
        strict = Client(enforce_csrf_checks=True)
        self.assertEqual(self.post(posted(), strict).status_code, 403)
        self.assertEqual(HeadReading.objects.count(), 0)
        strict.get(reverse("heads:list"))                      # no cookie there ...
        strict.cookies["csrftoken"] = "a" * 32                 # ... so set the way the page's cookie is
        r = strict.post(self.url, json.dumps(posted()), content_type="application/json",
                        HTTP_X_CSRFTOKEN="a" * 32)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(HeadReading.objects.count(), 1)

    def test_decode_image_unit(self):
        self.assertEqual(capture.decode_image(""), (None, None))
        self.assertEqual(capture.decode_image(None), (None, None))
        self.assertEqual(capture.decode_image(data_url(PNG)), (PNG, None))


class PicturePageTests(TestCase):
    def setUp(self):
        self.head = Head.objects.create(label="7", channel=1)
        self.other = Head.objects.create(label="3", channel=2)

    def make(self, head, when_offset, caption="", reading=True):
        from datetime import timedelta
        from django.utils import timezone
        when = timezone.now() + timedelta(minutes=when_offset)
        rd = HeadReading.objects.create(head=head, taken_at=when) if reading else None
        return HeadImage.objects.create(head=head, reading=rd, taken_at=when, channel=1,
                                        caption=caption, png=PNG)

    def test_head_page_lists_its_pictures_newest_first_and_only_its_own(self):
        old = self.make(self.head, -60, "the old one")
        new = self.make(self.head, 0, "the new one")
        foreign = self.make(self.other, 0, "belongs to head 3")
        body = self.client.get(reverse("heads:head", args=["7"])).content.decode()
        self.assertLess(body.index("the new one"), body.index("the old one"))
        self.assertNotIn("belongs to head 3", body)
        self.assertIn(reverse("heads:image", args=[new.pk]), body)
        self.assertIn(reverse("heads:image_png", args=[old.pk]), body)       # the thumbnail
        self.assertNotIn(reverse("heads:image_png", args=[foreign.pk]), body)
        self.assertIn('href="#reading-%d"' % new.reading_id, body)            # to its readings ...
        self.assertIn('id="reading-%d"' % new.reading_id, body)               # ... which have that anchor

    def test_a_head_with_no_pictures_says_so(self):
        self.assertContains(self.client.get(reverse("heads:head", args=["7"])), "No graph pictures yet.")

    def test_only_the_newest_are_shown_and_it_says_so(self):
        for i in range(C.IMAGES_SHOWN + 2):
            self.make(self.head, -i, reading=False)
        r = self.client.get(reverse("heads:head", args=["7"]))
        self.assertEqual(r.content.decode().count('class="thumb"'), C.IMAGES_SHOWN)
        self.assertContains(r, "Only the newest %d pictures" % C.IMAGES_SHOWN)

    def test_head_page_does_not_load_the_picture_bytes(self):
        self.make(self.head, 0)
        with CaptureQueriesContext(connection) as q:
            self.client.get(reverse("heads:head", args=["7"]))
        self.assertEqual(len(q), 3)             # head, its pictures, its readings: not one query per picture
        self.assertFalse([x for x in q.captured_queries if '"heads_headimage"."png"' in x["sql"]])

    def test_full_size_page_and_the_png(self):
        im = self.make(self.head, 0, "caption here")
        page = self.client.get(reverse("heads:image", args=[im.pk]))
        self.assertContains(page, "caption here")
        self.assertContains(page, reverse("heads:image_png", args=[im.pk]))
        self.assertContains(page, "#reading-%d" % im.reading_id)
        png = self.client.get(reverse("heads:image_png", args=[im.pk]))
        self.assertEqual(png["Content-Type"], C.IMAGE_MIME)
        self.assertEqual(png.content, PNG)
        self.assertIn("max-age", png["Cache-Control"])
        self.assertEqual(self.client.get(reverse("heads:image", args=[9999])).status_code, 404)
        self.assertEqual(self.client.get(reverse("heads:image_png", args=[9999])).status_code, 404)

    def test_deleting_a_reading_keeps_its_picture_but_a_head_with_pictures_cannot_go(self):
        im = self.make(self.head, 0)
        HeadReading.objects.filter(pk=im.reading_id).delete()
        im.refresh_from_db()
        self.assertIsNone(im.reading)
        with self.assertRaises(ProtectedError):
            self.head.delete()

    def test_records_file_leaves_pictures_out(self):
        self.make(self.head, 0)
        data = records.export_data()
        self.assertNotIn("heads.HeadImage", data["tables"])
        json.dumps(data)                      # and the file is still plain JSON


class ImageBackupTests(BackupDirMixin, TransactionTestCase):
    def test_the_database_backup_carries_the_pictures(self):
        head = Head.objects.create(label="7", channel=1)
        HeadImage.objects.create(head=head, channel=1, png=PNG)
        out = backup.make_backup(C.WHY_MANUAL)["db"]
        rows = _rows_in_copy(out, "heads_headimage")
        self.assertEqual(len(rows), 1)
        self.assertIn(PNG, [bytes(v) for v in rows[0] if isinstance(v, (bytes, memoryview))])

"""The admin's Head images list shows a thumbnail of each picture, and the change page the picture.

    python manage.py test heads.tests_admin_images
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from . import constants as C
from .models import Head, HeadImage
from .tests_capture import PNG


class AdminHeadImageTests(TestCase):
    def setUp(self):
        self.head = Head.objects.create(label="7", channel=1)
        self.image = HeadImage.objects.create(head=self.head, channel=1, caption="a <b> caption", png=PNG)
        self.staff = get_user_model().objects.create_superuser("boss", "boss@example.com", "pw")
        self.png_url = reverse("heads:image_png", args=[self.image.pk])
        self.page_url = reverse("heads:image", args=[self.image.pk])
        self.list_url = reverse("admin:heads_headimage_changelist")
        self.change_url = reverse("admin:heads_headimage_change", args=[self.image.pk])

    def test_the_list_shows_a_lazy_thumbnail_linked_to_the_full_size_page(self):
        self.client.force_login(self.staff)
        r = self.client.get(self.list_url)
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn('<img src="%s"' % self.png_url, body)
        self.assertIn('loading="lazy"', body)
        self.assertIn('href="%s"' % self.page_url, body)
        self.assertIn("max-width:%dpx" % C.ADMIN_THUMB_MAX_PX, body)
        self.assertIn("a &lt;b&gt; caption", body)          # the caption stays escaped
        self.assertEqual(self.client.get(self.png_url).content, PNG)

    def test_the_change_page_shows_the_picture_read_only(self):
        self.client.force_login(self.staff)
        r = self.client.get(self.change_url)
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn('<img src="%s"' % self.png_url, body)
        self.assertIn("max-width:%dpx" % C.ADMIN_PICTURE_MAX_PX, body)
        self.assertNotIn('name="png"', body)

    def test_the_admin_pages_need_a_staff_login(self):
        for url in (self.list_url, self.change_url):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertIn("/admin/login/", r["Location"])

    def test_the_list_does_not_read_the_png_bytes_of_every_row(self):
        self.client.force_login(self.staff)
        from django.test.utils import CaptureQueriesContext
        from django.db import connection
        with CaptureQueriesContext(connection) as q:
            self.client.get(self.list_url)
        rows = [x["sql"] for x in q.captured_queries if "heads_headimage" in x["sql"] and x["sql"].lstrip().upper().startswith("SELECT")]
        self.assertTrue(rows)
        for sql in rows:
            self.assertNotIn('"png"', sql)

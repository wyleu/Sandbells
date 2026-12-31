"""Tests for the sandheads page, once the Alignment page (bells/align.py, the farm_heads view,
static/js/align.js and css/align.css)."""
import re
import shutil
import subprocess
from pathlib import Path
from unittest import mock, skipUnless

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from bells import align

HOME, TOWER = "ws://192.168.0.81/ws", "ws://10.42.0.81/ws"
FARM = [{"id": "sandbells", "name": "sandbells", "family": "sandbells", "kind": "host",
         "status_url": "", "ws_url": "", "poll_hint_sec": 5},
        {"id": "sandswing", "name": "sandswing", "family": "sandswing", "kind": "pico",
         "status_url": "http://192.168.0.81/status", "ws_url": HOME,
         "alt_ws_urls": [TOWER, HOME], "poll_hint_sec": 5}]
NO_CONCENTRATOR = FARM[:1]
HERE = Path(__file__).resolve().parent
CSS = HERE / "static" / "css" / "align.css"
NODE = shutil.which("node")


class AlignHelperTests(SimpleTestCase):
    def test_ws_urls_main_first_then_alts_without_repeats(self):
        self.assertEqual(align.ws_urls(FARM[1]), [HOME, TOWER])
        self.assertEqual(align.ws_urls({"ws_url": ""}), [])
        self.assertEqual(align.ws_urls({"ws_url": TOWER, "alt_ws_urls": None}), [TOWER])

    def test_pick_first_concentrator_or_the_named_one(self):
        self.assertEqual(align.pick(FARM), (1, FARM[1]))
        self.assertEqual(align.pick(FARM, 1), (1, FARM[1]))
        self.assertEqual(align.pick(FARM, 0), (None, None))      # a host, not a concentrator
        self.assertEqual(align.pick(FARM, 7), (None, None))
        self.assertEqual(align.pick(NO_CONCENTRATOR), (None, None))

    def test_active_kinds_match_the_pico(self):
        # sandswing src/align_scope.py ACTIVE_KINDS: a laser fitted (and a
        # sensor, except the laser test head, which has the laser side only)
        self.assertEqual(align.ACTIVE_KINDS, ("head_new", "head_old", "head_laser"))
        self.assertEqual(align.LASER_TEST_KINDS, ("head_laser",))
        for kind in ("empty", "trigger", "loopback", "fault", "unknown"):
            self.assertNotIn(kind, align.ACTIVE_KINDS)

    def test_page_config_names_the_laser_test_kind(self):
        cfg = align.page_config(FARM[1])
        self.assertEqual(cfg["activeKinds"], ["head_new", "head_old", "head_laser"])
        self.assertEqual(cfg["laserTestKinds"], ["head_laser"])

    def test_the_laser_test_refusal_reads_plainly(self):
        # sandswing heads_cc.WHY: "laser test head" -> 24
        from events import constants as EC
        self.assertEqual(EC.HEADS_WHY[24], "laser test head: no PT side")


    def test_page_config_names_the_head_records_pages_only_when_given(self):
        self.assertNotIn("heads", align.page_config(FARM[1]))
        urls = {"channelUrl": "/heads/channel/", "captureUrl": "/heads/capture/", "recordsUrl": "/heads/"}
        self.assertEqual(align.page_config(FARM[1], align.VIA_WS, None, urls)["heads"], urls)

    def test_page_config_names_every_bell_note_with_its_colour_for_the_graphs_marks(self):
        from . import bell_map
        notes = align.page_config(FARM[1])["notes"]
        self.assertEqual(sorted(int(k) for k in notes), sorted(bell_map.MIDI_NOTES))
        self.assertEqual(notes["65"]["name"], "F4")
        self.assertEqual((notes["65"]["bell"], notes["53"]["bell"], notes["53"]["name"]), (1, 8, "F3"))
        colours = bell_map.colours()[0]
        for n in notes.values():
            self.assertEqual(n["colour"], colours[n["bell"]])        # the front page's colours, none of our own
            self.assertRegex(n["colour"], r"^#[0-9a-f]{6}$")

    def test_page_config_carries_every_address(self):
        cfg = align.page_config(FARM[1])
        self.assertEqual(cfg["wsUrls"], [HOME, TOWER])
        self.assertEqual(cfg["id"], "sandswing")
        self.assertLess(cfg["keepAliveMs"], 10000)                # the Pico stops after 10 s


@mock.patch("bells.views.load_farm_instances", return_value=FARM)
class AlignPageTests(TestCase):
    def test_page_renders_for_the_concentrator(self, _):
        r = self.client.get(reverse("farm_heads"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'id="align-main"')
        self.assertContains(r, 'id="align-heads"')                # the row of head buttons
        self.assertContains(r, 'id="align-cfg"')                  # json_script
        self.assertContains(r, HOME)
        self.assertContains(r, "Align.start(")
        self.assertContains(r, "sandswing")
        self.assertEqual(r.context["inst"]["id"], "sandswing")

    def test_the_page_is_told_where_the_save_button_posts(self, _):
        # over Wi-Fi or USB the readings and the picture go to Django, never to the Pico
        for query in ("?via=ws", "?via=serial"):
            r = self.client.get(reverse("farm_heads") + query)
            heads = r.context["cfg"]["heads"]
            self.assertEqual(heads, {"channelUrl": reverse("heads:channel"),
                                     "captureUrl": reverse("heads:capture"),
                                     "recordsUrl": reverse("heads:list")})
            self.assertContains(r, "/heads/capture/")

    def test_both_addresses_reach_the_page(self, _):
        body = self.client.get(reverse("farm_heads")).content.decode()
        self.assertIn("192.168.0.81", body)
        self.assertIn("10.42.0.81", body)

    def test_by_index_and_other_devices_are_404(self, _):
        self.assertEqual(self.client.get(reverse("farm_heads_index", args=[1])).status_code, 200)
        self.assertEqual(self.client.get(reverse("farm_heads_index", args=[0])).status_code, 404)
        self.assertEqual(self.client.get(reverse("farm_heads_index", args=[9])).status_code, 404)

    def test_the_old_alignment_addresses_go_to_the_new_ones(self, _):
        self.assertEqual(reverse("farm_heads"), "/farm/heads/")
        self.assertEqual(reverse("farm_align"), "/farm/align/")
        r = self.client.get("/farm/align/")
        self.assertRedirects(r, "/farm/heads/", fetch_redirect_response=False)
        self.assertEqual(self.client.get("/farm/align/", follow=True).status_code, 200)
        r = self.client.get("/farm/align/1/")
        self.assertRedirects(r, "/farm/heads/1/", fetch_redirect_response=False)
        self.assertEqual(self.client.get("/farm/align/0/", follow=True).status_code, 404)
        self.assertEqual(self.client.get("/farm/align/9/", follow=True).status_code, 404)

    def test_live_only_note_is_on_the_page(self, _):
        r = self.client.get(reverse("farm_heads"))
        self.assertContains(r, 'id="align-note"')
        self.assertContains(r, "not saved")
        self.assertContains(r, "settings.json")
        self.assertContains(r, "reboot")

    def test_header_has_the_sandswing_photo_like_its_farm_status_page(self, _):
        body = self.client.get(reverse("farm_heads")).content.decode()
        farm = self.client.get(reverse("farm_status_index", args=[1])).content.decode()
        img = re.search(r'<img src="(/static/img/farm/sandswing\.jpg\?v=[^"]*)"', body)
        self.assertTrue(img, "the sandswing photo is in the header")
        self.assertIn(img.group(1), farm)                         # the very same picture
        self.assertIn('alt="sandswing"', body)
        self.assertEqual(body.count("border-radius: 18%"), 1)                  # its look comes with the shared top line, once

    def test_the_sandheads_page_is_a_tab_with_a_row_for_the_heads(self, _):
        r = self.client.get(reverse("farm_heads"))
        self.assertContains(r, "<title>sandheads")
        self.assertContains(r, '<h1 id="align-title">sandheads</h1>')
        self.assertContains(r, 'id="align-heads"')
        self.assertContains(r, 'role="tablist"')

    def test_scripts_are_cache_busted_like_the_farm_page(self, _):
        body = self.client.get(reverse("farm_heads")).content.decode()
        self.assertRegex(body, r'css/align\.css\?v=[0-9a-z]+-mapping-1"')
        self.assertRegex(body, r'js/align\.js\?v=[0-9a-z]+-mapping-1"')

    def test_not_a_live_page_and_no_template_comment_leaks(self, _):
        body = self.client.get(reverse("farm_heads")).content.decode()
        self.assertNotIn("with-live", body)
        self.assertNotIn("{#", body)
        self.assertNotIn("live-events", body)

    def test_the_page_has_the_bench_override_places(self, _):
        body = self.client.get(reverse("farm_heads")).content.decode()
        self.assertIn('id="align-bench"', body)         # the one big toggle goes here
        self.assertIn('id="align-benchpill"', body)     # "BENCH: tower ignored", driven by the Pico
        self.assertIn("Ignore tower (bench)", body)

    def test_no_red_on_the_page(self, _):
        body = strip_comments(self.client.get(reverse("farm_heads")).content.decode())
        self.assertNotRegex(body, r"(?i)\bred\b")
        self.assertEqual(red_colours(CSS.read_text()), [])
        self.assertEqual(red_colours((HERE / "static" / "js" / "align.js").read_text()), [])


@mock.patch("bells.views.load_farm_instances", return_value=NO_CONCENTRATOR)
class AlignNoConcentratorTests(TestCase):
    def test_page_says_there_is_nothing_to_align(self, _):
        r = self.client.get(reverse("farm_heads"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "nothing to align")
        self.assertNotContains(r, "Align.start(")
        self.assertEqual(self.client.get(reverse("farm_heads_index", args=[0])).status_code, 404)


def strip_comments(text):
    """Without css/js block comments and html comments (a shared menu style may
    say, in a comment, that the alarm colour is kept for something else)."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


def red_colours(text):
    """Hex colours (#rgb / #rrggbb) and rgb() in text that read as red, plus
    the css word red."""
    bad = []
    for h in re.findall(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b", text):
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
        if r >= 0xA0 and g <= 0x70 and b <= 0x70:
            bad.append("#" + h)
    for m in re.findall(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", text):
        r, g, b = map(int, m)
        if r >= 0xA0 and g <= 0x70 and b <= 0x70:
            bad.append("rgb%s" % (m,))
    bad += re.findall(r"(?i)(?<![\w-])red(?![\w-])", text)
    return bad


class RedDetectorTests(SimpleTestCase):
    def test_detector_sees_red_and_lets_the_warm_palette_through(self):
        self.assertTrue(red_colours("color: #f66;"))
        self.assertTrue(red_colours("color: #c00;"))
        self.assertTrue(red_colours("background: red"))
        self.assertTrue(red_colours("rgba(220, 40, 40, 0.5)"))
        for ok in ("#ffd978", "#6fdc7f", "#b48cff", "#251f16", "#fc3", "#1b3a22", "#40341a",
                   "rgba(150, 110, 220, 0.28)", "#a58a4a"):
            self.assertEqual(red_colours(ok), [], ok)


@skipUnless(NODE, "node not installed")
class AlignJsTests(SimpleTestCase):
    def test_node_unit_tests(self):
        p = subprocess.run([NODE, "--test"] + sorted(map(str, (HERE / "js_tests").glob("*.test.js"))), capture_output=True,
                           text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


@mock.patch("bells.views.load_farm_instances", return_value=FARM)
class AlignMappingTests(TestCase):
    def test_page_carries_the_mapping_identity(self, _):
        from django.utils import timezone
        from events.models import ChannelMap, PhysicalHead
        PhysicalHead.ensure_seeded()
        ChannelMap.objects.all().delete()
        PhysicalHead.objects.filter(head_number=3).update(bell=1)
        ChannelMap.objects.create(ch=1, bell=1, valid_from=timezone.now())
        ChannelMap.objects.create(ch=2, bell=4, valid_from=timezone.now())
        for query in ("?via=ws", "?via=serial"):
            r = self.client.get(reverse("farm_heads") + query)
            m = r.context["cfg"]["mapping"]
            self.assertEqual(len(m), 8)
            self.assertEqual(m["1"], {"head": 3, "bell": 1})
            self.assertEqual(m["2"], {"head": None, "bell": 4})
            self.assertEqual(m["3"], {"head": None, "bell": None})
            self.assertContains(r, "-mapping-1")
            self.assertContains(r, "the PT level (Orange/White)")
            self.assertNotContains(r, "head 1 only")

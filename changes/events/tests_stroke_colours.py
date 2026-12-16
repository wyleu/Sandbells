"""Strokes page (/events/strokes/) and ring page: each stroke's beat mark and bar (the
"timing swipe") take the colour of the bell that rang, not of its channel.  The bell is
the one the stroke's channel was mapped to when the stroke rang (ChannelMap, valid_from),
the same bell the "bell" column shows.  Colours come from the one identity table
(BELL_IDENTITY in bell_band.js, read by bells.bell_map); the tests compare with that
table's screen colours and never paste a hex value."""
import json
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from unittest import skipUnless

from django.test import TestCase
from django.urls import reverse

from bells import bell_map

from . import constants as C
from .models import ChannelMap
from .queries import reset_ring_cache
from .tests_pages import BOOT, SRC, add_strokes, utc_ms

from pathlib import Path
HERE = Path(__file__).resolve().parent
TPL = HERE / "templates" / "events"
NODE = shutil.which("node")
MIDI = "midi"
T0 = utc_ms(2026, 12, 16, 10)
GAP_MS = 2500
FIRST = 1
THIRD = 3
TENOR = 8
NO_BELL_CH = 7
BELL_COUNT = 8


def at(ms):
    return datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=ms)


def page_colours(body):
    m = re.search(r'<script id="bell-colours" type="application/json">(.*?)</script>', body, re.S)
    assert m, "no bell colours on the page"
    return json.loads(m.group(1))


def table_colours():
    return {str(n): c for n, c in bell_map.colours()[0].items()}


def since_bells(client):
    r = client.get(reverse("events:api_since"), {"limit": 100})
    return [(e["ch"], e["bell"]) for e in json.loads(r.content)["events"]
            if e["type"] == C.TYPE_STROKE]


class StrokeColourPageTests(TestCase):
    def test_page_carries_every_bell_screen_colour_from_the_identity_table(self):
        body = self.client.get(reverse("events:strokes")).content.decode()
        self.assertEqual(page_colours(body), table_colours())
        self.assertEqual(set(table_colours()), {str(n) for n in range(1, BELL_COUNT + 1)})

    def test_bell_colours_are_all_different_so_each_bell_reads_apart(self):
        got = list(table_colours().values())
        self.assertEqual(len(set(got)), len(got))

    def test_list_paints_mark_and_bar_from_the_strokes_bell(self):
        body = self.client.get(reverse("events:strokes")).content.decode()
        self.assertIn("window.StrokeColours.paint(mark, bar, e.bell, bellColours)", body)
        self.assertIn("function colourFor(bell, colours)", body)        # stroke_colours.js inlined
        self.assertNotIn("<script src", body)                             # still no collectstatic

    def test_unknown_bell_is_a_hollow_dashed_outline_not_a_fill(self):
        body = self.client.get(reverse("events:strokes")).content.decode()
        rule = re.search(r"#live-table \.beat-mark\.unknown \{(.*?)\}", body, re.S).group(1)
        self.assertIn("background: transparent", rule)
        self.assertIn("dashed", rule)


class StrokeBellResolutionTests(TestCase):
    """The bell a stroke carries is the mapping in force when it rang."""

    def setUp(self):
        reset_ring_cache()

    def test_tenor_on_channel_1_and_remapping_by_time(self):
        ChannelMap.objects.create(src=SRC, ch=1, bell=TENOR, valid_from=at(T0 - GAP_MS))
        ChannelMap.objects.create(src=SRC, ch=2, bell=FIRST, valid_from=at(T0 - GAP_MS))
        ChannelMap.objects.create(src=SRC, ch=2, bell=THIRD, valid_from=at(T0 + 2 * GAP_MS))
        add_strokes([(1, T0, 1), (2, T0 + GAP_MS, 2), (3, T0 + 2 * GAP_MS, 2),
                     (4, T0 + 3 * GAP_MS, NO_BELL_CH)])
        self.assertEqual(since_bells(self.client),
                         [(1, TENOR), (2, FIRST), (2, THIRD), (NO_BELL_CH, None)])

    def test_midi_strokes_use_the_concentrators_mapping(self):
        ChannelMap.objects.create(src=SRC, ch=1, bell=TENOR, valid_from=at(T0 - GAP_MS))
        add_strokes([(1, T0, 1)], src=MIDI)
        self.assertEqual(since_bells(self.client), [(1, TENOR)])


class RingPageColourTests(TestCase):
    def setUp(self):
        reset_ring_cache()

    def test_ring_page_carries_the_colours_and_each_strokes_bell(self):
        ChannelMap.objects.create(src=SRC, ch=1, bell=TENOR, valid_from=at(T0 - GAP_MS))
        add_strokes([(1, T0, 1), (2, T0 + GAP_MS, 1), (3, T0 + 2 * GAP_MS, NO_BELL_CH)])
        body = self.client.get(reverse("events:ring", args=[SRC, BOOT, 1])).content.decode()
        self.assertEqual(page_colours(body), table_colours())
        data = json.loads(re.search(
            r'<script id="ring-data" type="application/json">(.*?)</script>', body, re.S).group(1))
        self.assertEqual([e["bell"] for e in data["events"]], [TENOR, TENOR, None])


@skipUnless(NODE, "node not installed")
class StrokeColourJsRuleTests(TestCase):
    """The page's JS picks the same colour for each bell as bell_colour.py works out."""

    def test_js_colour_for_each_bell_matches_python(self):
        colours = page_colours(self.client.get(reverse("events:strokes")).content.decode())
        code = ("const sc = require(%s); const c = %s; const out = {};"
                "for (let b = 1; b <= %d; b++) out[b] = sc.colourFor(b, c);"
                "out.none = sc.colourFor(null, c); console.log(JSON.stringify(out));"
                % (json.dumps(str(TPL / "stroke_colours.js")), json.dumps(colours), BELL_COUNT))
        p = subprocess.run([NODE, "-e", code], capture_output=True, text=True, check=True)
        out = json.loads(p.stdout)
        self.assertEqual({k: v for k, v in out.items() if k != "none"}, table_colours())
        self.assertIsNone(out["none"])

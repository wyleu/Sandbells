"""The bell colours are one rule on one identity table, not a list of pasted hex values.

bell_band.js BELL_IDENTITY is the table; bell_colour.py is the rule (screen, print, LED);
bell_map reads the table.  These tests check the properties the colours must have, and
that the browser's rule and the Python rule give the same screen colours.
"""

import colorsys
import itertools
import json
import shutil
import subprocess
import unittest
from pathlib import Path

from django.test import SimpleTestCase

from . import bell_colour as BC
from . import bell_map

BELL_BAND_JS = Path(__file__).resolve().parent / "static" / "js" / "bell_band.js"
CABLE_ORDER = ["red", "orange", "yellow", "green", "blue", "purple", "pink", "grey"]
BELL_NUMBERS = range(1, 9)

# What "different colours" and "readable" mean here (each is a floor a test holds the rule to).
MIN_DELTA_E = 30               # CIE76 colour difference between any two bells (about 2.3 is just noticeable)
HUE_TOLERANCE = 4               # degrees: darkening must not change a colour's hue (8 bit rounding)
HUE_MAGENTA = 300               # degrees
NODE_TIMEOUT_S = 20
NODE_SHOW = (
    "const fs=require('fs'),vm=require('vm');const w={};"
    "vm.runInNewContext(fs.readFileSync(process.argv[1],'utf8'),"
    "{window:w,document:{},requestAnimationFrame(){},Math});"
    "console.log(JSON.stringify({id:w.BellBand.BELL_IDENTITY,col:w.BellBand.BELL_COLOURS}));"
)


# CIE 1976 L*a*b* (D65), to judge how different two colours look
XYZ_ROWS = ((0.4124, 0.3576, 0.1805), (0.2126, 0.7152, 0.0722), (0.0193, 0.1192, 0.9505))
WHITE_XYZ = (0.9505, 1.0, 1.089)
LAB_EPSILON = 0.008856
LAB_LINEAR_SLOPE = 7.787
LAB_LINEAR_OFFSET = 16 / 116
LAB_L_SCALE, LAB_L_OFFSET, LAB_A_SCALE, LAB_B_SCALE = 116, 16, 500, 200


def _lab(rgb):
    lin = [BC._linear(c) for c in rgb]
    xyz = [sum(m * c for m, c in zip(row, lin)) / w for row, w in zip(XYZ_ROWS, WHITE_XYZ)]
    fx, fy, fz = (t ** (1 / 3) if t > LAB_EPSILON else LAB_LINEAR_SLOPE * t + LAB_LINEAR_OFFSET for t in xyz)
    return (LAB_L_SCALE * fy - LAB_L_OFFSET, LAB_A_SCALE * (fx - fy), LAB_B_SCALE * (fy - fz))


def _distance(a, b):
    """CIE76 delta E between two 8 bit RGB colours."""
    return sum((x - y) ** 2 for x, y in zip(_lab(a), _lab(b))) ** 0.5


def _led_as_seen(led):
    """The sRGB colour an LED value looks like: undo the LED's linear light."""
    return tuple(BC.CHANNEL_MAX * (c / BC.LED_PEAK) ** (1 / BC.LED_GAMMA) for c in led)


def _hex_rgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def _identities():
    return {n: i for n, i in bell_map.identities()[0].items()}


class IdentityTableTests(SimpleTestCase):
    def test_the_cables_are_in_the_agreed_order(self):
        ids = _identities()
        self.assertEqual([ids[n]["name"] for n in BELL_NUMBERS], CABLE_ORDER)

    def test_grey_has_no_colour_and_the_others_are_full_colour(self):
        ids = _identities()
        self.assertEqual(ids[8]["sat"], 0)
        for n in BELL_NUMBERS:
            if n != 8:
                self.assertEqual(ids[n]["sat"], 100, ids[n]["name"])

    def test_the_table_is_read_from_the_front_page_file(self):
        found, src = bell_map.identities()
        self.assertIn("bell_band.js", src)
        self.assertEqual(found, bell_map.parse_bell_identity(BELL_BAND_JS.read_text()))

    def test_the_fallback_is_the_front_page_table(self):
        self.assertEqual(bell_map.parse_bell_identity(BELL_BAND_JS.read_text()),
                         BC.IDENTITY_FALLBACK)
        self.assertEqual(bell_map.COLOURS_FALLBACK, bell_map.colours()[0])

    def test_a_table_that_is_not_complete_is_not_used(self):
        text = BELL_BAND_JS.read_text()
        self.assertIsNone(bell_map.parse_bell_identity("var BELL_IDENTITY = {\n 1: { name: \"red\" }\n };"))
        self.assertIsNone(bell_map.parse_bell_identity("nothing here"))
        self.assertIsNotNone(bell_map.parse_bell_identity(text))


class RuleTests(SimpleTestCase):
    def test_hsl_corners(self):
        self.assertEqual(BC.hsl_to_rgb(0, 100, 50), (255, 0, 0))
        self.assertEqual(BC.hsl_to_rgb(120, 100, 50), (0, 255, 0))
        self.assertEqual(BC.hsl_to_rgb(240, 100, 50), (0, 0, 255))
        self.assertEqual(BC.hsl_to_rgb(0, 0, 100), (255, 255, 255))
        self.assertEqual(BC.hsl_to_rgb(0, 0, 0), (0, 0, 0))
        self.assertEqual(BC.hsl_to_rgb(360, 100, 50), BC.hsl_to_rgb(0, 100, 50))

    def test_contrast_with_white_is_the_wcag_figure(self):
        self.assertAlmostEqual(BC.contrast_with_white((255, 255, 255)), 1.0)
        self.assertAlmostEqual(BC.contrast_with_white((0, 0, 0)), 21.0)
        self.assertAlmostEqual(BC.contrast_with_white((255, 0, 0)), 4.0, places=2)

    def test_hex_is_lower_case_and_six_digits(self):
        self.assertEqual(BC.rgb_hex((255, 0, 10)), "#ff000a")


class ScreenColourTests(SimpleTestCase):
    def setUp(self):
        self.ids = _identities()
        self.screen = {n: _hex_rgb(h) for n, h in bell_map.colours()[0].items()}

    def test_a_full_colour_uses_the_whole_range_and_grey_is_grey(self):
        for n in BELL_NUMBERS:
            r, g, b = self.screen[n]
            name = self.ids[n]["name"]
            if name == "grey":
                self.assertEqual(r, g, name)
                self.assertEqual(g, b, name)
            elif name == "pink":
                self.assertEqual(max(self.screen[n]), 255, name)       # light, so no channel is zero
                self.assertGreater(min(self.screen[n]), 0, name)
            else:
                self.assertEqual((max(self.screen[n]), min(self.screen[n])), (255, 0), name)

    def test_every_bell_differs_from_every_other(self):
        for a, b in itertools.combinations(BELL_NUMBERS, 2):
            self.assertGreaterEqual(_distance(self.screen[a], self.screen[b]), MIN_DELTA_E,
                                    "%s and %s" % (self.ids[a]["name"], self.ids[b]["name"]))

    def test_pink_is_a_lighter_red_magenta_not_red(self):
        red, pink = self.screen[1], self.screen[7]
        self.assertGreater(BC.luminance(pink), BC.luminance(red))
        h, _l, _s = colorsys.rgb_to_hls(*(c / BC.CHANNEL_MAX for c in pink))
        self.assertGreater(h * BC.HUE_TURN, HUE_MAGENTA)               # between magenta and red
        self.assertLess(h * BC.HUE_TURN, BC.HUE_TURN)

    def test_the_rainbow_cables_run_round_the_wheel_in_order(self):
        hues = [self.ids[n]["hue"] for n in range(1, 7)]
        self.assertEqual(hues, sorted(hues))
        self.assertEqual(len(set(hues)), 6)

    def test_the_page_colours_are_these_colours(self):
        from . import align
        for n in BELL_NUMBERS:
            self.assertEqual(bell_map.colours()[0][n], BC.screen_hex(self.ids[n]))
        for midi, entry in align.note_table().items():
            self.assertEqual(entry["colour"], bell_map.colours()[0][entry["bell"]], midi)


class PrintColourTests(SimpleTestCase):
    def setUp(self):
        self.ids = _identities()
        self.screen = {n: BC.screen_rgb(i) for n, i in self.ids.items()}
        self.print = {n: BC.print_rgb(i) for n, i in self.ids.items()}

    def test_every_notehead_can_be_seen_on_white_paper(self):
        for n in BELL_NUMBERS:
            self.assertGreaterEqual(BC.contrast_with_white(self.print[n]), BC.PRINT_MIN_CONTRAST,
                                    self.ids[n]["name"])

    def test_a_colour_that_is_already_dark_enough_is_left_alone(self):
        for n in BELL_NUMBERS:
            if BC.contrast_with_white(self.screen[n]) >= BC.PRINT_MIN_CONTRAST:
                self.assertEqual(self.print[n], self.screen[n], self.ids[n]["name"])

    def test_yellow_and_grey_are_darkened_and_keep_their_look(self):
        for n in BELL_NUMBERS:
            self.assertLessEqual(BC.luminance(self.print[n]), BC.luminance(self.screen[n]))
        yellow, grey = self.ids[3]["name"], self.ids[8]["name"]
        self.assertEqual((yellow, grey), ("yellow", "grey"))
        self.assertLess(BC.luminance(self.print[3]), BC.luminance(self.screen[3]))
        self.assertLess(BC.luminance(self.print[8]), BC.luminance(self.screen[8]))
        self.assertEqual(len(set(self.print[8])), 1)                  # still grey
        h_screen = colorsys.rgb_to_hls(*(c / 255 for c in self.screen[3]))[0] * BC.HUE_TURN
        h_print = colorsys.rgb_to_hls(*(c / 255 for c in self.print[3]))[0] * BC.HUE_TURN
        self.assertLess(abs(h_screen - h_print), HUE_TOLERANCE)       # still yellow, not olive green

    def test_darkening_keeps_every_hue(self):
        for n in BELL_NUMBERS:
            if self.ids[n]["sat"] == 0:
                continue
            hs = colorsys.rgb_to_hls(*(c / 255 for c in self.screen[n]))[0] * BC.HUE_TURN
            hp = colorsys.rgb_to_hls(*(c / 255 for c in self.print[n]))[0] * BC.HUE_TURN
            self.assertLess(abs(hs - hp), HUE_TOLERANCE, self.ids[n]["name"])

    def test_every_bell_differs_from_every_other_on_paper(self):
        for a, b in itertools.combinations(BELL_NUMBERS, 2):
            self.assertGreaterEqual(_distance(self.print[a], self.print[b]), MIN_DELTA_E,
                                    "%s and %s" % (self.ids[a]["name"], self.ids[b]["name"]))

    def test_print_colours_are_the_maps(self):
        for n in BELL_NUMBERS:
            self.assertEqual(bell_map.print_colours()[0][n], BC.rgb_hex(self.print[n]))


class LedColourTests(SimpleTestCase):
    def setUp(self):
        self.ids = _identities()
        self.led = {n: BC.led_rgb(i) for n, i in self.ids.items()}

    def test_values_are_small_whole_numbers_within_the_peak(self):
        for n in BELL_NUMBERS:
            self.assertEqual(len(self.led[n]), 3)
            for c in self.led[n]:
                self.assertIsInstance(c, int)
                self.assertTrue(0 <= c <= BC.LED_PEAK, (self.ids[n]["name"], c))

    def test_a_full_colour_reaches_the_peak_and_grey_is_dimmer_and_equal(self):
        for n in BELL_NUMBERS:
            name = self.ids[n]["name"]
            if name == "grey":
                self.assertEqual(len(set(self.led[n])), 1, name)
                self.assertLess(max(self.led[n]), BC.LED_PEAK, name)    # not the panel's bright white
                self.assertGreater(max(self.led[n]), 0, name)
            else:
                self.assertEqual(max(self.led[n]), BC.LED_PEAK, name)

    def test_every_bell_differs_from_every_other_on_the_leds(self):
        for a, b in itertools.combinations(BELL_NUMBERS, 2):
            self.assertGreaterEqual(_distance(_led_as_seen(self.led[a]), _led_as_seen(self.led[b])), MIN_DELTA_E,
                                    "%s and %s" % (self.ids[a]["name"], self.ids[b]["name"]))

    def test_gamma_makes_a_half_bright_channel_dimmer_than_half(self):
        half_green = {"hue": 120, "sat": 100, "light": BC.LIGHT_FULL / 2}   # the green channel is 50 %
        self.assertLess(BC.led_rgb(half_green)[1], BC.LED_PEAK / 2)

    def test_the_peak_is_a_parameter(self):
        self.assertEqual(max(BC.led_rgb(self.ids[1], peak=10)), 10)
        self.assertEqual(BC.led_rgb(self.ids[1], peak=0), (0, 0, 0))

    def test_the_led_colours_are_the_maps(self):
        for n in BELL_NUMBERS:
            self.assertEqual(bell_map.led_colours()[0][n], self.led[n])


@unittest.skipUnless(shutil.which("node"), "node is not installed here")
class BrowserRuleTests(SimpleTestCase):
    """The page's JavaScript rule and the Python rule give the same colours."""

    def test_the_browser_draws_the_colours_python_works_out(self):
        out = subprocess.run(["node", "-e", NODE_SHOW, str(BELL_BAND_JS)], capture_output=True,
                             text=True, timeout=NODE_TIMEOUT_S, check=True).stdout
        page = json.loads(out)
        self.assertEqual({int(n): i for n, i in page["id"].items()}, _identities())
        self.assertEqual({int(n): c for n, c in page["col"].items()}, bell_map.colours()[0])
        self.assertEqual({int(n): c for n, c in page["col"].items()},
                         {n: BC.screen_hex(i) for n, i in BC.IDENTITY_FALLBACK.items()})

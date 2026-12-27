"""The home page's Zynthian sound control: a rotary volume knob in the middle of the full
250 x 250 bell display, whose centre (a loudspeaker icon, with a red slash when muted) is the
Mute / Unmute button.  The separate volume fader and the bell pad clicks are gone."""

import os
import re
import tempfile
from pathlib import Path
from unittest import mock

from django.test import TestCase
from django.urls import reverse

from events import constants as EC

JS = Path(__file__).resolve().parent / "static" / "js"


class HomeSoundTests(TestCase):
    def setUp(self):
        # Isolate from any live /run/sandbells-ingest/serial_status.json on a Pi.
        p = mock.patch.dict(os.environ, {
            EC.SERIAL_STATUS_ENV: os.path.join(tempfile.gettempdir(), "no-such-serial-status-home-sound.json"),
            EC.SOUND_STATE_ENV: os.path.join(tempfile.gettempdir(), "no-such-sound-state-home-sound.json"),
        })
        p.start()
        self.addCleanup(p.stop)
        self.body = self.client.get("/").content.decode("utf-8")

    def test_the_separate_volume_fader_is_gone(self):
        for gone in ("home-vol-range", 'class="home-vol"', "home-vol-pct", "slider-vertical", 'type="range"'):
            self.assertNotIn(gone, self.body, gone)

    def test_the_bell_display_is_back_to_its_full_250px_size(self):
        b = self.body
        self.assertIn('id="bell-sound"', b)
        self.assertIn('data-url="%s"' % reverse("chime_bells_sound"), b)
        display_html = b.split('id="bell-display"')[1].split('id="home-sound-state"')[0]
        self.assertIn('id="bell-circle"', display_html)
        self.assertIn('id="home-knob"', display_html)
        self.assertNotIn("bell-ring-wrap", b)
        disp_css = b.split(".bell-display {")[1].split("}")[0]
        self.assertIn("width: 250px", disp_css)
        self.assertIn("height: 250px", disp_css)
        self.assertNotIn("padding", disp_css)
        circle_css = b.split("#bell-circle {")[1].split("}")[0]
        for rule in ("width: 250px", "height: 250px", "min-width: 250px", "min-height: 250px"):
            self.assertIn(rule, circle_css)

    def test_the_home_bell_pads_have_no_click_action_and_do_not_look_clickable(self):
        kiosk = (JS / "kiosk_bells.js").read_text()
        self.assertNotIn("onPadClick", kiosk)
        self.assertIn("BellBand.draw(el, {", kiosk)
        band = (JS / "bell_band.js").read_text()
        # the pointer cursor is only set for pads that have a click action (bell_band.html keeps its own)
        self.assertRegex(band, r'if \(opts\.onPadClick\) \{\s*g\.style\.cursor = "pointer";')
        self.assertEqual(band.count('g.style.cursor = "pointer"'), 1)

    def test_the_rotary_knob_has_a_pointer_ticks_and_a_hover_colour(self):
        b = self.body
        knob = b.split('id="home-knob"')[1].split("</button>")[0]
        self.assertIn('role="slider"', knob.split(">")[0])
        self.assertIn('tabindex="0"', knob.split(">")[0])
        self.assertIn('id="home-knob-pointer"', knob)
        self.assertIn('class="knob-pointer"', knob)
        self.assertIn('class="knob-track"', knob)
        self.assertGreaterEqual(knob.count('class="knob-tick"'), 11)
        self.assertIn('fill="#ffffff"', knob.split('class="knob-face"')[1].split("/>")[0])
        css = b.split(".home-knob {")[1].split("}")[0]
        for rule in ("position: absolute", "left: 50%", "top: 50%", "width: 100px", "height: 100px",
                     "border-radius: 50%"):
            self.assertIn(rule, css)
        self.assertIn(".home-knob .knob-pointer { fill: #263238; }", b)
        hover = b.split(".home-knob:hover .knob-pointer,")[1].split("}")[0]
        self.assertIn("fill: #1a73e8", hover)
        svg_css = b.split(".home-knob .home-knob-svg {")[1].split("}")[0]
        self.assertIn("border: none", svg_css)                      # style.css borders every svg
        # the old clapper highlight dot is gone
        self.assertNotIn(".home-mute::before", b)
        self.assertNotIn(".home-mute::after", b)

    def test_the_centre_is_the_mute_target_with_a_red_slash_on_white_when_muted(self):
        b = self.body
        knob = b.split('id="home-knob"')[1].split("</button>")[0]
        self.assertIn('id="home-mute"', knob)
        self.assertIn('class="knob-centre"', knob)
        self.assertIn('<path d="M6 24h12L34 10v44L18 40H6z"', knob)          # speaker cone
        slash = knob.split('class="knob-slash"')[1].split("/>")[0]
        self.assertIn('d="M8 8l48 48"', slash)
        self.assertIn('stroke="#d32f2f"', slash)                            # bold red slash
        self.assertIn(".home-knob .knob-slash { display: none; }", b)
        self.assertIn(".home-knob.is-muted .knob-slash { display: block; }", b)
        # white in both states: no dark red / brown fill on mute
        self.assertNotIn("#5a1f1f", b)
        self.assertNotIn("is-muted {\n      background", b)
        self.assertNotIn(">Mute</button>", b)

    def test_the_home_page_sets_the_csrf_cookie_for_the_sound_post(self):
        r = self.client.get("/")
        self.assertIn("csrftoken", r.cookies)
        self.assertIn('id="home-sound-csrf"', self.body)

    def test_the_script_posts_to_the_sound_endpoint(self):
        js = (JS / "home_sound.js").read_text()
        self.assertIn("post({ mute: muted })", js)
        self.assertIn("post({ percent: percent, mute: muted })", js)
        self.assertIn('x.open("GET", url, true)', js)
        self.assertIn("POLL_MS = 5000", js)
        for ev in ("pointerdown", "pointermove", "pointerup", "wheel", "keydown"):
            self.assertIn('"%s"' % ev, js, ev)
        self.assertNotIn("home-vol-range", js)
        self.assertIn('getElementById("home-knob")', js)


class HomeSoundMutedTests(TestCase):
    def test_muted_pico_state_renders_the_knob_muted(self):
        state = {"available": True, "stale": False, "age_s": 1.0, "volume": 100,
                 "mute": True, "percent": 79, "reason": None}
        with mock.patch.dict(os.environ, {
                EC.SERIAL_STATUS_ENV: os.path.join(tempfile.gettempdir(), "no-such-serial-status-home-sound.json"),
                EC.SOUND_STATE_ENV: os.path.join(tempfile.gettempdir(), "no-such-sound-state-home-sound.json")}):
            with mock.patch("bells.midi_vol.pico_state", return_value=state):
                body = self.client.get("/").content.decode("utf-8")
        knob = body.split('id="home-knob"')[1].split(">")[0]
        self.assertIn("is-muted", knob)
        button = body.split('id="home-mute"')[1].split(">")[0]
        self.assertIn('aria-pressed="true"', button)
        self.assertIn('aria-label="Unmute sound"', button)
        self.assertIn('data-percent="79"', body)
        self.assertTrue(re.search(r'aria-valuenow="79"', body))

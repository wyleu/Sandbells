"""The home page's Zynthian sound controls: a vertical volume slider to the right of the bell
display, as tall as it, and a Mute / Unmute button in the middle of the bell display."""

import os
import tempfile
from unittest import mock

from django.test import TestCase
from django.urls import reverse

from events import constants as EC


class HomeSoundTests(TestCase):
    def setUp(self):
        # Isolate from any live /run/sandbells-ingest/serial_status.json on a Pi.
        p = mock.patch.dict(os.environ, {
            EC.SERIAL_STATUS_ENV: os.path.join(tempfile.gettempdir(), "no-such-serial-status-home-sound.json"),
        })
        p.start()
        self.addCleanup(p.stop)
        self.body = self.client.get("/").content.decode("utf-8")

    def test_home_page_has_the_sound_controls_inside_the_250px_bell_display(self):
        b = self.body
        self.assertIn('id="bell-sound"', b)
        self.assertIn('data-url="%s"' % reverse("chime_bells_sound"), b)
        self.assertIn('id="bell-display"', b)
        # .home-vol lives inside #bell-display (before #home-sound-state), all within 250 px
        display_html = b.split('id="bell-display"')[1].split('id="home-sound-state"')[0]
        self.assertIn('class="bell-ring-wrap"', display_html)
        self.assertIn('id="bell-circle"', display_html)
        self.assertIn('id="home-mute"', display_html)
        self.assertIn('class="home-vol"', display_html)
        self.assertIn('id="home-vol-range"', display_html)
        self.assertLess(display_html.index('id="bell-circle"'), display_html.index('id="home-mute"'))
        self.assertLess(display_html.index('id="home-mute"'), display_html.index('class="home-vol"'))
        self.assertIn("js/home_sound.js", b)
        # total width stays within the 250 px #west column
        disp_css = b.split(".bell-display {")[1].split("}")[0]
        self.assertIn("width: 250px", disp_css)
        self.assertIn("height: 250px", disp_css)
        self.assertIn("box-sizing: border-box", disp_css)
        ring_css = b.split(".bell-ring-wrap {")[1].split("}")[0]
        self.assertIn("width: 194px", ring_css)
        vol_css = b.split(".home-vol {")[1].split("}")[0]
        self.assertIn("width: 46px", vol_css)

    def test_the_volume_slider_is_vertical(self):
        self.assertIn('id="home-vol-range" type="range" min="0" max="100" step="1"', self.body)
        self.assertIn('orient="vertical"', self.body)
        self.assertIn("writing-mode: vertical-lr", self.body)
        self.assertIn(".home-vol {\n      display: flex;\n      flex-direction: column;", self.body)
        self.assertIn("height: 100%;\n      width: 46px;", self.body)

    def test_the_mute_button_is_centred_on_the_bell_display_with_the_bell_highlight(self):
        self.assertIn('aria-pressed="false"', self.body)
        self.assertIn('aria-label="Mute sound"', self.body)
        self.assertIn('title="Mute sound"', self.body)
        # a loudspeaker icon, not the word Mute / Unmute
        self.assertNotIn(">Mute</button>", self.body)
        self.assertNotIn(">Unmute</button>", self.body)
        button = self.body.split('id="home-mute"')[1].split("</button>")[0]
        self.assertNotIn("Mute<", button)
        self.assertEqual(button.count("<svg"), 2)
        on = button.split('class="home-mute-icon icon-sound-on"')[1].split("</svg>")[0]
        off = button.split('class="home-mute-icon icon-sound-off"')[1].split("</svg>")[0]
        self.assertIn('<path d="M6 24h12L34 10v44L18 40H6z"', on)          # speaker cone
        self.assertNotIn('d="M8 8l48 48"', on)
        self.assertIn('<path d="M6 24h12L34 10v44L18 40H6z"', off)
        self.assertIn('d="M8 8l48 48"', off)                               # the slash when muted
        self.assertIn(".home-mute .icon-sound-off { display: none; }", self.body)
        self.assertIn(".home-mute.is-muted .icon-sound-on { display: none; }", self.body)
        self.assertIn(".home-mute.is-muted .icon-sound-off { display: block; }", self.body)
        css = self.body.split(".home-mute {")[1].split("}")[0]
        for rule in ("position: absolute", "left: 50%", "top: 50%", "border-radius: 50%", "border: 3px solid #5a5a5a"):
            self.assertIn(rule, css)
        dot = self.body.split(".home-mute::before {")[1].split("}")[0]
        self.assertIn("background: #ffffff", dot)                          # bell_band.js bell-highlight fill
        self.assertIn("border-radius: 50%", dot)

    def test_the_home_page_sets_the_csrf_cookie_for_the_sound_post(self):
        r = self.client.get("/")
        self.assertIn("csrftoken", r.cookies)
        self.assertIn('id="home-sound-csrf"', self.body)

    def test_the_script_posts_to_the_sound_endpoint(self):
        from pathlib import Path
        js = (Path(__file__).resolve().parent / "static" / "js" / "home_sound.js").read_text()
        self.assertIn('post({ mute: muted })', js)
        self.assertNotIn("btn.textContent", js)                           # the icon stays; no word is written
        self.assertIn('muted ? "Unmute sound" : "Mute sound"', js)
        self.assertIn("post({ percent: parseInt(range.value, 10) })", js)
        self.assertIn('x.open("GET", url, true)', js)


class HomeSoundMutedTests(TestCase):
    def test_muted_pico_state_renders_the_slashed_icon_and_unmute_label(self):
        from unittest import mock
        state = {"available": True, "stale": False, "age_s": 1.0, "volume": 100,
                 "mute": True, "percent": 79, "reason": None}
        with mock.patch("bells.midi_vol.pico_state", return_value=state):
            body = self.client.get("/").content.decode("utf-8")
        button = body.split('id="home-mute"')[1].split("</button>")[0]
        self.assertIn("is-muted", button.split(">")[0])
        self.assertIn('aria-pressed="true"', button)
        self.assertIn('aria-label="Unmute sound"', button)
        self.assertIn('title="Unmute sound"', button)

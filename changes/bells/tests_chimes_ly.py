"""Sandchime: the SANDCHIME-LY marker, earlier .ly versions and reverting,
and tools/chimes/ly2chime's reading of a .ly (no LilyPond needed, except the
tests marked needs_lilypond, which are skipped where it is not installed)."""

import importlib.machinery
import importlib.util
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from django.contrib.auth.models import User
from django.core.management import call_command, CommandError
from django.test import TestCase
from django.urls import reverse

from bells import chime_marker
from bells import chimes as chime_files
from bells.models import ChimeLyVersion, ChimeTune
from bells.tests_chimes import ChimesRootMixin
from bells.tests_chimes_play import add_ly, make_bundle, needs_poppler

TOOLS = Path(__file__).resolve().parents[2] / "tools" / "chimes"
LY2CHIME = TOOLS / "ly2chime"
HAVE_LILYPOND = bool(shutil.which("lilypond"))
needs_lilypond = unittest.skipUnless(HAVE_LILYPOND, "LilyPond is not installed here")
OURS = chime_marker.stamp('\\version "2.24.0"\nmelody = { f\'\' }\n', "tools/chimes/ly2chime",
                          1, "x.ly", "0" * 64, "2026-11-24 16:00 GMT")
FOREIGN = '\\version "2.24.0"\n{ f\'\' }\n'
ADMIN_PW = "pw-for-tests-only"


def load_ly2chime():
    loader = importlib.machinery.SourceFileLoader("ly2chime_under_test", str(LY2CHIME))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class MarkerTests(unittest.TestCase):
    def test_ours_is_recognised(self):
        found = chime_marker.read_marker(OURS)
        self.assertTrue(found["ours"])
        self.assertEqual(found["version"], chime_marker.MARKER_VERSION)
        self.assertEqual(found["tool_version"], 1)
        self.assertIn("made by Sandchime", chime_marker.describe(found))

    def test_foreign_is_not(self):
        found = chime_marker.read_marker(FOREIGN)
        self.assertFalse(found["ours"])
        self.assertIn("foreign", chime_marker.describe(found))

    def test_marker_far_down_does_not_count(self):
        text = "\n" * chime_marker.MARKER_SCAN_LINES + "% SANDCHIME-LY v1\n"
        self.assertFalse(chime_marker.read_marker(text)["ours"])

    def test_untouched_until_edited(self):
        self.assertTrue(chime_marker.untouched(OURS))
        self.assertFalse(chime_marker.untouched(OURS + "% my edit\n"))
        self.assertFalse(chime_marker.untouched(FOREIGN))

    def test_body_of_drops_only_the_marker(self):
        self.assertEqual(chime_marker.body_of(OURS), '\\version "2.24.0"\nmelody = { f\'\' }\n')

    def test_tune_json_keys(self):
        self.assertEqual(chime_marker.marker_json(chime_marker.read_marker(OURS))
                         ["sandchime_marker"], True)
        self.assertEqual(chime_marker.marker_json(chime_marker.read_marker(FOREIGN)),
                         {"sandchime_marker": False, "sandchime_marker_version": None,
                          "sandchime_tool": "", "sandchime_tool_version": None})


class Ly2chimeReadingTests(unittest.TestCase):
    """How ly2chime splits a file: what it keeps and what it leaves out."""

    @classmethod
    def setUpClass(cls):
        cls.l2c = load_ly2chime()

    def tune(self, text, music=None):
        return self.l2c.Tune(text, "t.ly", music)

    def test_minimal_variable(self):
        t = self.tune('\\version "2.24.1"\n\\language "english"\n'
                      '\\header { title = "Little Donkey" }\n'
                      "melody = { a'8 a' c''2 a'4 | }\n")
        self.assertEqual(t.music_name, "melody")
        self.assertEqual(t.title, "Little Donkey")
        self.assertEqual(t.version, (2, 24, 1))
        self.assertEqual(t.dropped, [])
        self.assertEqual(t.check_text.count("\n"), 4)

    def test_bare_music_becomes_melody(self):
        t = self.tune("\\relative c'' { a4 c a c }\n")
        self.assertEqual(t.music_name, "melody")
        self.assertIn("melody = \\relative", t.music_text)
        self.assertIn("melody = \\relative", t.check_text)

    def test_decorated_file_is_stripped_keeping_line_numbers(self):
        text = ('\\version "2.24.1"\n#(set-global-staff-size 48)\n'
                '\\include "bell-colours.ily"\n\\paper { page-count = 1 }\n'
                "voiceooh = \\relative c'' {\n  \\override NoteHead.color = #color-notehead\n"
                "  f4 f f f\n}\n"
                '\\score { << \\voiceooh \\new Lyrics \\lyricsto "" { "1" } >> \\layout { } }\n'
                "\\score { \\voiceooh \\midi { \\tempo 4=84 } }\n")
        t = self.tune(text)
        self.assertEqual(t.music_name, "voiceooh")
        self.assertEqual(t.midi_tempo, 84)
        self.assertEqual(len(t.dropped), 6)
        self.assertNotIn("color-notehead", t.music_text)
        self.assertEqual(t.check_text.count("\n"), text.count("\n"))
        self.assertEqual(t.check_text.splitlines()[6], "  f4 f f f")
        self.assertNotIn("\\score", t.check_text)

    def test_commented_out_music_in_the_score_is_not_picked(self):
        t = self.tune("bells = { f'4 }\nvoice = { a'4 }\n"
                      "\\score {\n% \\bells\n\\voice\n}\n")
        self.assertEqual(t.music_name, "voice")

    def test_several_tunes_need_music_option(self):
        text = "one = { f'4 }\ntwo = { a'4 }\n"
        with self.assertRaises(self.l2c.LyShapeError):
            self.tune(text)
        self.assertEqual(self.tune(text, music="two").music_name, "two")

    def test_unbalanced_braces_are_reported_with_a_line(self):
        with self.assertRaisesRegex(self.l2c.LyShapeError, "line 3"):
            self.tune("melody = {\n  a'4\n  } } b'4\n")

    def test_header_keeps_other_fields_and_sets_tagline(self):
        t = self.tune('\\header { title = "Old" composer = "Trad" tagline = ##f }\n'
                      "melody = { f'4 }\n")
        h = t.header("New")
        self.assertIn('title = "New"', h)
        self.assertIn('composer = "Trad"', h)
        self.assertIn('tagline = "Sandbells"', h)
        self.assertNotIn("##f", h)

    def test_sheet_has_house_layout_and_numbers(self):
        t = self.tune("melody = { f'4 }\n")
        body = self.l2c.sheet_body(t, "T", 70, "2.24.0")
        for want in ('\\include "bell-colours.ily"', "#(set-global-staff-size 48)",
                     '#(set-paper-size "a4landscape")', "page-count = 1",
                     "ragged-last-bottom = ##t", "ragged-bottom = ##t",
                     '\\lyricsto "bells" { \\bellNumbers \\bellTune }',
                     "\\tempo 4=70", "\\override NoteHead.color = #color-notehead",
                     '\\clef "treble_8"'):
            self.assertIn(want, body)
        self.assertNotIn(r"\transpose", body)   # f' is already F4, no fold



class BellColoursIlyTests(TestCase):
    """The committed ily must colour sounding F4 as bell 1, not bell 8.

    The old F5-F4 pitch table, after \\transpose c c,, painted only the
    top-line F (sounding F4, bell 1) and used bell 8's dark red; every
    other head stayed black.
    """

    def test_ily_uses_tower_midi_not_the_old_f5_pitch_map(self):
        import re
        from bells import bell_map
        ily = (TOOLS / "bell-colours.ily").read_text()
        self.assertNotIn("bell 1 F5", ily)
        self.assertNotIn("bell 8 F4", ily)
        # MIDI lookup: each tower note's (cons note rgb) is that bell's print colour, by procedure.
        prints = bell_map.print_colours()[0]
        names = bell_map.cable_names()
        for number, midi, name in bell_map.BELLS:
            r, g, b = (int(prints[number][i:i + 2], 16) for i in (1, 3, 5))
            self.assertIn(
                "(cons %d (rgb-color (/ %d 255) (/ %d 255) (/ %d 255))) ; bell %d %s %s %s"
                % (midi, r, g, b, number, name, names[number], prints[number]), ily)
        self.assertEqual(len(re.findall(r"\(cons \d+ \(rgb-color", ily)), 8)
        self.assertIn("sandchime-color-by-midi", ily)
        self.assertIn("assv (sandchime-midi-of pitch)", ily)
        # The old map looked up ly:make-pitch with equal?; that is the bug.
        self.assertNotIn("ly:make-pitch", ily)
        self.assertNotIn("color-mapping", ily)

    def test_the_noteheads_are_print_colours_not_the_screen_colours(self):
        from bells import bell_colour, bell_map
        ily = (TOOLS / "bell-colours.ily").read_text()
        for number, identity in bell_map.identities()[0].items():
            rgb = bell_colour.print_rgb(identity)
            self.assertGreaterEqual(bell_colour.contrast_with_white(rgb), bell_colour.PRINT_MIN_CONTRAST)
            self.assertIn(bell_colour.rgb_hex(rgb), ily)

    def test_little_donkey_takes_its_colours_from_the_include(self):
        text = (TOOLS / "tunes" / "ly" / "little-donkey.ly").read_text()
        self.assertIn('\\include "bell-colours.ily"', text)
        self.assertNotIn("rgb-color", text)
        self.assertNotIn("ly:make-pitch", text)
        self.assertIn('\\clef "treble_8"', text)      # sounds in the tower range, F4 .. F3

    def test_committed_ily_matches_the_generator(self):
        zss = load_ly2chime().zss2ly
        self.assertEqual(
            (TOOLS / "bell-colours.ily").read_text(),
            zss.bell_colours_ily_text(),
        )


TEMPO_MUSIC = ('\\version "2.24.0"\n\\language "english"\n'
               "melody = {\n  \\tempo 4 = 90\n  a'4 c'' a' c'' |\n"
               '  \\tempo "Slower" 4 = 60\n  f\'\'1 |\n}\n')


class Ly2chimeTempoTests(unittest.TestCase):
    """--tempo wins everywhere; without it the file's own tempo is kept."""

    @classmethod
    def setUpClass(cls):
        cls.l2c = load_ly2chime()

    def test_tempo_option_replaces_the_music_tempo(self):
        t = self.l2c.Tune(TEMPO_MUSIC, "t.ly")
        replaced = t.set_tempo(70)
        self.assertEqual(replaced, ["4 = 90", "4 = 60"])
        body = self.l2c.sheet_body(t, "T", 70, "2.24.0")
        self.assertNotIn("= 90", body)
        self.assertNotIn("= 60", body)
        self.assertIn("\\tempo 4 = 70", body)
        self.assertIn('\\tempo "Slower" 4 = 70', body)
        self.assertIn("\\tempo 4=70", body)                   # the \midi block

    def test_without_tempo_option_the_file_tempo_is_kept(self):
        t = self.l2c.Tune(TEMPO_MUSIC, "t.ly")
        self.assertEqual(t.midi_tempo, 90)
        body = self.l2c.sheet_body(t, "T", t.midi_tempo, "2.24.0")
        self.assertIn("\\tempo 4 = 90", body)
        self.assertIn("\\tempo 4=90", body)

    def test_midi_block_tempo_comes_before_the_music_tempo(self):
        t = self.l2c.Tune(TEMPO_MUSIC + "\\score { \\melody \\midi { \\tempo 4=84 } }\n", "t.ly")
        self.assertEqual(t.midi_tempo, 84)

    def test_text_only_tempo_is_left_alone(self):
        t = self.l2c.Tune('melody = { \\tempo "Andante" f\'4 }\n', "t.ly")
        self.assertEqual(t.set_tempo(70), [])
        self.assertIn('\\tempo "Andante" f', t.music_text)


@needs_lilypond
@needs_poppler
class Ly2chimeTempoBuildTests(unittest.TestCase):
    """A real build: chime-build's bpm follows --tempo, else the file."""

    def build(self, *extra):
        with tempfile.TemporaryDirectory() as tmp:
            ly = Path(tmp) / "tempo-test.ly"
            ly.write_text(TEMPO_MUSIC)
            done = subprocess.run(
                [sys.executable, str(LY2CHIME), str(ly), "--ly-out", str(Path(tmp) / "sheet.ly"),
                 "-o", str(Path(tmp) / "out"), "--title", "Tempo Test", *extra],
                capture_output=True, text=True)
        return done.returncode, done.stdout + done.stderr

    def test_tempo_option_wins(self):
        code, out = self.build("--tempo", "70")
        self.assertEqual(code, 0, out)
        self.assertIn("at 70 bpm", out)

    def test_file_tempo_without_option(self):
        code, out = self.build()
        self.assertEqual(code, 0, out)
        self.assertIn("at 90 bpm", out)


@needs_lilypond
class Ly2chimeCheckTests(unittest.TestCase):
    """ly2chime --check-only with LilyPond (skipped where it is not installed)."""

    def run_check(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            ly = Path(tmp) / "t.ly"
            ly.write_text(text)
            done = subprocess.run([sys.executable, str(LY2CHIME), str(ly), "--check-only"],
                                  capture_output=True, text=True)
        return done.returncode, done.stdout + done.stderr

    def test_good(self):
        code, out = self.run_check('\\version "2.24.0"\n\\language "english"\n'
                                   "melody = { a'4 bf' c'' <f' f''> }\n")
        self.assertEqual(code, 0, out)
        self.assertIn("folded -12 semitones", out)
        self.assertIn("all notes are on the 8 bells", out)

    def test_syntax_error(self):
        code, out = self.run_check('\\version "2.24.0"\nmelody = {\n a\'4 } c\'\'4\n}\n')
        self.assertEqual(code, 1, out)
        self.assertIn("line 3", out)

    def test_off_bell(self):
        code, out = self.run_check('\\version "2.24.0"\n\\language "english"\n'
                                   "melody = {\n a'4 b'4 }\n")
        self.assertEqual(code, 2, out)
        self.assertIn("line 4", out)
        self.assertIn("B3", out)          # folded with the A down an octave
        self.assertIn("advice:", out)
        self.assertIn("grey cross", out)


class LyHistoryTestsBase(ChimesRootMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix="chime-ly-history-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.folder = make_bundle(self.tmp / "b")

    def load(self, text):
        add_ly(self.folder, text=text)
        out = io.StringIO()
        call_command("chime_load", str(self.folder), stdout=out)
        return out.getvalue()

    def admin_login(self):
        User.objects.create_superuser("admin", "a@example.invalid", ADMIN_PW)
        self.client.login(username="admin", password=ADMIN_PW)


@needs_poppler
class LyMarkerLoadTests(LyHistoryTestsBase):
    def test_load_says_sandchime(self):
        out = self.load(OURS)
        self.assertIn("made by Sandchime", out)
        self.assertNotIn("not made by Sandchime", out)
        self.assertTrue(ChimeTune.objects.get().ly_marker()["ours"])

    def test_load_says_foreign_but_loads(self):
        out = self.load(FOREIGN)
        self.assertIn("NOTE: this tune's .ly was not made by Sandchime", out)
        t = ChimeTune.objects.get()
        self.assertTrue(t.ly)
        self.assertFalse(t.ly_marker()["ours"])

    def test_admin_shows_made_by(self):
        self.load(FOREIGN)
        self.admin_login()
        t = ChimeTune.objects.get()
        r = self.client.get(reverse("admin:bells_chimetune_change", args=[t.pk]))
        self.assertContains(r, "Not made by Sandchime")
        self.load(OURS)
        r = self.client.get(reverse("admin:bells_chimetune_change", args=[t.pk]))
        self.assertContains(r, "made by Sandchime")


@needs_poppler
class LyHistoryTests(LyHistoryTestsBase):
    def test_same_ly_again_keeps_no_version(self):
        self.load(FOREIGN)
        self.load(FOREIGN)
        self.assertEqual(ChimeLyVersion.objects.count(), 0)

    def test_changed_ly_keeps_the_old_one(self):
        self.load(FOREIGN)
        out = self.load(OURS)
        self.assertIn("kept as an earlier version", out)
        t = ChimeTune.objects.get()
        v = t.ly_versions.get()
        self.assertEqual(v.sha256, chime_marker.text_sha256(FOREIGN))
        with v.file.open("rb") as f:
            self.assertEqual(f.read().decode(), FOREIGN)
        self.assertTrue(v.file.name.startswith("%s/%d/" % (chime_files.LY_HISTORY_DIR, t.pk)))
        self.assertEqual(Path(t.ly.path).read_text(), OURS)
        self.assertFalse(t.ly_out_of_date())
        self.assertEqual(t.ly_files(), ["source.ly", "bell-colours.ily"])

    def test_revert_command_puts_it_back_and_keeps_the_replaced_one(self):
        self.load(FOREIGN)
        self.load(OURS)
        t = ChimeTune.objects.get()
        old = t.ly_versions.get()
        listing = io.StringIO()
        call_command("chime_ly_revert", t.slug, stdout=listing)
        self.assertIn(str(old.pk), listing.getvalue())
        out = io.StringIO()
        call_command("chime_ly_revert", t.slug, str(old.pk), stdout=out)
        self.assertIn("current .ly again", out.getvalue())
        self.assertIn("raspberrypi", out.getvalue())
        t.refresh_from_db()
        self.assertEqual(Path(t.ly.path).read_text(), FOREIGN)
        self.assertEqual(t.ly_sha256, chime_marker.text_sha256(FOREIGN))
        self.assertTrue(t.ly_out_of_date())
        self.assertEqual(t.ly_versions.count(), 2)
        newest = t.ly_versions.first()
        with newest.file.open("rb") as f:
            self.assertEqual(f.read().decode(), OURS)
        again = io.StringIO()
        call_command("chime_ly_revert", t.slug, str(old.pk), stdout=again)
        self.assertIn("already the current", again.getvalue())
        self.assertEqual(t.ly_versions.count(), 2)

    def test_revert_command_errors(self):
        self.load(FOREIGN)
        with self.assertRaisesRegex(CommandError, "no tune"):
            call_command("chime_ly_revert", "nope", stdout=io.StringIO())
        with self.assertRaisesRegex(CommandError, "no earlier version"):
            call_command("chime_ly_revert", ChimeTune.objects.get().slug, "999",
                         stdout=io.StringIO())

    def test_admin_lists_downloads_and_reverts(self):
        self.load(FOREIGN)
        self.load(OURS)
        t = ChimeTune.objects.get()
        v = t.ly_versions.get()
        dl = reverse("chime_ly_version", args=[t.slug, v.pk])
        revert = reverse("admin:bells_chimetune_ly_revert", args=[t.pk, v.pk])
        self.assertEqual(self.client.get(dl).status_code, 302)          # staff only
        self.admin_login()
        r = self.client.get(reverse("admin:bells_chimetune_change", args=[t.pk]))
        self.assertContains(r, "Revert to this version")
        self.assertContains(r, dl)
        self.assertContains(r, revert)
        r = self.client.get(dl)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(b"".join(r.streaming_content).decode(), FOREIGN)
        self.assertEqual(self.client.get(revert).status_code, 405)      # POST only
        r = self.client.post(revert, follow=True)
        self.assertContains(r, "is the current .ly again")
        self.assertContains(r, "Rebuild this tune")
        t.refresh_from_db()
        self.assertEqual(Path(t.ly.path).read_text(), FOREIGN)
        self.assertEqual(t.ly_versions.count(), 2)

    def test_admin_revert_needs_staff(self):
        self.load(FOREIGN)
        self.load(OURS)
        t = ChimeTune.objects.get()
        v = t.ly_versions.get()
        r = self.client.post(reverse("admin:bells_chimetune_ly_revert", args=[t.pk, v.pk]))
        self.assertEqual(r.status_code, 302)                            # to the login
        t.refresh_from_db()
        self.assertEqual(Path(t.ly.path).read_text(), OURS)

    def test_reload_after_revert_is_up_to_date_again(self):
        self.load(FOREIGN)
        self.load(OURS)
        t = ChimeTune.objects.get()
        t.revert_ly(t.ly_versions.get())
        self.load(FOREIGN)
        t.refresh_from_db()
        self.assertFalse(t.ly_out_of_date())

    def test_deleting_the_tune_removes_its_history(self):
        self.load(FOREIGN)
        self.load(OURS)
        t = ChimeTune.objects.get()
        folder = Path(self.root) / chime_files.LY_HISTORY_DIR / str(t.pk)
        self.assertTrue(folder.is_dir())
        t.delete()
        self.assertFalse(folder.exists())
        self.assertEqual(ChimeLyVersion.objects.count(), 0)


class BellMapTests(TestCase):
    """The one table: tower F4..F3, same MIDI as ingest."""

    def test_the_table_matches_ingest(self):
        from bells import bell_map
        from events import constants as C
        self.assertEqual(dict(bell_map.MIDI_NOTE_TO_CH), dict(C.MIDI_NOTE_TO_CH))
        self.assertEqual(bell_map.USB_MIDI_CHANNEL, C.MIDI_CHANNEL)
        self.assertEqual(bell_map.MIDI_NOTES, (65, 64, 62, 60, 58, 57, 55, 53))
        self.assertEqual(bell_map.NAMES[1], "F4")
        self.assertEqual(bell_map.NAMES[8], "F3")

    def test_fold_shift_is_whole_tune_only(self):
        from bells import bell_map
        self.assertEqual(bell_map.fold_shift([77, 65]), -12)   # F5 and F4
        self.assertEqual(bell_map.fold_shift([65, 53]), 0)     # already in range
        self.assertIsNone(bell_map.fold_shift([77, 53]))      # F5 and F3: no one shift
        self.assertEqual(bell_map.fold_shift([71]), 0)        # B only: nothing to fold

    def test_colours_come_from_the_front_page(self):
        from bells import bell_map
        from bells import bell_colour
        colours, src = bell_map.colours()
        self.assertEqual(set(colours), set(range(1, 9)))
        self.assertIn("bell_band.js", src)
        for number, identity in bell_map.identities()[0].items():
            self.assertEqual(colours[number], bell_colour.screen_hex(identity))

    def test_sheet_folds_with_transpose_and_treble_eight(self):
        l2c = load_ly2chime()
        t = l2c.Tune("melody = { f''4 }\n", "t.ly")
        body = l2c.sheet_body(t, "T", 70, "2.24.0", shift=-12)
        self.assertIn(r'\clef "treble_8"', body)
        self.assertIn(r"\transpose c c,", body)
        self.assertIn("Folded -12 semitones", body)


class BellMappingPageTests(TestCase):
    def test_the_page_lists_the_eight_bells_and_the_channel_form(self):
        from datetime import datetime, timezone
        from events.models import ChannelMap
        ChannelMap.objects.create(src="sandswing", ch=4, bell=8,
                                  valid_from=datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc),
                                  note="tenor head")
        r = self.client.get(reverse("chime_bells"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Bell mapping")
        self.assertContains(r, "F4")
        self.assertContains(r, "F3")
        self.assertContains(r, "65")
        self.assertContains(r, "53")
        self.assertContains(r, "USB MIDI channel")
        self.assertContains(r, "Which bell is on which channel")
        self.assertContains(r, 'name="bell-4"')
        self.assertContains(r, 'class="swatch big"')
        from bells import bell_map
        for number, colour in bell_map.colours()[0].items():
            self.assertContains(r, "background: %s" % colour)
        # the cable names are in the channel rows and the bell pickers now (no table at the top)
        for name in bell_map.cable_names().values():
            self.assertContains(r, name)

    def test_the_menu_has_the_page_next_to_chimes(self):
        r = self.client.get(reverse("chimes"))
        body = r.content.decode()
        self.assertIn('href="%s"' % reverse("chime_bells"), body)
        self.assertLess(body.index(">Chimes</a>"), body.index(">Bell mapping</a>"))
        r = self.client.get(reverse("chime_bells"))
        self.assertContains(r, 'class="navbtn bells-map on"')

"""Chimes Play: MIDI reading and timing, note maps (chime-build's), the 8-bell
check, the player's process handling (fake fluidsynth, mocked kills), the
player views, the MIDI / note-map fields and bundle loading."""

import io
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command, CommandError
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from bells import chime_driver, chime_midi, chime_notemap, chime_player
from bells import chime_ringing, chime_styles
from bells import chimes as chime_files
from bells.admin import ChimeTuneForm
from bells.management.commands.chime_load import SAMPLE_FILE
from bells.models import ChimeTune
from bells.tests_chimes import ChimesRootMixin, HAVE_POPPLER, NEEDS_POPPLER, png_bytes

SAMPLES = SAMPLE_FILE.parent
SAMPLE_MIDI = SAMPLES / "boars-head-carol.midi"
SAMPLE_NOTEMAP = SAMPLES / "boars-head-carol.notemap.json"
SMALL = 200
PPQ = chime_midi.DEFAULT_PPQ
BPM_60 = 60
BPM_120 = 120
F3, F4, E4, D4, C4, C5, F5, G5, C3 = 53, 65, 64, 62, 60, 72, 77, 79, 48
LOCAL = "127.0.0.1"
PUBLIC = "8.8.8.8"
needs_poppler = unittest.skipUnless(HAVE_POPPLER, NEEDS_POPPLER)
HAVE_LILYPOND = bool(shutil.which("lilypond"))
needs_lilypond = unittest.skipUnless(HAVE_LILYPOND, "LilyPond is not installed here")
CHIME_TOOLS = Path(__file__).resolve().parents[2] / "tools" / "chimes"
NOTEMAP_ILY = CHIME_TOOLS / "chime-notemap.ily"
Bb3, A3, G3 = 58, 57, 55


def quarter(n):
    return n * PPQ


def small_midi(pitches=(C5, F5, F4), bpm=BPM_60):
    """One quarter note each, in a row."""
    return chime_midi.write_midi(
        [(quarter(i), quarter(i + 1), p) for i, p in enumerate(pitches)], bpm=bpm)


TSV_HEAD = "\t".join(chime_notemap.TSV_COLUMNS + (chime_notemap.TSV_TIED,))


def tsv_row(page, x, y, moment, bar, bar_pos, midi, pitch="3:0:1", staff="bells",
            length="1/4", paper=(100.0, 50.0)):
    """A row without its tied column (the caller adds it, or the reader takes 0)."""
    half = 0.5
    return "\t".join(str(v) for v in (
        page, paper[0], paper[1], x - half, x + half, -y - half, -y + half,
        moment, bar, bar_pos, midi, pitch, staff, length))


class ChimeMidiTests(TestCase):
    def test_round_trip_and_times_at_the_written_tempo(self):
        mf = chime_midi.read_midi(small_midi(bpm=BPM_120))
        notes = chime_midi.notes(mf)
        self.assertEqual([n.pitch for n in notes], [C5, F5, F4])
        self.assertEqual([n.sec for n in notes], [0.0, 0.5, 1.0])
        self.assertEqual(chime_midi.TempoMap(mf).first_bpm(), BPM_120)

    def test_tempo_change_mid_file(self):
        body = small_midi(bpm=BPM_60)
        mf = chime_midi.read_midi(body)
        mf.tracks[0].append(chime_midi.MidiEvent(
            quarter(1), chime_midi.META, meta_type=chime_midi.META_TEMPO,
            meta=(chime_midi.DEFAULT_TEMPO_US // 2).to_bytes(3, "big")))
        tm = chime_midi.TempoMap(mf)
        self.assertAlmostEqual(tm.seconds(quarter(1)), 1.0)
        self.assertAlmostEqual(tm.seconds(quarter(3)), 1.5)   # 240 bpm after beat 1

    def test_chords_group_by_tick(self):
        mf = chime_midi.read_midi(chime_midi.write_midi(
            [(0, quarter(1), F5), (0, quarter(1), F4), (quarter(1), quarter(2), C5)]))
        self.assertEqual([c[2] for c in chime_midi.chords(chime_midi.notes(mf))],
                         [(F4, F5), (C5,)])

    def test_scale_times_divides_by_the_factor_and_starts_where_asked(self):
        msgs = chime_midi.playback_messages(chime_midi.read_midi(small_midi()))
        fast = chime_midi.scale_times(msgs, 2.0)
        ons = [m for m in fast if m[1] == "on"]
        self.assertEqual([m[0] for m in ons], [0.0, 0.5, 1.0])
        later = [m for m in chime_midi.scale_times(msgs, 1.0, from_sec=1.0) if m[1] == "on"]
        self.assertEqual([(m[0], m[3]) for m in later], [(0.0, F5), (1.0, F4)])
        with self.assertRaises(ValueError):
            chime_midi.scale_times(msgs, 0)

    def test_program_changes_only_when_asked(self):
        mf = chime_midi.read_midi(small_midi())
        mf.tracks[0].insert(0, chime_midi.MidiEvent(0, chime_midi.PROGRAM_CHANGE, 0, (52,)))
        self.assertFalse([m for m in chime_midi.playback_messages(mf) if m[1] == "prog"])
        self.assertTrue([m for m in chime_midi.playback_messages(mf, program_changes=True)
                         if m[1] == "prog"])

    def test_garbage_is_refused(self):
        with self.assertRaises(chime_midi.MidiError):
            chime_midi.read_midi(b"not midi at all")

    def test_pitch_names(self):
        self.assertEqual(chime_midi.pitch_name(70), "Bb4")
        self.assertEqual(chime_midi.pitch_name(F5), "F5")

    def test_the_sample_midi_from_lilypond(self):
        mf = chime_midi.read_midi(SAMPLE_MIDI.read_bytes())
        self.assertEqual(mf.ppq, PPQ)
        pitches = {n.pitch for n in chime_midi.notes(mf)}
        # built for the older written F5-F4 range; not the tower set F4-F3
        self.assertTrue(pitches)
        self.assertFalse(pitches <= set(chime_notemap.BELLS_8))
        self.assertTrue(pitches <= set(range(F4, F5 + 1)))


class ChimeNotemapTests(TestCase):
    def heads(self):
        rows = [TSV_HEAD,
                tsv_row(1, 10, 5, "0/1", 1, "0/1", C4, "0:0:0"),
                tsv_row(1, 20, 5, "1/4", 1, "1/4", F4, "3:0:0"),
                tsv_row(1, 30, 10, "1/2", 1, "1/2", F3, "3:0:-1"),
                tsv_row(2, 10, 5, "3/4", 1, "3/4", G5, "4:0:1")]
        return chime_notemap.parse_heads("\n".join(rows) + "\n")

    def test_parse_heads_gives_page_fractions_from_the_top_left(self):
        h = self.heads()
        self.assertEqual(len(h), 4)
        self.assertAlmostEqual(h[0].fx, 0.1)
        self.assertAlmostEqual(h[0].fy, 0.1)
        self.assertEqual(h[1].moment, Fraction(1, 4))
        self.assertEqual(h[3].name, "G5")

    def test_missing_columns_are_refused(self):
        with self.assertRaises(chime_notemap.NotemapError):
            chime_notemap.parse_heads("page\tx1\n1\t2\n")


    def _chord(self, moment, bar, pitches, fx):
        heads = [chime_notemap.Head(
            page=1, fx=fx, fy=0.2 if bar <= 4 else 0.5, fw=0.02, fh=0.02,
            moment=Fraction(moment), bar=bar, bar_pos=Fraction(0),
            midi=pitches[0], name="", staff="", length=Fraction(1, 4))]
        return chime_notemap.PrintedChord(Fraction(moment), tuple(pitches), heads)

    def sandbach_volta(self):
        """The Sandbach Example shape: 4-bar intro, volta body (bars 5-6),
        1st ending (7-8), 2nd ending (9-10).  Pitches are the tower range."""
        # moments 0..21 in printed order; body 9-13, alt1 14-17, alt2 18-21
        seq = [
            (1, (F3,)), (1, (A3,)), (1, (C4,)),
            (2, (F4,)), (2, (E4,)),
            (3, (D4,)), (3, (C4,)), (3, (Bb3,)),
            (4, (A3,)),
            (5, (C4,)), (5, (D4,)), (5, (E4,)),
            (6, (F4,)), (6, (C4,)),
            (7, (A3,)), (7, (Bb3,)), (7, (G3,)),
            (8, (F3,)),
            (9, (Bb3,)), (9, (G3,)), (9, (E4,)),
            (10, (F3, F4)),
        ]
        printed = [self._chord(i, bar, pits, 0.05 * (i + 1))
                   for i, (bar, pits) in enumerate(seq)]
        tsv = (
            "kind\tmoment\tbar\trepeat_count\tvolta_numbers\tdir\n"
            "start\t9/1\t5\t2\t\t\n"
            "alt\t14/1\t7\t\t1\t-1\n"
            "end\t18/1\t9\t\t\t\n"
            "alt\t18/1\t9\t\t2\t0\n"
            "alt\t22/1\t11\t\t\t1\n"
        )
        repeats = chime_notemap.parse_repeats(tsv)
        intro = [F3, A3, C4, F4, E4, D4, C4, Bb3, A3]
        body = [C4, D4, E4, F4, C4]
        alt1 = [A3, Bb3, G3, F3]
        alt2 = [Bb3, G3, E4, (F3, F4)]
        seq_p = intro + body + alt1 + body + alt2
        played = [(i, float(i), p if isinstance(p, tuple) else (p,))
                  for i, p in enumerate(seq_p)]
        return printed, played, repeats

    def test_align_follows_a_repeat_back(self):
        printed = [chime_notemap.PrintedChord(Fraction(i), (p,), []) for i, p in
                   enumerate((C5, F5, F4, G5))]
        played = [(i, float(i), (p,)) for i, p in enumerate((C5, F5, F4, C5, F5, F4, G5))]
        self.assertEqual(chime_notemap.align(played, printed), [0, 1, 2, 0, 1, 2, 3])

    def test_volta_second_pass_bar_6_c4_is_not_the_bar_3_head(self):
        # Hardware: on the 2nd time through, the dot on bar 6's green 4 (C4)
        # jumped to the green 4 in bar 3, then went into the 2nd ending.
        # align() on the folded score still does that (C4-Bb3 is a longer
        # prefix than C4 then the 1st ending); unfolding the volta first
        # is what maps the event to the bar 6 head.
        printed, played, repeats = self.sandbach_volta()
        where = chime_notemap.align(played, chime_notemap.unfold_printed(printed, repeats))
        unfolded = chime_notemap.unfold_printed(printed, repeats)
        ev = unfolded[where[22]]
        self.assertEqual(ev.pitches, (C4,))
        self.assertEqual(ev.heads[0].bar, 6)
        self.assertNotEqual(ev.heads[0].bar, 3)
        # same printed head as the first-pass bar 6 C4
        first = unfolded[where[13]]
        self.assertIs(ev, first)
        self.assertEqual(ev.heads[0].fx, first.heads[0].fx)

    def test_unfold_printed_replays_the_body_then_each_ending(self):
        printed, played, repeats = self.sandbach_volta()
        self.assertEqual(len(repeats), 1)
        self.assertEqual(repeats[0].count, 2)
        bars = [c.heads[0].bar for c in chime_notemap.unfold_printed(printed, repeats)]
        self.assertEqual(bars, [
            1, 1, 1, 2, 2, 3, 3, 3, 4,
            5, 5, 5, 6, 6, 7, 7, 7, 8,
            5, 5, 5, 6, 6, 9, 9, 9, 10,
        ])

    def test_volta_second_ending_that_starts_like_the_body(self):
        # 2nd ending starts on C4, same as the repeated body.  After the
        # 1st ending the MIDI goes back through the body, not into the 2nd
        # ending.
        printed = [self._chord(i, bar, (p,), 0.1 * (i + 1)) for i, (bar, p) in
                   enumerate(((1, C4), (1, D4), (1, E4),
                              (2, F4), (2, G3),
                              (3, C4), (3, A3)))]
        tsv = (
            "kind\tmoment\tbar\trepeat_count\tvolta_numbers\tdir\n"
            "start\t0/1\t1\t2\t\t\n"
            "alt\t3/1\t2\t\t1\t-1\n"
            "end\t5/1\t3\t\t\t\n"
            "alt\t5/1\t3\t\t2\t0\n"
            "alt\t7/1\t4\t\t\t1\n"
        )
        repeats = chime_notemap.parse_repeats(tsv)
        played = [(i, float(i), (p,)) for i, p in
                  enumerate((C4, D4, E4, F4, G3, C4, D4, E4, C4, A3))]
        where = chime_notemap.align(played, chime_notemap.unfold_printed(printed, repeats))
        unfolded = chime_notemap.unfold_printed(printed, repeats)
        bars = [unfolded[j].heads[0].bar for j in where]
        self.assertEqual(bars, [1, 1, 1, 2, 2, 1, 1, 1, 3, 3])

    def test_tied_to_heads_are_not_matched(self):
        rows = [TSV_HEAD,
                tsv_row(1, 10, 5, "0/1", 1, "0/1", C5) + "\t0",
                tsv_row(1, 20, 5, "1/2", 1, "1/2", C5) + "\t1",      # c2~ c2
                tsv_row(1, 30, 5, "1/1", 2, "0/1", F5) + "\t0"]
        heads = chime_notemap.parse_heads("\n".join(rows) + "\n")
        self.assertTrue(heads[1].tied)
        printed = chime_notemap.printed_chords(heads)
        self.assertEqual([p.moment for p in printed], [Fraction(0), Fraction(1)])
        played = [(0, 0.0, (C5,)), (2, 2.0, (F5,))]
        self.assertEqual(chime_notemap.align(played, printed), [0, 1])

    def test_unknown_chord_is_unplaced(self):
        printed = [chime_notemap.PrintedChord(Fraction(0), (C5,), [])]
        self.assertEqual(chime_notemap.align([(0, 0.0, (G5,))], printed), [None])

    def test_bell_check_is_strict_and_says_where(self):
        problems = chime_notemap.bell_check(self.heads())
        self.assertEqual(len(problems), 1)
        self.assertEqual((problems[0]["bar"], problems[0]["beat"], problems[0]["pitch"]),
                         (1, 4.0, "G5"))
        self.assertIn("bar 1 beat 4: G5 (MIDI 79)", chime_notemap.describe_problem(problems[0]))

    def test_bell_check_also_reads_the_played_notes(self):
        played = chime_midi.notes(chime_midi.read_midi(small_midi((C3,))))
        problems = chime_notemap.bell_check([], played)
        self.assertEqual(problems[0]["pitch"], "C3")
        self.assertIsNone(problems[0]["bar"])

    def test_the_eight_bells_are_f_major_f4_down_to_f3(self):
        self.assertEqual([chime_midi.pitch_name(p) for p in chime_notemap.BELLS_8],
                         ["F4", "E4", "D4", "C4", "Bb3", "A3", "G3", "F3"])
        self.assertEqual(chime_notemap.BELL_NUMBER[F4], 1)
        self.assertEqual(chime_notemap.BELL_NUMBER[F3], 8)

    def test_build_places_each_played_chord(self):
        heads = self.heads()
        mf = chime_midi.read_midi(small_midi((C4, F4, F3, G5)))
        data = chime_notemap.build(heads, mf, title="T")
        self.assertEqual([(e["page"], round(e["fx"], 2)) for e in data["events"]],
                         [(1, 0.1), (1, 0.2), (1, 0.3), (2, 0.1)])
        self.assertEqual(data["unplaced"], 0)
        self.assertEqual(len(data["out_of_set"]), 1)
        chime_notemap.load(json.dumps(data))                 # its own output loads

    def test_load_refuses_bad_maps(self):
        for text in ("nope", "{}", json.dumps({"format": chime_notemap.NOTEMAP_FORMAT}),
                     json.dumps({"format": chime_notemap.NOTEMAP_FORMAT,
                                 "events": [{"sec": 1}, {"sec": 0}]}),
                     json.dumps({"format": chime_notemap.NOTEMAP_FORMAT,
                                 "events": [{"sec": 0, "page": 1, "fx": 2, "fy": 0}]})):
            with self.assertRaises(chime_notemap.NotemapError):
                chime_notemap.load(text)

    def test_the_sample_note_map(self):
        data = chime_notemap.load(SAMPLE_NOTEMAP.read_text())
        self.assertEqual(data["out_of_set"], [])          # stored: built for F5-F4
        self.assertTrue(chime_notemap.problems_from_map(data))
        self.assertEqual(data["unplaced"], 0)
        self.assertTrue(all(e["page"] == 1 for e in data["events"]))

    def test_event_at(self):
        events = [{"sec": 0.0}, {"sec": 1.0}, {"sec": 2.0}]
        self.assertEqual(chime_notemap.event_at(events, -0.5), -1)
        self.assertEqual(chime_notemap.event_at(events, 1.0), 1)
        self.assertEqual(chime_notemap.event_at(events, 9), 2)


# Same volta shape as tools/chimes/examples/example-minimal.ly, already in
# the tower range so the test does not need ly2chime's octave fold.
VOLTA_EXAMPLE_LY = r"""\version "2.24.0"
\language "english"
\header { title = "Volta Dot Test" }
music = {
  \key f \major
  \time 3/4
  \tempo 4 = 70
  \clef "treble_8"
  f4 a c' | f'2 e'4 | d'4 c' bf | a2. |
  \repeat volta 2 {
    c'4 d' e' | f'2 c'4 |
  }
  \alternative {
    { a4 bf g | f2. | }
    { bf4 g e' | <f f'>2.~ | q2. | }
  }
}
\score { \new Voice { \music } \layout { } }
\score { \unfoldRepeats \new Voice { \music } \midi { } }
"""


@needs_lilypond
class VoltaNotemapLilypondTests(unittest.TestCase):
    """Build the Sandbach-shaped volta with the real ily and check the map."""

    def test_second_pass_bar_6_c4_maps_to_the_bar_6_head(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            ly = tmp / "volta.ly"
            ly.write_text(VOLTA_EXAMPLE_LY)
            env = dict(os.environ, CHIME_NOTEMAP_OUT=str(tmp / "notemap.tsv"))
            done = subprocess.run(
                ["lilypond", "-dinclude-settings=%s" % NOTEMAP_ILY,
                 "-o", str(tmp / "volta"), str(ly)],
                cwd=tmp, env=env, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr[-2000:])
            tsv = tmp / "notemap.tsv"
            repeats_path = chime_notemap.repeats_tsv_path(tsv)
            self.assertTrue(tsv.is_file(), "note-head table was not written")
            self.assertTrue(repeats_path.is_file(), "volta sidecar was not written")
            midis = list(tmp.glob("*.mid")) + list(tmp.glob("*.midi"))
            self.assertTrue(midis, "no MIDI from the \\midi block")
            heads = chime_notemap.parse_heads(tsv.read_text())
            repeats = chime_notemap.parse_repeats(repeats_path.read_text())
            self.assertTrue(repeats, repeats_path.read_text())
            mf = chime_midi.read_midi(midis[0].read_bytes())
            data = chime_notemap.build(heads, mf, title="Volta Dot Test",
                                       repeats=repeats)
        evs = data["events"]
        self.assertEqual(data["unplaced"], 0)
        # 2nd pass: after 1st ending F3, body C4 D4 E4 F4 C4; that last C4
        # is bar 6 beat 3, and must not use the bar 3 C4 head.
        self.assertGreater(len(evs), 22)
        ev = evs[22]
        self.assertEqual(ev["pitches"], [C4], ev)
        self.assertEqual(ev["bar"], 6, ev)
        self.assertNotEqual(ev["bar"], 3)
        first = evs[13]
        self.assertEqual(first["bar"], 6)
        self.assertEqual(first["pitches"], [C4])
        self.assertAlmostEqual(ev["fx"], first["fx"])
        self.assertAlmostEqual(ev["fy"], first["fy"])
        # and then the 2nd ending, not back through bar 7
        self.assertEqual(evs[23]["bar"], 9, evs[23])


FAKE_FLUIDSYNTH = """#!%s
import os, sys
log = open(os.environ["FAKE_FS_LOG"], "a")
log.write("ARGS " + repr(sys.argv[1:]) + "\\n"); log.flush()
for line in sys.stdin:
    log.write(line); log.flush()
    if line.strip() == "fonts":
        sys.stdout.write("ID  Name\\n 1  font.sf2\\n"); sys.stdout.flush()
    if line.strip() == "quit":
        break
"""
DEAD_FLUIDSYNTH = "#!/bin/sh\nexit 1\n"
APLAYMIDI_LIST = """ Port    Client name                      Port name
 14:0    Midi Through                     Midi Through Port-0
 20:0    Roland SC-8820                   Roland SC-8820 MIDI 1
 24:0    Pico 2 W                         Pico 2 W MIDI 1
"""
FAKE_APLAYMIDI = """#!%s
import os, shutil, sys, time
log = open(os.environ["FAKE_AP_LOG"], "a")
log.write("ARGS " + repr(sys.argv[1:]) + "\\n"); log.flush()
if sys.argv[1:] == ["-l"]:
    sys.stdout.write(os.environ.get("FAKE_AP_LIST", "")); sys.exit(0)
if sys.argv[1] == "-p":
    n = len([f for f in os.listdir(os.environ["FAKE_AP_DIR"]) if f.startswith("sent")])
    shutil.copy(sys.argv[3], os.path.join(os.environ["FAKE_AP_DIR"], "sent%%d.mid" %% n))
    sys.exit(int(os.environ.get("FAKE_AP_EXIT", "0")))
"""
PORT_ROLAND, PORT_THROUGH, PORT_PICO = "20:0", "14:0", "24:0"


class FakeFluidsynthMixin:
    """A fake fluidsynth (logs its stdin shell) and a fake aplaymidi (lists
    APLAYMIDI_LIST, keeps each file it is asked to play)."""

    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix="chime-play-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.fs = self.tmp / "fluidsynth"
        self.fs.write_text(FAKE_FLUIDSYNTH % sys.executable)
        self.fs.chmod(self.fs.stat().st_mode | stat.S_IEXEC)
        self.ap = self.tmp / "aplaymidi"
        self.ap.write_text(FAKE_APLAYMIDI % sys.executable)
        self.ap.chmod(self.ap.stat().st_mode | stat.S_IEXEC)
        self.sent = self.tmp / "sent"
        self.sent.mkdir()
        self.log = self.tmp / "fs.log"
        self.ap_log = self.tmp / "ap.log"
        patcher = mock.patch.dict(os.environ, {
            "FAKE_FS_LOG": str(self.log), "FAKE_AP_LOG": str(self.ap_log),
            "FAKE_AP_DIR": str(self.sent), "FAKE_AP_LIST": APLAYMIDI_LIST})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.font = self.tmp / "Sandbach Bells_n_12.sf2"     # a space in the name
        self.font.write_bytes(b"sf2")
        self.midi = self.tmp / "t.midi"
        self.midi.write_bytes(small_midi(bpm=BPM_120))
        self.state = self.tmp / "state.json"

    def args(self, **kw):
        a = dict(midi=str(self.midi), state=str(self.state), soundfont=str(self.font),
                 fluidsynth=str(self.fs), aplaymidi=str(self.ap), midi_port="", hdmi=True,
                 audio_driver="alsa", audio_device=chime_player.DEFAULT_HDMI_DEVICE,
                 gain=0.5, factor=2.0, from_sec=0.0, slug="t", title="T",
                 program_changes=False, daemon=False)
        a.update(kw)
        return SimpleNamespace(**a)

    def sent_files(self):
        return sorted(self.sent.iterdir(), key=lambda p: int(p.stem[len("sent"):]))

    def ap_calls(self):
        if not self.ap_log.exists():
            return []
        return [eval(l[len("ARGS "):]) for l in self.ap_log.read_text().splitlines()]


def sounded(midi_bytes):
    """(sec, pitch) of every note on in a MIDI file."""
    return [(round(n.sec, 3), n.pitch) for n in chime_midi.notes(chime_midi.read_midi(midi_bytes))]


class ChimeMidiOutFileTests(TestCase):
    def test_write_messages_plays_at_the_given_seconds(self):
        msgs = [(0.0, "prog", 0, 14, 0), (0.0, "on", 0, C5, 90), (0.25, "off", 0, C5, 0),
                (1.5, "on", 3, F4, 80), (2.0, "off", 3, F4, 0)]
        mf = chime_midi.read_midi(chime_midi.write_messages(msgs))
        self.assertEqual(sounded(chime_midi.write_messages(msgs)), [(0.0, C5), (1.5, F4)])
        progs = [e for e in mf.events() if e.status == chime_midi.PROGRAM_CHANGE]
        self.assertEqual([(p.channel, p.data) for p in progs], [(0, (14,))])

    def test_all_off_covers_every_channel(self):
        mf = chime_midi.read_midi(chime_midi.all_off_midi())
        ccs = {(e.channel, e.data[0]) for e in mf.events()
               if e.status == chime_midi.CONTROL_CHANGE}
        for ch in range(chime_midi.MIDI_CHANNEL_COUNT):
            self.assertIn((ch, chime_midi.CC_ALL_NOTES_OFF), ccs)
            self.assertIn((ch, chime_midi.CC_ALL_SOUND_OFF), ccs)


class ChimeDriverTests(FakeFluidsynthMixin, TestCase):
    def test_fluidsynth_has_no_midi_input_and_the_soundfont_is_one_argument(self):
        cmd = chime_driver.fluidsynth_command(self.args())
        self.assertIn("-n", cmd)                      # never opens a MIDI port (Pico)
        self.assertIn("audio.alsa.device=" + chime_player.DEFAULT_HDMI_DEVICE, cmd)
        self.assertEqual(cmd[-1], str(self.font))
        self.assertNotIn("-i", cmd)

    def test_hdmi_plays_every_note_through_the_shell_then_quits(self):
        chime_driver.play(self.args(), sleep=lambda s: None)
        lines = self.log.read_text().splitlines()
        self.assertEqual(lines[1], "fonts")
        self.assertEqual([l for l in lines if l.startswith("noteon")],
                         ["noteon 0 %d %d" % (p, chime_midi.DEFAULT_VELOCITY)
                          for p in (C5, F5, F4)])
        self.assertEqual(lines[-1], "quit")
        self.assertEqual(self.ap_calls(), [])          # MIDI out off
        state = json.loads(self.state.read_text())
        self.assertFalse(state["playing"])
        self.assertEqual(state["phase"], "finished")
        self.assertEqual(state["tempo_factor"], 2.0)
        self.assertEqual(state["outputs"], {"midi_out": False, "midi_port": "",
                                            "hdmi_audio": True})
        self.assertIsNotNone(state["started_at"])

    def test_midi_out_plays_a_tempo_scaled_copy_to_the_port(self):
        chime_driver.play(self.args(hdmi=False, midi_port=PORT_ROLAND, factor=2.0,
                                    from_sec=0.5), sleep=lambda s: None)
        self.assertFalse(self.log.exists())            # no fluidsynth
        (call,) = self.ap_calls()
        self.assertEqual(call[:2], ["-p", PORT_ROLAND])
        # 120 bpm: notes at 0, 0.5, 1.0 s; from 0.5 s at x2 -> 0 and 0.25 s
        self.assertEqual(sounded(self.sent_files()[0].read_bytes()), [(0.0, F5), (0.25, F4)])
        state = json.loads(self.state.read_text())
        self.assertEqual(state["phase"], "finished")
        self.assertEqual(state["outputs"]["midi_port"], PORT_ROLAND)

    def test_both_outputs_together(self):
        chime_driver.play(self.args(midi_port=PORT_ROLAND), sleep=lambda s: None)
        self.assertEqual(len(self.ap_calls()), 1)
        self.assertIn("quit", self.log.read_text())

    def test_neither_output_still_keeps_time_for_the_dot(self):
        sleeps = []
        fixed = [0.0]
        chime_driver.play(self.args(hdmi=False, midi_port="", factor=1.0),
                          sleep=lambda s: (sleeps.append(s), fixed.__setitem__(0, fixed[0] + s)),
                          clock=lambda: fixed[0])
        self.assertFalse(self.log.exists())
        self.assertEqual(self.ap_calls(), [])
        # 120 bpm: last note off at 1.5 s after the start lead
        self.assertAlmostEqual(fixed[0], chime_driver.START_LEAD_S + 1.5, places=3)
        self.assertEqual(json.loads(self.state.read_text())["phase"], "finished")

    def test_aplaymidi_that_fails_is_an_error_in_the_state(self):
        with mock.patch.dict(os.environ, {"FAKE_AP_EXIT": "1"}):
            with self.assertRaises(RuntimeError):
                chime_driver.play(self.args(hdmi=False, midi_port=PORT_ROLAND),
                                  sleep=lambda s: None)
        state = json.loads(self.state.read_text())
        self.assertEqual(state["phase"], "error")
        self.assertIn("aplaymidi -p %s" % PORT_ROLAND, state["error"])

    def test_tempo_factor_sets_the_gaps(self):
        sleeps = []
        fixed = [0.0]                                      # a clock that only sleep moves

        def fake_clock():
            return fixed[0]

        def fake_sleep(s):
            sleeps.append(round(s, 3))
            fixed[0] += s

        chime_driver.play(self.args(factor=2.0), sleep=fake_sleep, clock=fake_clock)
        # 120 bpm quarters are 0.5 s; at factor 2 the notes are 0.25 s apart
        on_gaps = [s for s in sleeps if s and s != chime_driver.RELEASE_TAIL_S]
        self.assertIn(0.25, on_gaps)

    def test_fluidsynth_that_dies_is_an_error_in_the_state(self):
        self.fs.write_text(DEAD_FLUIDSYNTH)
        with self.assertRaises(RuntimeError):
            chime_driver.play(self.args(), sleep=lambda s: None)
        state = json.loads(self.state.read_text())
        self.assertEqual(state["phase"], "error")
        self.assertIn("did not start", state["error"])


class ChimePortTests(TestCase):
    def test_the_pico_is_never_listed(self):
        ports, left_out = chime_player.parse_ports(APLAYMIDI_LIST)
        self.assertEqual([p["id"] for p in ports], [PORT_THROUGH, PORT_ROLAND])
        self.assertEqual(left_out, [PORT_PICO])
        self.assertEqual(ports[1]["client"], "Roland SC-8820")

    def test_circuitpython_and_extra_names_are_left_out_too(self):
        text = APLAYMIDI_LIST + " 28:0    CircuitPython usb_midi.ports[0]  CircuitPython MIDI 1\n"
        ports, left_out = chime_player.parse_ports(
            text, chime_player.EXCLUDED_PORT_NAMES + ("roland",))
        self.assertEqual([p["id"] for p in ports], [PORT_THROUGH])
        self.assertEqual(sorted(left_out), [PORT_ROLAND, PORT_PICO, "28:0"])

    def test_pick_port(self):
        ports, left_out = chime_player.parse_ports(APLAYMIDI_LIST)
        self.assertEqual(chime_player.pick_port("", ports), PORT_ROLAND)   # not Midi Through
        self.assertEqual(chime_player.pick_port("", ports[:1]), PORT_THROUGH)
        self.assertEqual(chime_player.pick_port("roland", ports), PORT_ROLAND)
        self.assertEqual(chime_player.pick_port(PORT_THROUGH, ports), PORT_THROUGH)
        for pico in ("Pico 2 W", PORT_PICO):
            with self.assertRaisesRegex(chime_player.PlayerError, "Pico"):
                chime_player.pick_port(pico, ports, left_out=left_out)
        with self.assertRaisesRegex(chime_player.PlayerError, "not there"):
            chime_player.pick_port("99:0", ports)
        with self.assertRaisesRegex(chime_player.PlayerError, "no MIDI port"):
            chime_player.pick_port("", [])


@override_settings()
class ChimePlayerTests(ChimesRootMixin, FakeFluidsynthMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.js = {"soundfont": str(self.font), "fluidsynth": str(self.fs),
                   "aplaymidi": str(self.ap)}
        cfg = mock.patch("bells.chime_player._json_settings", side_effect=lambda: self.js)
        cfg.start()
        self.addCleanup(cfg.stop)
        self.tune = ChimeTune.objects.create(
            title="Tune", source=SimpleUploadedFile("t.png", png_bytes(SMALL, SMALL)),
            midi=SimpleUploadedFile("t.midi", small_midi()))
        self.addCleanup(chime_player.stop)

    def test_config_defaults(self):
        with mock.patch("bells.chime_player._json_settings", return_value={}):
            eight = self.tmp / "sandbach_bells_8.sf2"
            gm = self.tmp / "FluidR3_GM.sf2"
            gm.write_bytes(b"")
            with mock.patch.object(chime_player, "DEFAULT_SOUNDFONTS", (eight, gm)):
                self.assertEqual(chime_player.player_config()["soundfont"], str(gm))
                eight.write_bytes(b"")
                cfg = chime_player.player_config()
                self.assertEqual(cfg["soundfont"], str(eight))
            self.assertEqual(cfg["audio_device"], "hdmi:CARD=vc4hdmi,DEV=0")
            self.assertTrue(cfg["midi_out"])
            self.assertFalse(cfg["hdmi_audio"])
            self.assertEqual(cfg["midi_port"], "")
            self.assertEqual(cfg["sheet_style"], "numbers")
            self.assertIn("Pico", cfg["midi_exclude"])
            self.assertEqual(chime_player.SOUNDFONT_SANDBACH_8.name, "sandbach_bells_8.sf2")

    def test_settings_block_and_django_settings(self):
        self.js.update(midi_out=False, hdmi_audio=True, hdmi_device="plughw:CARD=b1",
                       midi_port="roland", midi_exclude=["SC-8820"],
                       sheet_style="black")
        cfg = chime_player.player_config()
        self.assertEqual((cfg["midi_out"], cfg["hdmi_audio"]), (False, True))
        self.assertEqual(cfg["sheet_style"], "black")
        self.assertEqual(cfg["audio_device"], "plughw:CARD=b1")
        self.assertEqual(cfg["midi_port"], "roland")
        self.assertIn("SC-8820", cfg["midi_exclude"])
        self.assertIn("Pico", cfg["midi_exclude"])      # can only add, never drop the Pico
        with override_settings(SANDBELLS_CHIMES_SOUNDFONT="/x/y z.sf2",
                               SANDBELLS_CHIMES_HDMI_DEVICE="hw:9"):
            cfg = chime_player.player_config()
            self.assertEqual(cfg["soundfont"], "/x/y z.sf2")
            self.assertEqual(cfg["audio_device"], "hw:9")

    def test_outputs_row_starts_from_the_settings_and_keeps_changes(self):
        from bells.models import ChimeOutputs
        self.js.update(midi_out=False, hdmi_audio=True)
        self.assertEqual(chime_player.outputs().as_dict(),
                         {"midi_out": False, "midi_port": "", "hdmi_audio": True,
                          "sheet_style": "numbers"})
        self.js.update(midi_out=True, hdmi_audio=False)            # only first values
        self.assertFalse(chime_player.outputs().midi_out)
        chime_player.set_outputs(midi_out=True)
        self.assertEqual(ChimeOutputs.objects.get().as_dict(),
                         {"midi_out": True, "midi_port": "", "hdmi_audio": True,
                          "sheet_style": "numbers"})
        chime_player.set_outputs(midi_port=PORT_ROLAND, hdmi_audio=False)
        self.assertEqual(chime_player.outputs().as_dict(),
                         {"midi_out": True, "midi_port": PORT_ROLAND, "hdmi_audio": False,
                          "sheet_style": "numbers"})
        for pico in ("Pico 2 W", PORT_PICO):
            with self.assertRaisesRegex(chime_player.PlayerError, "Pico"):
                chime_player.set_outputs(midi_port=pico)
        self.assertEqual(chime_player.outputs().midi_port, PORT_ROLAND)
        self.assertEqual(ChimeOutputs.objects.count(), 1)

    def test_list_ports_without_aplaymidi_says_why(self):
        self.js["aplaymidi"] = str(self.tmp / "missing")
        listing = chime_player.list_ports()
        self.assertEqual(listing["ports"], [])
        self.assertIn("aplaymidi -l", listing["error"])

    def test_tempo_percent_is_clamped(self):
        self.assertEqual(chime_player.tempo_factor(chime_player.TEMPO_PERCENT_MAX * 2),
                         chime_player.TEMPO_PERCENT_MAX / chime_player.PERCENT)
        self.assertEqual(chime_player.tempo_factor("junk"), 1.0)

    def test_state_lives_with_the_chimes_files(self):
        self.assertEqual(chime_player.state_path().parent, Path(self.root))

    def driver_cmd(self, *a, **kw):
        listing = chime_player.list_ports()        # the fake aplaymidi, before Popen is mocked
        with mock.patch("bells.chime_player.list_ports", return_value=listing), \
                mock.patch("bells.chime_player._stop_unlocked") as stop, \
                mock.patch("bells.chime_player.subprocess.Popen") as popen:
            out = chime_player.play(self.tune, *a, **kw)
        stop.assert_called_once()
        popen.assert_called_once()
        return popen.call_args[0][0], out

    def test_play_stops_the_old_player_first_and_starts_one_driver(self):
        cmd, out = self.driver_cmd(120)
        self.assertIn(chime_driver.__file__, cmd)
        self.assertEqual(cmd[cmd.index("--factor") + 1], "1.2")
        self.assertEqual(cmd[cmd.index("--midi-port") + 1], PORT_ROLAND)   # auto, not the Pico
        self.assertNotIn("--hdmi", cmd)                                      # default off
        self.assertIn("--daemon", cmd)
        self.assertEqual(out["outputs"], {"midi_out": True, "midi_port": PORT_ROLAND,
                                          "hdmi_audio": False})

    def test_play_follows_the_switches(self):
        chime_player.set_outputs(midi_out=False, hdmi_audio=True)
        cmd, _ = self.driver_cmd()
        self.assertEqual(cmd[cmd.index("--midi-port") + 1], "")
        self.assertIn("--hdmi", cmd)
        self.assertEqual(cmd[cmd.index("--soundfont") + 1], str(self.font))
        self.assertEqual(cmd[cmd.index("--audio-device") + 1], chime_player.DEFAULT_HDMI_DEVICE)
        chime_player.set_outputs(midi_out=False, hdmi_audio=False)       # silent: dot only
        cmd, _ = self.driver_cmd()
        self.assertEqual(cmd[cmd.index("--midi-port") + 1], "")
        self.assertNotIn("--hdmi", cmd)
        chime_player.set_outputs(midi_out=True, midi_port=PORT_THROUGH)
        cmd, _ = self.driver_cmd()
        self.assertEqual(cmd[cmd.index("--midi-port") + 1], PORT_THROUGH)

    def test_play_refuses_the_pico_even_from_the_settings(self):
        self.js["midi_port"] = "Pico 2 W"
        with self.assertRaisesRegex(chime_player.PlayerError, "Pico"):
            chime_player.play(self.tune)
        from bells.models import ChimeOutputs
        ChimeOutputs.objects.filter(pk=1).update(midi_port=PORT_PICO)    # e.g. by hand
        with self.assertRaisesRegex(chime_player.PlayerError, "Pico"):
            chime_player.play(self.tune)

    def test_play_without_midi_or_soundfont_or_ports_says_why(self):
        self.tune.midi = ""
        with self.assertRaises(chime_player.PlayerError):
            chime_player.play(self.tune)
        self.tune.refresh_from_db()
        chime_player.set_outputs(hdmi_audio=True)
        self.font.unlink()
        with self.assertRaisesRegex(chime_player.PlayerError, "soundfont"):
            chime_player.play(self.tune)
        chime_player.set_outputs(hdmi_audio=False)
        self.js["aplaymidi"] = str(self.tmp / "missing")
        with self.assertRaisesRegex(chime_player.PlayerError, "MIDI out"):
            chime_player.play(self.tune)

    def test_stop_kills_the_driver_group_never_our_own(self):
        chime_driver.write_state(chime_player.state_path(),
                                 {"playing": True, "pid": 4242, "pgid": 4242})
        alive = iter([True, False, False])
        with mock.patch("bells.chime_player._driver_alive", side_effect=lambda p: next(alive)), \
                mock.patch("bells.chime_player.os.killpg") as killpg:
            state = chime_player.stop()
        killpg.assert_called_once_with(4242, signal.SIGTERM)
        self.assertFalse(state["playing"])
        chime_driver.write_state(chime_player.state_path(),
                                 {"playing": True, "pid": 4243, "pgid": os.getpgrp()})
        alive = iter([True, False, False])
        with mock.patch("bells.chime_player._driver_alive", side_effect=lambda p: next(alive)), \
                mock.patch("bells.chime_player.os.killpg") as killpg, \
                mock.patch("bells.chime_player.os.kill") as kill:
            chime_player.stop()
        killpg.assert_not_called()
        kill.assert_called_once_with(4243, signal.SIGTERM)

    def test_stop_sends_all_notes_off_to_the_port_it_played_to(self):
        chime_driver.write_state(chime_player.state_path(), {
            "playing": True, "pid": 4242, "pgid": 4242,
            "outputs": {"midi_out": True, "midi_port": PORT_ROLAND, "hdmi_audio": False}})
        alive = iter([True, False, False])
        with mock.patch("bells.chime_player._driver_alive", side_effect=lambda p: next(alive)), \
                mock.patch("bells.chime_player.os.killpg"):
            chime_player.stop()
        (call,) = self.ap_calls()
        self.assertEqual(call[:2], ["-p", PORT_ROLAND])
        self.assertEqual(self.sent_files()[0].read_bytes(), chime_midi.all_off_midi())

    def test_all_off_never_goes_to_the_pico(self):
        chime_player.send_all_off("Pico 2 W")
        self.assertEqual(self.ap_calls(), [])

    def test_a_dead_driver_reads_as_stopped(self):
        chime_driver.write_state(chime_player.state_path(),
                                 {"playing": True, "pid": 999999, "phase": "playing"})
        self.assertFalse(chime_player.read_state()["playing"])

    def test_a_reused_pid_is_not_our_driver(self):
        self.assertFalse(chime_player._driver_alive(os.getpid()))   # the test runner

    def test_status_works_out_the_event_and_has_the_switches(self):
        chime_driver.write_state(chime_player.state_path(), {
            "playing": True, "pid": 1, "slug": "tune", "started_at": 100.0,
            "tempo_factor": 2.0, "phase": "playing",
            "outputs": {"midi_out": True, "midi_port": PORT_ROLAND, "hdmi_audio": False}})
        events = [{"sec": 0.0}, {"sec": 1.0}, {"sec": 3.0}]
        chime_player.set_outputs(hdmi_audio=True)
        with mock.patch("bells.chime_player._driver_alive", return_value=True):
            st = chime_player.status(events, now=101.0)
        self.assertEqual(st["event_index"], 1)                 # 1 s at x2 = 2 s written
        self.assertEqual(st["playing_to"]["midi_port"], PORT_ROLAND)
        self.assertTrue(st["outputs"]["hdmi_audio"])          # the switch, for the next Play

    @unittest.skipUnless(sys.platform.startswith("linux"), "uses /proc")
    def test_real_driver_detaches_and_stop_ends_it(self):
        chime_player.set_outputs(midi_out=True, hdmi_audio=True)
        long_midi = chime_midi.write_midi(
            [(quarter(i), quarter(i + 1), C5) for i in range(40)], bpm=BPM_60)
        self.tune.midi.save("long.midi", SimpleUploadedFile("long.midi", long_midi))
        chime_player.play(self.tune)
        deadline = time.monotonic() + 10
        st = {}
        while time.monotonic() < deadline:
            st = chime_player.read_state()
            if st.get("phase") == "playing":
                break
            time.sleep(0.05)
        self.assertEqual(st.get("phase"), "playing", st)
        pid = st["pid"]
        self.assertTrue(chime_player._driver_alive(pid))
        chime_player.stop()
        self.assertFalse(chime_player._driver_alive(pid))
        self.assertFalse(chime_player.read_state()["playing"])
        out = subprocess.run(["pgrep", "-f", str(self.fs)], capture_output=True, text=True)
        self.assertEqual(out.stdout.strip(), "", "fluidsynth left behind")
        calls = self.ap_calls()
        self.assertEqual(calls[-1][:2], ["-p", PORT_ROLAND])    # all notes off after Stop
        self.assertEqual(self.sent_files()[-1].read_bytes(), chime_midi.all_off_midi())


class ChimeTuneMidiFieldTests(ChimesRootMixin, TestCase):
    def make(self, **kw):
        return ChimeTune.objects.create(
            title="T", source=SimpleUploadedFile("t.png", png_bytes(SMALL, SMALL)), **kw)

    def test_out_of_set_midi_notes_are_recorded(self):
        t = self.make(midi=SimpleUploadedFile("t.mid", small_midi((F4, G5))))
        self.assertIn("G5 (MIDI 79)", t.bell_problems)
        self.assertEqual(len(t.bell_problems.splitlines()), 1)

    def test_a_tune_on_the_bells_has_no_problems(self):
        t = self.make(midi=SimpleUploadedFile("t.mid", small_midi((F4, E4, F3))))
        self.assertEqual(t.bell_problems, "")

    def test_an_older_f5_bundle_is_now_out_of_set(self):
        t = self.make(midi=SimpleUploadedFile("t.mid", SAMPLE_MIDI.read_bytes()),
                      notemap=SimpleUploadedFile("n.json", SAMPLE_NOTEMAP.read_bytes()))
        self.assertTrue(t.bell_problems)
        self.assertEqual(len(t.notemap_data()["events"]), 60)

    def test_note_map_problems_name_the_bar(self):
        data = json.loads(SAMPLE_NOTEMAP.read_text())
        ev = dict(data["events"][0])
        ev.update(pitches=[G5], bar=3, beat_in_bar=2.0, tick=-1)
        data["events"] = [ev]
        t = self.make(notemap=SimpleUploadedFile("n.json", json.dumps(data).encode()))
        self.assertIn("bar 3 beat 2: G5", t.bell_problems)

    def test_replacing_or_deleting_removes_the_files(self):
        t = self.make(midi=SimpleUploadedFile("a.mid", small_midi()))
        old = Path(t.midi.path)
        t.midi = SimpleUploadedFile("b.mid", small_midi())
        t.save()
        self.assertFalse(old.exists())
        new = Path(t.midi.path)
        t.delete()
        self.assertFalse(new.exists())

    def test_admin_form_refuses_bad_midi_and_note_maps(self):
        files = {"source": SimpleUploadedFile("t.png", png_bytes(SMALL, SMALL)),
                 "midi": SimpleUploadedFile("t.mid", b"junk"),
                 "notemap": SimpleUploadedFile("n.json", b"{}")}
        form = ChimeTuneForm(data={"title": "T", "order": 1}, files=files)
        self.assertFalse(form.is_valid())
        self.assertIn("midi", form.errors)
        self.assertIn("notemap", form.errors)

    def test_migrations_match_the_models(self):
        out = io.StringIO()
        call_command("makemigrations", "bells", "--check", "--dry-run", stdout=out)


def make_bundle(folder: Path, title="Boars Head Test", slug="boars-head-test"):
    folder.mkdir(parents=True)
    shutil.copy(SAMPLE_FILE, folder / "score.pdf")
    shutil.copy(SAMPLE_MIDI, folder / "tune.midi")
    shutil.copy(SAMPLE_NOTEMAP, folder / "notemap.json")
    (folder / "tune.json").write_text(json.dumps({
        "format": "sandbells-chime-bundle", "version": 1, "title": title, "slug": slug,
        "pdf": "score.pdf", "midi": "tune.midi", "notemap": "notemap.json", "pages": []}))
    return folder


@needs_poppler
class ChimeBundleLoadTests(ChimesRootMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix="chime-bundle-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_load_a_bundle_folder(self):
        out = io.StringIO()
        call_command("chime_load", str(make_bundle(self.tmp / "b")), stdout=out)
        t = ChimeTune.objects.get()
        self.assertEqual(t.title, "Boars Head Test")
        self.assertTrue(t.midi and t.notemap)
        self.assertEqual(t.page_count, 1)
        self.assertIn("from bundle", out.getvalue())

    def test_load_a_bundle_zip_twice(self):
        folder = make_bundle(self.tmp / "b")
        zpath = self.tmp / "b.chime.zip"
        with zipfile.ZipFile(zpath, "w") as z:
            for f in folder.iterdir():
                z.write(f, "boars-head-test/" + f.name)
        call_command("chime_load", str(zpath), stdout=io.StringIO())
        call_command("chime_load", str(zpath), stdout=io.StringIO())
        self.assertEqual(ChimeTune.objects.count(), 1)
        midi_dir = Path(self.root) / chime_files.MIDI_DIR
        self.assertEqual(len(list(midi_dir.iterdir())), 1)

    def test_a_zip_with_paths_outside_is_refused(self):
        zpath = self.tmp / "evil.zip"
        with zipfile.ZipFile(zpath, "w") as z:
            z.writestr("../evil.txt", "x")
        with self.assertRaisesRegex(CommandError, "unsafe"):
            call_command("chime_load", str(zpath), stdout=io.StringIO())

    def test_not_a_bundle(self):
        (self.tmp / "x").mkdir()
        with self.assertRaises(CommandError):
            call_command("chime_load", str(self.tmp / "x"), stdout=io.StringIO())


LY_TEXT = '\\version "2.24.0"\n\\include "bell-colours.ily"\n{ f\'\' }\n'
ILY_TEXT = "% colours\n"


def add_ly(folder: Path, text=LY_TEXT, sha=None, includes=("bell-colours.ily",)):
    """Give a make_bundle folder its source.ly (and include), as chime-build does."""
    (folder / "source.ly").write_text(text)
    for name in includes:
        (folder / name).write_text(ILY_TEXT)
    meta = json.loads((folder / "tune.json").read_text())
    meta.update({"ly": "source.ly", "ly_includes": list(includes),
                 "ly_sha256": sha or chime_files.file_sha256(folder / "source.ly")})
    (folder / "tune.json").write_text(json.dumps(meta))
    return folder


@needs_poppler
class ChimeBundleLyTests(ChimesRootMixin, TestCase):
    """The bundle's source.ly is the tune's master copy, kept in Django."""

    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix="chime-bundle-ly-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_source_ly_and_include_are_stored(self):
        out = io.StringIO()
        call_command("chime_load", str(add_ly(make_bundle(self.tmp / "b"))), stdout=out)
        t = ChimeTune.objects.get()
        self.assertEqual(t.ly.name, "%s/%s/source.ly" % (chime_files.LY_DIR, t.slug))
        self.assertEqual(Path(t.ly.path).read_text(), LY_TEXT)
        self.assertEqual(t.ly_sha256, chime_files.file_sha256(Path(t.ly.path)))
        self.assertEqual(t.ly_files(), ["source.ly", "bell-colours.ily"])
        self.assertEqual((t.ly_dir() / "bell-colours.ily").read_text(), ILY_TEXT)
        self.assertIn("LilyPond source", out.getvalue())
        self.assertIn("Rebuild with ly2chime", out.getvalue())  # older F5-F4 sample

    def test_reload_keeps_one_copy_and_takes_a_changed_ly(self):
        folder = add_ly(make_bundle(self.tmp / "b"))
        call_command("chime_load", str(folder), stdout=io.StringIO())
        call_command("chime_load", str(folder), stdout=io.StringIO())
        changed = LY_TEXT + "% edited\n"
        add_ly(folder, text=changed)
        call_command("chime_load", str(folder), stdout=io.StringIO())
        t = ChimeTune.objects.get()
        self.assertEqual(Path(t.ly.path).read_text(), changed)
        self.assertEqual(sorted(p.name for p in t.ly_dir().iterdir()),
                         ["bell-colours.ily", "source.ly"])

    def test_bundle_without_ly_loads_with_a_warning(self):
        out = io.StringIO()
        call_command("chime_load", str(make_bundle(self.tmp / "b")), stdout=out)
        t = ChimeTune.objects.get()
        self.assertFalse(t.ly)
        self.assertEqual(t.ly_sha256, "")
        self.assertEqual(t.page_count, 1)
        self.assertIn("WARNING", out.getvalue())
        self.assertIn("no source.ly", out.getvalue())

    def test_wrong_sha_stops(self):
        folder = add_ly(make_bundle(self.tmp / "b"), sha="0" * 64)
        with self.assertRaisesRegex(CommandError, "sha256"):
            call_command("chime_load", str(folder), stdout=io.StringIO())

    def test_missing_include_warns(self):
        folder = add_ly(make_bundle(self.tmp / "b"))
        (folder / "bell-colours.ily").unlink()
        out = io.StringIO()
        call_command("chime_load", str(folder), stdout=out)
        self.assertIn("bell-colours.ily is missing", out.getvalue())
        self.assertEqual(ChimeTune.objects.get().ly_files(), ["source.ly"])

    def test_include_names_with_folders_are_ignored(self):
        folder = add_ly(make_bundle(self.tmp / "b"), includes=())
        meta = json.loads((folder / "tune.json").read_text())
        meta["ly_includes"] = ["../evil.ily"]
        (folder / "tune.json").write_text(json.dumps(meta))
        out = io.StringIO()
        call_command("chime_load", str(folder), stdout=out)
        self.assertIn("missing", out.getvalue())
        self.assertFalse((Path(self.root) / chime_files.LY_DIR / "evil.ily").exists())

    def test_deleting_the_tune_removes_its_ly_folder(self):
        call_command("chime_load", str(add_ly(make_bundle(self.tmp / "b"))),
                     stdout=io.StringIO())
        t = ChimeTune.objects.get()
        folder = t.ly_dir()
        t.delete()
        self.assertFalse(folder.exists())

    def test_admin_links_and_downloads_the_ly(self):
        from django.contrib.auth.models import User
        call_command("chime_load", str(add_ly(make_bundle(self.tmp / "b"))),
                     stdout=io.StringIO())
        t = ChimeTune.objects.get()
        url = reverse("chime_ly_file", args=[t.slug, "source.ly"])
        self.assertEqual(self.client.get(url).status_code, 302)    # staff only
        User.objects.create_superuser("admin", "a@example.invalid", "pw-for-tests-only")
        self.client.login(username="admin", password="pw-for-tests-only")
        r = self.client.get(reverse("admin:bells_chimetune_change", args=[t.pk]))
        self.assertContains(r, url)
        self.assertContains(r, "Download %s.ly" % t.slug)
        self.assertContains(r, "Download bell-colours.ily")
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(b"".join(r.streaming_content).decode(), LY_TEXT)
        self.assertIn('filename="%s.ly"' % t.slug, r["Content-Disposition"])
        self.assertEqual(self.client.get(
            reverse("chime_ly_file", args=[t.slug, "notes.txt"])).status_code, 404)

    def test_admin_without_ly_says_none_yet(self):
        from django.contrib.auth.models import User
        call_command("chime_load", str(make_bundle(self.tmp / "b")), stdout=io.StringIO())
        User.objects.create_superuser("admin", "a@example.invalid", "pw-for-tests-only")
        self.client.login(username="admin", password="pw-for-tests-only")
        r = self.client.get(reverse("admin:bells_chimetune_change",
                                    args=[ChimeTune.objects.get().pk]))
        self.assertContains(r, "none yet")


@needs_poppler
class ChimePlayerViewTests(ChimesRootMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.tune = ChimeTune.objects.create(
            title="Carol", source=SimpleUploadedFile("c.pdf", SAMPLE_FILE.read_bytes()),
            midi=SimpleUploadedFile("c.midi", SAMPLE_MIDI.read_bytes()),
            notemap=SimpleUploadedFile("c.json", SAMPLE_NOTEMAP.read_bytes()))
        self.plain = ChimeTune.objects.create(
            title="Plain", source=SimpleUploadedFile("p.png", png_bytes(SMALL, SMALL)))
        self.csrf_client = Client(enforce_csrf_checks=True, REMOTE_ADDR=LOCAL)

    def token(self):
        r = self.csrf_client.get(reverse("chime_tune", args=[self.tune.slug]))
        return r.cookies["csrftoken"].value

    def post(self, name, body, addr=LOCAL, token=True):
        headers = {"HTTP_X_CSRFTOKEN": self.token()} if token else {}
        return self.csrf_client.post(reverse(name), json.dumps(body),
                                     content_type="application/json", REMOTE_ADDR=addr,
                                     **headers)

    def test_page_with_midi_has_the_player_and_the_dot(self):
        r = self.client.get(reverse("chime_tune", args=[self.tune.slug]))
        self.assertContains(r, 'id="chime-player"')
        self.assertContains(r, 'id="chime-dot"')
        self.assertContains(r, 'max="%d"' % chime_player.TEMPO_PERCENT_MAX)
        self.assertContains(r, reverse("chime_notemap", args=[self.tune.slug]))
        # this sample is an older F5-F4 bundle
        self.assertContains(r, "not on the 8 bells")
        self.assertContains(r, "Rebuild with ly2chime")

    def test_full_screen_has_the_player_too(self):
        r = self.client.get(reverse("chime_full", args=[self.tune.slug, 1]))
        self.assertContains(r, 'data-image-id="chime-full-image"')
        self.assertContains(r, 'data-full="1"')

    def test_page_without_midi_has_no_player(self):
        r = self.client.get(reverse("chime_tune", args=[self.plain.slug]))
        self.assertNotContains(r, 'id="chime-player"')

    def test_out_of_set_tune_shows_a_warning(self):
        r = self.client.get(reverse("chime_tune", args=[self.tune.slug]))
        self.assertContains(r, "not on the 8 bells")
        self.assertContains(r, "Rebuild with ly2chime")

    def test_notemap_json_is_compact(self):
        r = self.client.get(reverse("chime_notemap", args=[self.tune.slug]))
        data = r.json()
        self.assertEqual(len(data["events"][0]), 4)
        self.assertEqual(data["bpm"], 100.0)
        self.assertEqual(self.client.get(
            reverse("chime_notemap", args=[self.plain.slug])).status_code, 404)

    def test_play_needs_csrf_and_the_lan(self):
        with mock.patch("bells.chime_player.play") as play:
            self.assertEqual(self.post("chime_player_play", {"slug": self.tune.slug},
                                       token=False).status_code, 403)
            self.assertEqual(self.post("chime_player_play", {"slug": self.tune.slug},
                                       addr=PUBLIC).status_code, 403)
            play.assert_not_called()

    def test_play_and_stop(self):
        with mock.patch("bells.chime_player.play", return_value={"playing": True}) as play:
            r = self.post("chime_player_play", {"slug": self.tune.slug, "tempo": 80})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(play.call_args[0][1], 80)
        with mock.patch("bells.chime_player.stop") as stop:
            r = self.post("chime_player_stop", {})
        self.assertTrue(r.json()["ok"])
        stop.assert_called_once()

    def test_play_unknown_tune_or_player_error(self):
        self.assertEqual(self.post("chime_player_play", {"slug": "nope"}).status_code, 404)
        with mock.patch("bells.chime_player.play",
                        side_effect=chime_player.PlayerError("soundfont not found: x")):
            r = self.post("chime_player_play", {"slug": self.tune.slug})
        self.assertEqual(r.status_code, 503)
        self.assertIn("soundfont", r.json()["error"])

    def test_state_reports_the_event_for_the_dot(self):
        chime_driver.write_state(chime_player.state_path(), {
            "playing": True, "pid": 1, "slug": self.tune.slug, "title": "Carol",
            "started_at": time.time() - 2.0, "tempo_factor": 1.0, "phase": "playing"})
        with mock.patch("bells.chime_player._driver_alive", return_value=True):
            data = self.client.get(reverse("chime_player_state")).json()
        self.assertTrue(data["playing"])
        self.assertEqual(data["event_index"], 0)               # first note is at 1.8 s
        self.assertIn("now", data)
        self.assertEqual(self.client.post(reverse("chime_player_state")).status_code, 405)

    def test_screen_has_the_output_switches(self):
        r = self.client.get(reverse("chime_tune", args=[self.tune.slug]))
        self.assertContains(r, 'id="chime-midi"')
        self.assertContains(r, 'id="chime-hdmi"')
        self.assertContains(r, 'id="chime-port"')
        self.assertContains(r, reverse("chime_player_outputs"))
        self.assertContains(r, reverse("chime_player_ports"))
        r = self.client.get(reverse("chime_full", args=[self.tune.slug, 1]))
        self.assertContains(r, 'id="chime-midi"')

    def test_outputs_post_needs_csrf_and_the_lan_and_is_kept(self):
        from bells.models import ChimeOutputs
        self.assertEqual(self.post("chime_player_outputs", {"midi_out": False},
                                   token=False).status_code, 403)
        self.assertEqual(self.post("chime_player_outputs", {"midi_out": False},
                                   addr=PUBLIC).status_code, 403)
        self.assertEqual(self.client.get(reverse("chime_player_outputs")).status_code, 405)
        r = self.post("chime_player_outputs", {"midi_out": False, "hdmi_audio": True})
        self.assertEqual(r.json()["outputs"],
                         {"midi_out": False, "midi_port": "", "hdmi_audio": True,
                          "sheet_style": "numbers"})
        self.assertEqual(ChimeOutputs.objects.get().as_dict(), r.json()["outputs"])
        r = self.client.get(reverse("chime_tune", args=[self.tune.slug]))   # a reload
        self.assertContains(r, 'id="chime-hdmi" class="chime-toggle" aria-pressed="true"')
        self.assertContains(r, 'id="chime-midi" class="chime-toggle" aria-pressed="false"')
        data = self.client.get(reverse("chime_player_state")).json()
        self.assertEqual(data["outputs"], r.context["player"]["outputs"])

    def test_outputs_post_refuses_the_pico(self):
        r = self.post("chime_player_outputs", {"midi_port": "Pico 2 W"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("Pico", r.json()["error"])

    def test_ports_lists_aplaymidi_without_the_pico(self):
        with mock.patch("bells.chime_player.subprocess.run", return_value=SimpleNamespace(
                returncode=0, stdout=APLAYMIDI_LIST, stderr="")):
            data = self.client.get(reverse("chime_player_ports")).json()
        self.assertEqual([p["id"] for p in data["ports"]], [PORT_THROUGH, PORT_ROLAND])
        self.assertEqual(data["left_out"], 1)
        self.assertNotIn("Pico", json.dumps(data["ports"]))
        self.assertIn("outputs", data)

    def test_admin_outputs_form_refuses_the_pico(self):
        from bells.admin import ChimeOutputsForm
        form = ChimeOutputsForm(data={"midi_out": "on", "midi_port": "Pico 2 W"})
        self.assertFalse(form.is_valid())
        self.assertIn("midi_port", form.errors)
        form = ChimeOutputsForm(data={"midi_out": "on", "midi_port": PORT_ROLAND})
        self.assertTrue(form.is_valid(), form.errors)



def add_style_pdfs(folder: Path):
    """Turn a v1 make_bundle folder into a v2 bundle (same PDF for each style)."""
    import shutil
    shutil.copy(folder / "score.pdf", folder / "score-black.pdf")
    shutil.copy(folder / "score.pdf", folder / "score-numbers.pdf")
    meta = json.loads((folder / "tune.json").read_text())
    meta["version"] = 2
    meta["styles"] = {
        "coloured": {"pdf": "score.pdf", "pages": ["pages/page-001.png"]},
        "black": {"pdf": "score-black.pdf", "pages": ["pages/black/page-001.png"]},
        "numbers": {"pdf": "score-numbers.pdf", "pages": ["pages/numbers/page-001.png"]},
    }
    (folder / "tune.json").write_text(json.dumps(meta))
    return folder


class ChimeStyleHelperTests(unittest.TestCase):
    def test_names_and_fallback(self):
        self.assertEqual(chime_styles.normalise_style("black"), "black")
        self.assertEqual(chime_styles.normalise_style("nope"), "coloured")
        self.assertEqual(chime_styles.normalise_style(""), "coloured")
        self.assertEqual(chime_styles.pages_relpath("coloured", "page-001.png"),
                         "page-001.png")
        self.assertEqual(chime_styles.pages_relpath("black", "page-001.png"),
                         "black/page-001.png")
        self.assertEqual(chime_styles.pages_relpath("ringing", "page-001.png"),
                         "ringing/page-001.png")
        self.assertEqual(chime_styles.print_pdf_name("god-rest", "ringing"),
                         "god-rest-ringing.pdf")
        self.assertTrue(chime_styles.tsvs_identical("a\r\nb\n", "a\nb\n"))
        self.assertFalse(chime_styles.tsvs_identical("a\n", "b\n"))
        self.assertEqual(chime_styles.normalise_style("ringing"), "ringing")
        self.assertEqual(chime_styles.missing_styles_note(["coloured"]),
                         chime_styles.V1_MISSING_STYLES_NOTE)
        self.assertEqual(
            chime_styles.missing_styles_note(["coloured", "black", "numbers"]),
            chime_styles.MISSING_RINGING_NOTE)
        self.assertEqual(
            chime_styles.missing_styles_note(list(chime_styles.SHEET_STYLES)), "")


@needs_poppler
class ChimeSheetStyleTests(ChimesRootMixin, TestCase):
    """v1 bundles keep one sheet; v2 bundles load all three and the screen can switch."""

    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix="chime-style-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.csrf_client = Client(enforce_csrf_checks=True, REMOTE_ADDR=LOCAL)

    def token(self):
        # any chimes page sets the cookie
        r = self.csrf_client.get(reverse("chimes"))
        return r.cookies["csrftoken"].value

    def post_outputs(self, body):
        return self.csrf_client.post(
            reverse("chime_player_outputs"), json.dumps(body),
            content_type="application/json", REMOTE_ADDR=LOCAL,
            HTTP_X_CSRFTOKEN=self.token())

    def test_v1_bundle_has_only_the_coloured_sheet(self):
        call_command("chime_load", str(make_bundle(self.tmp / "v1")), stdout=io.StringIO())
        t = ChimeTune.objects.get()
        self.assertEqual(t.available_styles(), ["coloured"])
        self.assertFalse(t.source_black)
        self.assertFalse(t.source_numbers)
        self.assertEqual(t.pages.count(), 1)
        self.assertEqual(t.pages.get().style, "coloured")
        r = self.client.get(reverse("chime_tune", args=[t.slug]))
        self.assertContains(r, "Coloured notes")
        self.assertContains(r, "Black notes")
        self.assertContains(r, "Numbers only")
        self.assertContains(r, "Ringing sheet")
        self.assertContains(r, "Print sheet")
        self.assertContains(r, chime_styles.V1_MISSING_STYLES_NOTE)
        self.assertContains(r, "disabled")
        self.assertContains(r, "style=coloured")
        # missing styles fall back to the coloured PNG
        img = self.client.get(reverse("chime_image", args=[t.slug, 1]), {"style": "numbers"})
        self.assertEqual(img.status_code, 200)
        self.assertEqual(img["Content-Type"], "image/png")

    def test_v2_bundle_loads_three_styles_and_keeps_the_pdfs(self):
        folder = add_style_pdfs(make_bundle(self.tmp / "v2", title="Styled", slug="styled"))
        out = io.StringIO()
        call_command("chime_load", str(folder), stdout=out)
        t = ChimeTune.objects.get()
        self.assertEqual(t.available_styles(), ["coloured", "black", "numbers"])
        self.assertTrue(t.source_black)
        self.assertTrue(t.source_numbers)
        self.assertFalse(t.source_ringing)
        self.assertEqual(t.pages.count(), 3)
        self.assertEqual(t.page_count, 1)
        self.assertIn("styles: coloured, black, numbers", out.getvalue())
        self.assertNotIn(chime_styles.V1_MISSING_STYLES_NOTE, out.getvalue())
        self.assertIn(chime_styles.MISSING_RINGING_NOTE, out.getvalue())
        # re-render from the stored PDFs still has the three staff styles
        t.render_pages(force=True)
        t.refresh_from_db()
        self.assertEqual(t.available_styles(), ["coloured", "black", "numbers"])
        self.assertEqual(t.pages.count(), 3)
        for style in chime_styles.STAFF_STYLES:
            page = t.page_for(1, style)
            self.assertEqual(page.style, style)
            r = self.client.get(reverse("chime_image", args=[t.slug, 1]), {"style": style})
            self.assertEqual(r.status_code, 200, style)
            self.assertEqual(b"".join(r.streaming_content)[:4], b"\x89PNG")
        page = self.client.get(reverse("chime_tune", args=[t.slug]))
        self.assertContains(page, "Ringing sheet")
        self.assertContains(page, chime_styles.MISSING_RINGING_NOTE)

    def test_the_screen_switches_style_without_a_new_page(self):
        call_command("chime_load",
                     str(add_style_pdfs(make_bundle(self.tmp / "v2", title="Swap", slug="swap"))),
                     stdout=io.StringIO())
        t = ChimeTune.objects.get()
        r = self.post_outputs({"sheet_style": "black"})
        self.assertTrue(r.json()["ok"])
        self.assertEqual(r.json()["outputs"]["sheet_style"], "black")
        page = self.client.get(reverse("chime_tune", args=[t.slug]))
        self.assertContains(page, "style=black")
        self.assertNotContains(page, chime_styles.V1_MISSING_STYLES_NOTE)
        self.assertContains(page, 'data-style="black"')
        self.assertContains(page, 'aria-pressed="true"')
        bad = self.post_outputs({"sheet_style": "rainbow"})
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(chime_player.outputs().sheet_style, "black")



def add_ringing_pdf(folder: Path):
    """Turn a v2 make_bundle folder into a v3 bundle with a ringing sheet."""
    import shutil
    folder = add_style_pdfs(folder)
    shutil.copy(folder / "score.pdf", folder / "score-ringing.pdf")
    meta = json.loads((folder / "tune.json").read_text())
    meta["version"] = 3
    styles = meta["styles"]
    styles["ringing"] = {"pdf": "score-ringing.pdf",
                         "pages": ["pages/ringing/page-001.png"]}
    data = json.loads((folder / "notemap.json").read_text())
    # A matching ringing map (same events, shifted a little) so the dot can run.
    ring = json.loads(json.dumps(data))
    for ev in ring.get("events") or []:
        if ev.get("fx") is not None:
            ev["fx"] = min(0.9, ev["fx"] + 0.05)
    data[chime_ringing.STYLE_MAPS_KEY] = {"ringing": ring}
    (folder / "notemap.json").write_text(json.dumps(data))
    (folder / "tune.json").write_text(json.dumps(meta))
    return folder


class ChimeRingingLayoutTests(unittest.TestCase):
    """The ringing sheet's numbers, rests, quaver arcs and chord labels."""

    def test_a_chord_uses_the_plain_staff_label(self):
        # C4, A3, F3 = bells 4, 6, 8 (highest pitch first)
        self.assertEqual(chime_ringing.bell_label((60, 57, 53)), "4/6/8")
        self.assertEqual(chime_ringing.bell_label((55,)), "7")
        self.assertEqual(chime_ringing.bell_label((63,)), "?")

    def test_a_tune_written_an_octave_high_uses_the_same_fold_as_ly2chime(self):
        # The Boar's Head master is written at F5..C5, with a few F4s already
        # in the tower (the low note of a chord).  Exact MIDI lookup would
        # print '?' for everything except those F4s (bell 1).  ly2chime's
        # whole-tune fold of -12 maps F5->1, C5->4, and the low F4->8.
        from fractions import Fraction
        from bells.chime_notemap import Head, printed_chords
        midis = [77, 76, 74, 72, 70, 69, 67, 65]   # F5..G4 plus F4
        self.assertEqual(chime_ringing.tune_fold_shift(midis), -12)
        self.assertEqual(chime_ringing.bell_label((77, 72, 65), shift=-12), "1/4/8")
        self.assertEqual(chime_ringing.bell_label((77,), shift=-12), "1")
        # Already in the tower range: no fold.
        self.assertEqual(chime_ringing.tune_fold_shift([65, 64, 60, 53]), 0)
        # Eb (God Rest placeholder) is not a bell, before or after the fold.
        self.assertEqual(chime_ringing.bell_label((63,), shift=-12), "?")

        def head(moment, bar, pos, midi, length):
            return Head(page=1, fx=0.1, fy=0.1, fw=0.01, fh=0.01,
                        moment=Fraction(moment), bar=bar,
                        bar_pos=Fraction(pos), midi=midi, name="x",
                        staff="bells", length=Fraction(length), tied=False)

        heads = [
            head("0", 1, "0", 72, "1/4"),
            head("1/4", 1, "1/4", 77, "1/2"),
            head("3/4", 1, "3/4", 76, "1/4"),
            head("1", 2, "0", 77, "1/4"),
            head("1", 2, "0", 65, "1/4"),
            head("5/4", 2, "1/4", 70, "3/4"),
        ]
        bars = chime_ringing.bars_from_heads(heads, time_signature=(4, 4))
        self.assertEqual(
            [s.text for s in bars[0].syllables],
            ["4", "1", chime_ringing.HOLD_MARK, "2"])
        self.assertEqual(bars[1].syllables[0].text, "1/8")

    def test_chords_are_stacked_and_a_bar_is_counted_in_beats(self):
        from fractions import Fraction
        from pathlib import Path
        import tempfile
        Bar = chime_ringing.Bar
        Syllable = chime_ringing.Syllable
        # Four 4-note chords in a 4/4 bar: one column each, not 16 "syllables".
        bar = Bar(1, [Syllable("1/4/6/8", Fraction(1, 4), False) for _ in range(4)])
        self.assertEqual(bar.width, 4)
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "r.ly"
            n = chime_ringing.write_lilypond(
                "Stacked", [bar], Path(tmp) / "hook.ily", dest, (4, 4))
            text = dest.read_text()
        self.assertIn("center-column", text)
        self.assertIn('"1" "4" "6" "8"', text)
        self.assertNotIn('"1/4/6/8"', text)
        self.assertIn("StaffSymbol.stencil", text)
        self.assertIn("BarLine.bar-extent", text)
        self.assertEqual(n, 4)

    def test_a_rest_is_a_short_dash_and_quavers_are_paired(self):
        from fractions import Fraction
        from bells.chime_notemap import Head, printed_chords

        def head(moment, bar, pos, midi, length, tied=False):
            return Head(page=1, fx=0.1, fy=0.1, fw=0.01, fh=0.01,
                        moment=Fraction(moment), bar=bar,
                        bar_pos=Fraction(pos), midi=midi, name="x",
                        staff="bells", length=Fraction(length), tied=tied)

        # One 4/4 bar: crotchet, two quavers, crotchet rest, crotchet
        heads = [
            head("0", 1, "0", 55, "1/4"),
            head("1/4", 1, "1/4", 60, "1/8"),
            head("3/8", 1, "3/8", 58, "1/8"),
            head("3/4", 1, "3/4", 53, "1/4"),
            head("1", 2, "0", 55, "1"),  # next bar, so bar 1 can be measured
        ]
        bars = chime_ringing.bars_from_chords(printed_chords(heads))
        self.assertEqual(len(bars), 2)
        texts = [(s.text, s.is_rest, s.slur_start, s.slur_end) for s in bars[0].syllables]
        self.assertEqual(texts[0][0], "7")
        self.assertFalse(texts[0][1])
        self.assertEqual(texts[1][0], "4")
        self.assertTrue(texts[1][2] and not texts[1][3])
        self.assertEqual(texts[2][0], "5")
        self.assertTrue(texts[2][3] and not texts[2][2])
        self.assertEqual(texts[3][0], chime_ringing.REST_MARK)
        self.assertTrue(texts[3][1])
        self.assertEqual(texts[4][0], "8")

    def test_busy_bars_do_not_cram_eight_quavers_onto_a_four_bar_line(self):
        from fractions import Fraction
        Bar = chime_ringing.Bar
        Syllable = chime_ringing.Syllable
        busy = Bar(1, [Syllable("7", Fraction(1, 8), False) for _ in range(8)])
        short = Bar(2, [Syllable("8", Fraction(1, 4), False) for _ in range(3)])
        lines = chime_ringing.pack_lines([busy, short, short, short, short])
        self.assertLessEqual(max(len(line) for line in lines), chime_ringing.BARS_PER_LINE)
        for line in lines:
            if len(line) > 1:
                self.assertLessEqual(sum(b.width for b in line),
                                     chime_ringing.LINE_SYLLABLE_BUDGET)
        # Five short bars are shared 3 + 2 over two lines, not 4 + 1.
        five_short = chime_ringing.pack_lines([short] * 5)
        self.assertEqual([len(line) for line in five_short], [3, 2])

    def _head(self, moment, bar, pos, midi, length, tied=False):
        from fractions import Fraction
        from bells.chime_notemap import Head
        return Head(page=1, fx=0.1, fy=0.1, fw=0.01, fh=0.01,
                    moment=Fraction(moment), bar=bar,
                    bar_pos=Fraction(pos), midi=midi, name="x",
                    staff="bells", length=Fraction(length), tied=tied)

    def test_held_beats_are_dots_and_rests_are_one_dash_per_beat(self):
        # 4/4: opening dotted-minim rest then a crotchet; bar 5 a dotted
        # minim then a crotchet (God Rest): "– – – 7" and "3 · · 7".
        from bells.chime_notemap import printed_chords
        heads = [
            self._head("3/4", 1, "3/4", 55, "1/4"),
            self._head("1", 2, "0", 62, "3/4"),
            self._head("7/4", 2, "3/4", 55, "1/4"),
            self._head("2", 3, "0", 55, "1"),
        ]
        bars = chime_ringing.bars_from_chords(printed_chords(heads))
        self.assertEqual(
            [s.text for s in bars[0].syllables],
            [chime_ringing.REST_MARK, chime_ringing.REST_MARK,
             chime_ringing.REST_MARK, "7"])
        self.assertTrue(all(s.is_rest for s in bars[0].syllables[:3]))
        self.assertEqual(
            [s.text for s in bars[1].syllables],
            ["3", chime_ringing.HOLD_MARK, chime_ringing.HOLD_MARK, "7"])
        self.assertTrue(bars[1].syllables[1].is_hold)
        self.assertTrue(bars[1].syllables[2].is_hold)
        self.assertFalse(bars[1].syllables[0].is_hold)
        self.assertEqual(bars[0].time_signature, (4, 4))

    def test_a_tied_note_continues_as_hold_dots_in_the_next_bar(self):
        # 3/4: dotted minim tied into the next bar's dotted minim.
        heads = [
            self._head("0", 1, "0", 53, "3/4"),
            self._head("3/4", 2, "0", 53, "3/4", tied=True),
        ]
        bars = chime_ringing.bars_from_heads(heads, time_signature=(3, 4))
        self.assertEqual(len(bars), 2)
        self.assertEqual(
            [s.text for s in bars[0].syllables],
            ["8", chime_ringing.HOLD_MARK, chime_ringing.HOLD_MARK])
        self.assertEqual(
            [s.text for s in bars[1].syllables],
            [chime_ringing.HOLD_MARK, chime_ringing.HOLD_MARK,
             chime_ringing.HOLD_MARK])
        self.assertTrue(all(s.is_hold for s in bars[1].syllables))
        units = chime_ringing.units_for_lines(bars)
        # Six engraved marks, only the opening number is a dot event.
        self.assertEqual(len(units), 6)
        fake_rows = [{
            "page": "1", "paper_w": "100", "paper_h": "100",
            "x1": str(10 + i * 10), "x2": str(16 + i * 10),
            "y1": "20", "y2": "28",
        } for i in range(6)]
        positions = chime_ringing.positions_from_sheet(fake_rows, units)
        self.assertEqual(len(positions), 1)

    def test_time_signature_is_read_from_the_source(self):
        self.assertEqual(
            chime_ringing.time_signature_from_source(r"\time 3/4"), (3, 4))
        self.assertEqual(
            chime_ringing.time_signature_from_source(r"\time 6/8"), (6, 8))
        self.assertIsNone(chime_ringing.time_signature_from_source("no time"))
        from fractions import Fraction
        self.assertEqual(
            chime_ringing.time_signature_from_measure(Fraction(3, 4)), (3, 4))
        self.assertEqual(
            chime_ringing.time_signature_from_measure(Fraction(1)), (4, 4))

    def test_volta_brackets_and_repeat_marks_follow_the_staff_spans(self):
        from fractions import Fraction
        from bells.chime_notemap import RepeatSpan, printed_chords
        # Four 3/4 bars: two-bar body, one-bar 1st ending, one-bar 2nd ending.
        heads = [
            self._head("0", 1, "0", 60, "3/4"),
            self._head("3/4", 2, "0", 62, "3/4"),
            self._head("3/2", 3, "0", 64, "3/4"),
            self._head("9/4", 4, "0", 65, "3/4"),
        ]
        span = RepeatSpan(
            start=Fraction(0), body_end=Fraction(3, 2), end=Fraction(3),
            count=2,
            alternatives=[
                (Fraction(3, 2), Fraction(9, 4), (1,)),
                (Fraction(9, 4), Fraction(3), (2,)),
            ])
        bars = chime_ringing.bars_from_chords(
            printed_chords(heads), repeats=[span], time_signature=(3, 4))
        self.assertEqual(len(bars), 4)
        self.assertTrue(bars[0].start_repeat)
        self.assertFalse(bars[0].end_repeat)
        self.assertEqual(bars[2].volta_start, "1.")
        self.assertTrue(bars[2].volta_end)
        self.assertTrue(bars[2].end_repeat)
        self.assertEqual(bars[3].volta_start, "2.")
        self.assertTrue(bars[3].volta_end)
        self.assertFalse(bars[3].end_repeat)
        self.assertTrue(bars[3].final)
        ly = chime_ringing.write_lilypond(
            "Repeat Test", bars, Path("/tmp/unused.ily"),
            Path("/tmp/ringing-v2-volta-test.ly"), time_signature=(3, 4))
        text = Path("/tmp/ringing-v2-volta-test.ly").read_text()
        self.assertIn("\\time 3/4", text)
        self.assertIn("start-repeat", text)
        self.assertIn("end-repeat", text)
        self.assertIn('(volta "1.")', text)
        self.assertIn('(volta "2.")', text)
        self.assertEqual(ly, 4)


class ChimeRingingEvenLayoutTests(unittest.TestCase):
    """Ringing v4: even beat columns, real bar lines, balanced lines."""

    @staticmethod
    def _bar(n, texts, length="1/4"):
        from fractions import Fraction
        Bar, Syllable = chime_ringing.Bar, chime_ringing.Syllable
        return Bar(n, [Syllable(t, Fraction(length), t == chime_ringing.REST_MARK,
                                is_hold=t == chime_ringing.HOLD_MARK)
                       for t in texts])

    def _bars(self, count, texts=("1", "2", "3", "4")):
        return [self._bar(i + 1, texts) for i in range(count)]

    def _write(self, bars, ts=(4, 4)):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "r.ly"
            n = chime_ringing.write_lilypond(
                "Even", bars, Path(tmp) / "hook.ily", dest, ts)
            return dest.read_text(), n

    def test_bars_are_shared_evenly_so_the_last_line_is_not_half_empty(self):
        for count, expect in [(1, [1]), (3, [3]), (4, [4]), (5, [3, 2]),
                              (9, [3, 3, 3]), (13, [4, 3, 3, 3]),
                              (16, [4, 4, 4, 4]), (17, [4, 4, 3, 3, 3]),
                              (19, [4, 4, 4, 4, 3])]:
            bars = self._bars(count)
            lines = chime_ringing.pack_lines(bars)
            self.assertEqual([len(line) for line in lines], expect, count)
            flat = [b for line in lines for b in line]
            self.assertEqual(flat, bars)               # same bars, same order
            sizes = [len(line) for line in lines]
            self.assertLessEqual(max(sizes) - min(sizes), 1 if count > 4 else 0)
        # A very wide bar still gets a line of its own rather than failing.
        wide = self._bar(1, ["1"] * 20)
        self.assertEqual(chime_ringing.pack_lines([wide]), [[wide]])

    def test_every_beat_is_a_box_of_the_same_width(self):
        from fractions import Fraction
        Bar, Syllable = chime_ringing.Bar, chime_ringing.Syllable
        pair = Bar(2, [
            Syllable("7", Fraction(1, 8), False, slur_start=True),
            Syllable("1", Fraction(1, 8), False, slur_end=True),
            Syllable("2", Fraction(1, 4), False),
            Syllable(chime_ringing.REST_MARK, Fraction(1, 4), True),
            Syllable("1/4/6/8", Fraction(1, 4), False)])
        first = self._bar(1, ["1/8", "3", chime_ringing.HOLD_MARK, "5"])
        text, n = self._write([first, pair])
        half = chime_ringing.COLUMN_WIDTH / 2
        box = "\\pad-to-box #'(-%s . %s) #'(0 . 0)" % (half, half)
        # Eight beat-columns (the 7-1 quaver pair is one) all in a box.
        self.assertEqual(text.count(box), 8)
        self.assertEqual(text.count("\\markup"), 8 + 2)   # + the title and its gap
        self.assertIn("\\overtie", text)
        self.assertEqual(n, 3 + 4)       # not the hold or the rest; 7 and 1 are two

    def test_stacked_numbers_are_spaced_apart_not_a_fraction(self):
        text, _ = self._write([self._bar(1, ["1/6", "2/7", "1/4/8", "5"])])
        self.assertIn("baseline-skip . %s" % chime_ringing.STACK_PITCH, text)
        self.assertGreater(chime_ringing.STACK_PITCH, chime_ringing.DIGIT_HEIGHT * 1.3)
        # Stack members are separate strings, never "1/6" drawn as one mark.
        self.assertNotIn('"1/6"', text)
        self.assertIn('"1" "4" "8"', text)

    def test_a_dash_or_dot_sits_at_the_height_of_a_digit(self):
        text, _ = self._write([self._bar(1, [chime_ringing.REST_MARK, "1",
                                            chime_ringing.HOLD_MARK, "2"])])
        self.assertIn('\\transparent "0"', text)

    def test_bar_lines_cover_the_tallest_stack_on_their_line(self):
        one = chime_ringing.bar_extent(1)
        four = chime_ringing.bar_extent(4)

        def nums(extent):
            return [float(x) for x in extent.replace("#'(", "").rstrip(")").split(" . ")]
        (lo1, hi1), (lo4, hi4) = nums(one), nums(four)
        self.assertEqual(hi1, hi4)
        self.assertGreater(hi1, chime_ringing.ROW_TOP)         # starts above the top number
        self.assertLess(lo1, chime_ringing.ROW_TOP - chime_ringing.DIGIT_HEIGHT)
        self.assertLess(lo4, lo1 - 3 * chime_ringing.STACK_PITCH + 0.01)
        self.assertEqual(chime_ringing.line_rows([self._bar(1, ["1", "2/5", "3", "4"])]), 2)
        self.assertEqual(chime_ringing.line_rows([self._bar(1, ["1/4/6/8"])]), 4)
        # Line one has a 1-row stack and line two a 4-row stack.
        bars = self._bars(4) + self._bars(4, ("1/4/6/8", "2", "3", "4"))
        text, _ = self._write(bars)
        self.assertIn("BarLine.bar-extent = %s" % one, text)
        self.assertIn("Staff.BarLine.bar-extent = %s" % four, text)
        self.assertIn("BarLine.extra-spacing-width", text)

    def test_a_repeat_sign_at_the_start_of_a_tall_line_gets_a_tall_bar(self):
        short, tall = self._bars(4), self._bars(4, ("1/4/6/8", "2", "3", "4"))
        tall[0].start_repeat = True
        text, _ = self._write(short + tall)
        # The bar at the end of line one is also the |: of line two.
        before_break = text.split("\\break")[0]
        self.assertTrue(before_break.rstrip().endswith(
            "Staff.BarLine.bar-extent = %s" % chime_ringing.bar_extent(4)))
        plain = self._bars(4) + self._bars(4, ("1/4/6/8", "2", "3", "4"))
        text2, _ = self._write(plain)
        self.assertTrue(text2.split("\\break")[0].rstrip().endswith(
            "Staff.BarLine.bar-extent = %s" % chime_ringing.bar_extent(1)))

    def test_balanced_lines_fill_the_width_and_only_a_tiny_last_line_is_ragged(self):
        text, _ = self._write(self._bars(9))
        self.assertIn("ragged-last = ##f", text)
        text, _ = self._write(self._bars(1))
        self.assertIn("ragged-last = ##t", text)

    def test_marks_are_read_into_lines_by_their_tops(self):
        # A four-number stack hangs far below a single number on the same line,
        # so its middle is a long way down; its top is level with the others.
        def row(i, x, top, bottom):
            return {"index": str(i), "text": "x", "page": "1", "paper_w": "595",
                    "paper_h": "842", "x1": str(x), "x2": str(x + 5),
                    "y1": str(-bottom), "y2": str(-top)}
        rows = [row(0, 10, 100, 104), row(1, 20, 100, 124), row(2, 30, 100, 104),
                row(3, 10, 140, 144), row(4, 20, 140, 144)]
        order = chime_ringing.parse_ringing_tsv(
            "index\ttext\tpage\tpaper_w\tpaper_h\tx1\tx2\ty1\ty2\n"
            + "\n".join("\t".join(r[k] for k in (
                "index", "text", "page", "paper_w", "paper_h", "x1", "x2", "y1", "y2"))
                for r in rows) + "\n")
        self.assertEqual([r["index"] for r in order], ["0", "1", "2", "3", "4"])


@needs_lilypond
class ChimeRingingEvenLilypondTests(unittest.TestCase):
    """Engrave a v4 sheet with the real LilyPond and measure the columns."""

    def test_columns_are_evenly_spaced_and_tops_line_up(self):
        from fractions import Fraction
        Bar, Syllable = chime_ringing.Bar, chime_ringing.Syllable

        def bar(n, items):
            return Bar(n, [Syllable(t, Fraction(1, 4),
                                    t == chime_ringing.REST_MARK,
                                    is_hold=t == chime_ringing.HOLD_MARK)
                           for t in items])
        bars = []
        sets = [("1", "2", "3", "4"), ("1/4/6/8", "5", chime_ringing.REST_MARK, "3/5"),
                ("7", "6", "5", "4"), ("2/7", "1/6", "3", chime_ringing.HOLD_MARK)]
        for i in range(9):
            bars.append(bar(i + 1, sets[i % 4]))
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            ly = tmp / "ringing.ly"
            n = chime_ringing.write_lilypond(
                "Even", bars, CHIME_TOOLS / "chime-ringing-notemap.ily", ly, (4, 4))
            env = dict(os.environ, CHIME_NOTEMAP_OUT=str(tmp / "notemap.tsv"))
            done = subprocess.run(
                ["lilypond", "-I", str(CHIME_TOOLS), "-o", str(tmp / "r"), str(ly)],
                cwd=tmp, env=env, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr[-2000:])
            rows = chime_ringing.parse_ringing_tsv((tmp / "notemap.tsv").read_text())
        self.assertEqual(len(rows), 36)
        # Three lines of three bars: 12 beats each.
        by_line = {}
        for r in rows:
            by_line.setdefault(round(max(float(r["y1"]), float(r["y2"]))), []).append(r)
        lines = [by_line[k] for k in sorted(by_line, reverse=True)]
        self.assertEqual([len(line) for line in lines], [12, 12, 12])
        for line in lines:
            line.sort(key=lambda r: float(r["x1"]))
            widths = {round(float(r["x2"]) - float(r["x1"]), 2) for r in line}
            self.assertEqual(len(widths), 1, widths)     # every beat box is as wide
            centres = [(float(r["x1"]) + float(r["x2"])) / 2 for r in line]
            gaps = [b - a for a, b in zip(centres, centres[1:])]
            inside = [g for i, g in enumerate(gaps) if (i + 1) % 4]
            self.assertLess(max(inside) - min(inside), 0.05, gaps)   # even in a bar
            across = [g for i, g in enumerate(gaps) if not (i + 1) % 4]
            self.assertLess(max(across) - min(across), 0.05, gaps)
            self.assertGreater(min(across), max(inside))              # room at a bar line
            tops = {round(max(float(r["y1"]), float(r["y2"])), 1) for r in line}
            self.assertLessEqual(max(tops) - min(tops), 0.5, tops)    # tops are level
        self.assertEqual(n, 32)           # not the 2 rests or the 2 hold dots


@needs_poppler
class ChimeRingingSheetTests(ChimesRootMixin, TestCase):
    """A v3 bundle loads the ringing sheet, Print sheet, and the ringing note map."""

    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix="chime-ringing-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.csrf_client = Client(enforce_csrf_checks=True, REMOTE_ADDR=LOCAL)

    def token(self):
        r = self.csrf_client.get(reverse("chimes"))
        return r.cookies["csrftoken"].value

    def post_outputs(self, body):
        return self.csrf_client.post(
            reverse("chime_player_outputs"), json.dumps(body),
            content_type="application/json", REMOTE_ADDR=LOCAL,
            HTTP_X_CSRFTOKEN=self.token())

    def test_v3_bundle_loads_the_ringing_sheet_and_print_link(self):
        folder = add_ringing_pdf(make_bundle(self.tmp / "v3", title="Carol", slug="carol"))
        out = io.StringIO()
        call_command("chime_load", str(folder), stdout=out)
        t = ChimeTune.objects.get()
        self.assertEqual(t.available_styles(),
                         ["coloured", "black", "numbers", "ringing"])
        self.assertTrue(t.source_ringing)
        self.assertEqual(t.pages.count(), 4)
        self.assertIn("styles: coloured, black, numbers, ringing", out.getvalue())
        self.assertNotIn(chime_styles.MISSING_RINGING_NOTE, out.getvalue())
        t.render_pages(force=True)
        t.refresh_from_db()
        self.assertEqual(t.available_styles(),
                         ["coloured", "black", "numbers", "ringing"])
        page = self.client.get(reverse("chime_tune", args=[t.slug]))
        self.assertContains(page, "Ringing sheet")
        self.assertContains(page, "Print sheet")
        self.assertContains(page, "sheet.pdf")
        self.assertNotContains(page, chime_styles.MISSING_RINGING_NOTE)
        img = self.client.get(reverse("chime_image", args=[t.slug, 1]),
                              {"style": "ringing"})
        self.assertEqual(img.status_code, 200)
        self.assertEqual(b"".join(img.streaming_content)[:4], b"\x89PNG")
        pdf = self.client.get(reverse("chime_pdf", args=[t.slug]),
                              {"style": "ringing"})
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf["Content-Type"], "application/pdf")
        nm = self.client.get(reverse("chime_notemap", args=[t.slug]))
        self.assertEqual(nm.status_code, 200)
        body = nm.json()
        self.assertIn("style_events", body)
        self.assertEqual(len(body["style_events"]["ringing"]), len(body["events"]))
        r = self.post_outputs({"sheet_style": "ringing"})
        self.assertTrue(r.json()["ok"])
        self.assertEqual(r.json()["outputs"]["sheet_style"], "ringing")

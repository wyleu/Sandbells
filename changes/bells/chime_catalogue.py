"""Possible-song catalogue: book lists, paper-sheet photos, and a starter .ly.

The playable ChimeTune (sheet, MIDI, dot) is still made by ly2chime and
loaded by chime_load.  This module is the list of tunes the band may want,
the photos of the paper sheets, and a first .ly typed from bell numbers.

Stdlib only, so the number parser and the starter .ly can be tested
without Django.  The models and the admin live beside it.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path


# ---------------------------------------------------------------------------
# Constants (no magic numbers at the call sites)
# ---------------------------------------------------------------------------

SONG_VERSION_DEFAULT = 1
SONG_VERSION_MIN = 1
# tune.json key for the arrangement version.  Do not use "version": that
# already holds the bundle format (1, 2, …).
BUNDLE_SONG_VERSION_KEY = "song_version"

STATUS_LISTED = "listed"
STATUS_PHOTO = "photo"
STATUS_LY = "ly"
STATUS_CHECKED = "checked"
STATUS_BUILT = "built"
STATUS_DEFAULT = STATUS_LISTED
STATUS_CHOICES = (
    (STATUS_LISTED, "Not started"),
    (STATUS_PHOTO, "Photo uploaded"),
    (STATUS_LY, ".ly in progress"),
    (STATUS_CHECKED, "Checked"),
    (STATUS_BUILT, "Built"),
)
STATUS_LABELS = dict(STATUS_CHOICES)
STATUS_MAX = 16

SHEET_KIND_NUMBERS = "numbers"
SHEET_KIND_STAFF = "staff"
SHEET_KIND_OTHER = "other"
SHEET_KIND_DEFAULT = SHEET_KIND_OTHER
SHEET_KIND_CHOICES = (
    (SHEET_KIND_NUMBERS, "Numbers only (portrait)"),
    (SHEET_KIND_STAFF, "Staff and numbers (landscape)"),
    (SHEET_KIND_OTHER, "Other"),
)
SHEET_KIND_MAX = 16

# Written pitch inside  melody = \\transpose c c' { ... }
# (the later \\transpose c c, cancels the octave, so these names are the
# sounding pitches: bell 7 G3 is written g, bell 1 F4 is written f').
BELL_PITCHES = {
    1: "f'",
    2: "e'",
    3: "d'",
    4: "c'",
    5: "bf",
    6: "a",
    7: "g",
    8: "f",
}
BELL_MIN = 1
BELL_MAX = 8

DURATION_CROTCHET = 4
DURATION_QUAVER = 8
DEFAULT_KEY = "f \\major"
DEFAULT_TIME = "4/4"
DEFAULT_TEMPO = 140
LILYPOND_VERSION = "2.24.4"
STARTER_STAFF_SIZE = 20
BARS_PER_LINE = 4
COLOURS_ILY = "bell-colours.ily"
STARTER_LY_NAME = "starter.ly"
README_NAME = "README.txt"
PHOTOS_DIR_NAME = "photos"
OFF_BELL_PITCH = "c'"          # placeholder; a comment marks it
OFF_BELL_MARK = "?"

SEED_FILE = Path(__file__).resolve().parent / "data" / "chime_songbooks.json"
EXPECTED_SEED_SONGS = 109

# Admin help: how to type the numbers (plain language).
NUMBERS_HELP = (
    "Type the bell numbers as they appear on the paper sheet.\n"
    "\n"
    "• 1 to 8 are the bells.  Each one is a crotchet (a quarter note) "
    "until you say otherwise.\n"
    "• Write the notes of one bar together, with no spaces: 4443 means "
    "bells 4, 4, 4 and 3.\n"
    "• A space or a | starts a new bar.  A new line does the same.\n"
    "• - is a rest (a crotchet).  ---7 is three rests and then bell 7, "
    "which is how a pickup often starts.\n"
    "• (32) is a pair of quavers (eighth notes): bell 3 then bell 2.  "
    "You can put that pair in the middle of a bar, for example 7(56)7.\n"
    "• ? is a note that is not on the 8 bells.  The starter .ly puts a "
    "placeholder there for you to correct in Frescobaldi.\n"
    "\n"
    "Example (O Christmas Tree):\n"
    "7 4443 222 | 2 3(21) 7 344\n"
    "\n"
    "Timing is only a start (crotchets, and quavers for the marked pairs).  "
    "Correct the lengths by ear in Frescobaldi, then run ly2chime."
)


class ChimeNumbersError(ValueError):
    """The typed bell numbers could not be read.  The message says why."""


@dataclass(frozen=True)
class NumberEvent:
    """One rest, one bell, or one off-bell placeholder."""
    kind: str                    # "note", "rest", "off"
    bell: int | None             # 1-8 when kind is "note"
    duration: int                # 4 or 8
    pair_start: bool = False
    pair_end: bool = False

    def pitch(self) -> str:
        if self.kind == "rest":
            return "r"
        if self.kind == "off":
            return OFF_BELL_MARK
        return BELL_PITCHES[self.bell]


# ---------------------------------------------------------------------------
# Song version and bundle lookup
# ---------------------------------------------------------------------------

def normalise_song_version(value, default=SONG_VERSION_DEFAULT) -> int:
    """A version number of 1 or more, or default (blank, text, or too small)."""
    if value is None or value == "":
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if number >= SONG_VERSION_MIN else default


def song_version_from_bundle(meta: dict, explicit=None) -> int:
    """The arrangement version: the --song-version flag, else tune.json
    song_version, else 1.  The bundle format field "version" is ignored."""
    if explicit is not None and explicit != "":
        return normalise_song_version(explicit)
    if not isinstance(meta, dict):
        return SONG_VERSION_DEFAULT
    return normalise_song_version(meta.get(BUNDLE_SONG_VERSION_KEY))


def display_title(title: str, song_version: int = SONG_VERSION_DEFAULT) -> str:
    """The title, with (v2) etc. when it is not version 1."""
    if normalise_song_version(song_version) == SONG_VERSION_DEFAULT:
        return title
    return "%s (v%d)" % (title, int(song_version))


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------

_BAR_SPLIT = re.compile(r"[|\n]+")


def parse_bell_numbers(text: str) -> list[list[NumberEvent]]:
    """Turn the typed numbers into a list of bars, each a list of events.

    A space or a | (or a new line) starts a new bar.  Inside a bar, digits
    1-8 are crotchets, - is a rest, ? is an off-bell placeholder, and
    (32) is a pair of quavers.
    """
    if text is None:
        raise ChimeNumbersError("Type some bell numbers first.")
    raw = text.strip()
    if not raw:
        raise ChimeNumbersError("Type some bell numbers first.")

    bars: list[list[NumberEvent]] = []
    # Split on | and newlines first, then on whitespace, so both
    # "7 4443" and "7 | 4443" make two bars.
    for chunk in _BAR_SPLIT.split(raw):
        for token in chunk.split():
            events = _parse_bar_token(token)
            if events:
                bars.append(events)
    if not bars:
        raise ChimeNumbersError("Type some bell numbers first.")
    return bars


def _parse_bar_token(token: str) -> list[NumberEvent]:
    events: list[NumberEvent] = []
    i = 0
    n = len(token)
    while i < n:
        ch = token[i]
        if ch == "(":
            end = token.find(")", i)
            if end < 0:
                raise ChimeNumbersError(
                    "The pair %s has no closing ).  Write a pair as (32)."
                    % token[i:])
            events.extend(_parse_pair(token[i + 1:end]))
            i = end + 1
            continue
        if ch == ")":
            raise ChimeNumbersError("A ) has no matching (.  Write a pair as (32).")
        if ch == "-":
            events.append(NumberEvent("rest", None, DURATION_CROTCHET))
            i += 1
            continue
        if ch == OFF_BELL_MARK:
            events.append(NumberEvent("off", None, DURATION_CROTCHET))
            i += 1
            continue
        if ch.isdigit():
            bell = int(ch)
            if bell < BELL_MIN or bell > BELL_MAX:
                raise ChimeNumbersError(
                    "0 is not a bell.  Use 1 to 8, or - for a rest.")
            events.append(NumberEvent("note", bell, DURATION_CROTCHET))
            i += 1
            continue
        raise ChimeNumbersError(
            "I do not understand %r in %s.  Use 1-8, -, ? or a pair such as (32)."
            % (ch, token))
    return events


def _parse_pair(inner: str) -> list[NumberEvent]:
    inner = inner.strip()
    if not inner:
        raise ChimeNumbersError("A pair () is empty.  Write two notes, for example (32).")
    # Allow (32) or (3 2) or (3-2) inside the brackets, but only two items.
    parts: list[str] = []
    buf = ""
    for ch in inner:
        if ch.isspace():
            if buf:
                parts.append(buf)
                buf = ""
            continue
        buf += ch
    if buf:
        parts.append(buf)
    # If it was written (32), parts is ["32"]; split into two symbols.
    symbols: list[str] = []
    for part in parts:
        if len(part) == 2 and all(c.isdigit() or c in "-?" for c in part):
            symbols.extend(list(part))
        else:
            symbols.append(part)
    if len(symbols) != 2:
        raise ChimeNumbersError(
            "A pair must have two notes, for example (32).  I found (%s)."
            % inner)
    events = []
    for i, sym in enumerate(symbols):
        evs = _parse_bar_token(sym)
        if len(evs) != 1:
            raise ChimeNumbersError(
                "A pair must have two notes, for example (32).  I found (%s)."
                % inner)
        ev = evs[0]
        events.append(NumberEvent(
            ev.kind, ev.bell, DURATION_QUAVER,
            pair_start=(i == 0), pair_end=(i == 1)))
    return events


def event_pitches(bars: list[list[NumberEvent]]) -> list[str]:
    """Written pitch names (and r / ?) in order, for tests."""
    return [ev.pitch() for bar in bars for ev in bar]


# ---------------------------------------------------------------------------
# Starter .ly
# ---------------------------------------------------------------------------

def _lily_string(text: str) -> str:
    return (text or "").replace("\\", "\\\\").replace('"', '\\"')


def _lily_note(ev: NumberEvent) -> str:
    if ev.kind == "rest":
        body = "r"
    elif ev.kind == "off":
        body = OFF_BELL_PITCH
    else:
        body = BELL_PITCHES[ev.bell]
    text = "%s%d" % (body, ev.duration)
    if ev.pair_start:
        text += "("
    if ev.pair_end:
        text += ")"
    if ev.kind == "off":
        text += "  % ? not on the 8 bells — correct this pitch"
    return text


def starter_ly(title: str, bars: list[list[NumberEvent]],
               tempo: int = DEFAULT_TEMPO) -> str:
    """A Frescobaldi starter .ly in the usual Sandbells template."""
    lines = []
    for i, bar in enumerate(bars):
        notes = " ".join(_lily_note(ev) for ev in bar)
        end = "  | \\break" if (i + 1) % BARS_PER_LINE == 0 and i + 1 < len(bars) else "  |"
        lines.append("  %s%s" % (notes, end))
    body = "\n".join(lines) if lines else "  r1  |"
    return _STARTER_TEMPLATE.format(
        version=LILYPOND_VERSION,
        title=_lily_string(title),
        staff_size=STARTER_STAFF_SIZE,
        colours=COLOURS_ILY,
        key=DEFAULT_KEY,
        time=DEFAULT_TIME,
        tempo=int(tempo),
        melody=body,
    )


_STARTER_TEMPLATE = """\
\\version "{version}"
\\language "english"
#(set-global-staff-size {staff_size})

\\header {{
  title = "{title}"
  tagline = "Sandbells"
}}
\\include "{colours}"

% Starter .ly from the typed bell numbers.  Timing is only a start:
% crotchets, and quavers for pairs written as (32).  Correct the lengths
% by ear, then build with tools/chimes/ly2chime.
%
% The two \\transpose forms cancel: the names inside melody are the
% sounding pitches (bell 1 F4 = f', bell 7 G3 = g, bell 8 F3 = f).

% A simple final bar line; ly2chime will replace this when it rebuilds.
bellEnd =
#(define-music-function (music) (ly:music?)
   #{{ \\bar "|." #}})

melody = \\transpose c c' {{
  \\key {key}
  \\time {time}
  \\tempo 4 = {tempo}

{melody}
}}

bellTune = {{
  \\override NoteHead.color = #color-notehead
  \\clef "treble_8"
  \\numericTimeSignature
  \\transpose c c, {{ \\melody }}
  \\bellEnd \\melody
}}

\\score {{
  \\new Staff = "bells" \\with {{
    instrumentName = "Bells"
    midiInstrument = "tubular bells"
  }}
  \\new Voice = "bells" \\bellTune
  \\layout {{ }}
}}
\\score {{
  \\unfoldRepeats {{ \\bellTune }}
  \\midi {{
    \\tempo 4 = {tempo}
  }}
}}
"""


def starter_ly_from_text(title: str, text: str, tempo: int = DEFAULT_TEMPO) -> str:
    """Parse the typed numbers and return a starter .ly, or raise."""
    return starter_ly(title, parse_bell_numbers(text), tempo=tempo)


# ---------------------------------------------------------------------------
# Download pack (zip)
# ---------------------------------------------------------------------------

def short_name(title: str, song_version: int = SONG_VERSION_DEFAULT) -> str:
    """A folder-friendly name: god-rest-ye-merry-gentlemen or …-v2."""
    from django.utils.text import slugify  # only when Django is present

    base = slugify(title) or "song"
    version = normalise_song_version(song_version)
    if version == SONG_VERSION_DEFAULT:
        return base
    return "%s-v%d" % (base, version)


def pack_readme(title: str, song_version: int, slug: str,
                has_starter: bool, photo_names: list[str]) -> str:
    version_note = ""
    if normalise_song_version(song_version) != SONG_VERSION_DEFAULT:
        version_note = (
            "This is version %d of the title (for a second arrangement of "
            "the same name).\n"
            "When you load the bundle, use:  --song-version %d\n"
            % (int(song_version), int(song_version)))
    starter_note = (
        "starter.ly is a first draft from the typed bell numbers.  Open it "
        "in Frescobaldi (keep %s next to it), correct the timing by ear, "
        "then build:\n" % COLOURS_ILY
        if has_starter else
        "There is no starter .ly yet.  Type the bell numbers on the song "
        "page, or write the .ly yourself in Frescobaldi, then build:\n"
    )
    photos = "\n".join("  photos/%s" % n for n in photo_names) or "  (none yet)"
    return (
        "Sandbells work pack: %s\n"
        "\n"
        "%s"
        "%s"
        "  cd ~/Code/Sandbells-chimes\n"
        "  tools/chimes/ly2chime ~/Documents/sandbells-docs/chimes/%s.ly "
        "--slug %s\n"
        "  scp ~/chime-bundles/%s.chime.zip sandbells@sandbells2.local:/tmp/\n"
        "\n"
        "Then on sandbells2, load the zip and, in admin, set this song's "
        "Playable tune to the one that was just loaded.\n"
        "\n"
        "Paper photos in this pack:\n"
        "%s\n"
        "\n"
        "How to type bell numbers (also on the song page):\n"
        "\n"
        "%s\n"
        % (display_title(title, song_version), version_note, starter_note,
           slug, slug, slug, photos, NUMBERS_HELP)
    )


def build_pack_zip(title: str, song_version: int, slug: str,
                   starter_text: str | None,
                   colours_bytes: bytes | None,
                   photos: list[tuple[str, bytes]],
                   recording: tuple[str, bytes] | None = None) -> bytes:
    """A zip: README, optional starter .ly and bell-colours.ily, photos."""
    buf = io.BytesIO()
    root = slug or short_name(title, song_version)
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "%s/%s" % (root, README_NAME),
            pack_readme(title, song_version, root, bool(starter_text),
                        [name for name, _ in photos]))
        if starter_text:
            z.writestr("%s/%s" % (root, STARTER_LY_NAME), starter_text)
        if colours_bytes and starter_text:
            z.writestr("%s/%s" % (root, COLOURS_ILY), colours_bytes)
        for name, data in photos:
            z.writestr("%s/%s/%s" % (root, PHOTOS_DIR_NAME, Path(name).name), data)
        if recording:
            z.writestr("%s/%s" % (root, Path(recording[0]).name), recording[1])
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Seed data
# ---------------------------------------------------------------------------

def load_seed(path: Path | None = None) -> list[dict]:
    """The four book lists: [{slug, name, order, songs: [{page, title}]}]."""
    data = json.loads((path or SEED_FILE).read_text())
    return list(data["books"])


def seed_song_count(books: list[dict] | None = None) -> int:
    return sum(len(b["songs"]) for b in (books if books is not None else load_seed()))

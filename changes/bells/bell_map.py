"""The 8 Sandbach bells: one table for chimes, ingest and the mapping page.

Tower MIDI range, the same as sandswing ring.NOTES and events
MIDI_NOTE_TO_CH: bell 1 (treble) is F4 = MIDI 65, down to bell 8 (tenor)
F3 = MIDI 53.  This is the only place those MIDI numbers are written.

Each bell's identity (its cable colour: name, hue, saturation) is BELL_IDENTITY in
changes/bells/static/js/bell_band.js, the front-page list; bell_colour.py has the one
rule that turns it into the screen, print and LED colours.  A matching fallback is
used if that file is not found.

Stdlib only, no Django: tools/chimes (ly2chime, zss2ly, chime-build) and
the Django apps both import this.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

try:                                   # inside Django: bells.bell_colour
    from . import bell_colour
except ImportError:                    # tools/chimes: plain module on sys.path
    import bell_colour

# (bell number, MIDI note, note name).  Bell 1 = treble, bell 8 = tenor.
# sandswing src/ring.py NOTES and events.constants.MIDI_NOTE_TO_CH must match.
BELLS = (
    (1, 65, "F4"),
    (2, 64, "E4"),
    (3, 62, "D4"),
    (4, 60, "C4"),
    (5, 58, "Bb3"),
    (6, 57, "A3"),
    (7, 55, "G3"),
    (8, 53, "F3"),
)

MIDI_TO_BELL = {midi: number for number, midi, _name in BELLS}
BELL_TO_MIDI = {number: midi for number, midi, _name in BELLS}
NAMES = {number: name for number, _midi, name in BELLS}
MIDI_NAMES = {midi: name for _number, midi, name in BELLS}
MIDI_NOTES = tuple(midi for _number, midi, _name in BELLS)
MIDI_NOTE_TO_CH = {midi: number for number, midi, _name in BELLS}
# sandswing ring.open_midi: adafruit out_channel=0 is MIDI channel 1.
USB_MIDI_CHANNEL = 1
# Sounds an octave below the written staff position, so F4..F3 sit where
# F5..F4 sat on concert treble.  Sounding pitch (MIDI) is still the tower range.
CLEF = "treble_8"
OCTAVE = 12
# LilyPond octave 0 is C4..B4; MIDI 60 is C4.
LILY_OCTAVE_OF_C4 = 5          # midi // 12 - this = LilyPond octave
# F-major bell pitch classes, including Bb (not A#): C D E F G A Bb
# step 0=C .. 6=B, alteration in LilyPond semitones (flat = -0.5).
_SPELLING_PC = {
    0: (0, 0.0),
    2: (1, 0.0),
    4: (2, 0.0),
    5: (3, 0.0),
    7: (4, 0.0),
    9: (5, 0.0),
    10: (6, -0.5),
}
PITCH_CLASSES = frozenset(_SPELLING_PC)
# Shift search: enough to bring any MIDI note 0..127 into F4..F3.
_SHIFT_OCTAVES = range(-6, 7)

# The screen colours of the fallback identity (bell_colour.IDENTITY_FALLBACK), used only
# if bell_band.js is not found.
COLOURS_FALLBACK = {number: bell_colour.screen_hex(identity)
                    for number, identity in bell_colour.IDENTITY_FALLBACK.items()}

_identity_cache = None


def is_bell(midi: int) -> bool:
    return midi in MIDI_TO_BELL


def is_bell_pitch_class(midi: int) -> bool:
    return (midi % OCTAVE) in PITCH_CLASSES


def spelling(midi: int):
    """LilyPond (octave, step, alteration) for a bell MIDI note.

    Octave 0 is C4..B4.  Only the eight bell spellings (Bb, not A#).
    """
    try:
        step, alt = _SPELLING_PC[midi % OCTAVE]
    except KeyError:
        raise ValueError("MIDI %d is not a bell pitch class" % midi)
    return (midi // OCTAVE - LILY_OCTAVE_OF_C4, step, alt)


def spellings():
    """midi -> (octave, step, alteration) for every bell."""
    return {midi: spelling(midi) for midi in MIDI_NOTES}


def scheme_bell_of_midi() -> str:
    """Scheme association list ((midi . bell) ...) for a generated .ly."""
    return "'(%s)" % " ".join("(%d . %d)" % (midi, number) for number, midi, _n in BELLS)


def lily_transpose(shift: int) -> str:
    """A LilyPond \\transpose command that moves sounding pitch by shift (a multiple of 12).

    Empty string if shift is 0.  \\transpose c c, is down one octave, \\transpose c c' up one.
    """
    if shift % OCTAVE:
        raise ValueError("shift must be a whole number of octaves, not %d" % shift)
    if shift == 0:
        return ""
    octaves = shift // OCTAVE
    dest = "c" + ("'" * octaves if octaves > 0 else "," * (-octaves))
    return "\\transpose c %s" % dest


def fold_shift(midis) -> int | None:
    """Whole-tune shift (a multiple of 12) that puts every bell-class note in range.

    Notes that are not a bell pitch class are ignored here (they are never
    auto-changed).  0 if a shift is not needed, or if there are no bell-class
    notes.  None if no single shift fits all bell-class notes.
    """
    bell_notes = [n for n in midis if is_bell_pitch_class(n)]
    if not bell_notes:
        return 0
    allowed = set(MIDI_NOTES)
    found = [sh for sh in (octaves * OCTAVE for octaves in _SHIFT_OCTAVES)
             if all((n + sh) in allowed for n in bell_notes)]
    if not found:
        return None
    return min(found, key=lambda s: (abs(s), s))


def nearest_bells(midi: int) -> list:
    """The bell or bells closest in semitones: [(distance, number, name, midi), ...]."""
    rows = sorted((abs(m - midi), number, name, m) for number, m, name in BELLS)
    best = rows[0][0]
    return [r for r in rows if r[0] == best]


def range_label() -> str:
    """Plain list of the eight written names, treble to tenor."""
    return " ".join(name for _n, _m, name in BELLS)


def _bell_band_candidates():
    out = []
    envf = os.environ.get("SANDBELLS_BELL_BAND")
    if envf:
        out.append(Path(envf))
    roots = []
    for e in ("SANDBELLS", "SANDBELLS_ROOT"):
        if os.environ.get(e):
            roots.append(Path(os.environ[e]))
    here = Path(__file__).resolve()
    # this file is changes/bells/bell_map.py: parents[2] is the Sandbells root
    roots.append(here.parents[2])
    if here.parent.name == "bells":
        out.append(here.parent / "static" / "js" / "bell_band.js")
    roots += [
        Path.home() / "Code" / "Sandbells-chimes",
        Path.home() / "Code" / "Sandbells",
        Path.home() / "Sandbells",
    ]
    rel = Path("changes") / "bells" / "static" / "js" / "bell_band.js"
    out.extend(r / rel for r in roots)
    return out


def parse_bell_identity(text: str):
    """BELL_IDENTITY in bell_band.js -> {bell number: {"name", "hue", "sat"[, "light"]}}, or None
    if it is not there complete."""
    m = re.search(r"BELL_IDENTITY\s*=\s*\{(.*?)\n\s*\};", text, re.S)
    if not m:
        return None
    found = {}
    for number, body in re.findall(r"(\d+)\s*:\s*\{([^}]*)\}", m.group(1)):
        fields = {}
        for key, value in re.findall(r'(\w+)\s*:\s*("[^"]*"|-?\d+)', body):
            fields[key] = value.strip('"') if value.startswith('"') else int(value)
        if not {bell_colour.KEY_NAME, bell_colour.KEY_HUE, bell_colour.KEY_SAT} <= set(fields):
            return None
        found[int(number)] = fields
    if set(found) != set(range(1, 9)):
        return None
    return found


def identities():
    """-> (bell_number -> identity dict, source description)."""
    global _identity_cache
    if _identity_cache is not None:
        return _identity_cache
    seen = set()
    for p in _bell_band_candidates():
        try:
            p = p.resolve()
        except OSError:
            continue
        if p in seen or not p.is_file():
            continue
        seen.add(p)
        got = parse_bell_identity(p.read_text())
        if got:
            _identity_cache = (got, str(p))
            return _identity_cache
    _identity_cache = (dict(bell_colour.IDENTITY_FALLBACK),
                       "embedded fallback (bell_band.js not found)")
    return _identity_cache


def colours():
    """-> (bell_number -> screen '#rrggbb', source description): the front page's colours."""
    found, src = identities()
    return {n: bell_colour.screen_hex(i) for n, i in found.items()}, src


def print_colours():
    """-> (bell_number -> '#rrggbb' for LilyPond noteheads on white paper, source)."""
    found, src = identities()
    return {n: bell_colour.print_hex(i) for n, i in found.items()}, src


def led_colours():
    """-> (bell_number -> (r, g, b) for an RGB LED, source)."""
    found, src = identities()
    return {n: bell_colour.led_rgb(i) for n, i in found.items()}, src


def cable_names():
    """-> {bell number: the cable colour's name}."""
    return {n: i[bell_colour.KEY_NAME] for n, i in identities()[0].items()}

"""Ringing sheet: large serif bell numbers, one mark per beat.

Built from the same .ly as the staff styles (the coloured note-head table
gives pitch, rhythm, bar and volta).  The page is A4 portrait: an
underlined title, a stacked time signature at the start, and about four
bars to a line of numbers on a single rhythm line.  Each beat is one
column: the bell number sits on the beat a note starts; a further held
beat is a centred dot; a rest is a short dash for each beat.  Two
quavers (or a dotted quaver and a semiquaver) share one beat under an
arc.  Repeat bar marks and 1st/2nd-time brackets follow the staff
score.  Chords are stacked vertically (highest bell at the top), centred
on the beat, so a 4-note chord takes the same beat width as a
single number.  Bell numbers use the same whole-tune octave fold
as ly2chime, so a master written an octave above the tower (F5
for bell 1, and so on) still maps.  Bar lines run through the
row of numbers.

The dancing-dot map is taken from the visible numbers only (held-beat
dots and rest dashes are not events), then checked against the coloured
run (one event per chord).  Stdlib only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

try:                                   # inside Django
    from . import bell_map
    from . import chime_notemap
    from . import chime_styles
except ImportError:                    # chime-build
    import bell_map
    import chime_notemap
    import chime_styles

# Layout (also written into the generated .ly, so the numbers stay large
# enough to read across the room).
PAPER_SIZE = "a4"                      # portrait; the staff sheets are landscape
BARS_PER_LINE = 4
# A busy bar (wide 1/4/6/8 chords) uses more of the line; stop adding
# bars once this many beat-columns would be on it.  Four 4/4 bars is 16.
LINE_SYLLABLE_BUDGET = 16
MARGIN_MM = 16
TITLE_FONT_SIZE = 7                    # LilyPond font-size steps (readable title)
NUMBER_FONT_SIZE = 9                   # large serif numbers
TIME_SIG_FONT_SIZE = 5                 # stacked 4/4 (etc.) at the start
TITLE_GAP = 2                          # \markup \vspace after the title
SYSTEM_BASIC_DISTANCE = 22
SYSTEM_MINIMUM_DISTANCE = 18
SYSTEM_PADDING = 3
SYSTEM_STRETCHABILITY = 40
# Staff line is hidden; bar lines run down through the lyric row.
# LilyPond staff-space units: 0 is the (omitted) staff line, lyrics sit below.
BARLINE_EXTENT = "#'(-12 . 2)"
BARLINE_HAIR_THICKNESS = 2.4
BARLINE_THICK_THICKNESS = 5.0
STAFF_SIZE = 22
FONT_NAME = "TeXGyre Schola"           # LilyPond 2.24 ships this serif
REST_MARK = "\u2013"                   # short en-dash, one per rest beat
HOLD_MARK = "\u00b7"                   # centred dot, one per held beat
LABEL_JOIN = "/"                       # same chord label as the staff lyrics
QUAVER = Fraction(1, 8)
DEFAULT_MEASURE = Fraction(1)          # 4/4 when the bar length cannot be read
DEFAULT_TIME_SIGNATURE = (4, 4)
LILYPOND_VERSION = "2.24.4"
STYLE_MAPS_KEY = "style_maps"          # extra maps in notemap.json (ringing)
TIME_SIGNATURE_RE = re.compile(r"\\time\s+(\d+)\s*/\s*(\d+)")
# A gap smaller than this is still the same tie continuation.
TIE_SLACK = Fraction(1, 32)


class RingingError(ValueError):
    """The ringing sheet could not be built from the note-head table."""


@dataclass
class Syllable:
    """One visible mark: a bell number, a chord label, a hold-dot, or a rest."""
    text: str
    length: Fraction
    is_rest: bool
    is_hold: bool = False
    chord: object = None               # PrintedChord, or None for a rest
    slur_start: bool = False           # first of a same-beat group under an arc
    slur_end: bool = False


@dataclass
class Bar:
    number: int
    syllables: list = field(default_factory=list)
    start: Fraction = Fraction(0)
    measure: Fraction = DEFAULT_MEASURE
    time_signature: tuple | None = None
    start_repeat: bool = False         # |: at the start of this bar
    end_repeat: bool = False           # :| at the end of this bar
    volta_start: str = ""              # e.g. "1." or "2."
    volta_end: bool = False            # close the bracket at the end
    final: bool = False                # final bar line |.

    @property
    def width(self) -> int:
        """How many beat-columns this bar uses (a chord is one column)."""
        return len(units_in_bar(self))


@dataclass
class Sounding:
    """A printed attack and the sounding length through any following ties."""
    start: Fraction
    end: Fraction
    chord: object
    pitches: tuple


def _is_event(syllable: Syllable) -> bool:
    """True for a number the dancing dot may land on (not a hold or a rest)."""
    return not syllable.is_rest and not syllable.is_hold


def tune_fold_shift(midis) -> int:
    """The same whole-tune octave shift ly2chime applies, or 0 if none fits."""
    midis = list(midis or [])
    if not midis:
        return 0
    shift = bell_map.fold_shift(midis)
    return 0 if shift is None else shift


def bell_parts(pitches, shift=0) -> list:
    """Bell numbers, highest first; off-bell notes (after the fold) are '?'."""
    parts = []
    for midi in sorted(set(pitches), reverse=True):
        n = chime_notemap.BELL_NUMBER.get(midi + shift)
        parts.append(str(n) if n is not None else "?")
    return parts


def bell_label(pitches, shift=0) -> str:
    """The plain staff-sheet label: highest bell first, off-bell notes as '?'."""
    parts = bell_parts(pitches, shift=shift)
    return LABEL_JOIN.join(parts) if parts else REST_MARK


def _most_common(values):
    counts = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    return max(counts, key=lambda v: (counts[v], v))


def measure_length(chords: list, default=DEFAULT_MEASURE) -> Fraction:
    """Length of a full bar, from the starts of successive bars."""
    starts = {}
    for c in chords:
        bar = c.heads[0].bar
        start = c.moment - c.heads[0].bar_pos
        starts.setdefault(bar, start)
    deltas = []
    nums = sorted(starts)
    for a, b in zip(nums, nums[1:]):
        d = starts[b] - starts[a]
        if d > 0:
            deltas.append(d)
    return _most_common(deltas) if deltas else default


def time_signature_from_source(text: str):
    """The first \\time N/M in a LilyPond source, or None if there is none."""
    m = TIME_SIGNATURE_RE.search(text or "")
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)))


def time_signature_from_measure(measure: Fraction,
                                default=DEFAULT_TIME_SIGNATURE):
    """Infer N/M from a bar length (4/4, 3/4, 6/8, …)."""
    if measure is None or measure <= 0:
        return default
    for den in (4, 8, 2, 16):
        beats = measure * den
        if beats.denominator == 1 and beats > 0:
            return (int(beats), den)
    return default


def beat_length(time_signature) -> Fraction:
    """One counted beat: the lower number of the time signature as a duration."""
    _num, den = time_signature or DEFAULT_TIME_SIGNATURE
    if den <= 0:
        den = DEFAULT_TIME_SIGNATURE[1]
    return Fraction(1, den)


def sounding_events(heads: list) -> list:
    """Printed chords with length extended through tied-to notes."""
    printed = chime_notemap.printed_chords(heads)
    tied = [h for h in heads if h.tied]
    events = []
    used = set()
    for c in printed:
        start = c.moment
        length = c.heads[0].length or QUAVER
        end = start + length
        while True:
            nxt = [h for h in tied if h.moment == end and id(h) not in used]
            if not nxt:
                nxt = [h for h in tied
                       if end < h.moment < end + TIE_SLACK and id(h) not in used]
            if not nxt:
                break
            moment = min(h.moment for h in nxt)
            group = [h for h in nxt if h.moment == moment]
            for h in group:
                used.add(id(h))
            end = moment + (group[0].length or QUAVER)
        events.append(Sounding(start=start, end=end, chord=c, pitches=c.pitches))
    return events


def _bar_starts_from_heads(heads: list) -> list:
    """Unique bar-start moments in written (folded) order, with bar numbers."""
    starts = {}
    for h in heads:
        pos = h.bar_pos if h.bar_pos >= 0 else Fraction(0)
        starts.setdefault(h.moment - pos, h.bar)
    return [(moment, starts[moment]) for moment in sorted(starts)]


def _bar_starts_from_chords(chords: list) -> list:
    starts = {}
    for c in chords:
        pos = c.heads[0].bar_pos
        if pos < 0:
            pos = Fraction(0)
        starts.setdefault(c.moment - pos, c.heads[0].bar)
    return [(moment, starts[moment]) for moment in sorted(starts)]


def _beats_for_bar(bar_start, measure, beat, events, fill_trailing_rests=True,
                   shift=0):
    """One mark per beat: a number, a same-beat group under an arc, a hold, or a dash."""
    syllables = []
    if beat <= 0 or measure <= 0:
        return syllables
    t = bar_start
    bar_end = bar_start + measure
    slack = beat / 8
    while t < bar_end - slack:
        t_end = min(t + beat, bar_end)
        slot = t_end - t
        starting = sorted(
            (e for e in events if t <= e.start < t_end),
            key=lambda e: e.start)
        holding = [e for e in events if e.start < t < e.end]
        if starting:
            if len(starting) == 1:
                e = starting[0]
                syllables.append(Syllable(
                    bell_label(e.pitches, shift=shift), slot, False, chord=e.chord))
            else:
                for i, e in enumerate(starting):
                    s = Syllable(
                        bell_label(e.pitches, shift=shift), e.end - e.start, False,
                        chord=e.chord)
                    if i == 0:
                        s.slur_start = True
                    if i == len(starting) - 1:
                        s.slur_end = True
                    syllables.append(s)
        elif holding:
            syllables.append(Syllable(
                HOLD_MARK, slot, False, is_hold=True, chord=holding[0].chord))
        else:
            syllables.append(Syllable(REST_MARK, slot, True))
        t = t_end
    if not fill_trailing_rests:
        while syllables and syllables[-1].is_rest:
            syllables.pop()
    return syllables


def _volta_label(numbers, index: int) -> str:
    if numbers:
        return ", ".join(str(n) for n in numbers) + "."
    return "%d." % (index + 1)


def annotate_repeats(bars: list, repeats: list) -> None:
    """Mark |:, :| and 1st/2nd-time brackets from the staff RepeatSpans."""
    if not bars or not repeats:
        return

    def end_moment(bar: Bar) -> Fraction:
        return bar.start + bar.measure

    def covers_end(bar: Bar, moment: Fraction) -> bool:
        return bar.start < moment and (
            end_moment(bar) == moment or bar.start < moment <= end_moment(bar))

    for span in repeats:
        for bar in bars:
            if bar.start == span.start:
                bar.start_repeat = True
            if not span.alternatives and covers_end(bar, span.end):
                bar.end_repeat = True
            for i, alt in enumerate(span.alternatives):
                a0, a1, nums = alt[0], alt[1], alt[2]
                if bar.start == a0:
                    bar.volta_start = _volta_label(nums, i)
                if covers_end(bar, a1):
                    bar.volta_end = True
                    if i == 0:
                        bar.end_repeat = True


def _bars_from_starts(starts, measure, ts, events, shift=0) -> list:
    beat = beat_length(ts)
    last_i = len(starts) - 1
    out = []
    for i, (bar_start, number) in enumerate(starts):
        if i < last_i:
            this_measure = starts[i + 1][0] - bar_start
        else:
            this_measure = measure
        if this_measure <= 0:
            this_measure = measure
        syllables = _beats_for_bar(
            bar_start, this_measure, beat, events,
            fill_trailing_rests=(i != last_i), shift=shift)
        out.append(Bar(
            number, syllables, start=bar_start, measure=this_measure,
            time_signature=ts if i == 0 else None))
    if out and not out[-1].end_repeat:
        out[-1].final = True
    return out


def bars_from_heads(heads: list, repeats=None, time_signature=None) -> list:
    """Written bars, one mark per beat, with ties continuing as hold-dots."""
    if not heads:
        raise RingingError("no printed chords to make a ringing sheet from")
    printed = chime_notemap.printed_chords(heads)
    if not printed:
        raise RingingError("no printed chords to make a ringing sheet from")
    measure = measure_length(printed)
    ts = time_signature or time_signature_from_measure(measure)
    if time_signature is not None:
        measure = Fraction(time_signature[0], time_signature[1])
    events = sounding_events(heads)
    shift = tune_fold_shift(m for e in events for m in e.pitches)
    bars = _bars_from_starts(_bar_starts_from_heads(heads), measure, ts, events,
                             shift=shift)
    annotate_repeats(bars, repeats or [])
    if bars and not bars[-1].end_repeat:
        bars[-1].final = True
    return bars


def bars_from_chords(chords: list, repeats=None, time_signature=None,
                     heads=None) -> list:
    """Written bars from printed chords (no tie continuation unless heads given)."""
    if heads is not None:
        return bars_from_heads(heads, repeats=repeats,
                               time_signature=time_signature)
    if not chords:
        raise RingingError("no printed chords to make a ringing sheet from")
    measure = measure_length(chords)
    ts = time_signature or time_signature_from_measure(measure)
    if time_signature is not None:
        measure = Fraction(time_signature[0], time_signature[1])
    events = []
    for c in chords:
        length = c.heads[0].length or QUAVER
        events.append(Sounding(
            start=c.moment, end=c.moment + length, chord=c, pitches=c.pitches))
    shift = tune_fold_shift(m for e in events for m in e.pitches)
    bars = _bars_from_starts(_bar_starts_from_chords(chords), measure, ts, events,
                             shift=shift)
    annotate_repeats(bars, repeats or [])
    if bars and not bars[-1].end_repeat:
        bars[-1].final = True
    return bars


def pack_lines(bars: list, bars_per_line=BARS_PER_LINE,
               budget=LINE_SYLLABLE_BUDGET) -> list:
    """Groups of about four bars; fewer when a line would have too many beats."""
    lines, current, used = [], [], 0
    for bar in bars:
        w = bar.width
        if current and (len(current) >= bars_per_line or used + w > budget):
            lines.append(current)
            current, used = [], 0
        current.append(bar)
        used += w
    if current:
        lines.append(current)
    return lines


def _lily_string(text: str) -> str:
    return '"%s"' % text.replace("\\", "\\\\").replace('"', '\\"')


def _lily_column(text: str) -> str:
    """One beat: a single mark, or a vertical stack of up to four bell numbers."""
    parts = text.split(LABEL_JOIN) if LABEL_JOIN in text else [text]
    if len(parts) == 1:
        body = _lily_string(parts[0])
    else:
        body = "\\center-column { %s }" % " ".join(_lily_string(p) for p in parts)
    # Top-align so a single number sits on the same line as a chord's
    # highest bell, and hold-dots stay on that line.
    return "\\general-align #Y #UP %s" % body


def _lily_lyric(syllable: Syllable) -> str:
    """One beat-column, padded so neighbours do not run together."""
    return "\\markup { \\pad-x #0.45 %s }" % _lily_column(syllable.text)


def _lily_group(group: list) -> str:
    """One lyric grob: a single mark, or an arc over the numbers that share a beat."""
    if len(group) == 1:
        return _lily_lyric(group[0])
    # Already inside \markup, so the pair is commands, not a nested \markup.
    # A little space between the pair so "7 1" is not read as "71".
    inner = " \\hspace #0.7 ".join(_lily_column(s.text) for s in group)
    return "\\markup { \\pad-x #0.45 \\overtie \\line { %s } }" % inner


def units_in_bar(bar: Bar) -> list:
    """Syllables as engraved: a same-beat group is one mark with an arc over it."""
    units = []
    syl, k = bar.syllables, 0
    while k < len(syl):
        s = syl[k]
        if s.slur_start:
            group = [s]
            k += 1
            while k < len(syl):
                group.append(syl[k])
                k += 1
                if group[-1].slur_end:
                    break
            units.append(group)
        else:
            units.append([s])
            k += 1
    return units


def layout_units(bars: list) -> list:
    """Syllables as engraved, with a placeholder after each bar (not written)."""
    units = []
    for bar in bars:
        units.extend(units_in_bar(bar))
        units.append(None)
    return units


def _repeat_cmd(cmds: list) -> str:
    return "\\set Score.repeatCommands = #'(%s)" % " ".join(cmds)


def _cmds_at_barline(prev: Bar | None, bar: Bar | None) -> list:
    """LilyPond repeatCommands for the barline between prev and bar."""
    cmds = []
    if prev is not None:
        if prev.volta_end:
            cmds.append("(volta #f)")
        if prev.end_repeat:
            cmds.append("end-repeat")
    if bar is not None:
        if bar.start_repeat:
            cmds.append("start-repeat")
        if bar.volta_start:
            cmds.append("(volta %s)" % _lily_string(bar.volta_start))
    return cmds


def write_lilypond(title: str, bars: list, notemap_ily: Path, dest: Path,
                   time_signature=None) -> int:
    """Write the ringing-sheet .ly.  Returns how many numbered syllables it has."""
    lines = pack_lines(bars)
    ts = time_signature
    if ts is None and bars:
        ts = bars[0].time_signature
    if ts is None:
        ts = DEFAULT_TIME_SIGNATURE
    num, den = ts
    dur = str(den)
    voice, lyrics = [], []
    n_numbers = 0
    prev = None
    first_bar_done = False
    for i, line in enumerate(lines):
        for bar in line:
            cmds = _cmds_at_barline(prev, bar)
            if cmds:
                voice.append(_repeat_cmd(cmds))
            for group in units_in_bar(bar):
                voice.append("c" + dur)
                lyrics.append(_lily_group(group))
                n_numbers += sum(1 for s in group if _is_event(s))
            if not first_bar_done:
                voice.append(
                    "\\override Staff.TimeSignature.stencil = ##f")
                first_bar_done = True
            prev = bar
        if i < len(lines) - 1:
            voice.append("\\break")
    tail = _cmds_at_barline(prev, None)
    if tail:
        voice.append(_repeat_cmd(tail))
    if prev is not None and prev.final:
        voice.append('\\bar "|."')
    title_s = _lily_string(title)
    font_s = _lily_string(FONT_NAME)
    ily = notemap_ily.as_posix().replace("\\", "/")
    dest.parent.mkdir(parents=True, exist_ok=True)
    ragged_last = "##t" if (not lines or len(lines[-1]) < BARS_PER_LINE) else "##f"
    dest.write_text(
        "\\version \"%s\"\n"
        "\\include \"%s\"\n\n"
        "#(set-global-staff-size %s)\n\n"
        "\\header { title = ##f composer = ##f tagline = ##f }\n\n"
        "\\paper {\n"
        "  #(set-paper-size \"%s\")\n"
        "  indent = 0\n"
        "  short-indent = 0\n"
        "  left-margin = %d\\mm\n"
        "  right-margin = %d\\mm\n"
        "  top-margin = %d\\mm\n"
        "  bottom-margin = %d\\mm\n"
        "  page-count = 1\n"
        "  print-page-number = ##f\n"
        "  ragged-right = ##f\n"
        "  ragged-last = %s\n"
        "  ragged-bottom = ##f\n"
        "  ragged-last-bottom = ##f\n"
        "  system-system-spacing =\n"
        "    #'((basic-distance . %s) (minimum-distance . %s)\n"
        "       (padding . %s) (stretchability . %s))\n"
        "  markup-system-spacing =\n"
        "    #'((basic-distance . 8) (minimum-distance . 6)\n"
        "       (padding . 2) (stretchability . 8))\n"
        "}\n\n"
        "\\markup \\fill-line {\n"
        "  \\override #'(font-name . %s)\n"
        "  \\fontsize #%d \\underline \\bold %s\n"
        "}\n"
        "\\markup \\vspace #%s\n\n"
        "\\score {\n"
        "  <<\n"
        "    \\new Staff = \"ring\" \\with {\n"
        "      \\omit Clef\n"
        "      \\omit KeySignature\n"
        "      \\omit Score.BarNumber\n"
        "      \\omit Stem\n"
        "      \\omit Flag\n"
        "      \\omit Beam\n"
        "      \\omit Rest\n"
        "      \\omit Dots\n"
        "      \\omit Accidental\n"
        "      \\omit LedgerLineSpanner\n"
        "      \\override StaffSymbol.stencil = ##f\n"
        "      \\override BarLine.bar-extent = %s\n"
        "      \\override BarLine.hair-thickness = #%s\n"
        "      \\override BarLine.thick-thickness = #%s\n"
        "      \\override TimeSignature.style = #'numbered\n"
        "      \\override TimeSignature.font-size = #%d\n"
        "      \\override TimeSignature.Y-offset = #-4\n"
        "      \\override TimeSignature.extra-spacing-width = #'(0 . 1.8)\n"
        "    } \\new Voice = \"ring\" {\n"
        "      \\numericTimeSignature\n"
        "      \\time %d/%d\n"
        "      \\hideNotes\n"
        "      \\override NoteHead.no-ledgers = ##t\n"
        "      \\override Score.SpacingSpanner.shortest-duration-space = #3.2\n"
        "      \\override Score.NonMusicalPaperColumn."
        "line-break-permission = ##f\n"
        "      \\override Score.VoltaBracket.font-name = %s\n"
        "      \\override Score.VoltaBracket.font-size = #1\n"
        "      \\override Score.VoltaBracket.thickness = #2.0\n"
        "      %s\n"
        "    }\n"
        "    \\new Lyrics \\with {\n"
        "      \\override LyricText.font-name = %s\n"
        "      \\override LyricText.font-size = #%d\n"
        "      \\override LyricSpace.minimum-distance = #0.2\n"
        "      \\override VerticalAxisGroup.nonstaff-relatedstaff-spacing =\n"
        "        #'((basic-distance . 1.8) (minimum-distance . 1.5)\n"
        "           (padding . 0.45) (stretchability . 0))\n"
        "    } { \\lyricsto \"ring\" { %s } }\n"
        "  >>\n"
        "  \\layout {\n"
        "    \\context {\n"
        "      \\Score\n"
        "      \\omit BarNumber\n"
        "    }\n"
        "  }\n"
        "}\n" % (
            LILYPOND_VERSION, ily, STAFF_SIZE, PAPER_SIZE,
            MARGIN_MM, MARGIN_MM, MARGIN_MM, MARGIN_MM,
            ragged_last,
            SYSTEM_BASIC_DISTANCE, SYSTEM_MINIMUM_DISTANCE,
            SYSTEM_PADDING, SYSTEM_STRETCHABILITY,
            font_s, TITLE_FONT_SIZE, title_s, TITLE_GAP,
            BARLINE_EXTENT, BARLINE_HAIR_THICKNESS, BARLINE_THICK_THICKNESS,
            TIME_SIG_FONT_SIZE, num, den, font_s,
            " ".join(voice),
            font_s, NUMBER_FONT_SIZE,
            " ".join(lyrics),
        ))
    return n_numbers


def _reading_order(rows: list) -> list:
    """Top-to-bottom, then left-to-right, clustered into lines by vertical gap."""
    if not rows:
        return []
    prepared = []
    for r in rows:
        y1, y2 = float(r["y1"]), float(r["y2"])
        x1, x2 = float(r["x1"]), float(r["x2"])
        prepared.append(((int(r["page"]), -(y1 + y2) / 2, (x1 + x2) / 2), r,
                         abs(y2 - y1)))
    prepared.sort(key=lambda item: (item[0][0], item[0][1], item[0][2]))
    heights = sorted(h for _, _, h in prepared if h > 0)
    line_gap = (heights[len(heights) // 2] if heights else 1.0) * 2
    lines, current, last_y, last_page = [], [], None, None
    for (page, neg_y, _x), row, _h in prepared:
        if current and (page != last_page or abs(neg_y - last_y) > line_gap):
            current.sort(key=lambda item: item[0][2])
            lines.extend(r for _, r, _ in current)
            current = []
        current.append(((page, neg_y, _x), row, _h))
        last_y, last_page = neg_y, page
    if current:
        current.sort(key=lambda item: item[0][2])
        lines.extend(r for _, r, _ in current)
    return lines


def parse_ringing_tsv(text: str) -> list:
    """Lyric boxes from chime-ringing-notemap.ily, in reading order."""
    import csv
    import io
    rows = list(csv.DictReader(io.StringIO(text), delimiter="\t"))
    needed = {"page", "paper_w", "paper_h", "x1", "x2", "y1", "y2"}
    if rows and needed - set(rows[0]):
        raise RingingError("ringing note table lacks columns %s"
                           % sorted(needed - set(rows[0])))
    return _reading_order(rows)


def units_for_lines(bars: list) -> list:
    """Engraved marks in the same order as the lyrics (no bar-gap placeholders)."""
    units = []
    for line in pack_lines(bars):
        for bar in line:
            units.extend(units_in_bar(bar))
    return units


def positions_from_sheet(rows: list, units: list) -> list:
    """One (page, fx, fy, fw, fh) per printed chord, from the visible numbers."""
    if len(rows) != len(units):
        raise RingingError(
            "ringing sheet has %d marks on the page, expected %d"
            % (len(rows), len(units)))
    out = []
    for row, group in zip(rows, units):
        page = int(row["page"])
        pw, ph = float(row["paper_w"]), float(row["paper_h"])
        if pw <= 0 or ph <= 0:
            raise RingingError("ringing sheet has a zero paper size")
        x1, x2 = float(row["x1"]), float(row["x2"])
        y1, y2 = float(row["y1"]), float(row["y2"])
        fy = -(y1 + y2) / 2 / ph
        fh = abs(y2 - y1) / ph
        if len(group) > 1:
            n = len(group)
            width = x2 - x1
            for i, s in enumerate(group):
                if not _is_event(s):
                    continue
                xa = x1 + width * i / n
                xb = x1 + width * (i + 1) / n
                out.append((page, (xa + xb) / 2 / pw, fy, abs(xb - xa) / pw, fh))
        else:
            first = group[0]
            if _is_event(first):
                out.append((page, (x1 + x2) / 2 / pw, fy,
                            abs(x2 - x1) / pw, fh))
    return out


def apply_positions(heads: list, positions: list) -> list:
    """Coloured heads with each printed chord's box taken from the ringing page."""
    printed = chime_notemap.printed_chords(heads)
    if len(positions) != len(printed):
        raise RingingError(
            "ringing sheet has %d numbered marks, coloured sheet has %d printed chords"
            % (len(positions), len(printed)))
    by_moment = {c.moment: pos for c, pos in zip(printed, positions)}
    out = []
    for h in heads:
        pos = by_moment.get(h.moment)
        if pos is None:
            continue                   # tied-to heads have no number; drop them
        page, fx, fy, fw, fh = pos
        out.append(chime_notemap.Head(
            page=page, fx=fx, fy=fy, fw=fw, fh=fh,
            moment=h.moment, bar=h.bar, bar_pos=h.bar_pos, midi=h.midi,
            name=h.name, staff=h.staff, length=h.length, tied=False))
    return out


def events_match(staff_events: list, ringing_events: list) -> bool:
    """True when both maps have the same played chords in the same order."""
    if len(staff_events) != len(ringing_events):
        return False
    for a, b in zip(staff_events, ringing_events):
        if a.get("sec") != b.get("sec") or list(a.get("pitches") or []) != list(b.get("pitches") or []):
            return False
        if b.get("page") is None or b.get("fx") is None or b.get("fy") is None:
            return False
    return True


def print_pdf_name(slug: str, style: str) -> str:
    """On-disk print copy: <slug>-coloured.pdf and so on."""
    return chime_styles.print_pdf_name(slug, style)

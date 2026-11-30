"""Ringing sheet: large serif bell numbers, laid out like the ringers' paper.

Built from the same .ly as the staff styles (the coloured note-head table
gives pitch, rhythm and bar).  The page is A4 portrait: an underlined title
and about four bars to a line of numbers only — no staff, clef, key, time,
notes or bar lines.  Numbers in a bar sit close; a gap separates bars.  An
arc over a pair marks two quavers.  A short dash is a rest.  Chords use the
plain 4/6/8 label already printed on the staff sheet.

The dancing-dot map is taken from the visible numbers on this sheet, then
checked against the coloured run (one event per chord).  Stdlib only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

try:                                   # inside Django
    from . import chime_notemap
    from . import chime_styles
except ImportError:                    # chime-build
    import chime_notemap
    import chime_styles

# Layout (also written into the generated .ly, so the numbers stay large
# enough to read across the room).
PAPER_SIZE = "a4"                      # portrait; the staff sheets are landscape
BARS_PER_LINE = 4
# A busy bar (a run of quavers, or a wide 1/4/6/8 chord) uses more of the
# line; stop adding bars once this many syllables would be on it.
LINE_SYLLABLE_BUDGET = 16
MARGIN_MM = 16
TITLE_FONT_SIZE = 6                    # LilyPond font-size steps (readable title)
NUMBER_FONT_SIZE = 7                   # large serif numbers
TITLE_GAP = 2                          # \markup \vspace after the title
SYSTEM_BASIC_DISTANCE = 13
SYSTEM_MINIMUM_DISTANCE = 11
SYSTEM_PADDING = 3
SLUR_HEIGHT_LIMIT = 1.6                # arc over a quaver pair
SLUR_RATIO = 0.35
SLUR_THICKNESS = 2.0
SLUR_Y = 5.5                           # positions of the arc above the numbers
FONT_NAME = "TeXGyre Schola"           # LilyPond 2.24 ships this serif
REST_MARK = "\u2013"                   # short en-dash, one per rest
LABEL_JOIN = "/"                       # same chord label as the staff lyrics
SYLLABLE_DURATION = "16"               # equal short notes: tight within a bar
BAR_GAP_DURATION = "4"                 # visible gap between bars, no syllable
QUAVER = Fraction(1, 8)
DEFAULT_MEASURE = Fraction(1)          # 4/4 when the bar length cannot be read
LILYPOND_VERSION = "2.24.4"
STYLE_MAPS_KEY = "style_maps"          # extra maps in notemap.json (ringing)


class RingingError(ValueError):
    """The ringing sheet could not be built from the note-head table."""


@dataclass
class Syllable:
    """One visible mark on the ringing sheet (a bell number, a chord label, or a rest)."""
    text: str
    length: Fraction
    is_rest: bool
    chord: object = None               # PrintedChord, or None for a rest
    slur_start: bool = False           # open an arc over this and the next number
    slur_end: bool = False


@dataclass
class Bar:
    number: int
    syllables: list = field(default_factory=list)

    @property
    def width(self) -> int:
        """How much of a line this bar uses (chord labels count a little more)."""
        n = 0
        for s in self.syllables:
            n += 1 + s.text.count(LABEL_JOIN)
        return n


def bell_label(pitches) -> str:
    """The plain staff-sheet label: highest bell first, off-bell notes as '?'."""
    bells = []
    for midi in sorted(set(pitches), reverse=True):
        n = chime_notemap.BELL_NUMBER.get(midi)
        bells.append(str(n) if n is not None else "?")
    return LABEL_JOIN.join(bells) if bells else REST_MARK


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


def _pair_quavers(syllables: list) -> None:
    """Mark consecutive quaver numbers (not rests) in twos with an arc."""
    run = []

    def flush():
        for i in range(0, len(run) - 1, 2):
            run[i].slur_start = True
            run[i + 1].slur_end = True
        run.clear()

    for s in syllables:
        if (not s.is_rest) and s.length == QUAVER:
            run.append(s)
        else:
            flush()
    flush()


def bars_from_chords(chords: list) -> list:
    """Written bars, with a dash for each rest (none after a short last bar)."""
    if not chords:
        raise RingingError("no printed chords to make a ringing sheet from")
    measure = measure_length(chords)
    by_bar = {}
    for c in chords:
        by_bar.setdefault(c.heads[0].bar, []).append(c)
    first, last = min(by_bar), max(by_bar)
    out = []
    for n in range(first, last + 1):
        items = sorted(by_bar.get(n, []), key=lambda c: c.moment)
        syllables = []
        cursor = Fraction(0)
        for c in items:
            pos = c.heads[0].bar_pos
            if pos < 0:
                pos = Fraction(0)
            if pos > cursor:
                syllables.append(Syllable(REST_MARK, pos - cursor, True))
            length = c.heads[0].length or QUAVER
            syllables.append(Syllable(bell_label(c.pitches), length, False, chord=c))
            cursor = pos + length
        if n != last and cursor < measure:
            syllables.append(Syllable(REST_MARK, measure - cursor, True))
        if not syllables:
            syllables.append(Syllable(REST_MARK, measure, True))
        _pair_quavers(syllables)
        out.append(Bar(n, syllables))
    return out


def pack_lines(bars: list, bars_per_line=BARS_PER_LINE,
               budget=LINE_SYLLABLE_BUDGET) -> list:
    """Groups of about four bars; fewer when a line would be too crowded."""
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


def _lily_lyric(syllable: Syllable) -> str:
    return _lily_string(syllable.text)


def _lily_pair(first: Syllable, second: Syllable) -> str:
    """Arc over a quaver pair, the way the paper sheets mark eighth notes."""
    return "\\markup \\overtie \\line { %s %s }" % (
        _lily_string(first.text), _lily_string(second.text))


def layout_units(bars: list) -> list:
    """Syllables as engraved: a quaver pair is one mark with an arc over it."""
    units = []
    for bar in bars:
        i = 0
        syl = bar.syllables
        while i < len(syl):
            s = syl[i]
            if s.slur_start and i + 1 < len(syl) and syl[i + 1].slur_end:
                units.append((s, syl[i + 1]))
                i += 2
            else:
                units.append((s, None))
                i += 1
        units.append(None)             # bar gap (not engraved; used by pack only)
        # the trailing gap after the last bar of a line is omitted in write_lilypond
    return units


def write_lilypond(title: str, bars: list, notemap_ily: Path, dest: Path) -> int:
    """Write the ringing-sheet .ly.  Returns how many numbered syllables it has."""
    lines = pack_lines(bars)
    voice, lyrics = [], []
    n_numbers = 0
    for i, line in enumerate(lines):
        for b, bar in enumerate(line):
            syl, k = bar.syllables, 0
            while k < len(syl):
                s = syl[k]
                if s.slur_start and k + 1 < len(syl) and syl[k + 1].slur_end:
                    voice.append("c" + SYLLABLE_DURATION)
                    lyrics.append(_lily_pair(s, syl[k + 1]))
                    n_numbers += 2
                    k += 2
                    continue
                voice.append("c" + SYLLABLE_DURATION)
                lyrics.append(_lily_lyric(s))
                if not s.is_rest:
                    n_numbers += 1
                k += 1
            if b < len(line) - 1:
                voice.append("\\skip %s" % BAR_GAP_DURATION)
        if i < len(lines) - 1:
            voice.append("\\break")
    title_s = _lily_string(title)
    font_s = _lily_string(FONT_NAME)
    ily = notemap_ily.as_posix().replace("\\", "/")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(
        "\\version \"%s\"\n"
        "\\include \"%s\"\n\n"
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
        "  ragged-right = ##t\n"
        "  ragged-last = ##t\n"
        "  ragged-bottom = ##t\n"
        "  ragged-last-bottom = ##t\n"
        "  system-system-spacing =\n"
        "    #'((basic-distance . %s) (minimum-distance . %s)\n"
        "       (padding . %s) (stretchability . 0))\n"
        "}\n\n"
        "\\markup \\fill-line {\n"
        "  \\override #'(font-name . %s)\n"
        "  \\fontsize #%d \\underline \\bold %s\n"
        "}\n"
        "\\markup \\vspace #%s\n\n"
        "\\score {\n"
        "  <<\n"
        "    \\new Staff = \"ring\" \\with {\n"
        "      \\omit StaffSymbol\n"
        "      \\omit Clef\n"
        "      \\omit KeySignature\n"
        "      \\omit TimeSignature\n"
        "      \\omit BarLine\n"
        "      \\omit SpanBar\n"
        "      \\omit BarNumber\n"
        "      \\omit Stem\n"
        "      \\omit Flag\n"
        "      \\omit Beam\n"
        "      \\omit Rest\n"
        "      \\omit Dots\n"
        "      \\omit Accidental\n"
        "      \\omit LedgerLineSpanner\n"
        "      \\override StaffSymbol.line-count = #0\n"
        "    } \\new Voice = \"ring\" {\n"
        "      \\cadenzaOn\n"
        "      \\hideNotes\n"
        "      \\override NoteHead.no-ledgers = ##t\n"
        "      \\override Score.NonMusicalPaperColumn.line-break-permission = ##f\n"
        "      %s\n"
        "    }\n"
        "    \\new Lyrics \\with {\n"
        "      alignAboveContext = \"ring\"\n"
        "      \\override VerticalAxisGroup.nonstaff-relatedstaff-spacing =\n"
        "        #'((basic-distance . 0) (minimum-distance . 0)\n"
        "           (padding . 0.15) (stretchability . 0))\n"
        "      \\override LyricText.font-name = %s\n"
        "      \\override LyricText.font-size = #%d\n"
        "      \\override LyricSpace.minimum-distance = #0.2\n"
        "    } { \\lyricsto \"ring\" { %s } }\n"
        "  >>\n"
        "  \\layout { }\n"
        "}\n" % (
            LILYPOND_VERSION, ily, PAPER_SIZE,
            MARGIN_MM, MARGIN_MM, MARGIN_MM, MARGIN_MM,
            SYSTEM_BASIC_DISTANCE, SYSTEM_MINIMUM_DISTANCE, SYSTEM_PADDING,
            font_s, TITLE_FONT_SIZE, title_s, TITLE_GAP,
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
            syl, k = bar.syllables, 0
            while k < len(syl):
                s = syl[k]
                if s.slur_start and k + 1 < len(syl) and syl[k + 1].slur_end:
                    units.append((s, syl[k + 1]))
                    k += 2
                else:
                    units.append((s, None))
                    k += 1
    return units


def positions_from_sheet(rows: list, units: list) -> list:
    """One (page, fx, fy, fw, fh) per printed chord, from the visible numbers."""
    if len(rows) != len(units):
        raise RingingError(
            "ringing sheet has %d marks on the page, expected %d"
            % (len(rows), len(units)))
    out = []
    for row, unit in zip(rows, units):
        first, second = unit
        page = int(row["page"])
        pw, ph = float(row["paper_w"]), float(row["paper_h"])
        if pw <= 0 or ph <= 0:
            raise RingingError("ringing sheet has a zero paper size")
        x1, x2 = float(row["x1"]), float(row["x2"])
        y1, y2 = float(row["y1"]), float(row["y2"])
        fy = -(y1 + y2) / 2 / ph
        fh = abs(y2 - y1) / ph
        if second is not None:
            mid = (x1 + x2) / 2
            for xa, xb in ((x1, mid), (mid, x2)):
                out.append((page, (xa + xb) / 2 / pw, fy, abs(xb - xa) / pw, fh))
        elif not first.is_rest:
            out.append((page, (x1 + x2) / 2 / pw, fy, abs(x2 - x1) / pw, fh))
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

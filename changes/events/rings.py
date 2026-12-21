"""rings.py -- group strokes into displayed "rings" (pure).

A ring is consecutive strokes of one src + boot_id (in seq order) with no
pause longer than RING_GAP_MS between them, measured on tick_ms (always
present, monotonic within a boot).  The firmware's own session counter
is kept as a raw field; rings are what the pages show.
"""

from collections import namedtuple

from . import constants as C

# at_ms: utc_ms, or received time when the stroke was unsynced
Stroke = namedtuple("Stroke", "src boot_id seq ch tick_ms at_ms bell", defaults=(None,))


class Ring:
    def __init__(self, first):
        self.src, self.boot_id = first.src, first.boot_id
        self.strokes = [first]

    @property
    def first(self):
        return self.strokes[0]

    @property
    def last(self):
        return self.strokes[-1]

    @property
    def key(self):
        return "%s/%s/%d" % (self.src, self.boot_id, self.first.seq)

    def continues(self, s, gap_ms):
        return (s.src == self.src and s.boot_id == self.boot_id
                and s.tick_ms - self.last.tick_ms <= gap_ms)


def group_rings(strokes, gap_ms=C.RING_GAP_MS):
    """strokes: any order.  -> [Ring], ordered by (src, boot_id, seq)."""
    rings = []
    for s in sorted(strokes, key=lambda s: (s.src, s.boot_id, s.seq)):
        if rings and rings[-1].continues(s, gap_ms):
            rings[-1].strokes.append(s)
        else:
            rings.append(Ring(s))
    return rings


def summarise(ring, mapper, ch_label, events_in_span):
    """Dict for the JSON API.  events_in_span: rows of any type stored with
    seq in [first.seq, last.seq] for this boot (for coverage).

    Stroke counts: several heads on one bell each see every stroke, so a
    bell's "strokes" is the MAX over its channels (not the sum); "per_ch"
    keeps each head's own count so the heads can be compared.  The ring's
    "strokes" is the sum of per-bell counts plus each channel's unmapped
    strokes; "events" is the raw number of stroke events stored.

    Each stroke is mapped at its own time, so a channel bound, unbound or
    rebound mid-ring counts once: under its bell(s) while mapped, and as
    "unmapped" (that channel's own count) while not.  A channel's "bell" is
    its mapping at its last stroke in the ring."""
    per_ch, per_bell, bell_no_ch = {}, {}, {}
    for s in ring.strokes:
        bell = mapper.bell_for_stroke(ring.src, s.ch, s.at_ms, s.bell)
        if s.ch is not None:
            c = per_ch.setdefault(s.ch, {"ch": s.ch, "label": ch_label(s.ch),
                                         "strokes": 0, "unmapped": 0})
            c["bell"] = bell
            c["strokes"] += 1
            if bell is None:
                c["unmapped"] += 1
            else:
                per_bell.setdefault(bell, {})
                per_bell[bell][s.ch] = per_bell[bell].get(s.ch, 0) + 1
        elif bell is not None:
            per_bell.setdefault(bell, {})
            bell_no_ch[bell] = bell_no_ch.get(bell, 0) + 1
    bells = [{"bell": bell, "chs": sorted(counts), "per_ch": dict(sorted(counts.items())),
              "strokes": (max(counts.values()) if counts else 0) + bell_no_ch.get(bell, 0)}
             for bell, counts in sorted(per_bell.items())]
    unmapped = sorted(c for c, v in per_ch.items() if v["unmapped"])
    span = ring.last.seq - ring.first.seq + 1
    times = [s.at_ms for s in ring.strokes if s.at_ms is not None]
    return {
        "key": ring.key, "src": ring.src, "boot_id": ring.boot_id,
        "start_ms": min(times) if times else None,
        "end_ms": max(times) if times else None,
        "duration_s": (ring.last.tick_ms - ring.first.tick_ms) / C.MS_PER_S,
        "strokes": (sum(b["strokes"] for b in bells)
                    + sum(per_ch[c]["unmapped"] for c in unmapped)),
        "events": len(ring.strokes),
        "bells": bells,
        "channels": [per_ch[k] for k in sorted(per_ch)],
        "unmapped_chs": unmapped,
        "seq_first": ring.first.seq, "seq_last": ring.last.seq,
        "seq_missing": max(span - events_in_span, 0),
    }

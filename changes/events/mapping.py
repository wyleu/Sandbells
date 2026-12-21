"""mapping.py -- channel -> bell at a given time (pure).

Rows are (src, ch, bell, valid_from_ms); the latest row at or before the
stroke time wins.  bell None = unmapped.  Many channels may share a bell.
A src with no rows of its own for that ch uses its MAP_SRC_FALLBACK src's
(MIDI strokes, src "midi", use the Pico's "sandswing" rows).
"""

from bisect import bisect_right

from . import constants as C


class ChannelMapper:
    def __init__(self, rows=()):
        self._by_key = {}            # (src, ch) -> ([from_ms...], [bell...])
        for src, ch, bell, from_ms in sorted(rows, key=lambda r: r[3]):
            froms, bells = self._by_key.setdefault((src, ch), ([], []))
            froms.append(from_ms)
            bells.append(bell)

    @classmethod
    def from_db(cls):
        from .models import ChannelMap
        return cls((m.src, m.ch, m.bell, m.valid_from_ms)
                   for m in ChannelMap.objects.all())

    def bell_for(self, src, ch, at_ms):
        """Bell number or None.  at_ms None: the latest mapping."""
        entry = self._by_key.get((src, ch))
        if entry is None and src in C.MAP_SRC_FALLBACK:
            entry = self._by_key.get((C.MAP_SRC_FALLBACK[src], ch))
        if entry is None or ch is None:
            return None
        froms, bells = entry
        i = len(froms) if at_ms is None else bisect_right(froms, at_ms)
        return bells[i - 1] if i else None

    def bell_for_stroke(self, src, ch, at_ms, bell=None):
        """Resolve a stroke's bell: use its recorded bell directly when present
        (bypassing ChannelMap so already-mapped MIDI strokes are never
        double-mapped), else fall back to ChannelMap."""
        if isinstance(bell, int) and not isinstance(bell, bool):
            return bell
        return self.bell_for(src, ch, at_ms)

    def bell_for_event(self, event, at_ms):
        """Resolve an Event row's bell: body['bell'] when present, else ChannelMap."""
        return self.bell_for_stroke(event.src, event.ch, at_ms, stroke_bell(event.body))


def stroke_bell(body):
    """Direct bell number carried on a stroke's body (e.g. MIDI strokes already
    mapped by sandswing bellmap), or None when absent or invalid."""
    if not isinstance(body, dict):
        return None
    v = body.get(C.BODY_BELL)
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def ch_label(ch):
    return C.CH_LABEL % ch

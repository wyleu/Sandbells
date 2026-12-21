"""channel_mapping.py -- which bell each concentrator channel senses, and which head is on it.

The Bells page (/chimes/bells/) shows 8 rows, one per channel, each with a bell and a head
picker.  Saving writes:
  * a new events.ChannelMap row (src sandswing, valid_from now) for each channel whose bell changed
    (older rows stay: the history of what each channel meant is kept), and
  * Head.channel and Head.bell for every head (a head that is on no row is "not plugged in").
Bells and heads are one-to-one here: a bell or head already used in another row is swapped
(the page's script does it as you pick; the view does it again, with the same rule, if the
script did not run).  The cable colour belongs to the bell (bell_map.colours / cable_names), so
a row's colour is the colour of the bell on it.

The page's version is a hash of what is recorded now; a form made before somebody else's save
carries an old one and is refused.  No new table, so no migration.

push_map_to_concentrator is the one place Sandbells tells the concentrator the map.  It does
nothing yet: sandswing does not take a map, so the notes the Pico sends still follow its channel.
"""

import hashlib
import logging
from dataclasses import dataclass, field
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from events import constants as EC
from events import serialheads, serialingest
from events.models import ChannelMap
from heads import constants as HC
from heads.models import Head, label_sort_key

from . import bell_map

log = logging.getLogger(EC.LOGGER_NAME + ".channel_mapping")

SRC = EC.DEFAULT_SRC                      # the concentrator's own rows; MIDI strokes use them too
CHANNELS = tuple(range(HC.CHANNEL_MIN, HC.CHANNEL_MAX + 1))
BELLS = tuple(number for number, _midi, _name in bell_map.BELLS)
BELL_FIELD = "bell-%d"
HEAD_FIELD = "head-%d"
DELAY_FIELD = "delay-%d"
DELAY_MIN_MS = EC.DELAY_MS_MIN
DELAY_MAX_MS = EC.DELAY_MS_MAX
DELAY_SLIDER_STEP = 5
VERSION_FIELD = "version"
NO_PICK = ""                              # the "none" choice in a picker
VERSION_LEN = 16                          # hex digits of the version hash
MAP_NOTE = "set on the Bells page"
ONE_MS = timedelta(milliseconds=1)
BELL_PLACES = {1: "treble", 8: "tenor"}   # the ends of the ring, named on the page


class MappingError(ValueError):
    """Nothing was saved; the text is for the person at the page."""


class StaleError(MappingError):
    """The page was made before the records changed."""


@dataclass
class State:
    bells: dict = field(default_factory=dict)      # channel -> bell number or None
    heads: dict = field(default_factory=dict)      # channel -> head label or None
    delays: dict = field(default_factory=dict)     # channel -> delay_ms (int 0..2000)
    shared: list = field(default_factory=list)    # (label, channel): a head recorded in a channel another head has
    version: str = ""


def _digest(parts):
    return hashlib.sha1(repr(parts).encode("utf-8")).hexdigest()[:VERSION_LEN]


def current():
    """What the records say now."""
    raw = {}
    raw_delays = {}
    for m in ChannelMap.objects.filter(src=SRC).order_by("valid_from", "id"):
        raw[m.ch] = m.bell                         # the latest row of each channel wins
        raw_delays[m.ch] = int(m.delay_ms or 0)
    all_heads = sorted(Head.objects.all(), key=lambda h: label_sort_key(h.label))
    state = State(bells={ch: raw.get(ch) for ch in CHANNELS},
                  heads={ch: None for ch in CHANNELS},
                  delays={ch: raw_delays.get(ch, 0) for ch in CHANNELS})
    for h in all_heads:
        if h.channel in state.heads:
            if state.heads[h.channel] is None:
                state.heads[h.channel] = h.label
            else:
                state.shared.append((h.label, h.channel))
    state.version = _digest((sorted((ch, raw.get(ch), raw_delays.get(ch, 0)) for ch in CHANNELS),
                             [(h.label, h.channel, h.bell) for h in all_heads]))
    return state


def _clean(picks, allowed):
    """A bell the page can show: one of allowed, else None."""
    return {ch: (v if v in allowed else None) for ch, v in picks.items()}


def _pick(post, name, label, allowed, what):
    text = (post.get(name) or NO_PICK).strip()
    if text == NO_PICK:
        return None
    if what == "bell":
        try:
            value = int(text)
        except ValueError:
            raise MappingError("%s: %r is not a bell number" % (label, text))
    else:
        value = text
    if value not in allowed:
        raise MappingError("%s: there is no %s %s" % (label, what, text))
    return value


def _pick_delay(post, name, label):
    text = (post.get(name) or "").strip()
    if text == "":
        return 0
    try:
        value = int(text)
    except ValueError:
        raise MappingError("%s: %r is not a delay in ms" % (label, text))
    if not DELAY_MIN_MS <= value <= DELAY_MAX_MS:
        raise MappingError("%s: delay must be between %d and %d ms"
                           % (label, DELAY_MIN_MS, DELAY_MAX_MS))
    return value


def parse(post):
    """The picks in a submitted form -> (bells, heads, delays)."""
    labels = set(Head.objects.values_list("label", flat=True))
    bells, heads, delays = {}, {}, {}
    for ch in CHANNELS:
        label = "Channel %d" % ch
        bells[ch] = _pick(post, BELL_FIELD % ch, label, BELLS, "bell")
        heads[ch] = _pick(post, HEAD_FIELD % ch, label, labels, "head")
        delays[ch] = _pick_delay(post, DELAY_FIELD % ch, label)
    return bells, heads, delays


def resolve_swaps(new, old):
    """new / old: {channel: value or None}.  A value that two rows now share, where one row
    is the one just changed and the other still has what it had, is a swap: the unchanged
    row takes the changed row's old value.  Anything else is left for validate() to refuse."""
    new = dict(new)
    for _ in range(len(new)):
        users = {}
        for ch, v in new.items():
            if v is not None:
                users.setdefault(v, []).append(ch)
        clash = next((chs for chs in users.values() if len(chs) > 1), None)
        if clash is None or len(clash) != 2:
            break
        changed = [ch for ch in clash if new[ch] != old.get(ch)]
        same = [ch for ch in clash if new[ch] == old.get(ch)]
        if len(changed) != 1 or len(same) != 1:
            break
        new[same[0]] = old.get(changed[0])
    return new


def validate(picks, what, word):
    """Refuse a bell or head that is on two channels."""
    seen = {}
    for ch in CHANNELS:
        v = picks[ch]
        if v is None:
            continue
        if v in seen:
            raise MappingError("%s %s is on channel %d and channel %d. Nothing was saved."
                               % (word, v, seen[v], ch))
        seen[v] = ch


def wire_payload(bells, delays=None):
    """Build the 8-element Pico bellmap command dict from {ch: bell} and {ch: delay_ms}.
    Unmapped channels fall back to identity (ch) on the Pico."""
    delays = delays or {}
    return {
        "cmd": EC.SERIAL_CMD_BELLMAP,
        "map": [bells.get(ch) if bells.get(ch) in BELLS else ch for ch in CHANNELS],
        "delay_ms": [int(delays.get(ch, 0)) for ch in CHANNELS],
    }


def push_map_to_concentrator(bells, delays=None, sock_path=None):
    """Send {"cmd":"bellmap","map":[...],"delay_ms":[...]} to ingest_serial's
    CommandInbox Unix datagram socket.  -> (True, None) if queued, or
    (False, reason) if ingest_serial could not be reached."""
    doc = wire_payload(bells, delays)
    line = serialheads.check_command(doc)
    try:
        serialheads.send_command(line, path=sock_path)
    except OSError as e:
        log.warning("bellmap push failed (%s): %s", sock_path or serialheads.cmd_sock_path(), e)
        return False, str(e)
    return True, None


def pico_readback(state, status_path=None):
    """Read live bellmap ("bm") and delays ("bd") from ingest_serial's latest
    heartbeat (serial_status.json) and compare with state."""
    info = serialingest.latest(path=status_path)
    if not info:
        return {"available": False, "stale": True, "reason": "no serial heartbeat yet",
                "age_s": None, "bm": None, "bd": None, "matches": False, "per_channel": {}}
    hb = info.get("heartbeat") or {}
    body = hb.get("body") if isinstance(hb.get("body"), dict) else {}
    bm = body.get("bm")
    bd = body.get("bd")
    age_s = None if info.get("age_ms") is None else round(info["age_ms"] / 1000.0, 1)
    stale = bool(info.get("stale"))
    valid = (isinstance(bm, list) and len(bm) == len(CHANNELS)
             and all(isinstance(x, int) and not isinstance(x, bool) for x in bm)
             and isinstance(bd, list) and len(bd) == len(CHANNELS)
             and all(isinstance(x, int) and not isinstance(x, bool) for x in bd))
    if not valid:
        return {"available": False, "stale": stale,
                "reason": "Pico heartbeat has no bellmap yet (update sandswing firmware)",
                "age_s": age_s, "bm": None, "bd": None, "matches": False, "per_channel": {}}
    expected = wire_payload(state.bells, state.delays)
    per_ch = {}
    for i, ch in enumerate(CHANNELS):
        per_ch[ch] = {
            "bm": bm[i],
            "bd": bd[i],
            "match": bm[i] == expected["map"][i] and bd[i] == expected["delay_ms"][i],
        }
    matches = all(v["match"] for v in per_ch.values())
    return {"available": True, "stale": stale, "reason": None, "age_s": age_s,
            "bm": bm, "bd": bd, "matches": matches, "per_channel": per_ch}


def save(post):
    """Check and save a submitted form.  -> the channels whose bell or delay changed (may be empty).
    Raises StaleError or MappingError, having saved nothing."""
    with transaction.atomic():
        state = current()
        if post.get(VERSION_FIELD) != state.version:
            raise StaleError("The records changed since this page was opened. "
                             "It has been reloaded; check it and press Save again.")
        bells, heads, delays = parse(post)
        bells = resolve_swaps(bells, _clean(state.bells, BELLS))
        heads = resolve_swaps(heads, state.heads)
        validate(bells, "bell", "Bell")
        validate(heads, "head", "Head")
        now = timezone.now()
        changed = [ch for ch in CHANNELS
                   if bells[ch] != state.bells[ch] or delays[ch] != state.delays[ch]]
        for ch in changed:
            latest = ChannelMap.objects.filter(src=SRC, ch=ch).order_by("-valid_from").first()
            when = now if latest is None else max(now, latest.valid_from + ONE_MS)
            ChannelMap.objects.create(src=SRC, ch=ch, bell=bells[ch],
                                      delay_ms=delays[ch], valid_from=when, note=MAP_NOTE)
        on_channel = {label: ch for ch, label in heads.items() if label is not None}
        for head in Head.objects.all():
            ch = on_channel.get(head.label)
            bell = bells[ch] if ch is not None else None
            if (head.channel, head.bell) != (ch, bell):
                head.channel, head.bell = ch, bell
                head.save(update_fields=["channel", "bell", "changed_at"])
    # Every Save pushes the map, even when nothing changed here: the Pico may have been
    # restarted, reflashed or missed an earlier push, and Save is how it is put right.
    push_map_to_concentrator(dict(bells), dict(delays))
    return changed


CONTRAST_MID = 0.179          # relative luminance where black and white text contrast equally
INK_DARK = "#000000"
INK_LIGHT = "#ffffff"


def _linear(channel):
    c = channel / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def ink_for(colour):
    """Black or white text, whichever reads better on the background colour '#rrggbb'."""
    h = (colour or "").lstrip("#")
    if len(h) != 6:
        return ""
    r, g, b = (_linear(int(h[i:i + 2], 16)) for i in (0, 2, 4))
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return INK_DARK if lum > CONTRAST_MID else INK_LIGHT


def bell_choices():
    """The bell picker's choices, one dict each for none and each bell:
    value, text, and the bell's colour and a readable ink for it (the dropdown shows the colours)."""
    cables = bell_map.cable_names()
    colours, _src = bell_map.colours()
    out = [{"value": NO_PICK, "text": "no bell", "colour": "", "ink": ""}]
    for number, midi, name in bell_map.BELLS:
        place = BELL_PLACES.get(number)
        text = "%d  %s  %s  MIDI %d" % (number, cables[number], name, midi)
        colour = colours.get(number, "")
        out.append({"value": str(number), "text": "%s  %s" % (text, place) if place else text,
                    "colour": colour, "ink": ink_for(colour)})
    return out


def head_choices():
    heads = sorted(Head.objects.all(), key=lambda h: label_sort_key(h.label))
    return [(NO_PICK, "no head")] + [(h.label, "head %s" % h.label) for h in heads]


def rows(state, pico=None):
    """What the page draws: one dict per channel."""
    colours, _src = bell_map.colours()
    cables = bell_map.cable_names()
    per_ch = (pico or {}).get("per_channel") or {}
    out = []
    for ch in CHANNELS:
        bell = state.bells[ch] if state.bells[ch] in BELLS else None
        p = per_ch.get(ch)
        colour = colours.get(bell, "")
        out.append({"ch": ch, "bell": "" if bell is None else str(bell),
                    "head": state.heads[ch] or NO_PICK,
                    "delay_ms": int(state.delays.get(ch, 0)),
                    "colour": colour, "ink": ink_for(colour), "cable": cables.get(bell, ""),
                    "note": bell_map.NAMES.get(bell, ""),
                    "midi": "" if bell is None else str(bell_map.BELL_TO_MIDI[bell]),
                    "bell_field": BELL_FIELD % ch, "head_field": HEAD_FIELD % ch,
                    "delay_field": DELAY_FIELD % ch,
                    "pico_bm": p["bm"] if p else None,
                    "pico_bd": p["bd"] if p else None,
                    "pico_match": p["match"] if p else None})
    return out


def bell_data():
    """For the page's script: each bell's colour and cable, so a row's swatch follows its picker."""
    colours, _src = bell_map.colours()
    cables = bell_map.cable_names()
    return {str(n): {"colour": colours[n], "ink": ink_for(colours[n]), "cable": cables[n],
                     "note": bell_map.NAMES[n], "midi": bell_map.BELL_TO_MIDI[n]} for n in BELLS}

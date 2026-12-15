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
from dataclasses import dataclass, field
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from events import constants as EC
from events.models import ChannelMap
from heads import constants as HC
from heads.models import Head, label_sort_key

from . import bell_map

SRC = EC.DEFAULT_SRC                      # the concentrator's own rows; MIDI strokes use them too
CHANNELS = tuple(range(HC.CHANNEL_MIN, HC.CHANNEL_MAX + 1))
BELLS = tuple(number for number, _midi, _name in bell_map.BELLS)
BELL_FIELD = "bell-%d"
HEAD_FIELD = "head-%d"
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
    shared: list = field(default_factory=list)    # (label, channel): a head recorded in a channel another head has
    version: str = ""


def _digest(parts):
    return hashlib.sha1(repr(parts).encode("utf-8")).hexdigest()[:VERSION_LEN]


def current():
    """What the records say now."""
    raw = {}
    for m in ChannelMap.objects.filter(src=SRC).order_by("valid_from", "id"):
        raw[m.ch] = m.bell                         # the latest row of each channel wins
    all_heads = sorted(Head.objects.all(), key=lambda h: label_sort_key(h.label))
    state = State(bells={ch: raw.get(ch) for ch in CHANNELS},
                  heads={ch: None for ch in CHANNELS})
    for h in all_heads:
        if h.channel in state.heads:
            if state.heads[h.channel] is None:
                state.heads[h.channel] = h.label
            else:
                state.shared.append((h.label, h.channel))
    state.version = _digest((sorted((ch, raw.get(ch)) for ch in CHANNELS),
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


def parse(post):
    """The picks in a submitted form -> (bells, heads), each {channel: value or None}."""
    labels = set(Head.objects.values_list("label", flat=True))
    bells, heads = {}, {}
    for ch in CHANNELS:
        label = "Channel %d" % ch
        bells[ch] = _pick(post, BELL_FIELD % ch, label, BELLS, "bell")
        heads[ch] = _pick(post, HEAD_FIELD % ch, label, labels, "head")
    return bells, heads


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


def push_map_to_concentrator(bells):
    """bells: {channel: bell or None}, as just saved.  The hook for telling the concentrator.
    Nothing to call yet (sandswing takes no map), so it does nothing."""
    return None


def save(post):
    """Check and save a submitted form.  -> the channels whose bell changed (may be empty).
    Raises StaleError or MappingError, having saved nothing."""
    with transaction.atomic():
        state = current()
        if post.get(VERSION_FIELD) != state.version:
            raise StaleError("The records changed since this page was opened. "
                             "It has been reloaded; check it and press Save again.")
        bells, heads = parse(post)
        bells = resolve_swaps(bells, _clean(state.bells, BELLS))
        heads = resolve_swaps(heads, state.heads)
        validate(bells, "bell", "Bell")
        validate(heads, "head", "Head")
        now = timezone.now()
        changed = [ch for ch in CHANNELS if bells[ch] != state.bells[ch]]
        for ch in changed:
            latest = ChannelMap.objects.filter(src=SRC, ch=ch).order_by("-valid_from").first()
            when = now if latest is None else max(now, latest.valid_from + ONE_MS)
            ChannelMap.objects.create(src=SRC, ch=ch, bell=bells[ch], valid_from=when,
                                      note=MAP_NOTE)
        on_channel = {label: ch for ch, label in heads.items() if label is not None}
        for head in Head.objects.all():
            ch = on_channel.get(head.label)
            bell = bells[ch] if ch is not None else None
            if (head.channel, head.bell) != (ch, bell):
                head.channel, head.bell = ch, bell
                head.save(update_fields=["channel", "bell", "changed_at"])
    if changed:
        push_map_to_concentrator(dict(bells))
    return changed


def bell_choices():
    """The bell picker's choices: (value, text) for none and each bell."""
    cables = bell_map.cable_names()
    out = [(NO_PICK, "no bell")]
    for number, _midi, name in bell_map.BELLS:
        place = BELL_PLACES.get(number)
        text = "%d  %s  (%s)" % (number, cables[number], name)
        out.append((str(number), "%s  %s" % (text, place) if place else text))
    return out


def head_choices():
    heads = sorted(Head.objects.all(), key=lambda h: label_sort_key(h.label))
    return [(NO_PICK, "no head")] + [(h.label, "head %s" % h.label) for h in heads]


def rows(state):
    """What the page draws: one dict per channel."""
    colours, _src = bell_map.colours()
    cables = bell_map.cable_names()
    out = []
    for ch in CHANNELS:
        bell = state.bells[ch] if state.bells[ch] in BELLS else None
        out.append({"ch": ch, "bell": "" if bell is None else str(bell),
                    "head": state.heads[ch] or NO_PICK,
                    "colour": colours.get(bell, ""), "cable": cables.get(bell, ""),
                    "bell_field": BELL_FIELD % ch, "head_field": HEAD_FIELD % ch})
    return out


def bell_data():
    """For the page's script: each bell's colour and cable, so a row's swatch follows its picker."""
    colours, _src = bell_map.colours()
    cables = bell_map.cable_names()
    return {str(n): {"colour": colours[n], "cable": cables[n]} for n in BELLS}

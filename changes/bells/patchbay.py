"""patchbay.py -- the Bells page (/chimes/bells/) drawn as the Option A patchbay:
concentrator channels CH 1..8 on top, bells 1..8 below, a Cat5 lead from each patched
bell up to its channel, and the 10 physical heads (events.PhysicalHead) with their lead
colours, each mounted on a bell or spare in the tray.

Saving writes the same records as before:
  * events.ChannelMap (src sandswing): channel -> bell, kept as history, and
  * events.PhysicalHead.bell: which bell each head is mounted on.
ChannelMap stays the one channel-to-bell mapping pushed to the concentrator.  The older
channel-row form (bell-N / head-N / delay-N) is still accepted by channel_mapping.save.

Every Save pushes the map ({"cmd":"bellmap",...}, as before).  For every channel whose
bell changed and now has a bell, it also sends
  {"cmd":"patch_guide","guides":{"<ch>":[r,g,b]}}
so that channel's LED flashes in the colour of the lead (the mounted head's lead colour,
else the bell's own colour) until the plug is pulled and put back.  Channels that changed
to "no bell" get {"cmd":"patch_guide","clear":[...]}.  The guides Sandbells has asked for
are remembered in a small JSON file (changes/patch_guides.json) so the page can show
"Clear flash" after a reload; the concentrator clears its own flash on replug.

The page's version is a hash of the map, delays and physical heads; a form made before
somebody else's save is refused.
"""

import hashlib
import json
import logging
import os
import time

from django.db import transaction
from django.utils import timezone

from events import constants as EC
from events import serialheads
from events.ingeststatus import write_json_atomic
from events.models import (ChannelMap, PhysicalHead, LEAD_COLOURS, PHYSICAL_HEAD_MAX,
                           PHYSICAL_HEAD_MIN)

from . import bell_map, channel_mapping as CM

log = logging.getLogger(EC.LOGGER_NAME + ".patchbay")

BELLS = CM.BELLS
CHANNELS = CM.CHANNELS
HEADS = tuple(range(PHYSICAL_HEAD_MIN, PHYSICAL_HEAD_MAX + 1))
FORM_MARK = "patchbay"                 # hidden field: this POST is the patchbay form
VERSION_FIELD = CM.VERSION_FIELD
CHAN_FIELD = "chan-%d"                 # per bell: the channel it is patched to, or ""
HEAD_FIELD = "head-%d"                 # per bell: the head mounted on it, or ""
DELAY_FIELD = CM.DELAY_FIELD           # per channel: MIDI Note On delay in ms
DELAY_FINE_STEP_MS = 10
DELAY_COARSE_STEP_MS = 50
NO_DELAY_STEP = 0
DELAY_DIRECTIONS = ((-1, "−"), (1, "+"))
DELAY_STEPS = tuple(
    {"step": sign * step, "label": "%s %d ms" % (symbol, step), "short": "%s %d" % (symbol, step)}
    for step in (DELAY_FINE_STEP_MS, DELAY_COARSE_STEP_MS)
    for sign, symbol in DELAY_DIRECTIONS
)
LEAD_FIELD = "lead-%d"                 # per head: its lead colour
VERSION_LEN = CM.VERSION_LEN
ONE_MS = CM.ONE_MS
MAP_NOTE = "set on the Bells page patchbay"
GUIDES_FILENAME = "patch_guides.json"
GUIDES_ENV = "SANDBELLS_PATCH_GUIDES"

# Screen colours of the Cat5 lead pack (the Option A mockup's swatches).
LEAD_HEX = {
    "red": "#d63031", "orange": "#e67e22", "yellow": "#f1c40f", "green": "#27ae60",
    "blue": "#2980b9", "purple": "#8e44ad", "pink": "#e84393", "grey": "#7f8c8d",
    "black": "#2d3436", "white": "#ecf0f1",
}

MappingError = CM.MappingError
StaleError = CM.StaleError


def _hex_rgb(h):
    h = h.lstrip("#")
    return [int(h[i:i + 2], 16) for i in (0, 2, 4)]


def bell_rgb():
    """bell -> [r, g, b] 0..255 sRGB of the bell's screen colour."""
    colours, _src = bell_map.colours()
    return {n: _hex_rgb(c) for n, c in colours.items()}


# ---- records -------------------------------------------------------------------
def heads_now():
    """The 10 physical heads (seeded on first use), in head order."""
    PhysicalHead.ensure_seeded()
    return list(PhysicalHead.objects.filter(head_number__in=HEADS).order_by("head_number"))


def current():
    """-> (state from channel_mapping.current(), heads list, version)."""
    state = CM.current()
    heads = heads_now()
    parts = (sorted((ch, state.bells[ch], state.delays[ch]) for ch in CHANNELS),
             [(h.head_number, h.bell, h.lead_colour) for h in heads])
    version = hashlib.sha1(repr(parts).encode("utf-8")).hexdigest()[:VERSION_LEN]
    return state, heads, version


def channel_of_bell(state):
    """bell -> channel, from {channel: bell}.  A bell on two channels keeps the lowest."""
    out = {}
    for ch in CHANNELS:
        b = state.bells[ch]
        if b in BELLS and b not in out:
            out[b] = ch
    return out


def lead_of_bell(heads):
    """bell -> the PhysicalHead mounted on it."""
    return {h.bell: h for h in heads if h.bell in BELLS}


# WS2813 guide colours for the four leads that looked wrong on the strip
# (red went purple, orange went yellow, purple looked pink, grey was too bright).
# sandswing passes any [r, g, b] whose largest component is <= 48 straight through.
LED_GUIDE_PEAK = 48
TUNED_LED_RGB = {
    "red": [48, 0, 0],
    "orange": [48, 8, 0],
    "purple": [14, 0, 48],
    "grey": [8, 8, 8],
}


def guide_name(bell, heads):
    """The colour name a bell's guide stands for: its mounted head's lead colour,
    else the bell's own cable colour."""
    h = lead_of_bell(heads).get(bell)
    if h is not None and h.lead_colour in LEAD_HEX:
        return h.lead_colour
    return bell_map.cable_names().get(bell)


def guide_colour(bell, heads):
    """[r, g, b] sRGB (screen colour) for a bell's guide flash: its mounted head's
    lead colour, else the bell's own colour.  Kept for the web mimic and the
    guides file; the Pico gets guide_led_rgb()."""
    h = lead_of_bell(heads).get(bell)
    if h is not None and h.lead_colour in LEAD_HEX:
        return _hex_rgb(LEAD_HEX[h.lead_colour])
    return bell_rgb().get(bell, [255, 255, 255])


def guide_led_rgb(bell, heads):
    """[r, g, b] sent to the concentrator for a bell's guide flash.
    Red, orange, purple and grey use the tuned WS2813 values; every other colour
    is the screen colour, which the Pico scales to panel brightness as before."""
    name = guide_name(bell, heads)
    if name in TUNED_LED_RGB:
        return list(TUNED_LED_RGB[name])
    return guide_colour(bell, heads)


def _pico_scale(rgb):
    """What sandswing scale_guide_rgb() makes of a 0..255 colour (peak 48)."""
    m = max(rgb)
    if m <= LED_GUIDE_PEAK:
        return list(rgb)
    out = []
    for c in rgb:
        if c <= 0:
            out.append(0)
        else:
            v = int(c * LED_GUIDE_PEAK / m + 0.5)
            out.append(v if v >= 1 else 1)
    return out


def guide_display_map():
    """LED value the concentrator echoes -> screen '#rrggbb' for the web mimic.
    Covers the tuned values, the old scaled lead colours and the scaled bell colours."""
    out = {}
    bells = bell_rgb()
    names = bell_map.cable_names()
    for n, rgb in bells.items():
        out[tuple(_pico_scale(rgb))] = "#%02x%02x%02x" % tuple(rgb)
        if names.get(n) in TUNED_LED_RGB:
            out[tuple(TUNED_LED_RGB[names[n]])] = "#%02x%02x%02x" % tuple(rgb)
    for name, h in LEAD_HEX.items():
        rgb = _hex_rgb(h)
        out[tuple(_pico_scale(rgb))] = h
        if name in TUNED_LED_RGB:
            out[tuple(TUNED_LED_RGB[name])] = h
    return {",".join(str(c) for c in k): v for k, v in sorted(out.items())}


# ---- page data -----------------------------------------------------------------
def page_context():
    state, heads, version = current()
    colours, _src = bell_map.colours()
    cables = bell_map.cable_names()
    chan = channel_of_bell(state)
    on_bell = lead_of_bell(heads)
    bells = []
    for n in BELLS:
        h = on_bell.get(n)
        lead = h.lead_colour if h is not None and h.lead_colour in LEAD_HEX else None
        bells.append({
            "bell": n, "note": bell_map.NAMES[n],
            "colour": colours[n], "ink": CM.ink_for(colours[n]), "cable": cables[n],
            "channel": chan.get(n),
            "head": h.head_number if h is not None else None,
            "lead": lead, "lead_hex": LEAD_HEX[lead] if lead else "",
            "lead_name": lead.capitalize() if lead else "",
            "cord_hex": LEAD_HEX[lead] if lead else colours[n],
            "chan_field": CHAN_FIELD % n, "head_field": HEAD_FIELD % n,
        })
    sockets = []
    for ch in CHANNELS:
        b = state.bells[ch] if state.bells[ch] in BELLS else None
        delay = state.delays[ch]
        buttons = []
        for d in DELAY_STEPS:
            step = d["step"]
            at_limit = ((step < NO_DELAY_STEP and delay <= CM.DELAY_MIN_MS) or
                        (step > NO_DELAY_STEP and delay >= CM.DELAY_MAX_MS))
            buttons.append(dict(d, disabled=at_limit))
        sockets.append({"ch": ch, "bell": b, "delay_ms": delay,
                        "delay_field": DELAY_FIELD % ch, "delay_buttons": buttons})
    head_rows = [{"n": h.head_number, "lead": h.lead_colour, "bell": h.bell,
                  "hex": LEAD_HEX.get(h.lead_colour, "#888888"),
                  "lead_field": LEAD_FIELD % h.head_number} for h in heads]
    fitted = sum(1 for h in heads if h.bell in BELLS)
    data = {
        "bells": {str(b["bell"]): {"channel": b["channel"], "head": b["head"],
                                   "colour": b["colour"], "ink": b["ink"]} for b in bells},
        "heads": {str(h["n"]): {"lead": h["lead"], "bell": h["bell"]} for h in head_rows},
        "leadHex": LEAD_HEX,
        "leadOrder": list(LEAD_COLOURS),
        "bellRgb": {str(n): v for n, v in bell_rgb().items()},
        "guideDisplay": guide_display_map(),
        "guides": guides_load(),
        "delays": {str(ch): state.delays[ch] for ch in CHANNELS},
        "delayLimits": {"min": CM.DELAY_MIN_MS, "max": CM.DELAY_MAX_MS},
        "delaySteps": [d["step"] for d in DELAY_STEPS],
    }
    return {"pb_bells": bells, "pb_sockets": sockets, "pb_heads": head_rows,
            "pb_fitted": fitted, "pb_total": len(HEADS), "pb_version": version,
            "pb_data": data, "pb_guides": guides_load(),
            "pb_lead_choices": [(c, c.capitalize()) for c in LEAD_COLOURS]}


# ---- saving --------------------------------------------------------------------
def _int_or_none(text, label, allowed, what):
    text = (text or "").strip()
    if text == "":
        return None
    try:
        v = int(text)
    except ValueError:
        raise MappingError("%s: %r is not a %s number" % (label, text, what))
    if v not in allowed:
        raise MappingError("%s: there is no %s %s" % (label, what, text))
    return v


def parse(post, heads):
    """-> (bell -> channel, bell -> head, head -> lead colour) from the patchbay form."""
    chan, head_of, leads = {}, {}, {}
    known = {h.head_number for h in heads}
    for n in BELLS:
        label = "Bell %d" % n
        chan[n] = _int_or_none(post.get(CHAN_FIELD % n), label, CHANNELS, "channel")
        head_of[n] = _int_or_none(post.get(HEAD_FIELD % n), label, known, "head")
    for h in heads:
        if LEAD_FIELD % h.head_number in post:
            c = (post.get(LEAD_FIELD % h.head_number) or "").strip().lower()
            if c not in LEAD_COLOURS:
                raise MappingError("Head %d: %r is not a lead colour" % (h.head_number, c))
            leads[h.head_number] = c
    used_ch, used_head = {}, {}
    for n in BELLS:
        c = chan[n]
        if c is not None:
            if c in used_ch:
                raise MappingError("Channel %d has bell %d and bell %d. Nothing was saved."
                                   % (c, used_ch[c], n))
            used_ch[c] = n
        h = head_of[n]
        if h is not None:
            if h in used_head:
                raise MappingError("Head %d is on bell %d and bell %d. Nothing was saved."
                                   % (h, used_head[h], n))
            used_head[h] = n
    return chan, head_of, leads


def parse_delays(post, old):
    """Channel delays from the form.  A form without a channel's delay keeps its saved one."""
    delays = dict(old)
    for ch in CHANNELS:
        name = DELAY_FIELD % ch
        if name not in post:
            continue
        label = "Channel %d" % ch
        if (post.get(name) or "").strip() == "":
            raise MappingError("%s: delay must be a whole number between %d and %d ms"
                               % (label, CM.DELAY_MIN_MS, CM.DELAY_MAX_MS))
        delays[ch] = CM._pick_delay(post, name, label)
    return delays


def save(post):
    """Check and save the patchbay form, push the map, send the guides.
    -> dict(changed=[channels], guides={ch: [r,g,b]}, cleared=[ch], pushed=(ok, why),
            guide_sent=(ok, why) or None).  Raises StaleError / MappingError."""
    with transaction.atomic():
        state, heads, version = current()
        if post.get(VERSION_FIELD) != version:
            raise StaleError("The records changed since this page was opened. "
                             "It has been reloaded; check it and press Save again.")
        chan, head_of, leads = parse(post, heads)
        delays = parse_delays(post, state.delays)
        new_bells = {ch: None for ch in CHANNELS}
        for n in BELLS:
            if chan[n] is not None:
                new_bells[chan[n]] = n
        now = timezone.now()
        changed = [ch for ch in CHANNELS if new_bells[ch] != state.bells[ch]]
        delays_changed = [ch for ch in CHANNELS if delays[ch] != state.delays[ch]]
        for ch in CHANNELS:
            if ch not in changed and ch not in delays_changed:
                continue
            latest = ChannelMap.objects.filter(src=CM.SRC, ch=ch).order_by("-valid_from").first()
            when = now if latest is None else max(now, latest.valid_from + ONE_MS)
            ChannelMap.objects.create(src=CM.SRC, ch=ch, bell=new_bells[ch],
                                      delay_ms=delays[ch], valid_from=when, note=MAP_NOTE)
        heads_changed = False
        for h in heads:
            bell = next((n for n in BELLS if head_of[n] == h.head_number), None)
            lead = leads.get(h.head_number, h.lead_colour)
            if (h.bell, h.lead_colour) != (bell, lead):
                heads_changed = True
        if heads_changed:
            # clear first, so moving a head from one bell to another never trips the
            # one-head-per-bell constraint half way through
            for h in heads:
                if h.bell is not None:
                    PhysicalHead.objects.filter(pk=h.pk).update(bell=None)
            for h in heads:
                bell = next((n for n in BELLS if head_of[n] == h.head_number), None)
                lead = leads.get(h.head_number, h.lead_colour)
                PhysicalHead.objects.filter(pk=h.pk).update(bell=bell, lead_colour=lead)
        heads_after = heads_now()

    pushed = CM.push_map_to_concentrator(dict(new_bells), delays)
    guides = {ch: guide_colour(new_bells[ch], heads_after)
              for ch in changed if new_bells[ch] is not None}
    led_guides = {ch: guide_led_rgb(new_bells[ch], heads_after)
                  for ch in guides}
    cleared = [ch for ch in changed if new_bells[ch] is None]
    guide_sent = None
    if guides or cleared:
        guide_sent = send_guides(guides, cleared, led_guides=led_guides)
    return {"changed": changed, "guides": guides, "cleared": cleared,
            "pushed": pushed, "guide_sent": guide_sent, "heads_changed": heads_changed,
            "delays_changed": delays_changed}


# ---- guides to the concentrator ------------------------------------------------
def send_doc(doc, sock_path=None):
    try:
        line = serialheads.check_command(doc)
        serialheads.send_command(line, path=sock_path)
    except (OSError, ValueError) as e:
        log.warning("patch_guide send failed: %s", e)
        return False, str(e)
    return True, None


def send_guides(guides, cleared=(), sock_path=None, led_guides=None):
    """Send the new guides, clear the channels that lost their bell, remember the result.
    guides: channel -> screen [r, g, b], remembered for the web mimic.
    led_guides: channel -> WS2813 [r, g, b] sent to the concentrator (default: guides)."""
    ok, why = True, None
    if guides:
        send_rgb = guides if led_guides is None else led_guides
        ok, why = send_doc({"cmd": EC.SERIAL_CMD_PATCH_GUIDE,
                            "guides": {str(ch): list(send_rgb[ch]) for ch in sorted(guides)}},
                           sock_path)
    if cleared:
        ok2, why2 = send_doc({"cmd": EC.SERIAL_CMD_PATCH_GUIDE, "clear": sorted(cleared)}, sock_path)
        if not ok2:
            ok, why = ok2, why2
    active = guides_load()
    for ch in cleared:
        active.pop(str(ch), None)
    for ch, rgb in guides.items():
        active[str(ch)] = list(rgb)
    guides_store(active)
    return ok, why


def clear_guide(ch, sock_path=None):
    """Clear one channel's awaiting-replug flash: {"cmd":"patch_guide","clear":[ch]} to the
    concentrator, and drop it from the guides file.  -> (ok, why)."""
    ok, why = send_doc({"cmd": EC.SERIAL_CMD_PATCH_GUIDE, "clear": [ch]}, sock_path)
    active = guides_load()
    active.pop(str(ch), None)
    guides_store(active)
    return ok, why


def ring_channel_for_bell(bell):
    """The concentrator channel now patched to bell (the lowest if several), or None.
    No ChannelMap rows for the concentrator yet: the identity map, channel n -> bell n."""
    if not ChannelMap.objects.filter(src=CM.SRC).exists():
        return bell if bell in CHANNELS else None
    return channel_of_bell(CM.current()).get(bell)


def send_test_strike(ch, sock_path=None):
    """Ring button: {"cmd":"test_strike","ch":k} to the concentrator.  -> (ok, why)."""
    try:
        line = serialheads.check_command({"cmd": EC.SERIAL_CMD_TEST_STRIKE, "ch": ch})
        serialheads.send_command(line, path=sock_path)
    except (OSError, ValueError) as e:
        log.warning("test_strike send failed: %s", e)
        return False, str(e)
    return True, None


def clear_all_guides(sock_path=None):
    ok, why = send_doc({"cmd": EC.SERIAL_CMD_PATCH_GUIDE, "guides": {}}, sock_path)
    guides_store({})
    return ok, why


def guides_path():
    env = os.environ.get(GUIDES_ENV)
    if env:
        return env
    changes_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(changes_dir, GUIDES_FILENAME)


def guides_load(path=None):
    try:
        with open(path or guides_path(), "r", encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return {}
    g = doc.get("guides") if isinstance(doc, dict) else None
    if not isinstance(g, dict):
        return {}
    out = {}
    for k, v in g.items():
        if (isinstance(k, str) and k.isdigit() and int(k) in CHANNELS
                and isinstance(v, list) and len(v) == 3
                and all(isinstance(x, int) and 0 <= x <= 255 for x in v)):
            out[k] = v
    return out


def guides_store(guides, path=None):
    try:
        write_json_atomic(path or guides_path(),
                          {"guides": guides, "updated_ms": int(time.time() * 1000)},
                          prefix=".guides-")
    except OSError as e:
        log.warning("patch guides file not written: %s", e)

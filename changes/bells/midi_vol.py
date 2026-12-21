"""midi_vol.py -- the Zynthian Sound bar on /chimes/bells/: mute and volume.

The page --POST--> Django (this module) --{"cmd":"midi_vol",...}-->
serialheads.check_command --> ingest_serial --> the Pico's USB data port.
The Pico sends MIDI CC 102 (mute: 127 muted, 0 not) and CC 7 (channel
volume, 0 while muted) on its MIDI outputs, 5-pin DIN first, so the
Zynthian on the DIN cable hears them.  The Pico reports its state back in
the serial heartbeat as "mv" (volume 0-127) and "mm" (mute), which this
module reads for the page.

The volume is shown as 0-100 % and sent as MIDI 0-127.

Nothing is stored in the database (no migration): the Pico holds the state
in RAM until it reboots.

Planned follow-on, not implemented: when the Zynthian is on the LAN, send
volume and mute straight to its mixer over OSC (UDP port 1370) instead of
through the Pico's DIN MIDI.
"""

import json
import logging

from events import serialheads, serialingest

log = logging.getLogger(__name__)

PERCENT_MAX = 100
MIDI_MAX = 127
CMD = "midi_vol"


def percent_to_midi(pct):
    """0-100 % -> MIDI 0-127, rounded."""
    pct = max(0, min(PERCENT_MAX, int(pct)))
    return (pct * MIDI_MAX + PERCENT_MAX // 2) // PERCENT_MAX


def midi_to_percent(value):
    """MIDI 0-127 -> 0-100 %, rounded."""
    value = max(0, min(MIDI_MAX, int(value)))
    return (value * PERCENT_MAX + MIDI_MAX // 2) // MIDI_MAX


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def command_from_request(doc):
    """The page's JSON -> the Pico command dict.
    Accepts {"percent": 0..100} and / or {"mute": bool}; "volume" (MIDI
    0..127) is accepted too.  ValueError(reason) if it is not one."""
    if not isinstance(doc, dict):
        raise ValueError("not a sound command")
    for k in doc:
        if k not in ("percent", "volume", "mute"):
            raise ValueError("unknown key %r" % str(k)[:20])
    if "percent" in doc and "volume" in doc:
        raise ValueError("percent and volume")
    out = {"cmd": CMD}
    if "percent" in doc:
        p = doc["percent"]
        if not _is_int(p) or not 0 <= p <= PERCENT_MAX:
            raise ValueError("bad percent")
        out["volume"] = percent_to_midi(p)
    if "volume" in doc:
        v = doc["volume"]
        if not _is_int(v) or not 0 <= v <= MIDI_MAX:
            raise ValueError("bad volume")
        out["volume"] = v
    if "mute" in doc:
        if not isinstance(doc["mute"], bool):
            raise ValueError("bad mute")
        out["mute"] = doc["mute"]
    if len(out) == 1:
        raise ValueError("no volume or mute")
    return out


def send(doc, sock_path=None):
    """Check and send one Pico midi_vol command.  -> (True, None) or (False, reason).
    ValueError if the command itself is bad."""
    line = serialheads.check_command(doc)
    try:
        serialheads.send_command(line, path=sock_path)
    except OSError as e:
        log.warning("midi_vol send failed (%s): %s", sock_path or serialheads.cmd_sock_path(), e)
        return False, "ingest_serial is not listening (%s)" % e
    return True, None


def pico_state(status_path=None):
    """The Pico's Zynthian sound from its newest serial heartbeat:
    {"available", "stale", "age_s", "volume", "mute", "percent", "reason"}."""
    info = serialingest.latest(path=status_path)
    if not info:
        return {"available": False, "stale": True, "age_s": None, "volume": None,
                "mute": None, "percent": None, "reason": "no serial heartbeat yet"}
    hb = info.get("heartbeat") or {}
    body = hb.get("body") if isinstance(hb.get("body"), dict) else {}
    mv, mm = body.get("mv"), body.get("mm")
    age_s = None if info.get("age_ms") is None else round(info["age_ms"] / 1000.0, 1)
    stale = bool(info.get("stale"))
    if not _is_int(mv) or not 0 <= mv <= MIDI_MAX or not isinstance(mm, bool):
        return {"available": False, "stale": stale, "age_s": age_s, "volume": None,
                "mute": None, "percent": None,
                "reason": "Pico heartbeat has no sound state yet (update sandswing firmware)"}
    return {"available": True, "stale": stale, "age_s": age_s, "volume": mv, "mute": mm,
            "percent": midi_to_percent(mv), "reason": None}


def dumps(obj):
    return json.dumps(obj)

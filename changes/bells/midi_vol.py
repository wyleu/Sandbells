"""midi_vol.py -- Zynthian sound control (home knob and /chimes/bells/ bar).

Sandbells is the canonical owner of the wanted (volume, mute) state once the
user changes sound from the UI: POST /chimes/bells/sound/ persists it atomically
to changes/sound_state.json (events.soundstate) and immediately sends
{"cmd":"midi_vol","volume":V,"mute":M,"force":true} through ingest_serial to the
Pico.  ingest_serial also re-asserts that canonical state periodically and
whenever a Pico heartbeat's mv/mm disagrees (e.g. after a Pico or Zynthian
reboot).

Until the user sets sound from Sandbells, GET /chimes/bells/sound/ falls back
to the Pico heartbeat's mv/mm and ingest_serial does not override the Pico.

The volume is shown as 0-100 % and sent as MIDI 0-127.
"""

import json
import logging

from events import constants as C
from events import serialheads, serialingest, soundstate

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


def apply_request(doc, status_path=None, state_path=None, sock_path=None):
    """Parse a POSTed sound change, merge with current canonical / Pico state,
    persist canonical (volume, mute) atomically, and send a forced midi_vol
    command to the Pico.  -> (ok, reason, wire_cmd, saved_state).
    Raises ValueError on bad input (nothing saved or sent)."""
    parsed = command_from_request(doc)
    canon = soundstate.load_canonical(path=state_path)
    pico = pico_state(status_path=status_path) if canon is None else None

    if "volume" in parsed:
        volume = parsed["volume"]
    elif canon is not None:
        volume = canon["volume"]
    elif pico and pico["available"]:
        volume = pico["volume"]
    else:
        volume = C.SOUND_DEFAULT_VOLUME

    if "mute" in parsed:
        mute = parsed["mute"]
    elif canon is not None:
        mute = canon["mute"]
    elif pico and pico["available"]:
        mute = pico["mute"]
    else:
        mute = False

    saved = soundstate.save_canonical(volume, mute, path=state_path)
    wire_cmd = {"cmd": CMD, "volume": volume, "mute": mute, "force": True}
    ok, why = send(wire_cmd, sock_path=sock_path)
    return ok, why, wire_cmd, saved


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


def sound_state(status_path=None, state_path=None):
    """Canonical sound state for GET /chimes/bells/sound/ and page templates.
    If canonical state has been saved, returns it (available=True, stale=False)
    alongside Pico readback and in_sync status.  Otherwise falls back to the
    Pico heartbeat."""
    pico = pico_state(status_path=status_path)
    canon = soundstate.load_canonical(path=state_path)
    if canon is None:
        return {
            "available": pico["available"],
            "stale": pico["stale"],
            "canonical": False,
            "age_s": pico["age_s"],
            "volume": pico["volume"],
            "mute": pico["mute"],
            "percent": pico["percent"],
            "reason": pico["reason"],
            "pico_available": pico["available"],
            "pico_stale": pico["stale"],
            "pico_volume": pico["volume"],
            "pico_mute": pico["mute"],
            "in_sync": bool(pico["available"] and not pico["stale"]),
        }
    vol = canon["volume"]
    mute = canon["mute"]
    in_sync = bool(
        pico["available"] and not pico["stale"]
        and pico["volume"] == vol and pico["mute"] == mute
    )
    return {
        "available": True,
        "stale": False,
        "canonical": True,
        "age_s": pico["age_s"],
        "volume": vol,
        "mute": mute,
        "percent": midi_to_percent(vol),
        "reason": None if pico["available"] else pico["reason"],
        "pico_available": pico["available"],
        "pico_stale": pico["stale"],
        "pico_volume": pico["volume"],
        "pico_mute": pico["mute"],
        "in_sync": in_sync,
    }


def dumps(obj):
    return json.dumps(obj)

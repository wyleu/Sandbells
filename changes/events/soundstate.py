"""Canonical Zynthian sound state (volume 0..127, mute bool) persisted on disk.

Stored as a small atomic JSON file beside db.sqlite3 (changes/sound_state.json,
overridable via SANDBELLS_SOUND_STATE).  Both gunicorn and sandbells-ingest-serial
run as sandbells:sandbells with WorkingDirectory=/home/sandbells/Code/Sandbells/changes,
so both processes share the file with zero DB migrations and zero SQLite lock contention.

Until the user sets volume or mute from Sandbells, no file exists: load_canonical()
returns None, GET /chimes/bells/sound/ falls back to the Pico heartbeat, and
ingest_serial does not override the Pico.  Once saved, Sandbells is canonical and
ingest_serial re-asserts {"cmd":"midi_vol","volume":V,"mute":M,"force":true} to the
Pico periodically and on any heartbeat mismatch.
"""

import json
import os
import time

from events import constants as C
from events import serialheads
from events.ingeststatus import write_json_atomic

MIDI_MIN = 0
MIDI_MAX = 127


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def sound_state_path():
    env = os.environ.get(C.SOUND_STATE_ENV)
    if env:
        return env
    changes_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(changes_dir, C.SOUND_STATE_FILENAME)


def load_canonical(path=None):
    """Read the saved canonical sound state, or None if missing / unreadable / invalid."""
    p = path or sound_state_path()
    try:
        with open(p, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    vol = doc.get("volume")
    mute = doc.get("mute")
    if not _is_int(vol) or not MIDI_MIN <= vol <= MIDI_MAX or not isinstance(mute, bool):
        return None
    updated_ms = doc.get("updated_ms")
    if not _is_int(updated_ms):
        updated_ms = None
    return {"volume": vol, "mute": mute, "updated_ms": updated_ms}


def save_canonical(volume, mute, path=None, wall=time.time):
    """Validate and atomically persist the canonical (volume, mute) state."""
    if not _is_int(volume) or not MIDI_MIN <= volume <= MIDI_MAX:
        raise ValueError("bad volume")
    if not isinstance(mute, bool):
        raise ValueError("bad mute")
    p = path or sound_state_path()
    doc = {
        "volume": volume,
        "mute": mute,
        "updated_ms": int(wall() * C.MS_PER_S),
    }
    write_json_atomic(p, doc)
    return doc


def build_reassert_line(state):
    """Build a checked JSON command line with force=True for serial Outbox."""
    cmd = {
        "cmd": C.SERIAL_CMD_MIDI_VOL,
        "volume": state["volume"],
        "mute": state["mute"],
        "force": True,
    }
    return serialheads.check_command(cmd) + b"\n"

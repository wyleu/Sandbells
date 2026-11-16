"""Chimes player: one tune at a time through fluidsynth on this Pi.

Play starts bells/chime_driver.py detached (it plays the MIDI and writes a
small state file); Stop kills its process group.  Every gunicorn worker
reads the same state file, so the page, a reload or the full-screen view
all see the same player.  A file lock keeps two Plays from racing.

Settings, all optional, read with defaults (no settings file is edited):
  /etc/sandbells/settings.json  {"chimes": {"soundfont": ..., "audio_device": ...,
                                             "gain": ..., "program_changes": false}}
  or Django settings SANDBELLS_CHIMES_SOUNDFONT, SANDBELLS_CHIMES_AUDIO_DEVICE,
  SANDBELLS_CHIMES_GAIN, SANDBELLS_CHIMES_PLAYER_STATE.
The default soundfont is the Sandbach 8-bell font when it is installed,
else FluidR3_GM.
"""

from __future__ import annotations

import fcntl
import os
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from django.conf import settings

from bells import chimes as chime_files
from bells import chime_driver, chime_notemap

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SOUNDFONT_DIR = Path("/usr/local/share/sounds/sf2")
SOUNDFONT_SANDBACH_8 = SOUNDFONT_DIR / "sandbach_bells_8.sf2"         # default
SOUNDFONT_SANDBACH_12 = SOUNDFONT_DIR / "Sandbach Bells_n_12.sf2"     # optional, by setting
SOUNDFONT_GM = Path("/usr/share/sounds/sf2/FluidR3_GM.sf2")           # fluid-soundfont-gm
DEFAULT_SOUNDFONTS = (SOUNDFONT_SANDBACH_8, SOUNDFONT_GM)
DEFAULT_AUDIO_DRIVER = "alsa"
DEFAULT_AUDIO_DEVICE = "hw:CARD=sndrpihifiberry"
DEFAULT_GAIN = 0.6
FLUIDSYNTH = "fluidsynth"

TEMPO_PERCENT_MIN = 50
TEMPO_PERCENT_MAX = 150
TEMPO_PERCENT_STEP = 5
TEMPO_PERCENT_DEFAULT = 100
PERCENT = 100

STATE_FILE_NAME = "player-state.json"
LOCK_FILE_NAME = "player.lock"
SPAWN_WAIT_S = 5               # the --daemon parent exits at once
STOP_WAIT_S = 2.0
STOP_POLL_S = 0.05
PROC_CMDLINE = "/proc/%d/cmdline"

SETTING_SOUNDFONT = "SANDBELLS_CHIMES_SOUNDFONT"
SETTING_AUDIO_DEVICE = "SANDBELLS_CHIMES_AUDIO_DEVICE"
SETTING_GAIN = "SANDBELLS_CHIMES_GAIN"
SETTING_STATE = "SANDBELLS_CHIMES_PLAYER_STATE"
SETTINGS_JSON_BLOCK = "chimes"


class PlayerError(Exception):
    """Play cannot start; the message says why."""


def _json_settings() -> dict:
    from bells.app_settings import _load
    raw, _ = _load()
    block = raw.get(SETTINGS_JSON_BLOCK) if isinstance(raw, dict) else None
    return block if isinstance(block, dict) else {}


def player_config() -> dict:
    js = _json_settings()

    def pick(setting, key, default):
        value = getattr(settings, setting, None)
        if value in (None, ""):
            value = js.get(key)
        return default if value in (None, "") else value

    soundfont = pick(SETTING_SOUNDFONT, "soundfont", None)
    if soundfont is None:
        soundfont = next((str(p) for p in DEFAULT_SOUNDFONTS if p.is_file()),
                         str(DEFAULT_SOUNDFONTS[0]))
    return {
        "soundfont": str(soundfont),
        "audio_driver": str(js.get("audio_driver") or DEFAULT_AUDIO_DRIVER),
        "audio_device": str(pick(SETTING_AUDIO_DEVICE, "audio_device", DEFAULT_AUDIO_DEVICE)),
        "gain": float(pick(SETTING_GAIN, "gain", DEFAULT_GAIN)),
        "fluidsynth": str(js.get("fluidsynth") or FLUIDSYNTH),
        "program_changes": bool(js.get("program_changes", False)),
    }


def state_path() -> Path:
    configured = getattr(settings, SETTING_STATE, None)
    return Path(configured) if configured else chime_files.chimes_root() / STATE_FILE_NAME


@contextmanager
def _locked():
    path = state_path().with_name(LOCK_FILE_NAME)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _driver_alive(pid) -> bool:
    """True only if pid is running and is our driver (not a reused pid)."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        with open(PROC_CMDLINE % pid, "rb") as f:
            return chime_driver.DRIVER_TAG.encode() in f.read()
    except OSError:
        return False


def tempo_factor(percent) -> float:
    try:
        p = float(percent)
    except (TypeError, ValueError):
        p = TEMPO_PERCENT_DEFAULT
    return max(TEMPO_PERCENT_MIN, min(TEMPO_PERCENT_MAX, p)) / PERCENT


def read_state() -> dict:
    state = chime_driver.read_state(state_path())
    if state.get("playing") and not _driver_alive(state.get("pid")):
        state.update(playing=False, phase=state.get("phase") if state.get("phase")
                     in ("finished", "error") else "stopped")
    return state


def stop() -> dict:
    with _locked():
        return _stop_unlocked()


def _stop_unlocked() -> dict:
    path = state_path()
    state = chime_driver.read_state(path)
    pid, pgid = state.get("pid"), state.get("pgid")
    if _driver_alive(pid):
        # its own process group (never ours: that would be the web worker's)
        target = (pgid if isinstance(pgid, int) and pgid > 0 and pgid != os.getpgrp()
                  else None)
        try:
            if target:
                os.killpg(target, signal.SIGTERM)
            else:
                os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        end = time.monotonic() + STOP_WAIT_S
        while _driver_alive(pid) and time.monotonic() < end:
            time.sleep(STOP_POLL_S)
        if _driver_alive(pid):
            try:
                if target:
                    os.killpg(target, signal.SIGKILL)
                else:
                    os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
    if state:
        state.update(playing=False, phase="stopped")
        path.parent.mkdir(parents=True, exist_ok=True)
        chime_driver.write_state(path, state)
    return state


def driver_command(tune, factor, from_sec, cfg) -> list:
    cmd = [sys.executable, chime_driver.__file__,
           "--midi", tune.midi.path, "--state", str(state_path()),
           "--soundfont", cfg["soundfont"], "--fluidsynth", cfg["fluidsynth"],
           "--audio-driver", cfg["audio_driver"], "--audio-device", cfg["audio_device"],
           "--gain", str(cfg["gain"]), "--factor", str(factor),
           "--from-sec", str(max(0.0, float(from_sec or 0))),
           "--slug", tune.slug, "--title", tune.title, "--daemon"]
    if cfg["program_changes"]:
        cmd.append("--program-changes")
    return cmd


def play(tune, percent=TEMPO_PERCENT_DEFAULT, from_sec=0.0) -> dict:
    """Stop whatever is playing, then play tune.  Raises PlayerError."""
    if not tune.midi:
        raise PlayerError("%s has no MIDI file" % tune.title)
    cfg = player_config()
    if not Path(cfg["soundfont"]).is_file():
        raise PlayerError("soundfont not found: %s" % cfg["soundfont"])
    factor = tempo_factor(percent)
    with _locked():
        _stop_unlocked()
        state_path().parent.mkdir(parents=True, exist_ok=True)
        try:
            spawn = subprocess.Popen(driver_command(tune, factor, from_sec, cfg),
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, close_fds=True)
            spawn.wait(SPAWN_WAIT_S)          # the daemon's first parent exits at once
        except (OSError, subprocess.TimeoutExpired) as e:
            raise PlayerError("could not start the player: %s" % e)
    return {"playing": True, "phase": "loading", "slug": tune.slug, "title": tune.title,
            "tempo_factor": factor, "from_sec": from_sec, "started_at": None}


def status(events=None, now=None) -> dict:
    """The state for the page, with the server clock and the current event."""
    now = time.time() if now is None else now
    state = read_state()
    out = {"playing": bool(state.get("playing")), "phase": state.get("phase", "stopped"),
           "slug": state.get("slug", ""), "title": state.get("title", ""),
           "started_at": state.get("started_at"),
           "tempo_factor": state.get("tempo_factor", 1.0),
           "error": state.get("error", ""), "now": now, "event_index": -1}
    if out["playing"] and out["started_at"] and events:
        written = (now - out["started_at"]) * out["tempo_factor"]
        out["event_index"] = chime_notemap.event_at(events, written)
        out["written_sec"] = written
    return out

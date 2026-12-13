"""align.py -- what the Alignment page needs from the farm registry.

The page talks to the concentrator Pico directly (its own WebSocket, like the
farm page), so Django only has to say which device and at which addresses.
Or, when the concentrator's USB data port is on this Pi (ingest_serial has it
open; the way with link.ring_send "off", no Wi-Fi), through Django and
ingest_serial: commands POSTed to /farm/heads/serial/cmd/, the Pico's lines
polled from /farm/heads/serial/ (events/serialheads.py).  pick_via() chooses;
?via=ws or ?via=serial on the page's address overrides.
Which heads are active comes from the Pico itself (align_info / heartbeat);
the rule lives here as ACTIVE_KINDS so the page and its tests agree with
sandswing's src/align_scope.py.
"""
import json

from events.constants import CONCENTRATOR_FAMILY

from . import bell_map

# survey kinds with a laser fitted and allowed to be driven (sandswing
# align_scope.ACTIVE_KINDS).  Not: empty, trigger, loopback, fault.
ACTIVE_KINDS = ("head_new", "head_old", "head_laser")
# a laser test head: laser side only, no PT / LM393 yet (sandswing
# align_scope.LASER_TEST_KINDS).  The page shows laser current and drive only.
LASER_TEST_KINDS = ("head_laser",)
KEEPALIVE_MS = 2000          # page -> Pico scope keep-alive (Pico stops after 10 s)
WINDOW_MS = 2000             # width of the rolling trace
VIA_WS = "ws"
VIA_SERIAL = "serial"
VIAS = (VIA_WS, VIA_SERIAL)


def pick_via(inst, serial_open, override=None):
    """"serial" or "ws": an override that is one of VIAS wins; else serial
    when ingest_serial has the Pico's data port open; else ws if the entry
    has an address; else serial (it says what is missing)."""
    if override in VIAS:
        return override
    if serial_open:
        return VIA_SERIAL
    return VIA_WS if ws_urls(inst) else VIA_SERIAL


def ws_urls(inst):
    """Every WebSocket address of a registry entry, the main one first, then
    alt_ws_urls (home / tower), without repeats."""
    out = []
    for u in [inst.get("ws_url")] + list(inst.get("alt_ws_urls") or []):
        if u and str(u) not in out:
            out.append(str(u))
    return out


def is_concentrator(inst):
    return inst.get("family") == CONCENTRATOR_FAMILY


def pick(instances, index=None):
    """-> (index, inst) of the concentrator to align, or (None, None).
    index None: the first concentrator.  An index that is not a concentrator
    gives (None, None) too (the view turns that into a 404)."""
    if index is None:
        for i, d in enumerate(instances):
            if is_concentrator(d):
                return i, d
        return None, None
    if 0 <= index < len(instances) and is_concentrator(instances[index]):
        return index, instances[index]
    return None, None


def note_table():
    """{"65": {"bell": 1, "name": "F4", "colour": "#ff2020"}, ...}: every bell note's number, name and
    colour, from bells/bell_map.py (the colours are the front page's, bell_band.js), for the graph's
    MIDI mark labels."""
    colours = bell_map.colours()[0]
    return {str(midi): {"bell": number, "name": name, "colour": colours[number]}
            for number, midi, name in bell_map.BELLS}


def page_config(inst, via=VIA_WS, serial_urls=None, heads_urls=None):
    """The dict the page's JS reads (rendered with json_script).
    serial_urls: {"cmdUrl", "pollUrl", "logUrl"} (the views' reverse()).
    heads_urls: {"channelUrl", "captureUrl", "recordsUrl"}: the Head records pages the
    "Save readings and graph" button talks to (always Django, whichever way the Pico is reached)."""
    from events import constants as EC
    cfg = {"id": inst.get("id", ""), "name": inst.get("name", ""),
           "wsUrls": ws_urls(inst), "keepAliveMs": KEEPALIVE_MS,
           "windowMs": WINDOW_MS, "activeKinds": list(ACTIVE_KINDS),
           "laserTestKinds": list(LASER_TEST_KINDS), "via": via,
           "notes": note_table()}
    if serial_urls:
        cfg["serial"] = dict(serial_urls, pollMs=EC.SERIAL_HEADS_POLL_MS,
                             liveMs=EC.SERIAL_HEADS_LIVE_MS)
    if heads_urls:
        cfg["heads"] = dict(heads_urls)
    return cfg

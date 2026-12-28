"""serialheads.py -- the sandheads page over the Pico's USB data port.

With link.ring_send "off" the concentrator has no Wi-Fi and no /ws, so the
sandheads page cannot talk to it directly.  ingest_serial is the one owner
of the data port (ttyACM1); this is the small path through it:

  page --POST--> Django (check_command) --datagram--> SERIAL_CMD_SOCK_PATH
       --> ingest_serial (CommandInbox) --line--> Pico (tune.SerialTune ->
       align_scope.Aligner)
  Pico --align / align_ack / align_info lines--> ingest_serial (HeadsFile)
       --> SERIAL_HEADS_PATH (tmpfs) <--GET poll-- page

Only {"cmd":"align",...} commands go through, re-serialised here from the
checked fields (a page can never put a newline or anything else on the
port).  The Pico stops the scope by itself 10 s after the last keep-alive
and at once when the port is closed, so a page or ingest_serial going away
leaves nothing running.  No Django import here (ingest_serial and the views
both use it).  Protocol: sandswing docs/align-scope.md.
"""

import errno
import json
import logging
import os
import socket
import time
from collections import deque

from . import constants as C
from .ingeststatus import read_ingest_status, write_json_atomic

log = logging.getLogger(C.LOGGER_NAME + ".serial")


def cmd_sock_path():
    return os.environ.get(C.SERIAL_CMD_SOCK_ENV) or C.SERIAL_CMD_SOCK_PATH


def heads_path():
    return os.environ.get(C.SERIAL_HEADS_ENV) or C.SERIAL_HEADS_PATH


# ---- the page's command -------------------------------------------------------
def _int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _check_bellmap_command(doc):
    for k in doc:
        if k not in C.SERIAL_CMD_BELLMAP_KEYS:
            raise ValueError("unknown key %r" % str(k)[:20])
    raw_map = doc.get("map")
    if not isinstance(raw_map, list) or len(raw_map) != C.SERIAL_CMD_BELLMAP_SLOTS:
        raise ValueError("bad map")
    bmap = []
    for b in raw_map:
        if not _int(b) or not 1 <= b <= C.SERIAL_CMD_BELLMAP_SLOTS:
            raise ValueError("bad bell")
        bmap.append(b)
    out = {"cmd": C.SERIAL_CMD_BELLMAP, "map": bmap}
    if "delay_ms" in doc and doc["delay_ms"] is not None:
        raw_d = doc["delay_ms"]
        if not isinstance(raw_d, list) or len(raw_d) != C.SERIAL_CMD_BELLMAP_SLOTS:
            raise ValueError("bad delay_ms")
        delays = []
        for d in raw_d:
            if not _int(d) or not C.DELAY_MS_MIN <= d <= C.DELAY_MS_MAX:
                raise ValueError("bad delay_ms")
            delays.append(d)
        out["delay_ms"] = delays
    line = json.dumps(out, separators=(",", ":")).encode(C.TEXT_ENCODING)
    if len(line) > C.SERIAL_CMD_MAX_B:
        raise ValueError("too long")
    return line


def _check_midi_vol_command(doc):
    """{"cmd":"midi_vol","volume":0..127,"mute":true|false}: either or both.
    volume a plain int, mute a plain bool (sandswing tune.py parse_command)."""
    for k in doc:
        if k not in C.SERIAL_CMD_MIDI_VOL_KEYS:
            raise ValueError("unknown key %r" % str(k)[:20])
    if "volume" not in doc and "mute" not in doc:
        raise ValueError("no volume or mute")
    out = {"cmd": C.SERIAL_CMD_MIDI_VOL}
    if "volume" in doc:
        v = doc["volume"]
        if not _int(v) or not 0 <= v <= C.MIDI_CC_MAX:
            raise ValueError("bad volume")
        out["volume"] = v
    if "mute" in doc:
        m = doc["mute"]
        if not isinstance(m, bool):
            raise ValueError("bad mute")
        out["mute"] = m
    if "force" in doc:
        f = doc["force"]
        if not isinstance(f, bool):
            raise ValueError("bad force")
        out["force"] = f
    line = json.dumps(out, separators=(",", ":")).encode(C.TEXT_ENCODING)
    if len(line) > C.SERIAL_CMD_MAX_B:
        raise ValueError("too long")
    return line


def _rgb(v):
    return (isinstance(v, list) and len(v) == 3
            and all(_int(x) and 0 <= x <= C.SERIAL_CMD_RGB_MAX for x in v))


def _check_patch_guide_command(doc):
    """{"cmd":"patch_guide","guides":{"<ch>":[r,g,b],...}} sets guides ({} clears all);
    {"cmd":"patch_guide","clear":[ch,...]} clears those channels.  Channels 1-based 1..8,
    written as decimal strings in "guides" (JSON object keys); [r,g,b] 0..255 sRGB."""
    for k in doc:
        if k not in C.SERIAL_CMD_PATCH_GUIDE_KEYS:
            raise ValueError("unknown key %r" % str(k)[:20])
    if ("guides" in doc) == ("clear" in doc):
        raise ValueError("need guides or clear")
    out = {"cmd": C.SERIAL_CMD_PATCH_GUIDE}
    if "guides" in doc:
        g = doc["guides"]
        if not isinstance(g, dict):
            raise ValueError("bad guides")
        guides = {}
        for k, v in g.items():
            if not (isinstance(k, str) and k.isdigit() and str(int(k)) == k
                    and 1 <= int(k) <= C.SERIAL_CMD_PATCH_GUIDE_MAX_CH):
                raise ValueError("bad guide channel")
            if not _rgb(v):
                raise ValueError("bad guide colour")
            guides[k] = list(v)
        out["guides"] = guides
    else:
        c = doc["clear"]
        if not isinstance(c, list) or not c:
            raise ValueError("bad clear")
        clear = []
        for ch in c:
            if not _int(ch) or not 1 <= ch <= C.SERIAL_CMD_PATCH_GUIDE_MAX_CH:
                raise ValueError("bad clear channel")
            clear.append(ch)
        out["clear"] = clear
    line = json.dumps(out, separators=(",", ":")).encode(C.TEXT_ENCODING)
    if len(line) > C.SERIAL_CMD_MAX_B:
        raise ValueError("too long")
    return line


def _check_test_strike_command(doc):
    """{"cmd":"test_strike","ch":k}: one test stroke on channel k (1..8), from the
    Bells page Ring button."""
    for k in doc:
        if k not in C.SERIAL_CMD_TEST_STRIKE_KEYS:
            raise ValueError("unknown key %r" % str(k)[:20])
    ch = doc.get("ch")
    if not _int(ch) or not 1 <= ch <= C.SERIAL_CMD_TEST_STRIKE_MAX_CH:
        raise ValueError("bad channel")
    return json.dumps({"cmd": C.SERIAL_CMD_TEST_STRIKE, "ch": ch},
                      separators=(",", ":")).encode(C.TEXT_ENCODING)


def check_command(doc):
    """A page command (parsed JSON) -> its line (bytes, no newline), built
    from the checked fields only.  ValueError(reason) if it is not one."""
    if not isinstance(doc, dict):
        raise ValueError("not an align command")
    if doc.get("cmd") == C.SERIAL_CMD_BELLMAP:
        return _check_bellmap_command(doc)
    if doc.get("cmd") == C.SERIAL_CMD_MIDI_VOL:
        return _check_midi_vol_command(doc)
    if doc.get("cmd") == C.SERIAL_CMD_PATCH_GUIDE:
        return _check_patch_guide_command(doc)
    if doc.get("cmd") == C.SERIAL_CMD_TEST_STRIKE:
        return _check_test_strike_command(doc)
    if doc.get("cmd") != C.SERIAL_CMD_NAME:
        raise ValueError("not an align command")
    for k in doc:
        if k not in C.SERIAL_CMD_KEYS:
            raise ValueError("unknown key %r" % str(k)[:20])
    out = {"cmd": C.SERIAL_CMD_NAME}
    if doc.get("info") is True:
        out["info"] = True
    elif "lasers" in doc:
        # every laser off / on (sandswing tune.Tuner.lasers_off / lasers_on): no ch
        if not isinstance(doc["lasers"], bool) or len(doc) != 2:
            raise ValueError("bad lasers")
        out["lasers"] = doc["lasers"]
    elif "bench" in doc:
        # "Ignore tower (bench)": the lease that lifts the tower refusals (sandswing
        # bench_lease.py); no ch; it lapses with the scope keep-alive
        if not isinstance(doc["bench"], bool) or len(doc) != 2:
            raise ValueError("bad bench")
        out["bench"] = doc["bench"]
    else:
        ch = doc.get("ch")
        if not _int(ch) or not 1 <= ch <= C.SERIAL_CMD_MAX_CH:
            raise ValueError("bad channel")
        out["ch"] = ch
        if "scope" in doc:
            if not isinstance(doc["scope"], bool):
                raise ValueError("bad scope")
            out["scope"] = doc["scope"]
        elif "laser" in doc:
            # one head's laser off / on (sandswing tune.Tuner.laser_off / laser_on)
            if not isinstance(doc["laser"], bool):
                raise ValueError("bad laser")
            out["laser"] = doc["laser"]
        elif "thr_mid" in doc:
            if doc["thr_mid"] is not True:
                raise ValueError("bad thr_mid")
            out["thr_mid"] = True
        else:
            for key in ("thr", "drive", "drive10", "thr10"):
                if key in doc:
                    v = doc[key]
                    if not _int(v) or v not in (-1, 1):
                        raise ValueError("bad step")
                    out[key] = v
                    break
            else:
                raise ValueError("nothing to do")
    line = json.dumps(out, separators=(",", ":")).encode(C.TEXT_ENCODING)
    if len(line) > C.SERIAL_CMD_MAX_B:
        raise ValueError("too long")
    return line


def send_command(line, path=None):
    """Django side: one checked line to ingest_serial.  -> True, or
    OSError (ingest_serial not running / not listening)."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    try:
        s.setblocking(False)
        s.sendto(line, path or cmd_sock_path())
    finally:
        s.close()
    return True


class CommandInbox:
    """ingest_serial side: the datagram socket the views send to.
    fileno() for select; take() -> checked lines (bytes, newline added)."""

    def __init__(self, path=None):
        self.path = path or cmd_sock_path()
        self.sock = None
        self.received = 0
        self.refused = 0

    def open(self):
        try:
            os.unlink(self.path)                  # a socket left by an earlier run
        except FileNotFoundError:
            pass
        s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        s.setblocking(False)
        s.bind(self.path)
        os.chmod(self.path, C.SERIAL_CMD_SOCK_MODE)
        self.sock = s
        return self

    def fileno(self):
        return self.sock.fileno()

    def take(self):
        out = []
        while self.sock is not None:
            try:
                data = self.sock.recv(C.SERIAL_CMD_MAX_B + 1)
            except OSError as e:
                if e.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EINTR):
                    break
                raise
            self.received += 1
            try:
                if len(data) > C.SERIAL_CMD_MAX_B:
                    raise ValueError("too long")
                line = check_command(json.loads(data.decode(C.TEXT_ENCODING)))
            except (ValueError, UnicodeDecodeError) as e:
                self.refused += 1                 # the view checks first; never trust it
                log.debug("serial command refused: %s", e)
                continue
            out.append(line + b"\n")
        return out

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            finally:
                self.sock = None
                try:
                    os.unlink(self.path)
                except OSError:
                    pass


# ---- the Pico's replies, for the page ----------------------------------------
def is_heads_line(doc):
    return (isinstance(doc, dict) and doc.get("schema") == C.SERIAL_HB_SCHEMA
            and doc.get("type") in C.SERIAL_HEADS_TYPES and isinstance(doc.get("body"), dict))


class HeadsFile:
    """The newest SERIAL_HEADS_KEEP scope lines, numbered, in SERIAL_HEADS_PATH
    (atomic, tmpfs), plus the relay's counters.  Never raises."""

    def __init__(self, path, wall=time.time, keep=C.SERIAL_HEADS_KEEP):
        self.path = path
        self.wall = wall
        self.items = deque(maxlen=keep)
        self.errors = 0
        self.doc = {"schema": C.SERIAL_HEADS_SCHEMA, "pid": os.getpid(),
                    "started_ms": self._now(), "connected": False, "n": 0,
                    "items": [], "relayed": 0, "dropped": 0, "refused": 0,
                    "last_cmd_ms": None, "last_line_ms": None}

    def _now(self):
        return int(self.wall() * C.MS_PER_S)

    def write(self):
        if not self.path:
            return
        self.doc["items"] = list(self.items)
        self.doc["written_ms"] = self._now()
        try:
            write_json_atomic(self.path, self.doc, prefix=".heads-")
        except Exception as e:
            self.errors += 1
            if self.errors == 1:
                log.warning("heads file %s: %s", self.path, e)

    def line(self, doc):
        now = self._now()
        self.doc["n"] += 1
        self.doc["last_line_ms"] = now
        self.items.append({"n": self.doc["n"], "ms": now, "doc": doc})
        self.write()

    def connected(self, yes):
        self.doc["connected"] = bool(yes)
        if not yes:
            self.items.clear()                    # a scope never outlives the port
        self.write()

    def relayed(self, n_ok, n_dropped, n_refused=0):
        self.doc["relayed"] += n_ok
        self.doc["dropped"] += n_dropped
        self.doc["refused"] += n_refused
        self.doc["last_cmd_ms"] = self._now()
        self.write()


def _aged(item, now):
    """The item's doc with C.HEADS_AGE_KEY in its body: ms from when it was true to now.  A mark
    says when in "at_ms" (the note); any other doc is as old as the file line (when it was written)."""
    doc = item["doc"]
    body = doc.get("body") if isinstance(doc, dict) else None
    if not isinstance(body, dict):
        return doc
    since = body.get("at_ms") if doc.get("type") == C.HEADS_MARK_TYPE else item.get("ms")
    if not isinstance(since, (int, float)) or isinstance(since, bool):
        return doc
    out = dict(doc)
    out["body"] = dict(body, **{C.HEADS_AGE_KEY: max(0, int(now - since))})
    return out


def heads(after=0, now_ms=None, path=None, aged=False):
    """For the page's poll: {"running", "connected", "n", "items" (newer than
    after, oldest first: the Pico's docs), "age_ms" (of the newest line),
    "relayed", "dropped"}.  running False: no file, or ingest_serial is not
    writing it.  aged: every item's body carries C.HEADS_AGE_KEY (the MIDI file: the page
    places readings and notes by it)."""
    doc, file_age = read_ingest_status(path or heads_path())
    now = int(time.time() * C.MS_PER_S) if now_ms is None else now_ms
    if not doc or doc.get("schema") != C.SERIAL_HEADS_SCHEMA:
        return {"running": False, "connected": False, "n": 0, "items": [], "age_ms": None,
                "relayed": 0, "dropped": 0}
    items = [_aged(i, now) if aged else i["doc"] for i in doc.get("items") or []
             if isinstance(i, dict) and isinstance(i.get("n"), int) and i["n"] > after]
    last = doc.get("last_line_ms")
    return {"running": True, "connected": bool(doc.get("connected")), "n": doc.get("n", 0),
            "items": items, "age_ms": None if last is None else max(0, now - last),
            "relayed": doc.get("relayed", 0), "dropped": doc.get("dropped", 0)}

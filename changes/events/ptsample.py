"""ptsample.py -- the channel 1 PT light log (PtSample rows) and its 24-hour graph.

sandswing's serial heartbeat body carries "pt": [ch, volts, spread]
(pt_level.brief: the Orange/White wire of channel 1 on GP27, only while that
channel is an active head).  ingest_serial hands every good heartbeat to
QuarterLogger.heartbeat(); the first one with a channel-1 reading at or after
each quarter hour (:00, :15, :30, :45) becomes one PtSample row, together with
the head and bell declared in channel 1 then on the Bells page patchbay,
and the rig location in force (RigLocation: Desk or Tower, set on the
sandheads light panel)
(ChannelMap channel -> bell, PhysicalHead.bell head -> bell).  No head
declared: head is empty.  No bell patched: bell is empty.  No "pt": no row.

More light pulls the PT voltage DOWN ("heads": {"pt_light": "lowers"}):
reflector about 0.16 V, blocked about 2 V.

graph() builds the 24-hour graph (UK time of day across, PT volts up, one
line per day) as plain SVG data for the sandheads page; no JavaScript draws it.
"""

import logging
import math
from datetime import datetime, timedelta, timezone

from django.utils import timezone as djtz

from . import constants as C
from . import localtime
from .headlog import reading

log = logging.getLogger(C.LOGGER_NAME + ".serial")

UTC = timezone.utc
SECONDS_PER_MIN = 60
QUARTER_S = C.PT_SAMPLE_EVERY_MIN * SECONDS_PER_MIN


def quarter_start(at):
    """The quarter-hour mark at or before the aware datetime at (UTC epoch)."""
    t = int(at.timestamp())
    return t - t % QUARTER_S


def current_location(at=None):
    """The rig location in force at the aware time at (now if None): the newest
    RigLocation row valid then, or PT_LOCATION_DEFAULT if never set."""
    from .models import RigLocation
    q = RigLocation.objects.all()
    if at is not None:
        q = q.filter(valid_from__lte=at)
    row = q.order_by("-valid_from", "-id").first()
    return row.location if row is not None else C.PT_LOCATION_DEFAULT


def location_is_set():
    from .models import RigLocation
    return RigLocation.objects.exists()


def set_location(location, at=None):
    """Record a change of rig location by hand (history kept).  Setting the
    manual location already in force changes nothing.  -> True if a row was added."""
    from .models import RigLocation
    if location not in C.PT_LOCATION_KEYS:
        raise ValueError("not a rig location: %r" % (location,))
    latest = RigLocation.objects.order_by("-valid_from", "-id").first()
    if (latest is not None and latest.location == location
            and latest.source == C.LOCATION_SOURCE_MANUAL):
        return False
    RigLocation.objects.create(location=location, source=C.LOCATION_SOURCE_MANUAL,
                               **({"valid_from": at} if at else {}))
    return True


def location_description():
    """The current location and how it was set, for the light panel."""
    from .autolocation import describe
    from .models import RigLocation
    latest = RigLocation.objects.order_by("-valid_from", "-id").first()
    if latest is None:
        return describe(C.PT_LOCATION_DEFAULT, C.LOCATION_SOURCE_MANUAL)
    return describe(latest.location, latest.source)


def clean_location(value):
    """A requested location if it is one of PT_LOCATION_KEYS, else None."""
    return value if value in C.PT_LOCATION_KEYS else None


def declared(channel=C.PT_SAMPLE_CHANNEL):
    """-> (PhysicalHead or None, bell or None) declared in the channel now.
    The bell is the one patched to the channel (ChannelMap); the head is the
    one mounted on that bell (PhysicalHead.bell)."""
    from bells import channel_mapping as CM
    from .models import PhysicalHead
    bell = CM.current().bells.get(channel)
    head = PhysicalHead.objects.filter(bell=bell).first() if bell is not None else None
    return head, bell


class QuarterLogger:
    """heartbeat(doc, now_ms): store a channel-1 reading on the first
    heartbeat at or after each quarter hour.  Never raises (a failed write
    is logged once, and tried again on the next heartbeat)."""

    def __init__(self, save=None, lookup=None, last_at=None):
        from .autolocation import Detector
        self.detector = Detector()
        self.save = save or _save
        self.lookup = lookup or declared
        self.last_at = last_at or _last_at
        self.slot = None          # quarter start (epoch s) of the last row
        self.loaded = False
        self.rows = 0
        self.failed = 0

    def heartbeat(self, doc, now_ms=None):
        try:
            return self._heartbeat(doc, now_ms)
        except Exception as e:
            self._failed(e)
            return False

    def _heartbeat(self, doc, now_ms):
        r = reading(doc)
        if r is None or r["ch"] != C.PT_SAMPLE_CHANNEL:
            return False
        at = (datetime.fromtimestamp(now_ms / C.MS_PER_S, UTC) if now_ms is not None
              else djtz.now())
        slot = quarter_start(at)
        if not self.loaded:
            last = self.last_at()
            self.slot = quarter_start(last) if last is not None else None
            self.loaded = True
        if self.slot is not None and slot <= self.slot:
            return False
        head, bell = self.lookup(C.PT_SAMPLE_CHANNEL)
        location = self.detector.detect(at)
        self.save({"at": at, "channel": r["ch"], "pt_v": r["pt_v"], "pt_span": r["pt_span"],
                   "head": head, "bell": bell, "uid": r["uid"],
                   "location": location})
        self.slot = slot
        self.rows += 1
        return True

    def _failed(self, e):
        self.failed += 1
        if self.failed == 1:
            log.warning("PT light log: %s", e)


def _save(row):
    from .models import PtSample
    PtSample.objects.create(**row)


def _last_at():
    from .models import PtSample
    last = PtSample.objects.filter(channel=C.PT_SAMPLE_CHANNEL).order_by("-at").first()
    return None if last is None else last.at


# ---- the 24-hour graph -------------------------------------------------------

# older days, oldest first; today is drawn on top in PT_TODAY_COLOUR
DAY_COLOURS = ("#7f8fa6", "#5fa8d3", "#9b7fd4", "#d47fb0", "#c9a36a", "#6fbf9a",
               "#b0b85f", "#d98c5f", "#8fb8c9", "#c98f8f", "#a0a0d0", "#80b080", "#c0a0e0")
PT_TODAY_COLOUR = "#ffd978"
DAY_WIDTH = 1.6
TODAY_WIDTH = 3.6
POINT_R = 3.2
LABEL_FONT = 20
SVG_DECIMALS = 1
MINUTES_PER_DAY = C.PT_SAMPLE_HOURS_PER_DAY * C.PT_SAMPLE_MINUTES_PER_HOUR


def _who(head_number, bell):
    if head_number is None and bell is None:
        return "no head declared"
    h = "head %d" % head_number if head_number is not None else "no head declared"
    b = "bell %d" % bell if bell is not None else "no bell"
    return "%s, %s" % (h, b)


def _r(v):
    return round(v, SVG_DECIMALS)


def graph(now=None, days=C.PT_SAMPLE_GRAPH_DAYS, location=None):
    """-> dict for the template: days (oldest first, each with its SVG
    segments and points), grid lines, labels, the latest sample."""
    from .models import PtSample
    tz = localtime.display_tz()
    now = (now or djtz.now()).astimezone(tz)
    today = now.date()
    first_day = today - timedelta(days=days - 1)
    start = datetime.combine(first_day, datetime.min.time(), tz)
    current = current_location()
    location = clean_location(location) or current
    rows = list(PtSample.objects.filter(channel=C.PT_SAMPLE_CHANNEL, at__gte=start,
                                        location=location)
                .select_related("head").order_by("at"))

    by_day = {}
    for s in rows:
        loc = s.at.astimezone(tz)
        by_day.setdefault(loc.date(), []).append((loc, s))

    vmax = C.PT_SAMPLE_GRAPH_V_MAX
    if rows:
        top = max(s.pt_v for s in rows)
        if top > vmax:
            vmax = math.ceil(top / C.PT_SAMPLE_GRAPH_V_STEP) * C.PT_SAMPLE_GRAPH_V_STEP

    x0, x1 = C.PT_SAMPLE_SVG_LEFT, C.PT_SAMPLE_SVG_W - C.PT_SAMPLE_SVG_RIGHT
    y0, y1 = C.PT_SAMPLE_SVG_TOP, C.PT_SAMPLE_SVG_H - C.PT_SAMPLE_SVG_BOTTOM

    def X(minutes):
        return _r(x0 + (x1 - x0) * minutes / MINUTES_PER_DAY)

    def Y(v):
        v = min(max(v, 0.0), vmax)
        return _r(y1 - (y1 - y0) * v / vmax)

    out_days = []
    day_list = sorted(by_day)
    older = [d for d in day_list if d != today]
    for d in day_list:
        is_today = d == today
        colour = (PT_TODAY_COLOUR if is_today
                  else DAY_COLOURS[(len(older) - 1 - older.index(d)) % len(DAY_COLOURS)])
        segs, pts, cur = [], [], []
        prev_at = None
        whos = []
        for loc, s in by_day[d]:
            minutes = loc.hour * C.PT_SAMPLE_MINUTES_PER_HOUR + loc.minute + loc.second / SECONDS_PER_MIN
            who = _who(s.head.head_number if s.head_id else None, s.bell)
            if who not in whos:
                whos.append(who)
            if prev_at is not None and (s.at - prev_at).total_seconds() > C.PT_SAMPLE_LINE_GAP_S:
                segs.append(cur)
                cur = []
            cur.append("%s,%s" % (X(minutes), Y(s.pt_v)))
            prev_at = s.at
            pts.append({"x": X(minutes), "y": Y(s.pt_v),
                        "title": "%s %s: %.3f V, %s" % (loc.strftime("%a %d %b"),
                                                        loc.strftime("%H:%M"), s.pt_v, who)})
        if cur:
            segs.append(cur)
        out_days.append({
            "date": d, "label": d.strftime("%a %d %b"), "today": is_today,
            "colour": colour, "width": TODAY_WIDTH if is_today else DAY_WIDTH,
            "segments": [" ".join(seg) for seg in segs if len(seg) > 1],
            "points": pts, "n": len(pts), "who": "; ".join(whos),
        })

    ylines = []
    v = 0.0
    while v <= vmax + 1e-9:
        ylines.append({"y": Y(v), "label": ("%g" % round(v, 2))})
        v += C.PT_SAMPLE_GRAPH_V_STEP
    xlines = []
    for h in range(0, C.PT_SAMPLE_HOURS_PER_DAY + 1, C.PT_SAMPLE_GRAPH_HOUR_STEP):
        xlines.append({"x": X(h * C.PT_SAMPLE_MINUTES_PER_HOUR), "label": "%02d:00" % h})

    latest = None
    if rows:
        s = rows[-1]
        loc = s.at.astimezone(tz)
        latest = {"when": loc.strftime("%a %d %b %H:%M"), "pt_v": s.pt_v,
                  "who": _who(s.head.head_number if s.head_id else None, s.bell)}
    return {
        "days": out_days, "ylines": ylines, "xlines": xlines, "vmax": vmax,
        "w": C.PT_SAMPLE_SVG_W, "h": C.PT_SAMPLE_SVG_H,
        "x0": x0, "x1": x1, "y0": y0, "y1": y1,
        "label_font": LABEL_FONT, "point_r": POINT_R,
        "n_days": days, "every_min": C.PT_SAMPLE_EVERY_MIN, "channel": C.PT_SAMPLE_CHANNEL,
        "latest": latest, "count": len(rows),
        # legend newest first
        "legend": list(reversed(out_days)),
        "location": location, "location_label": C.PT_LOCATION_LABELS[location],
        "current": current, "current_label": C.PT_LOCATION_LABELS[current],
        "location_description": location_description(),
        "location_recheck_min": C.LOCATION_RECHECK_MIN,
        "location_set": location_is_set(),
        "choices": [{"key": k, "label": lab, "shown": k == location, "current": k == current}
                    for k, lab in C.PT_LOCATIONS],
    }


def samples_json(now=None, days=C.PT_SAMPLE_GRAPH_DAYS, location=None):
    """The graph's samples as plain data (UK local times)."""
    from .models import PtSample
    tz = localtime.display_tz()
    now = (now or djtz.now()).astimezone(tz)
    start = datetime.combine(now.date() - timedelta(days=days - 1), datetime.min.time(), tz)
    out = []
    location = clean_location(location) or current_location()
    for s in (PtSample.objects.filter(channel=C.PT_SAMPLE_CHANNEL, at__gte=start,
                                      location=location)
              .select_related("head").order_by("at")):
        out.append({"at_utc": s.at.astimezone(UTC).isoformat(),
                    "at_local": s.at.astimezone(tz).isoformat(),
                    "channel": s.channel, "pt_v": s.pt_v, "pt_span": s.pt_span,
                    "head": s.head.head_number if s.head_id else None, "bell": s.bell,
                    "uid": s.uid, "location": s.location})
    return {"channel": C.PT_SAMPLE_CHANNEL, "days": days, "every_min": C.PT_SAMPLE_EVERY_MIN,
            "location": location, "current_location": current_location(),
            "samples": out}

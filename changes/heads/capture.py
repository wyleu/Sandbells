"""capture.py -- "Save readings and graph" on the sandheads page.

The page (static/js/align.js) tells Django which channel it is looking at; this
says which physical head is recorded in that channel, and saves one HeadReading
and (when the page sends one) the picture of the graph as a HeadImage.  Django
does all the checking: the page only reports what it shows.
"""

import base64
import binascii
import math

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from . import constants as C
from .models import Head, HeadImage, HeadReading, STAGE_ACCEPT, STAGES


class CaptureError(ValueError):
    """Nothing was saved; the text is for the person at the page."""

    def __init__(self, text, status=400):
        super().__init__(text)
        self.status = status


def heads_in_channel(ch):
    """Every head whose record says it is fitted now in channel ch, by label."""
    return sorted(Head.objects.filter(channel=ch), key=lambda h: h.label)


def lookup(ch):
    """What the sandheads card needs to know about channel ch."""
    return {
        "ch": ch,
        "heads": [{"label": h.label, "url": reverse("heads:head", args=[h.label])}
                  for h in heads_in_channel(ch)],
        "records_url": reverse("heads:list"),
        "stages": [[value, label] for value, label in STAGES],
        "max_image_bytes": C.IMAGE_MAX_BYTES,
    }


def _number(data, key, lo, hi, whole=False):
    """data[key] as a number in lo..hi, or None when absent / null."""
    v = data.get(key)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise CaptureError("%s is not a number" % key)
    if not lo <= v <= hi:
        raise CaptureError("%s is out of range (%s to %s)" % (key, lo, hi))
    return int(round(v)) if whole else float(v)


def _text(data, key, limit):
    v = data.get(key)
    if v is None:
        return ""
    if not isinstance(v, str):
        raise CaptureError("%s is not text" % key)
    return v.strip()[:limit]


def decode_image(text):
    """-> (png bytes, None), (None, None) when there is no picture, or
    (None, why) when there is one that cannot be kept."""
    if not text:
        return None, None
    if not isinstance(text, str) or not text.startswith(C.DATA_URL_PREFIX):
        return None, "the picture was not a PNG"
    try:
        png = base64.b64decode(text[len(C.DATA_URL_PREFIX):], validate=True)
    except (binascii.Error, ValueError):
        return None, "the picture could not be read"
    if not png.startswith(C.PNG_SIGNATURE):
        return None, "the picture was not a PNG"
    if len(png) > C.IMAGE_MAX_BYTES:
        return None, "the picture is too big (%d KB; the limit is %d KB)" % (
            -(-len(png) // 1024), C.IMAGE_MAX_BYTES // 1024)
    return png, None


def build_note(window_ms, stopped, pt_now, pt_min, pt_max, ma_old):
    """The reading's note: where the numbers came from."""
    parts = ["From sandheads, last %g s on the graph (%s)." % (
        window_ms / 1000.0, "stopped" if stopped else "running")]
    if pt_min is None or pt_max is None:
        parts.append("No PT level: only channel 1 has the PT wire.")
    else:
        parts.append("PT lit = lowest on the graph, dark = highest.")
        if pt_max - pt_min < C.PT_SWING_MIN_V:
            parts.append("PT hardly moved, so no mirror pass in this window.")
    if pt_now is not None:
        parts.append("PT now %.*f V." % (C.PT_DECIMALS, pt_now))
    if ma_old:
        parts.append("Laser mA is from before strokes began.")
    return " ".join(parts)[:C.NOTE_MAX_LEN]


def clean(data):
    """The posted JSON -> checked values, or CaptureError."""
    if not isinstance(data, dict):
        raise CaptureError("not a readings message")
    ch = _number(data, "ch", C.CHANNEL_MIN, C.CHANNEL_MAX, whole=True)
    if ch is None:
        raise CaptureError("no channel given")
    label = _text(data, "head", C.HEAD_LABEL_MAX)
    stage = _text(data, "stage", C.CHOICE_MAX_LEN) or STAGE_ACCEPT
    if stage not in dict(STAGES):
        raise CaptureError("unknown stage %r" % stage)
    return {
        "ch": ch, "label": label, "stage": stage,
        "drive_pct": _number(data, "drive_pct", C.DRIVE_PCT_MIN, C.DRIVE_PCT_MAX),
        "laser_ma": _number(data, "laser_ma", 0, C.LASER_MA_MAX),
        "threshold": _number(data, "threshold", 0, C.THRESHOLD_MAX, whole=True),
        "pt_now": _number(data, "pt_now", 0, C.PT_V_MAX),
        "pt_min": _number(data, "pt_min", 0, C.PT_V_MAX),
        "pt_max": _number(data, "pt_max", 0, C.PT_V_MAX),
        "window_ms": _number(data, "window_ms", 0, C.WINDOW_MS_MAX, whole=True) or 0,
        "stopped": data.get("stopped") is True,
        "ma_old": data.get("ma_old") is True,
        "caption": _text(data, "caption", C.IMAGE_CAPTION_MAX_LEN),
        "image": data.get("image"),
    }


def save(data):
    """Save one reading (and its picture) for the head recorded in the channel.
    -> dict for the page.  Raises CaptureError; then nothing was saved."""
    v = clean(data)
    heads = heads_in_channel(v["ch"])
    if not heads:
        raise CaptureError("No head is recorded in channel %d: nothing saved." % v["ch"], 409)
    if len(heads) > 1:
        raise CaptureError("%s are all recorded in channel %d: nothing saved. Change one "
                           "on the Head records page." % (
                               " and ".join("head %s" % h.label for h in heads), v["ch"]), 409)
    head = heads[0]
    if v["label"] != head.label:
        raise CaptureError("The records now say head %s is in channel %d, not head %s: "
                           "nothing saved. Reload this page." % (head.label, v["ch"], v["label"] or "?"), 409)
    png, why_not = decode_image(v["image"])
    now = timezone.now()
    with transaction.atomic():
        reading = HeadReading.objects.create(
            head=head, taken_at=now, stage=v["stage"], channel=v["ch"],
            drive_pct=v["drive_pct"], laser_ma=v["laser_ma"], threshold=v["threshold"],
            pt_v_lit=v["pt_min"], pt_v_dark=v["pt_max"],
            note=build_note(v["window_ms"], v["stopped"], v["pt_now"], v["pt_min"],
                            v["pt_max"], v["ma_old"]))
        image = None
        if png is not None:
            image = HeadImage.objects.create(
                head=head, reading=reading, taken_at=now, channel=v["ch"],
                caption=v["caption"], png=png)
    out = {
        "ok": True, "head": head.label, "reading_id": reading.pk,
        "reading_url": "%s#reading-%d" % (reverse("heads:head", args=[head.label]), reading.pk),
        "head_url": reverse("heads:head", args=[head.label]),
        "image_saved": image is not None,
        "image_url": reverse("heads:image", args=[image.pk]) if image else "",
        "image_problem": why_not or "",
    }
    return out

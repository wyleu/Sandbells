"""models.py -- one row per sand.event/v1 message.

Times are integer ms (BigInteger: utc_ms ~1.8e12 overflows 32 bits).
(src, boot_id, seq) is the natural key; re-sends are ignored on insert, so
DBs from sandbells and sandbells2 merge idempotently.  host records which
Sandbells received the row and is NOT part of the key.
"""

import socket
from datetime import datetime, timedelta, timezone

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

from . import constants as C

UNIX_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def receiving_host():
    """Short hostname of this Sandbells (e.g. 'sandbells2'), truncated."""
    return socket.gethostname().split(".")[0][:C.HOST_MAX_LEN]


class Event(models.Model):
    src = models.CharField(max_length=C.SRC_MAX_LEN)
    device_id = models.CharField(max_length=C.DEVICE_ID_MAX_LEN,
                                 help_text="'id' on the wire")
    boot_id = models.CharField(max_length=C.BOOT_ID_MAX_LEN)
    seq = models.BigIntegerField()
    type = models.CharField(max_length=C.TYPE_MAX_LEN)
    ch = models.SmallIntegerField(null=True, blank=True)
    tick_ms = models.BigIntegerField()
    utc_ms = models.BigIntegerField(null=True, blank=True)
    err_ms = models.FloatField(null=True, blank=True)
    acc = models.CharField(max_length=C.CHOICE_MAX_LEN, null=True, blank=True)
    sync = models.CharField(max_length=C.CHOICE_MAX_LEN, null=True, blank=True)
    mode = models.CharField(max_length=C.CHOICE_MAX_LEN, null=True, blank=True)
    epoch = models.IntegerField(null=True, blank=True)
    session = models.IntegerField(null=True, blank=True)
    srv = models.CharField(max_length=C.SRV_MAX_LEN, null=True, blank=True)
    stratum = models.SmallIntegerField(null=True, blank=True)
    body = models.JSONField(default=dict, blank=True)
    raw = models.JSONField(default=dict, blank=True)
    received_at = models.DateTimeField(auto_now_add=True)
    host = models.CharField(max_length=C.HOST_MAX_LEN, default="", blank=True,
                            help_text="Sandbells that received it")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["src", "boot_id", "seq"],
                                    name="event_src_boot_seq_uniq"),
        ]
        indexes = [
            models.Index(fields=["session", "utc_ms"],
                         name="event_session_utc_idx"),
            models.Index(fields=["utc_ms"], name="event_utc_idx"),
        ]

    def __str__(self):
        return "%s %s/%s #%s" % (self.type, self.src, self.boot_id, self.seq)

    @classmethod
    def from_parsed(cls, p, host=None):
        """Unsaved Event from a parse.ParsedEvent.  host defaults to this
        machine's hostname, read now (not at import)."""
        if host is None:
            host = receiving_host()
        return cls(
            src=p.src, device_id=p.device_id, boot_id=p.boot_id, seq=p.seq,
            type=p.type, ch=p.ch, tick_ms=p.tick_ms, utc_ms=p.utc_ms,
            err_ms=p.err_ms, acc=p.acc, sync=p.sync, mode=p.mode,
            epoch=p.epoch, session=p.session, srv=p.srv, stratum=p.stratum,
            body=p.body, raw=p.raw, host=host,
        )

    @property
    def utc(self):
        """Aware UTC datetime from utc_ms (display only), or None."""
        if self.utc_ms is None:
            return None
        return UNIX_EPOCH + timedelta(milliseconds=self.utc_ms)


class ChannelMap(models.Model):
    """Which bell a device channel senses, from valid_from on.

    Many channels may map to one bell (e.g. two heads on the tenor), and
    their strokes stay distinct by ch.  A later row for the same src+ch
    replaces the earlier one from its valid_from; bell left empty means
    "unmapped" again.  Unmapped channels show as "ch N"."""
    src = models.CharField(max_length=C.SRC_MAX_LEN, default=C.DEFAULT_SRC)
    ch = models.PositiveSmallIntegerField()
    bell = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text="Bell number (1 = treble); empty = unmapped")
    delay_ms = models.PositiveSmallIntegerField(
        default=0,
        validators=[MinValueValidator(C.DELAY_MS_MIN), MaxValueValidator(C.DELAY_MS_MAX)],
        help_text="Per-channel MIDI strike delay in ms (0-2000)")
    valid_from = models.DateTimeField(
        default=timezone.now, help_text="Applies to strokes from this time on")
    note = models.CharField(max_length=C.NOTE_MAX_LEN, blank=True)

    class Meta:
        ordering = ["src", "ch", "valid_from"]
        constraints = [
            models.UniqueConstraint(fields=["src", "ch", "valid_from"],
                                    name="chmap_src_ch_from_uniq"),
        ]

    def __str__(self):
        target = ("bell %d" % self.bell) if self.bell is not None else "unmapped"
        return "%s ch %d -> %s" % (self.src, self.ch, target)

    @property
    def valid_from_ms(self):
        return int((self.valid_from - UNIX_EPOCH) / timedelta(milliseconds=1))


class HeadLevel(models.Model):
    """One reading of a head's raw phototransistor level (the Orange/White
    wire, sandswing pt_level.py on GP27), stored by ingest_serial from the
    serial heartbeat at most every PT_LOG_EVERY_S, so the day / night drift
    of the PT can be reviewed later (/farm/heads/pt-log.csv)."""
    at = models.DateTimeField(default=timezone.now, db_index=True)
    uid = models.CharField(max_length=C.PT_LOG_UID_MAX_LEN, blank=True, default="",
                           help_text="the Pico's UID")
    ch = models.PositiveSmallIntegerField(help_text="1-based channel")
    pt_v = models.FloatField(help_text="PT level, volts (mean of a short burst)")
    pt_span = models.FloatField(null=True, blank=True, help_text="max - min over the burst, volts")
    thr = models.IntegerField(null=True, blank=True, help_text="threshold target duty")
    thr_rb = models.IntegerField(null=True, blank=True, help_text="GP28 threshold readback")
    tower = models.CharField(max_length=C.PT_LOG_TOWER_MAX_LEN, blank=True, default="")

    class Meta:
        ordering = ["at"]

    def __str__(self):
        return "%s ch %d %.3f V" % (self.at, self.ch, self.pt_v)


class PtSample(models.Model):
    """One quarter-hourly reading of channel 1's background phototransistor
    level (the Orange/White wire on GP27), stored by ingest_serial from the
    serial heartbeat, with the head and bell declared in channel 1 at that
    moment (the Bells page patchbay).  Drawn as a 24-hour graph on the
    sandheads page (events/ptsample.py).  Every head has the
    Orange/White wire."""
    at = models.DateTimeField(default=timezone.now, db_index=True, help_text="UTC")
    channel = models.PositiveSmallIntegerField(default=C.PT_SAMPLE_CHANNEL, help_text="1-based channel")
    pt_v = models.FloatField(help_text="PT level, volts (mean of a short burst)")
    pt_span = models.FloatField(null=True, blank=True, help_text="max - min over the burst, volts")
    head = models.ForeignKey("PhysicalHead", null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="pt_samples",
                             help_text="head declared in the channel then; empty: none declared")
    bell = models.PositiveSmallIntegerField(null=True, blank=True,
                                            help_text="bell patched to the channel then; empty: none")
    uid = models.CharField(max_length=C.PT_LOG_UID_MAX_LEN, blank=True, default="",
                           help_text="the Pico's UID")
    location = models.CharField(max_length=C.PT_LOCATION_MAX_LEN, choices=C.PT_LOCATIONS,
                                default=C.PT_LOCATION_DEFAULT,
                                help_text="where the rig was (RigLocation) when recorded")

    class Meta:
        ordering = ["at"]

    def __str__(self):
        return "%s ch %d %.3f V %s" % (self.at, self.channel, self.pt_v, self.location)


class RigLocation(models.Model):
    """Where the rig is, as set on the sandheads light panel: one row per
    change, kept as history (valid_from).  The newest row is the current
    location; with no rows it is PT_LOCATION_DEFAULT."""
    location = models.CharField(max_length=C.PT_LOCATION_MAX_LEN, choices=C.PT_LOCATIONS)
    valid_from = models.DateTimeField(default=timezone.now, db_index=True, help_text="UTC")
    source = models.CharField(max_length=C.LOCATION_SOURCE_MAX_LEN, choices=C.LOCATION_SOURCES,
                              default=C.LOCATION_SOURCE_MANUAL,
                              help_text="manual, or the time host that was found")

    class Meta:
        ordering = ["valid_from", "id"]

    def __str__(self):
        return "%s from %s" % (self.location, self.valid_from)


# ---- the 10 physical heads and their Cat5 leads (Bells page patchbay) ----
PHYSICAL_HEAD_MIN = 1
PHYSICAL_HEAD_MAX = 10          # heads in the tower kit (8 bells, up to 10 heads)
PHYSICAL_BELL_MIN = 1
PHYSICAL_BELL_MAX = 8
LEAD_COLOUR_MAX_LEN = 8
# The 10-colour 1aTTack Cat5 pack, in pack order (head n starts with colour n).
LEAD_COLOURS = ("red", "orange", "yellow", "green", "blue",
                "purple", "pink", "grey", "black", "white")
LEAD_COLOUR_CHOICES = [(c, c.capitalize()) for c in LEAD_COLOURS]


def default_lead_colour(head_number):
    return LEAD_COLOURS[(head_number - PHYSICAL_HEAD_MIN) % len(LEAD_COLOURS)]


class PhysicalHead(models.Model):
    """One of the 10 physical heads, with the colour of its Cat5 lead, and the bell
    it is mounted on (empty: a spare in the tray).  Separate from heads.Head (the
    build / acceptance records keyed by the number written on the head)."""
    head_number = models.PositiveSmallIntegerField(
        unique=True,
        validators=[MinValueValidator(PHYSICAL_HEAD_MIN), MaxValueValidator(PHYSICAL_HEAD_MAX)],
        help_text="1-10")
    lead_colour = models.CharField(max_length=LEAD_COLOUR_MAX_LEN, choices=LEAD_COLOUR_CHOICES,
                                   default=LEAD_COLOURS[0])
    bell = models.PositiveSmallIntegerField(
        null=True, blank=True,
        validators=[MinValueValidator(PHYSICAL_BELL_MIN), MaxValueValidator(PHYSICAL_BELL_MAX)],
        help_text="Bell the head is mounted on (1-8); empty = spare")
    notes = models.CharField(max_length=C.NOTE_MAX_LEN, blank=True, default="")

    class Meta:
        ordering = ["head_number"]
        constraints = [
            models.UniqueConstraint(fields=["bell"], condition=models.Q(bell__isnull=False),
                                    name="physicalhead_bell_uniq"),
            models.CheckConstraint(check=models.Q(head_number__gte=PHYSICAL_HEAD_MIN,
                                                  head_number__lte=PHYSICAL_HEAD_MAX),
                                   name="physicalhead_number_range"),
        ]

    def __str__(self):
        where = ("bell %d" % self.bell) if self.bell is not None else "spare"
        return "H%d %s lead, %s" % (self.head_number, self.lead_colour, where)

    @classmethod
    def ensure_seeded(cls):
        """Create any missing head 1..10 with its pack colour, spare.  Existing rows are
        never changed.  -> the number of rows created."""
        have = set(cls.objects.values_list("head_number", flat=True))
        missing = [n for n in range(PHYSICAL_HEAD_MIN, PHYSICAL_HEAD_MAX + 1) if n not in have]
        if missing:
            cls.objects.bulk_create([cls(head_number=n, lead_colour=default_lead_colour(n))
                                     for n in missing], ignore_conflicts=True)
        return len(missing)

"""models.py -- one record per physical head, and the readings taken on it.

A Head is keyed by the number written on the head, not by the channel it
happens to be plugged into: heads move between channels, the record stays
with the head.  ChannelMap (events) still says which bell a channel senses.
Readings are typed in by hand from what the boot survey, sandheads and the
strokes page show, so recording does not depend on the Pico firmware.
"""

from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.utils import timezone

from . import constants as C

YES, NO, NOT_CHECKED = "yes", "no", ""
YES_NO = [(NOT_CHECKED, "not checked"), (YES, "yes"), (NO, "no")]

STAGE_BENCH = "bench"
STAGE_ACCEPT = "accept"
STAGE_TOWER = "tower"
STAGE_CHECK = "check"
STAGES = [
    (STAGE_ACCEPT, "Acceptance test"),
    (STAGE_BENCH, "On the bench (building)"),
    (STAGE_TOWER, "In the tower"),
    (STAGE_CHECK, "Re-check"),
]

BOOT_HEAD_NEW = "head_new"
BOOT_FAULT = "fault"
BOOT_OTHER = "other"
BOOT_CHOICES = [
    (NOT_CHECKED, "not checked"),
    (BOOT_HEAD_NEW, "settled as head_new"),
    (BOOT_FAULT, "fault"),
    (BOOT_OTHER, "something else (say in the note)"),
]

RESULT_PASS = "pass"
RESULT_FAIL = "fail"
RESULTS = [(NOT_CHECKED, "not decided"), (RESULT_PASS, "pass"), (RESULT_FAIL, "fail")]


def _channel(**kw):
    return models.PositiveSmallIntegerField(
        null=True, blank=True,
        validators=[MinValueValidator(C.CHANNEL_MIN), MaxValueValidator(C.CHANNEL_MAX)], **kw)


def _number(top, **kw):
    return models.FloatField(
        null=True, blank=True,
        validators=[MinValueValidator(0), MaxValueValidator(top)], **kw)


def label_sort_key(label):
    """'2' before '10'; labels that are not numbers after the numbers."""
    s = (label or "").strip()
    return (0, int(s), "") if s.isdigit() else (1, 0, s.lower())


class Head(models.Model):
    label = models.CharField(
        "number on the head", max_length=C.HEAD_LABEL_MAX, unique=True,
        validators=[RegexValidator(r"^[A-Za-z0-9-]+$",
                                   "use the number on the head: digits, letters or -")],
        help_text="the number written on the head")
    laser_side = models.BooleanField("laser side built", default=False)
    yellow_led = models.BooleanField("yellow LED fitted", default=False)
    monitoring_side = models.BooleanField("monitoring side built", default=False)
    channel = _channel(verbose_name="fitted now in channel",
                       help_text="empty: not plugged in")
    bell = models.PositiveSmallIntegerField(
        "fitted now on bell", null=True, blank=True,
        validators=[MinValueValidator(C.BELL_MIN), MaxValueValidator(C.BELL_MAX)],
        help_text="empty: not on a bell")
    note = models.CharField(max_length=C.NOTE_MAX_LEN, blank=True, default="")
    added_at = models.DateTimeField(default=timezone.now)
    changed_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["label"]

    def __str__(self):
        return "head %s" % self.label

    @property
    def latest(self):
        return self.readings.order_by("-taken_at", "-id").first()


class HeadReading(models.Model):
    """One set of readings on one head on one occasion (the acceptance steps:
    channel, boot survey, laser current at the drive in use, the mirror test,
    the PT level on channel 1).  Every field but the head may be left empty."""
    head = models.ForeignKey(Head, on_delete=models.PROTECT, related_name="readings")
    taken_at = models.DateTimeField("when", default=timezone.now, db_index=True)
    stage = models.CharField(max_length=C.CHOICE_MAX_LEN, choices=STAGES, default=STAGE_ACCEPT)
    channel = _channel(verbose_name="channel it was tested in")
    boot = models.CharField("boot survey", max_length=C.CHOICE_MAX_LEN,
                            choices=BOOT_CHOICES, blank=True, default=NOT_CHECKED)
    boot_ma = _number(C.LASER_MA_MAX, verbose_name="boot survey laser current, mA")
    drive_pct = _number(C.DRIVE_PCT_MAX, verbose_name="laser drive in use, %")
    laser_ma = _number(C.LASER_MA_MAX, verbose_name="laser current at that drive, mA",
                       help_text="as sandheads shows it")
    green_out = models.CharField("mirror: green LED on the head went out",
                                 max_length=C.CHOICE_MAX_LEN, choices=YES_NO,
                                 blank=True, default=NOT_CHECKED)
    strokes = models.CharField("mirror: strokes page showed strokes",
                               max_length=C.CHOICE_MAX_LEN, choices=YES_NO,
                               blank=True, default=NOT_CHECKED)
    pt_v_lit = _number(C.PT_V_MAX, verbose_name="PT level, mirror reflecting, V",
                       help_text="channel 1 only (Orange/White, GP27)")
    pt_v_dark = _number(C.PT_V_MAX, verbose_name="PT level, mirror away, V",
                        help_text="channel 1 only (Orange/White, GP27)")
    threshold = models.IntegerField("threshold saved", null=True, blank=True)
    result = models.CharField(max_length=C.CHOICE_MAX_LEN, choices=RESULTS,
                              blank=True, default=NOT_CHECKED)
    note = models.CharField(max_length=C.NOTE_MAX_LEN, blank=True, default="")
    entered_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-taken_at", "-id"]

    def __str__(self):
        return "head %s %s %s" % (self.head.label, self.stage, self.taken_at)


class HeadImage(models.Model):
    """A picture kept against one head: the sandheads graph saved with the
    "Save readings and graph" button (acceptance evidence), optionally tied to
    the reading saved with it.  The PNG bytes live in the database, so the
    database backup covers the pictures (the records JSON file does not)."""
    head = models.ForeignKey(Head, on_delete=models.PROTECT, related_name="images")
    reading = models.ForeignKey(HeadReading, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name="images")
    taken_at = models.DateTimeField("when", default=timezone.now, db_index=True)
    channel = _channel(verbose_name="channel it was taken in")
    caption = models.CharField(max_length=C.IMAGE_CAPTION_MAX_LEN, blank=True, default="")
    png = models.BinaryField(editable=False)
    size_bytes = models.PositiveIntegerField(default=0, editable=False)
    entered_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-taken_at", "-id"]

    def __str__(self):
        return "head %s picture %s" % (self.head.label, self.taken_at)

    def save(self, *args, **kwargs):
        self.size_bytes = len(self.png or b"")
        super().save(*args, **kwargs)

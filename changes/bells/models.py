from operator import mod
from django.db import models
from django.db import utils
# from palletes.models import Pallete
from .functions import DifferingLength, IntegrityErrorUnique
from .functions import  sanity, db_process
#from midiutil import MIDIFile
from midiutil.MidiFile import MIDIFile

MIDI_ASCII_NOTE_OFFSET = 48


class Pattern(models.Model):
    name = models.CharField(max_length=200)
    pub_date = models.DateTimeField(auto_now=True)
    history = models.TextField(blank=True)
    pattern = models.CharField(max_length=100, blank=True, unique=True)
    order = models.SmallIntegerField(help_text="Ordering of patterns rounds should explicitly be 0",
                                      default=100)
    number = models.SmallIntegerField(editable=False, help_text ="Bells in Pattern (calculated)", default=0)
    count = models.SmallIntegerField(help_text="Number of changes in pattern", null=True,)
    enable = models.BooleanField(help_text="Enable this Pattern", default = True)

    class Meta:
        ordering = ["order"]

    def save(self, *args, **kwargs):
        self.number = len(self.pattern)
        super().save(*args, **kwargs)

    def midi_file(self, filename=None):
        if filename:
            self.filename = filename
        else:
            self.filename = ''.join(['sandbells_',self.name,'_', str(self.number),'.MID'])

        degrees  = [60, 62, 64, 65, 67, 69, 71, 72]  # MIDI note number
        track    = 0
        channel  = 0
        time     = 0    # In beats
        duration = 1    # In beats
        tempo    = 60   # In BPM
        volume   = 100  # 0-127, as per the MIDI standard

        MyMIDI = MIDIFile(1)  # One track, defaults to format 1 (tempo track is created
                            # automatically)
        MyMIDI.addTempo(track, time, tempo)

        for i, pitch in enumerate(str(self.pattern)):
            pitch = ord(pitch) - MIDI_ASCII_NOTE_OFFSET
            MyMIDI.addNote(track, channel, pitch, time + i, duration, volume)

        with open(self.filename, "wb") as output_file:
            MyMIDI.writeFile(output_file)

    def populate_count(self, count):
        if self.count is None:
            self.count = count
            self.save()

           
    def __str__(self):
        return " ".join([self.name,' On ',str(self.number)])
 
class Change(models.Model):
    from_pat = models.ForeignKey('Pattern', related_name="from_pattern",on_delete=models.PROTECT,)
    to_pat = models.ForeignKey('Pattern', related_name="to_pattern",on_delete=models.PROTECT,)
    number = models.SmallIntegerField(editable=False, default = 0, help_text="Number of Bells in Change")

    def __str__(self):
        return ''.join(['From:',self.from_pat.name,' To:', self.to_pat.name,'On ',str(self.number),])

    def save(self, *args, **kwargs):
        self.number = len(self.from_pat.pattern)
        super().save(*args, **kwargs)
    
    def express(self, build_reverse=False):
        " Render the patterns between the two identified patterns"
        # Fetch the from_pat and to_pat 
        # Are the pattern length the same ?
        if len(self.from_pat.pattern) != len(self.to_pat.pattern):
            raise DifferingLength('Express has detected differing lengths')
            return False
        calls, result, swappair = db_process(self.from_pat.pattern, self.to_pat.pattern)

        for step, call  in enumerate(calls):
            try:
                pat_obj = Pattern.objects.get(pattern = call[1])
            except(Pattern.DoesNotExist):
                pat_obj = Pattern(pattern = call[1],
                                  name = call[1],
                                  history = " Built from %s to %s" % ( self.from_pat.pattern, self.to_pat.pattern),
                                  order = 999
                                  )
                pat_obj.save()
            item_obj, item_created  = ChangeItem.objects.get_or_create(
                change = self,
                pattern = pat_obj,
                step = step+1 
            )
        
        if build_reverse:        
            calls, result, swappair = db_process(self.to_pat.pattern, self.from_pat.pattern)
            for step, call  in enumerate(calls):
                pat_obj, pat_created = Pattern.objects.get_or_create(
                    pattern = call[1],
                    name = call[1],
                    history = "Reverse to %s to %s" % (self.from_pat.pattern, self.to_pat.pattern,),
                    order = 300
                )
                item_obj, item_created  = ChangeItem.objects.get_or_create(
                    change = self,
                    pattern = pat_obj,
                    step = step+1 
                )

class ChangeItem(models.Model):
    change = models.ForeignKey('Change',on_delete=models.CASCADE)
    step = models.SmallIntegerField()
    pattern = models.ForeignKey('Pattern', on_delete=models.CASCADE)
    pattern_str = models.CharField(max_length= 100, default='', blank=True)

    def save(self, *args, **kwargs):
        self.pattern_str = self.pattern.pattern
        super().save(*args, **kwargs)

class TowerManager(models.Manager):
    def get_by_natural_key(self, name):
        return self.get(name=name)

class Tower(models.Model):
    name = models.CharField(max_length=200)
    #pallete= models.ForeignKey(
    ##    Pallete,
    #    on_delete=models.PROTECT,
    #    help_text="The Colour Pallete used at this tower")
    
    objects = TowerManager()

    def natural_key(self):
        return (self.name,)

    def __str__(self):
        return self.name

    # def get_pallete(self):
    #     return self.pallete.colour_set.all()



class Bell(models.Model):
    tower = models.ForeignKey('Tower', on_delete=models.CASCADE, help_text= 'Tower bell is located in')
    bell = models.CharField(max_length=4, blank=True)
    weight = models.CharField(max_length= 10,help_text='Bell Weight', blank=True)
    nominal = models.CharField(max_length= 10, blank=True)
    note = models.CharField(max_length=3,help_text="Pitch of bell", blank=True)
    diameter = models.DecimalField(max_digits=6, decimal_places =3, blank=True)
    dated = models.CharField(max_length=6, blank=True)
    founder = models.CharField(max_length=100, blank=True)

    def __str__(self):
        return ' '.join([self.bell, str(self.tower)])
    

class Function(models.Model):
    name = models.CharField(max_length=60, help_text="function Name", unique=True)
    order = models.PositiveSmallIntegerField(unique=True)
    active = models.BooleanField(default=True)
    function = models.CharField(max_length=255)

    def __str__(self):
        return ' '.join(self.name, str(self.order)) 


# ---------------------------------------------------------------------------
# Chimes: handbell tune sheets (bells/chimes.py does the file work)
# ---------------------------------------------------------------------------

import hashlib
from pathlib import Path

from django.core.files.base import ContentFile
from django.core.validators import FileExtensionValidator, MinValueValidator
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils import timezone
from django.utils.text import slugify

from . import chimes as chime_files
from . import chime_catalogue, chime_marker, chime_midi, chime_notemap, chime_styles

CHIME_TITLE_MAX = 200
CHIME_SLUG_MAX = 200
CHIME_ORDER_DEFAULT = 100
CHIME_FILE_NAME_MAX = 255
CHIME_SHA256_LEN = 64
CHIME_SLUG_FALLBACK = "tune"
CHIME_LY_NOTE_MAX = 200
CHIME_LY_TIME_FORMAT = "%d %b %Y %H:%M"         # shown to people, local time


def _read_field_file(field_file) -> bytes:
    """The bytes of a FileField's file, saved or still being uploaded (an
    upload is left open and rewound, ready for the storage to save it)."""
    if not field_file._committed:
        f = field_file.file
        f.seek(0)
        data = f.read()
        f.seek(0)
        return data
    with field_file.storage.open(field_file.name, "rb") as f:
        return f.read()


class ChimeTune(models.Model):
    """One handbell tune: an uploaded PDF (or image) and its page images."""
    title = models.CharField(max_length=CHIME_TITLE_MAX)
    song_version = models.PositiveSmallIntegerField(
        "Version", default=chime_catalogue.SONG_VERSION_DEFAULT,
        validators=[MinValueValidator(chime_catalogue.SONG_VERSION_MIN)],
        help_text="1 for the first arrangement of this title; 2, 3… for another "
                  "(Congratulations, Jerusalem, Jesu Joy).  An older bundle with "
                  "no version is version 1.")
    slug = models.SlugField(max_length=CHIME_SLUG_MAX, unique=True, blank=True,
                            help_text="Used in the page address; made from the title when blank")
    order = models.SmallIntegerField(default=CHIME_ORDER_DEFAULT,
                                     help_text="Position in the Chimes menu (lowest first)")
    enable = models.BooleanField(default=True, help_text="Show this tune in the Chimes menu")
    notes = models.TextField(blank=True)
    source = models.FileField(
        upload_to=chime_files.SOURCES_DIR, storage=chime_files.chime_storage,
        max_length=CHIME_FILE_NAME_MAX,
        validators=[FileExtensionValidator(
            [ext.lstrip(".") for ext in chime_files.ALLOWED_EXTENSIONS])],
        help_text="A PDF (each page becomes one screen) or a single image")
    source_sha256 = models.CharField(max_length=CHIME_SHA256_LEN, blank=True, editable=False)
    source_black = models.FileField(
        "black-notes PDF", upload_to=chime_files.SOURCES_DIR, storage=chime_files.chime_storage,
        blank=True, max_length=CHIME_FILE_NAME_MAX,
        validators=[FileExtensionValidator(
            [ext.lstrip(".") for ext in chime_files.PDF_EXTENSIONS])],
        help_text="Optional: the black-notes score from chime-build, so the sheet can be re-made")
    source_numbers = models.FileField(
        "numbers-only PDF", upload_to=chime_files.SOURCES_DIR, storage=chime_files.chime_storage,
        blank=True, max_length=CHIME_FILE_NAME_MAX,
        validators=[FileExtensionValidator(
            [ext.lstrip(".") for ext in chime_files.PDF_EXTENSIONS])],
        help_text="Optional: the numbers-only score from chime-build, so the sheet can be re-made")
    source_black_sha256 = models.CharField(max_length=CHIME_SHA256_LEN, blank=True, editable=False)
    source_numbers_sha256 = models.CharField(max_length=CHIME_SHA256_LEN, blank=True, editable=False)
    source_ringing = models.FileField(
        "ringing-sheet PDF", upload_to=chime_files.SOURCES_DIR, storage=chime_files.chime_storage,
        blank=True, max_length=CHIME_FILE_NAME_MAX,
        validators=[FileExtensionValidator(
            [ext.lstrip(".") for ext in chime_files.PDF_EXTENSIONS])],
        help_text="Optional: the ringing-sheet score from chime-build, so the sheet can be re-made")
    source_ringing_sha256 = models.CharField(max_length=CHIME_SHA256_LEN, blank=True, editable=False)
    page_count = models.SmallIntegerField(default=0, editable=False)
    rendered = models.DateTimeField(null=True, blank=True, editable=False)
    render_error = models.TextField(blank=True, editable=False)
    pub_date = models.DateTimeField(auto_now=True)
    midi = models.FileField(
        upload_to=chime_files.MIDI_DIR, storage=chime_files.chime_storage, blank=True,
        max_length=CHIME_FILE_NAME_MAX,
        validators=[FileExtensionValidator(
            [ext.lstrip(".") for ext in chime_files.MIDI_EXTENSIONS])],
        help_text="Optional: the tune's MIDI file, for Play on the Chimes page")
    notemap = models.FileField(
        upload_to=chime_files.NOTEMAP_DIR, storage=chime_files.chime_storage, blank=True,
        max_length=CHIME_FILE_NAME_MAX,
        validators=[FileExtensionValidator(
            [ext.lstrip(".") for ext in chime_files.NOTEMAP_EXTENSIONS])],
        help_text="Optional: notemap.json from chime-build, so a dot follows the music")
    bell_problems = models.TextField(
        blank=True, editable=False,
        help_text="Notes that are not on the 8 bells (from the note map or the MIDI)")
    ly = models.FileField(
        "LilyPond source", upload_to=chime_files.ly_upload_to,
        storage=chime_files.chime_storage, blank=True, editable=False,
        max_length=CHIME_FILE_NAME_MAX,
        help_text="The tune's .ly from chime-build: the master copy the sheet, "
                  "MIDI and note map are made from")
    ly_sha256 = models.CharField(max_length=CHIME_SHA256_LEN, blank=True, editable=False)
    ly_built_sha256 = models.CharField(
        max_length=CHIME_SHA256_LEN, blank=True, editable=False,
        help_text="sha256 of the .ly the sheet, MIDI and note map were made from "
                  "(the bundle's); differs from ly_sha256 after a revert")

    class Meta:
        ordering = ["order", "title", "song_version"]
        constraints = [
            models.UniqueConstraint(
                fields=["title", "song_version"],
                name="bells_chimetune_title_song_version"),
        ]

    FILE_FIELDS = ("source", "source_black", "source_numbers", "source_ringing", "midi", "notemap", "ly")

    def __str__(self):
        return chime_catalogue.display_title(self.title, self.song_version)

    def pages_dir(self) -> Path:
        return chime_files.chimes_root() / chime_files.PAGES_DIR / str(self.pk)

    def ly_dir(self) -> "Path | None":
        """The folder holding the .ly and the files it includes, or None."""
        if not self.ly:
            return None
        return chime_files.chimes_root() / Path(self.ly.name).parent

    def ly_files(self) -> list[str]:
        """Names in the .ly folder: source.ly first, then its includes."""
        folder = self.ly_dir()
        if folder is None or not folder.is_dir():
            return []
        main = Path(self.ly.name).name
        names = sorted(p.name for p in folder.iterdir()
                       if p.is_file() and p.name != main
                       and chime_files.ly_include_name_ok(p.name))
        return ([main] if (folder / main).is_file() else []) + names

    def _unique_slug(self) -> str:
        base = slugify(self.title)[:CHIME_SLUG_MAX] or CHIME_SLUG_FALLBACK
        slug, n = base, 1
        while ChimeTune.objects.filter(slug=slug).exclude(pk=self.pk).exists():
            n += 1
            suffix = "-%d" % n
            slug = base[:CHIME_SLUG_MAX - len(suffix)] + suffix
        return slug

    def style_source(self, style: str):
        """The FileField for this style's PDF or image, or None."""
        name = chime_styles.STYLE_SOURCE_FIELD.get(chime_styles.normalise_style(style))
        return getattr(self, name, None) if name else None

    def available_styles(self) -> list[str]:
        """Sheet styles that have at least one page image, coloured first."""
        have = set(self.pages.values_list("style", flat=True).distinct())
        return [s for s in chime_styles.SHEET_STYLES if s in have]

    def page_for(self, number: int, style: str):
        """The ChimePage for this number and style, or the coloured fallback, or None."""
        style = chime_styles.normalise_style(style)
        page = self.pages.filter(number=number, style=style).first()
        if page is None and style != chime_styles.SHEET_STYLE_FALLBACK:
            page = self.pages.filter(number=number, style=chime_styles.SHEET_STYLE_FALLBACK).first()
        return page

    def save(self, *args, render=True, **kwargs):
        """Save, then (re)make the page images when the source is new or changed.
        Raises chimes.ChimeRenderError if that fails (render_error keeps why)."""
        if not self.slug:
            self.slug = self._unique_slug()
        old_files = {}
        if self.pk:
            old_files = (ChimeTune.objects.filter(pk=self.pk)
                         .values(*self.FILE_FIELDS).first()) or {}
        self.bell_problems = self.check_bells()
        self.ly_sha256 = self.ly_hash()
        super().save(*args, **kwargs)
        for name in self.FILE_FIELDS:
            old = old_files.get(name)
            if old and old != getattr(self, name).name:
                chime_files.chime_storage.delete(old)
        if render:
            self.render_pages()

    def ly_hash(self) -> str:
        """sha256 of the stored .ly, or '' (none, or not readable)."""
        if not self.ly:
            return ""
        try:
            return chime_files.file_sha256(Path(self.ly.path))
        except OSError:
            return ""

    def ly_marker(self) -> dict:
        """The Sandchime marker of the stored .ly (chime_marker.read_marker),
        or None when there is no .ly."""
        if not self.ly:
            return None
        try:
            text = Path(self.ly.path).read_text(errors="replace")
        except OSError:
            return None
        return chime_marker.read_marker(text)

    def ly_out_of_date(self) -> bool:
        """True when the .ly is not the one the sheet and MIDI were made from
        (after a revert): they need making again on the desk Pi."""
        return bool(self.ly_sha256 and self.ly_built_sha256
                    and self.ly_sha256 != self.ly_built_sha256)

    def keep_ly_version(self, note: str = "") -> "ChimeLyVersion | None":
        """Copy the current .ly into the history (before it is replaced).
        None when there is nothing to keep."""
        if not (self.pk and self.ly):
            return None
        try:
            data = Path(self.ly.path).read_bytes()
        except OSError:
            return None
        sha = hashlib.sha256(data).hexdigest()
        when = timezone.now()
        version = ChimeLyVersion(tune=self, sha256=sha, saved_at=when,
                                 note=note[:CHIME_LY_NOTE_MAX])
        version.file.save(chime_files.ly_history_name(when, sha), ContentFile(data),
                          save=True)
        return version

    def revert_ly(self, version: "ChimeLyVersion") -> bool:
        """Make an earlier version the current .ly again; the one it replaces
        is kept in the history first.  The pictures, MIDI and note map are not
        remade here (use Rebuild this tune in the admin).  False if it already is current."""
        if version.tune_id != self.pk:
            raise ValueError("that version belongs to another tune")
        with version.file.open("rb") as f:
            data = f.read()
        sha = hashlib.sha256(data).hexdigest()
        if self.ly and sha == self.ly_hash():
            return False
        self.keep_ly_version("replaced when the version saved %s was put back"
                             % timezone.localtime(version.saved_at).strftime(
                                 CHIME_LY_TIME_FORMAT))
        if self.ly and Path(self.ly.path).parent.is_dir():
            Path(self.ly.path).write_bytes(data)
        else:
            self.ly.save(chime_files.LY_FILE, ContentFile(data), save=False)
        self.ly_sha256 = sha
        ChimeTune.objects.filter(pk=self.pk).update(ly=self.ly.name, ly_sha256=sha)
        return True

    def notemap_data(self):
        """The note map as a dict, or None (no note map, or unreadable)."""
        if not self.notemap:
            return None
        try:
            return chime_notemap.load(_read_field_file(self.notemap).decode("utf-8"))
        except (OSError, UnicodeDecodeError, chime_notemap.NotemapError):
            return None

    def check_bells(self) -> str:
        """One line per note that is not one of the 8 bells: from the note map
        (bar and beat) when there is one, else from the MIDI.  '' when all fit."""
        data = self.notemap_data()
        if data is not None:
            # Re-check against the current 8 bells (older F5-F4 maps may
            # have an empty stored out_of_set).
            return "\n".join(chime_notemap.describe_problem(p)
                             for p in chime_notemap.problems_from_map(data))
        if not self.midi:
            return ""
        try:
            played = chime_midi.notes(chime_midi.read_midi(_read_field_file(self.midi)))
        except (OSError, chime_midi.MidiError):
            return "the MIDI file could not be read"
        allowed = set(chime_notemap.BELLS_8)
        return "\n".join(
            "%.2f s: %s (MIDI %d) is not one of the 8 bells"
            % (n.sec, chime_midi.pitch_name(n.pitch), n.pitch)
            for n in played if n.pitch not in allowed)

    def render_pages(self, force=False) -> bool:
        """Make the PNG pages from each style's PDF (or the single source).
        False if they were already up to date.  Raises chimes.ChimeRenderError."""
        if not self.source:
            return False
        styles = [s for s in chime_styles.SHEET_STYLES if self.style_source(s)]
        shas = {}
        stored = {style: getattr(self, chime_styles.STYLE_SOURCE_SHA_FIELD[style], "")
                  for style in styles}
        for style in styles:
            field = self.style_source(style)
            shas[style] = chime_files.file_sha256(Path(field.path))
        all_present = (
            self.page_count
            and all(self.pages.filter(style=style).count() == self.page_count
                    for style in styles)
            and set(styles) == set(self.available_styles()))
        hashes_ok = all(shas[style] == stored[style] for style in styles)
        if not force and all_present and hashes_ok:
            return False
        try:
            made = {}
            for style in styles:
                dest = chime_files.style_pages_dir(self.pages_dir(), style)
                made[style] = chime_files.render_source(Path(self.style_source(style).path), dest)
        except chime_files.ChimeRenderError as e:
            self.render_error = str(e)
            ChimeTune.objects.filter(pk=self.pk).update(render_error=self.render_error)
            raise
        from PIL import Image
        root = chime_files.chimes_root()
        self.pages.all().delete()
        coloured_files = made[chime_styles.SHEET_STYLE_COLOURED]
        for style, files in made.items():
            for number, f in enumerate(files, start=1):
                with Image.open(f) as im:
                    width, height = im.size
                ChimePage.objects.create(tune=self, number=number, style=style,
                                         image=f.relative_to(root).as_posix(),
                                         width=width, height=height)
        for style, field in chime_styles.STYLE_SOURCE_SHA_FIELD.items():
            setattr(self, field, shas.get(style, ""))
        self.page_count = len(coloured_files)
        self.rendered = timezone.now()
        self.render_error = ""
        updates = {field: getattr(self, field)
                   for field in chime_styles.STYLE_SOURCE_SHA_FIELD.values()}
        updates.update(page_count=self.page_count, rendered=self.rendered,
                       render_error=self.render_error)
        ChimeTune.objects.filter(pk=self.pk).update(**updates)
        return True




class ChimePage(models.Model):
    """One generated screen of a tune (made by ChimeTune.render_pages)."""
    tune = models.ForeignKey("ChimeTune", related_name="pages", on_delete=models.CASCADE)
    number = models.PositiveSmallIntegerField()
    style = models.CharField(max_length=chime_files.SHEET_STYLE_MAX,
                             choices=[(s, chime_styles.SHEET_STYLE_LABELS[s])
                                      for s in chime_styles.SHEET_STYLES],
                             default=chime_styles.SHEET_STYLE_FALLBACK)
    image = models.FileField(storage=chime_files.chime_storage, max_length=CHIME_FILE_NAME_MAX)
    width = models.PositiveSmallIntegerField(default=0)
    height = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["tune", "style", "number"]
        unique_together = [("tune", "number", "style")]

    def __str__(self):
        return "%s p%d" % (self.tune.title, self.number)


@receiver(post_delete, sender=ChimeTune)
def _chime_tune_deleted(sender, instance, **kwargs):
    """A deleted tune takes its source and page images with it (admin bulk
    delete included)."""
    import shutil
    for name in ChimeTune.FILE_FIELDS:
        f = getattr(instance, name)
        if f:
            chime_files.chime_storage.delete(f.name)
    if instance.pk is not None:
        shutil.rmtree(instance.pages_dir(), ignore_errors=True)
    if instance.ly:                     # the folder, with the files it includes
        shutil.rmtree(chime_files.chimes_root() / Path(instance.ly.name).parent,
                      ignore_errors=True)
    if instance.pk is not None:         # its earlier .ly versions
        shutil.rmtree(chime_files.chimes_root() / chime_files.LY_HISTORY_DIR / str(instance.pk),
                      ignore_errors=True)


class ChimeLyVersion(models.Model):
    """An earlier .ly of a tune, kept when a new one replaced it (a bundle
    load or a revert), so it can be downloaded or put back."""
    tune = models.ForeignKey("ChimeTune", related_name="ly_versions", on_delete=models.CASCADE)
    file = models.FileField(upload_to=chime_files.ly_history_upload_to,
                            storage=chime_files.chime_storage, max_length=CHIME_FILE_NAME_MAX)
    sha256 = models.CharField(max_length=CHIME_SHA256_LEN)
    saved_at = models.DateTimeField(default=timezone.now,
                                    help_text="When it stopped being the current .ly")
    note = models.CharField(max_length=CHIME_LY_NOTE_MAX, blank=True)

    class Meta:
        ordering = ["-saved_at", "-pk"]
        verbose_name = "earlier LilyPond version"

    def __str__(self):
        return "%s, %s (%s)" % (self.tune.title,
                                timezone.localtime(self.saved_at).strftime(CHIME_LY_TIME_FORMAT),
                                self.sha256[:chime_files.LY_HISTORY_SHA_CHARS])

    def marker(self) -> dict:
        try:
            with self.file.open("rb") as f:
                return chime_marker.read_marker(f.read().decode("utf-8", "replace"))
        except OSError:
            return chime_marker.read_marker("")


@receiver(post_delete, sender=ChimeLyVersion)
def _chime_ly_version_deleted(sender, instance, **kwargs):
    if instance.file:
        chime_files.chime_storage.delete(instance.file.name)


CHIME_PORT_MAX = 100
CHIME_OUTPUTS_PK = 1                    # one row: the player's switches


class ChimeOutputs(models.Model):
    """Where Play sends the tune: the MIDI out and HDMI audio switches on the
    Chimes screen, kept here so they survive a reload or a restart.  The
    row is made on first use from the settings' "chimes" defaults
    (bells.chime_player.player_config); after that the screen (or the
    admin) changes it.  midi_port blank: the setting, else the first allowed
    port (never the Pico's)."""
    midi_out = models.BooleanField("MIDI out", default=True)
    midi_port = models.CharField(
        "MIDI port", max_length=CHIME_PORT_MAX, blank=True,
        help_text="ALSA sequencer port for aplaymidi -p, e.g. 14:0 or a client name; "
                  "blank: the setting, else the first allowed port. Never the Pico.")
    hdmi_audio = models.BooleanField("HDMI audio", default=False)
    sheet_style = models.CharField(
        "sheet style", max_length=chime_files.SHEET_STYLE_MAX,
        choices=[(s, chime_styles.SHEET_STYLE_LABELS[s])
                 for s in chime_styles.SHEET_STYLES],
        default=chime_styles.SHEET_STYLE_DEFAULT,
        help_text="How the tune sheet is shown: coloured notes, black notes, numbers only, or the ringing sheet")
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "chimes player outputs"
        verbose_name_plural = "chimes player outputs"

    def __str__(self):
        return "MIDI out %s%s, HDMI audio %s, sheet %s" % (
            "on" if self.midi_out else "off",
            " (%s)" % self.midi_port if self.midi_port else "",
            "on" if self.hdmi_audio else "off",
            chime_styles.SHEET_STYLE_LABELS.get(self.sheet_style, self.sheet_style))

    @classmethod
    def current(cls):
        row = cls.objects.filter(pk=CHIME_OUTPUTS_PK).first()
        if row is None:
            from . import chime_player
            cfg = chime_player.player_config()
            row, _ = cls.objects.get_or_create(pk=CHIME_OUTPUTS_PK, defaults={
                "midi_out": cfg["midi_out"], "hdmi_audio": cfg["hdmi_audio"],
                "sheet_style": cfg["sheet_style"]})
        return row

    def as_dict(self):
        return {"midi_out": self.midi_out, "midi_port": self.midi_port,
                "hdmi_audio": self.hdmi_audio, "sheet_style": self.sheet_style}


# ---------------------------------------------------------------------------
# Possible-song catalogue (paper sheets waiting to become a ChimeTune)
# ---------------------------------------------------------------------------

class ChimeBook(models.Model):
    """One of the band's printed books (Book 1, Book 2, Hymns, Christmas)."""
    name = models.CharField(max_length=CHIME_TITLE_MAX, unique=True)
    slug = models.SlugField(max_length=CHIME_SLUG_MAX, unique=True)
    order = models.PositiveSmallIntegerField(default=CHIME_ORDER_DEFAULT)

    class Meta:
        ordering = ["order", "name"]
        verbose_name = "song book"

    def __str__(self):
        return self.name


class ChimeSong(models.Model):
    """A possible song: a printed listing, photos of the paper sheet, and
    later a link to the playable ChimeTune.  A song not in a book (Gaudete,
    The Bells of St Mary's) has no book and no page."""
    book = models.ForeignKey(
        ChimeBook, related_name="songs", on_delete=models.SET_NULL,
        null=True, blank=True,
        help_text="Leave blank if this song is not in one of the printed books.")
    page = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text="Page in that book, if it has one.")
    title = models.CharField(
        "Title (as printed)", max_length=CHIME_TITLE_MAX)
    song_version = models.PositiveSmallIntegerField(
        "Version", default=chime_catalogue.SONG_VERSION_DEFAULT,
        validators=[MinValueValidator(chime_catalogue.SONG_VERSION_MIN)],
        help_text="1 for the first arrangement of this title; 2, 3… for another "
                  "of the same name.  If two listings are the same tune, turn "
                  "the poorer one off — do not delete it.")
    enable = models.BooleanField(
        default=True,
        help_text="Turn this off if the same tune is listed again and this "
                  "copy is the poorer one.  Do not delete it.")
    status = models.CharField(
        "How far along", max_length=chime_catalogue.STATUS_MAX,
        choices=chime_catalogue.STATUS_CHOICES,
        default=chime_catalogue.STATUS_DEFAULT)
    notes = models.TextField(blank=True)
    tune = models.ForeignKey(
        ChimeTune, related_name="catalogue_songs", on_delete=models.SET_NULL,
        null=True, blank=True, verbose_name="Playable tune on the Chimes page")
    bell_numbers = models.TextField(
        "Bell numbers", blank=True, help_text=chime_catalogue.NUMBERS_HELP)
    starter_ly = models.FileField(
        "Starter .ly", upload_to=chime_files.catalogue_starter_upload_to,
        storage=chime_files.chime_storage, blank=True,
        max_length=CHIME_FILE_NAME_MAX,
        validators=[FileExtensionValidator(
            [ext.lstrip(".") for ext in chime_files.LY_EXTENSIONS])])
    recording = models.FileField(
        "Reference recording", upload_to=chime_files.catalogue_audio_upload_to,
        storage=chime_files.chime_storage, blank=True,
        max_length=CHIME_FILE_NAME_MAX,
        validators=[FileExtensionValidator(
            [ext.lstrip(".") for ext in chime_files.AUDIO_EXTENSIONS])],
        help_text="Optional: a recording of this tune to listen to.")
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["book__order", "page", "title", "song_version"]
        verbose_name = "possible song"
        verbose_name_plural = "possible songs"

    def __str__(self):
        name = chime_catalogue.display_title(self.title, self.song_version)
        if self.book_id and self.page:
            name = "%s p%s: %s" % (self.book, self.page, name)
        elif self.book_id:
            name = "%s: %s" % (self.book, name)
        if not self.enable:
            name = "%s (off)" % name
        return name

    def short_name(self) -> str:
        return chime_catalogue.short_name(self.title, self.song_version)

    def advance_status(self, reached: str, save=True):
        """Move the status forward, never backward, when something new is added."""
        order = [c[0] for c in chime_catalogue.STATUS_CHOICES]
        if reached not in order:
            return
        if order.index(self.status) < order.index(reached):
            self.status = reached
            if save and self.pk:
                self.save(update_fields=["status", "updated"])

    def store_starter_ly(self, text: str):
        """Save the generated starter .ly (replacing a previous one)."""
        name = chime_catalogue.STARTER_LY_NAME
        if self.starter_ly:
            self.starter_ly.delete(save=False)
        self.starter_ly.save(name, ContentFile(text.encode("utf-8")), save=False)

    def starter_text(self, numbers=None) -> str:
        """A starter .ly from these (or the stored) numbers, or ''."""
        text = numbers if numbers is not None else self.bell_numbers
        if not (text or "").strip():
            return ""
        return chime_catalogue.starter_ly_from_text(self.title, text)


class ChimeSheetImage(models.Model):
    """A photo or PDF of the paper sheet for one possible song."""
    song = models.ForeignKey(
        ChimeSong, related_name="images", on_delete=models.CASCADE)
    image = models.FileField(
        "Photo or PDF", upload_to=chime_files.catalogue_sheet_upload_to,
        storage=chime_files.chime_storage, max_length=CHIME_FILE_NAME_MAX,
        validators=[FileExtensionValidator(
            [ext.lstrip(".") for ext in chime_files.ALLOWED_EXTENSIONS])])
    kind = models.CharField(
        "Kind of sheet", max_length=chime_catalogue.SHEET_KIND_MAX,
        choices=chime_catalogue.SHEET_KIND_CHOICES,
        default=chime_catalogue.SHEET_KIND_DEFAULT)
    note = models.CharField(max_length=CHIME_LY_NOTE_MAX, blank=True)
    uploaded = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["uploaded", "pk"]
        verbose_name = "paper sheet photo"

    def __str__(self):
        return Path(self.image.name).name if self.image else "photo"


@receiver(post_delete, sender=ChimeSong)
def _chime_song_deleted(sender, instance, **kwargs):
    import shutil
    for field in ("starter_ly", "recording"):
        f = getattr(instance, field)
        if f:
            chime_files.chime_storage.delete(f.name)
    if instance.pk is not None:
        root = chime_files.chimes_root()
        for sub in (chime_files.CATALOGUE_SHEETS_DIR,
                    chime_files.CATALOGUE_AUDIO_DIR,
                    chime_files.CATALOGUE_LY_DIR):
            shutil.rmtree(root / sub / str(instance.pk), ignore_errors=True)


@receiver(post_delete, sender=ChimeSheetImage)
def _chime_sheet_image_deleted(sender, instance, **kwargs):
    if instance.image:
        chime_files.chime_storage.delete(instance.image.name)

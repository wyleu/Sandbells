from django.contrib import admin

@admin.action(description='Build Patterms and Items for Change')
def build_items(modeladmin, request, queryset):
    for item in queryset:
        item.express()

@admin.action(description="Export MIDI")
def export_midi(modeladmin, request, queryset):
    for item in queryset:
        item.midi_file()


# Register your models here.
from .models import Pattern, Bell,  Change, ChangeItem

class PatternAdmin(admin.ModelAdmin):
    actions = [export_midi]
    list_display = ['name','number','pattern','pub_date','order','count','enable']
    readonly_fields=('number',)
    list_filter = ('number',)
    search_fields = ['name','pattern']

class BellAdmin(admin.ModelAdmin):
    list_display = ['tower','bell','weight','note',]

class ChangeAdmin(admin.ModelAdmin):
    list_display = ['from_pat','to_pat']
    actions = [build_items, export_midi]
    readonly_fields=('number',)

class ChangeItemAdmin(admin.ModelAdmin):
    list_display = ['step','change','pattern','pattern_str']

#class TowerAdmin(admin.ModelAdmin):
#    list_display = ['name',]

admin.site.register( Pattern, PatternAdmin)
#admin.site.register( Tower, TowerAdmin)
admin.site.register( Bell, BellAdmin)
admin.site.register( Change, ChangeAdmin)
admin.site.register( ChangeItem, ChangeItemAdmin)



# Chimes: handbell tune sheets.  Upload a PDF or an image; the page images are
# made on save (bells/chimes.py).
from pathlib import Path

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse, HttpResponseNotAllowed, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join

from . import chimes as chime_files
from . import (chime_catalogue, chime_lyupload, chime_marker, chime_midi,
               chime_notemap, chime_rebuild)
from .models import (
    ChimeTune, ChimePage, ChimeOutputs, ChimeLyVersion, CHIME_LY_TIME_FORMAT,
    ChimeBook, ChimeSong, ChimeSheetImage,
)


BELL_WARNING_MAX_LINES = 40


class ChimeTuneForm(forms.ModelForm):
    class Meta:
        model = ChimeTune
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields.get("song_version")
        if field is not None:
            field.required = False
            field.initial = chime_catalogue.SONG_VERSION_DEFAULT

    def clean_song_version(self):
        return chime_catalogue.normalise_song_version(
            self.cleaned_data.get("song_version"))

    def clean_source(self):
        source = self.cleaned_data.get("source")
        name = getattr(source, "name", "") or ""
        kind = chime_files.source_kind(name)
        if source and not kind:
            raise forms.ValidationError("Use a PDF or an image (%s)."
                                        % ", ".join(chime_files.ALLOWED_EXTENSIONS))
        if kind == "pdf" and not chime_files.pdftoppm_path():
            raise forms.ValidationError(chime_files.MISSING_POPPLER_MESSAGE)
        return source

    def clean_midi(self):
        midi = self.cleaned_data.get("midi")
        if midi and hasattr(midi, "read") and not getattr(midi, "_committed", False):
            try:
                midi.seek(0)
                chime_midi.read_midi(midi.read())
            except chime_midi.MidiError as e:
                raise forms.ValidationError("Not a MIDI file this Pi can play: %s" % e)
            finally:
                midi.seek(0)
        return midi

    def clean_notemap(self):
        notemap = self.cleaned_data.get("notemap")
        if notemap and hasattr(notemap, "read") and not getattr(notemap, "_committed", False):
            try:
                notemap.seek(0)
                chime_notemap.load(notemap.read().decode("utf-8"))
            except (UnicodeDecodeError, chime_notemap.NotemapError) as e:
                raise forms.ValidationError("Not a chime-build note map: %s" % e)
            finally:
                notemap.seek(0)
        return notemap


class ChimePageInline(admin.TabularInline):
    model = ChimePage
    extra = 0
    can_delete = False
    fields = ("number", "width", "height", "preview")
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False

    @admin.display(description="Page")
    def preview(self, page):
        if not page.pk:
            return ""
        url = reverse("chime_page", args=[page.tune.slug, page.number])
        return format_html('<a href="{}" target="_blank">open</a>', url)


@admin.action(description="Re-make page images")
def rerender_chimes(modeladmin, request, queryset):
    for tune in queryset:
        try:
            tune.render_pages(force=True)
        except chime_files.ChimeRenderError as e:
            modeladmin.message_user(request, "%s: %s" % (tune, e), messages.ERROR)


@admin.action(description="Rebuild selected tunes")
def rebuild_selected_chimes(modeladmin, request, queryset):
    """Start a background rebuild of the ticked tunes (does not wait for LilyPond)."""
    slugs = [s for s in queryset.values_list("slug", flat=True) if s]
    if not slugs:
        modeladmin.message_user(request, "No tunes were selected.", messages.WARNING)
        return
    started, msg = chime_rebuild.start_job(slugs)
    modeladmin.message_user(
        request, msg, messages.SUCCESS if started else messages.ERROR)
    return HttpResponseRedirect(reverse("admin:bells_chimetune_rebuild_status"))


class ChimeTuneAdmin(admin.ModelAdmin):
    form = ChimeTuneForm
    actions = [rerender_chimes, rebuild_selected_chimes]
    inlines = [ChimePageInline]
    list_display = ["title", "song_version", "order", "enable", "page_count", "on_the_bells",
                    "rendered", "render_error"]
    list_editable = ["order", "enable"]
    list_filter = ["enable"]
    search_fields = ["title", "notes"]
    readonly_fields = ("page_count", "rendered", "render_error", "source_sha256",
                       "bell_warning", "lilypond_source", "made_by", "ly_sha256",
                       "earlier_versions")

    REBUILD_WORDS = ("The sheet pictures, MIDI and note map were made from a different .ly. "
                     "Use Rebuild this tune (or Rebuild all tunes on the tunes list) to remake "
                     "them on this Pi from the current .ly.  If LilyPond is not installed here, "
                     "run install-steps/22-lilypond.sh, or rebuild on raspberrypi and load the "
                     "bundle again.")
    change_list_template = "admin/bells/chimetune/change_list.html"
    change_form_template = "admin/bells/chimetune/change_form.html"

    @admin.display(description="8 bells", boolean=True)
    def on_the_bells(self, tune):
        if not (tune.midi or tune.notemap):
            return None
        return not tune.bell_problems

    @admin.display(description="Notes not on the 8 bells")
    def bell_warning(self, tune):
        if not tune.bell_problems:
            return "none" if (tune.midi or tune.notemap) else "no MIDI or note map yet"
        lines = tune.bell_problems.splitlines()
        return format_html(
            '<strong style="color:#b00">&#9888; {} note(s) are not on the 8 bells; '
            'rearrange the tune.</strong><br><pre>{}</pre>',
            len(lines), "\n".join(lines[:BELL_WARNING_MAX_LINES])
            + ("\n..." if len(lines) > BELL_WARNING_MAX_LINES else ""))

    @admin.display(description="LilyPond source")
    def lilypond_source(self, tune):
        """Plain download links: the .ly (the master copy), then what it includes."""
        names = tune.ly_files()
        if not names:
            return "none yet (load a bundle made by chime-build)"
        main = Path(tune.ly.name).name
        links = format_html_join(
            format_html("<br>"), '<a href="{}" download>Download {}</a>',
            ((reverse("chime_ly_file", args=[tune.slug, n]),
              "%s.ly" % tune.slug if n == main else n) for n in names))
        if len(names) > 1:
            links = format_html("{}<br><small>Keep the included files next to the .ly "
                                "when you open it in Frescobaldi.</small>", links)
        if tune.ly_out_of_date():
            links = format_html('{}<br><strong style="color:#b00">&#9888; {}</strong>',
                                links, self.REBUILD_WORDS)
        return links

    @admin.display(description="Made by")
    def made_by(self, tune):
        found = tune.ly_marker()
        if found is None:
            return "no .ly yet"
        if found["ours"]:
            return chime_marker.describe(found)
        return format_html("<strong>Not made by Sandchime</strong> (a foreign .ly, used as it "
                           "is; it has no {} marker at its top).", chime_marker.MARKER_TAG)

    @admin.display(description="Earlier versions of the .ly")
    def earlier_versions(self, tune):
        versions = list(tune.ly_versions.all()) if tune.pk else []
        if not versions:
            return "none yet (an earlier .ly is kept here whenever a new one replaces it)"
        rows = format_html_join(
            "", '<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td>'
                '<td><a href="{}" download>Download</a></td>'
                '<td><button type="submit" formaction="{}" formmethod="post" '
                'onclick="return confirm(\'Put this version back as the current .ly?\');">'
                'Revert to this version</button></td></tr>',
            ((timezone.localtime(v.saved_at).strftime(CHIME_LY_TIME_FORMAT),
              v.sha256[:chime_files.LY_HISTORY_SHA_CHARS],
              "Sandchime" if v.marker()["ours"] else "foreign", v.note,
              reverse("chime_ly_version", args=[tune.slug, v.pk]),
              reverse("admin:bells_chimetune_ly_revert", args=[tune.pk, v.pk]))
             for v in versions))
        return format_html(
            '<table><tr><th>Saved</th><th>sha256</th><th>Made by</th><th>Why kept</th>'
            '<th></th><th></th></tr>{}</table><small>Reverting keeps the current .ly here '
            'too.  It does not remake the pictures or MIDI: use Rebuild this tune '
            'on this page (or Rebuild all tunes on the tunes list).</small>', rows)

    def get_urls(self):
        return [
            path("rebuild-all/",
                 self.admin_site.admin_view(self.rebuild_all_view),
                 name="bells_chimetune_rebuild_all"),
            path("rebuild-status/",
                 self.admin_site.admin_view(self.rebuild_status_view),
                 name="bells_chimetune_rebuild_status"),
            path("add-from-ly/",
                 self.admin_site.admin_view(self.add_from_ly_view),
                 name="bells_chimetune_add_from_ly"),
            path("add-from-ly/<str:token>/",
                 self.admin_site.admin_view(self.add_from_ly_review_view),
                 name="bells_chimetune_add_from_ly_review"),
            path("<int:tune_pk>/rebuild/",
                 self.admin_site.admin_view(self.rebuild_one_view),
                 name="bells_chimetune_rebuild_one"),
            path("<int:tune_pk>/ly-revert/<int:version_pk>/",
                 self.admin_site.admin_view(self.ly_revert_view),
                 name="bells_chimetune_ly_revert"),
        ] + super().get_urls()

    def _rebuild_context(self, tune=None):
        ready, msg = chime_rebuild.rebuild_ready()
        ctx = {
            "rebuild_ready": ready,
            "rebuild_ready_message": msg,
            "rebuild_running": chime_rebuild.job_is_running(),
            "rebuild_all_url": reverse("admin:bells_chimetune_rebuild_all"),
            "rebuild_status_url": reverse("admin:bells_chimetune_rebuild_status"),
            "add_from_ly_url": reverse("admin:bells_chimetune_add_from_ly"),
        }
        if tune is not None:
            ctx["rebuild_this_url"] = reverse(
                "admin:bells_chimetune_rebuild_one", args=[tune.pk])
        return ctx

    def changelist_view(self, request, extra_context=None):
        extra_context = dict(extra_context or {})
        extra_context.update(self._rebuild_context())
        return super().changelist_view(request, extra_context)

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        extra_context = dict(extra_context or {})
        tune = None
        if object_id:
            tune = ChimeTune.objects.filter(pk=object_id).first()
        extra_context.update(self._rebuild_context(tune))
        return super().changeform_view(request, object_id, form_url, extra_context)

    def rebuild_all_view(self, request):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not self.has_change_permission(request):
            raise PermissionDenied
        started, msg = chime_rebuild.start_job(None)
        self.message_user(request, msg, messages.SUCCESS if started else messages.ERROR)
        return HttpResponseRedirect(reverse("admin:bells_chimetune_rebuild_status"))

    def rebuild_one_view(self, request, tune_pk):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        tune = get_object_or_404(ChimeTune, pk=tune_pk)
        if not self.has_change_permission(request, tune):
            raise PermissionDenied
        started, msg = chime_rebuild.start_job([tune.slug])
        self.message_user(request, msg, messages.SUCCESS if started else messages.ERROR)
        return HttpResponseRedirect(reverse("admin:bells_chimetune_rebuild_status"))

    def rebuild_status_view(self, request):
        if not self.has_view_permission(request) and not self.has_change_permission(request):
            raise PermissionDenied
        status = chime_rebuild.read_status()
        ctx = {
            **self.admin_site.each_context(request),
            **self._rebuild_context(),
            "title": ("Adding a tune from a .ly file"
                      if status.get("upload_token") else "Rebuild status"),
            "opts": self.model._meta,
            "status": status,
            "running": chime_rebuild.job_is_running(status),
            "finished": status.get("state") == chime_rebuild.STATE_FINISHED,
            "log_tail": chime_rebuild.log_tail(),
            "changelist_url": reverse("admin:bells_chimetune_changelist"),
        }
        token = status.get("upload_token")
        if chime_lyupload.valid_token(token):
            ctx["upload_review_url"] = reverse(
                "admin:bells_chimetune_add_from_ly_review", args=[token])
        return TemplateResponse(
            request, "admin/bells/chimetune/rebuild_status.html", ctx)

    # ---- Add a tune from a .ly file (chime_lyupload) ----

    def _lyupload_context(self, title):
        return {
            **self._rebuild_context(),
            "title": title,
            "opts": self.model._meta,
            "changelist_url": reverse("admin:bells_chimetune_changelist"),
        }

    def add_from_ly_view(self, request):
        if not self.has_add_permission(request):
            raise PermissionDenied
        ctx = self._lyupload_context("Add a tune from a .ly file")
        ctx["typed_title"] = ""
        if request.method == "POST" and ctx["rebuild_ready"]:
            ctx["typed_title"] = request.POST.get("tune_title", "")
            upload = request.FILES.get("ly")
            try:
                if upload is None:
                    raise chime_lyupload.UploadError(
                        "Please choose the .ly file to add (the big Choose file button).")
                extras = [(f.name, f.read(chime_lyupload.MAX_LY_BYTES + 1))
                          for f in request.FILES.getlist("extras") if f.name]
                token = chime_lyupload.create_upload(
                    upload.name, upload.read(chime_lyupload.MAX_LY_BYTES + 1),
                    extras, ctx["typed_title"])
            except chime_lyupload.UploadError as e:
                ctx["problem"] = str(e)
            else:
                started, msg = chime_lyupload.start_check(token)
                if not started:
                    ctx["problem"] = msg
                else:
                    return HttpResponseRedirect(reverse(
                        "admin:bells_chimetune_add_from_ly_review", args=[token]))
        return TemplateResponse(
            request, "admin/bells/chimetune/add_from_ly.html", ctx)

    def add_from_ly_review_view(self, request, token):
        if not self.has_add_permission(request):
            raise PermissionDenied
        form_url = reverse("admin:bells_chimetune_add_from_ly")
        try:
            upload = chime_lyupload.read_upload(token)
        except chime_lyupload.UploadError:
            upload = None
        if upload is None:
            self.message_user(
                request, "That file is not waiting here any more. Please add it again.",
                messages.ERROR)
            return HttpResponseRedirect(form_url)
        check = chime_lyupload.check_state(token)
        done = check.get("state") == chime_lyupload.CHECK_STATE_DONE
        buildable = done and check.get("ok")
        title = chime_lyupload.clean_title(
            request.POST.get("tune_title") or upload["title"])
        matches = chime_lyupload.find_matches(title)
        newest = max(matches, key=lambda t: (t.song_version, t.pk), default=None)
        ctx = self._lyupload_context("Check your .ly file")
        if request.method == "POST":
            if not buildable:
                raise PermissionDenied
            enable = (request.POST.get("enable") == "1"
                      if request.POST.get("enable_sent") else None)
            try:
                chime_lyupload.make_plan(
                    token, title, request.POST.get("choice", ""), enable)
            except chime_lyupload.UploadError as e:
                ctx["problem"] = str(e)
            else:
                started, msg = chime_lyupload.start_build(token)
                if started:
                    self.message_user(request, msg, messages.SUCCESS)
                    return HttpResponseRedirect(
                        reverse("admin:bells_chimetune_rebuild_status"))
                ctx["problem"] = msg
        problems = check.get("problems", [])
        ctx.update(
            token=token, upload=upload, check=check, checking=(
                check.get("state") == chime_lyupload.CHECK_STATE_CHECKING),
            check_failed=check.get("state") == chime_lyupload.CHECK_STATE_FAILED,
            buildable=buildable, form_url=form_url, tune_title=title,
            matches=[{"tune": t, "pk": t.pk,
                      "replace_value": "replace:%d" % t.pk}
                     for t in matches],
            new_version_of=newest,
            new_value=("new:%d" % newest.pk) if newest else "",
            many_versions=len(matches) > 1,
            shown_problems=problems[:chime_lyupload.MAX_SHOWN_PROBLEMS],
            more_problems=max(len(problems) - chime_lyupload.MAX_SHOWN_PROBLEMS, 0),
            has_things=bool(problems or check.get("off_bells")),
            posted_choice=request.POST.get("choice", ""),
        )
        return TemplateResponse(
            request, "admin/bells/chimetune/add_from_ly_review.html", ctx)

    def ly_revert_view(self, request, tune_pk, version_pk):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        tune = get_object_or_404(ChimeTune, pk=tune_pk)
        if not self.has_change_permission(request, tune):
            raise PermissionDenied
        version = get_object_or_404(ChimeLyVersion, pk=version_pk, tune=tune)
        if tune.revert_ly(version):
            self.message_user(request, "The version saved %s is the current .ly again (the "
                              "one it replaced is kept below).  %s" % (
                                  timezone.localtime(version.saved_at).strftime(
                                      CHIME_LY_TIME_FORMAT), self.REBUILD_WORDS),
                              messages.SUCCESS)
        else:
            self.message_user(request, "That version is already the current .ly; nothing "
                              "changed.", messages.INFO)
        return HttpResponseRedirect(reverse("admin:bells_chimetune_change", args=[tune.pk]))

    def save_model(self, request, obj, form, change):
        try:
            obj.save()
        except chime_files.ChimeRenderError as e:
            self.message_user(request, "Saved, but the page images were not made: %s" % e,
                              messages.ERROR)
        if obj.bell_problems:
            self.message_user(request, "%s: %d note(s) are not on the 8 bells (see the tune)."
                              % (obj, len(obj.bell_problems.splitlines())), messages.WARNING)


admin.site.register(ChimeTune, ChimeTuneAdmin)


class ChimeOutputsForm(forms.ModelForm):
    class Meta:
        model = ChimeOutputs
        fields = ["midi_out", "midi_port", "hdmi_audio", "sheet_style"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["sheet_style"].required = False

    def clean_midi_port(self):
        from . import chime_player
        value = (self.cleaned_data.get("midi_port") or "").strip()
        if value and chime_player.is_excluded_name(value):
            raise forms.ValidationError("That is the Pico's port (ingest_midi reads it).")
        return value

    def clean_sheet_style(self):
        from . import chime_styles
        return chime_styles.normalise_style(
            self.cleaned_data.get("sheet_style"), chime_styles.SHEET_STYLE_DEFAULT)


class ChimeOutputsAdmin(admin.ModelAdmin):
    """The one row of player switches (also on the Chimes screen)."""
    form = ChimeOutputsForm
    list_display = ["__str__", "midi_out", "midi_port", "hdmi_audio", "sheet_style", "updated"]
    readonly_fields = ("allowed_ports",)

    @admin.display(description="Allowed MIDI ports now (aplaymidi -l, Pico left out)")
    def allowed_ports(self, obj):
        from . import chime_player
        listing = chime_player.list_ports()
        if listing["error"]:
            return listing["error"]
        return ", ".join("%s %s" % (p["id"], p["client"]) for p in listing["ports"]) or "none"

    def has_add_permission(self, request):
        return not ChimeOutputs.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.register(ChimeOutputs, ChimeOutputsAdmin)



# Possible-song catalogue: the printed book lists, paper photos, a starter .ly.

COLOURS_ILY_PATH = Path(__file__).resolve().parents[2] / "tools" / "chimes" / chime_catalogue.COLOURS_ILY


class ChimeBookAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "order", "song_count"]
    prepopulated_fields = {"slug": ("name",)}
    search_fields = ["name"]

    @admin.display(description="Songs")
    def song_count(self, book):
        return book.songs.count()


class ChimeSheetImageInline(admin.TabularInline):
    model = ChimeSheetImage
    extra = 1
    fields = ("image", "kind", "note", "uploaded")
    readonly_fields = ("uploaded",)


class ChimeSongAdmin(admin.ModelAdmin):
    inlines = [ChimeSheetImageInline]
    list_display = ["title", "book", "page", "song_version", "enable", "status",
                    "photo_count", "has_recording", "tune", "download_pack"]
    list_editable = ["enable", "status", "song_version"]
    list_filter = ["book", "status", "enable", "song_version"]
    search_fields = ["title", "notes"]
    autocomplete_fields = []
    raw_id_fields = []
    fields = (
        "book", "page", "title", "song_version", "enable", "status", "notes",
        "tune", "bell_numbers", "starter_ly", "recording",
    )
    readonly_fields = ("starter_ly",)

    @admin.display(description="Photos")
    def photo_count(self, song):
        return song.images.count()

    @admin.display(description="Recording", boolean=True)
    def has_recording(self, song):
        return bool(song.recording)

    @admin.display(description="Pack")
    def download_pack(self, song):
        if not song.pk:
            return ""
        return format_html(
            '<a href="{}">Download photos and a starter .ly</a>',
            reverse("admin:bells_chimesong_pack", args=[song.pk]))

    def get_urls(self):
        return [path("<int:song_pk>/pack/",
                     self.admin_site.admin_view(self.pack_view),
                     name="bells_chimesong_pack")] + super().get_urls()

    def pack_view(self, request, song_pk):
        song = get_object_or_404(ChimeSong, pk=song_pk)
        if not self.has_view_permission(request, song):
            raise PermissionDenied
        starter = ""
        numbers = (song.bell_numbers or "").strip()
        if numbers:
            try:
                starter = song.starter_text(numbers)
            except chime_catalogue.ChimeNumbersError as e:
                self.message_user(
                    request, "The bell numbers could not be read: %s" % e,
                    messages.ERROR)
                return HttpResponseRedirect(
                    reverse("admin:bells_chimesong_change", args=[song.pk]))
        elif song.starter_ly:
            starter = song.starter_ly.read().decode("utf-8")
        colours = COLOURS_ILY_PATH.read_bytes() if starter and COLOURS_ILY_PATH.is_file() else None
        photos = []
        for image in song.images.all():
            if image.image:
                photos.append((Path(image.image.name).name, image.image.read()))
        recording = None
        if song.recording:
            recording = (Path(song.recording.name).name, song.recording.read())
        data = chime_catalogue.build_pack_zip(
            song.title, song.song_version, song.short_name(),
            starter or None, colours, photos, recording)
        response = HttpResponse(data, content_type="application/zip")
        response["Content-Disposition"] = 'attachment; filename="%s.zip"' % song.short_name()
        return response

    def save_model(self, request, obj, form, change):
        # Save first so the starter .ly lands in catalogue/ly/<id>/.
        if obj.tune_id:
            obj.advance_status(chime_catalogue.STATUS_BUILT, save=False)
        super().save_model(request, obj, form, change)
        numbers = (obj.bell_numbers or "").strip()
        if not numbers:
            return
        try:
            text = chime_catalogue.starter_ly_from_text(obj.title, numbers)
        except chime_catalogue.ChimeNumbersError as e:
            self.message_user(
                request, "The song was saved, but the bell numbers could not "
                "be read: %s" % e, messages.ERROR)
            return
        obj.store_starter_ly(text)
        obj.advance_status(chime_catalogue.STATUS_LY, save=False)
        obj.save()
        self.message_user(request, "A starter .ly was made from the bell numbers.")

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        song = form.instance
        if song.images.exists():
            song.advance_status(chime_catalogue.STATUS_PHOTO)


admin.site.register(ChimeBook, ChimeBookAdmin)
admin.site.register(ChimeSong, ChimeSongAdmin)

"""views.py -- the Head records page: big buttons, no commands.

/heads/                     every head, "Add a head", and the Backup panel
/heads/head/<number>/       one head: its details and readings
/heads/head/<number>/readings/add/   "Add today's readings"
/heads/channel/?ch=N       which head is recorded in channel N (the sandheads card asks)
/heads/capture/            POST: the sandheads "Save readings and graph" button
/heads/image/<id>/         one saved graph picture, with its reading
"""

import functools
import json

from django.contrib import messages
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_GET, require_POST

from events.localtime import display_tz

from . import backup, capture, records
from . import constants as C
from .forms import HeadForm, ReadingForm, RecordsFileForm
from .models import Head, HeadImage, label_sort_key


def uk_time(view):
    """Forms and times on these pages in UK time, for this request only."""
    @functools.wraps(view)
    def wrapped(request, *args, **kwargs):
        with timezone.override(display_tz()):
            return view(request, *args, **kwargs)
    return wrapped


@uk_time
def heads_page(request):
    heads = sorted(Head.objects.prefetch_related("readings"),
                   key=lambda h: label_sort_key(h.label))
    return render(request, "heads/list.html", {
        "heads": heads, "backup": backup.status(), "file_form": RecordsFileForm(),
        "stale_days": C.BACKUP_STALE_DAYS})


@uk_time
def head_add(request):
    form = HeadForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        head = form.save()
        messages.success(request, "Head %s added." % head.label)
        return redirect("heads:head", label=head.label)
    return render(request, "heads/form.html", {
        "form": form, "title": "Add a head", "button": "Save this head"})


@uk_time
def head_page(request, label):
    head = get_object_or_404(Head, label=label)
    images = list(head.images.defer("png")[:C.IMAGES_SHOWN + 1])
    return render(request, "heads/head.html", {
        "head": head, "readings": head.readings.all()[:C.READINGS_SHOWN],
        "images": images[:C.IMAGES_SHOWN], "more_images": len(images) > C.IMAGES_SHOWN,
        "images_shown": C.IMAGES_SHOWN})


@uk_time
def head_change(request, label):
    head = get_object_or_404(Head, label=label)
    form = HeadForm(request.POST or None, instance=head)
    if request.method == "POST" and form.is_valid():
        head = form.save()
        messages.success(request, "Head %s saved." % head.label)
        return redirect("heads:head", label=head.label)
    return render(request, "heads/form.html", {
        "form": form, "head": head, "title": "Change head %s" % head.label,
        "button": "Save changes"})


@uk_time
def reading_add(request, label):
    head = get_object_or_404(Head, label=label)
    initial = {"taken_at": timezone.localtime().replace(second=0, microsecond=0),
               "channel": head.channel}
    form = ReadingForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        reading = form.save(commit=False)
        reading.head = head
        reading.save()
        messages.success(request, "Readings for head %s saved." % head.label)
        return redirect("heads:head", label=head.label)
    return render(request, "heads/form.html", {
        "form": form, "head": head, "title": "Today's readings for head %s" % head.label,
        "button": "Save these readings", "reading": True})


@require_POST
def backup_now(request):
    try:
        out = backup.make_backup(C.WHY_BUTTON)
    except (backup.BackupError, OSError) as e:
        messages.error(request, "Backup NOT made: %s" % e)
    else:
        messages.success(request, "Backup made: %s" % out["db"].name)
    return redirect("heads:list")


def backup_file(request, name):
    p = backup.find(name)
    if p is None:
        raise Http404("no such backup")
    return FileResponse(open(p, "rb"), as_attachment=True, filename=p.name)


def records_download(request):
    stamp = backup.local_now().strftime(C.STAMP_FORMAT)
    name = "%s-%s-%s-download%s" % (C.RECORDS_PREFIX, backup.host(), stamp, C.RECORDS_SUFFIX)
    resp = HttpResponse(records.export_json(), content_type="application/json")
    resp["Content-Disposition"] = 'attachment; filename="%s"' % name
    return resp


@require_POST
def records_add(request):
    form = RecordsFileForm(request.POST, request.FILES)
    if not form.is_valid():
        messages.error(request, "Choose a head records file first.")
        return redirect("heads:list")
    f = form.cleaned_data["file"]
    if f.size > C.RECORDS_UPLOAD_MAX_BYTES:
        messages.error(request, "That file is too big to be a head records file.")
        return redirect("heads:list")
    try:
        backup.make_backup(C.WHY_BEFORE_IMPORT)
        rep = records.add_from_bytes(f.read())
    except (backup.BackupError, OSError) as e:
        messages.error(request, "Nothing added: the backup first did not work (%s)" % e)
    except records.RecordsError as e:
        messages.error(request, "Nothing added: %s" % e)
    else:
        added = sum(n["added"] for n in rep["tables"].values())
        already = sum(n["already"] for n in rep["tables"].values())
        text = "Added %d records; %d were already here and were left as they are." % (
            added, already)
        if rep["left_out"]:
            text += " Not on this Sandbells, left out: %s." % ", ".join(rep["left_out"])
        messages.success(request, text)
    return redirect("heads:list")


@require_GET
def channel_lookup(request):
    """Which head the records say is in channel ?ch=N (the sandheads card)."""
    try:
        ch = int(request.GET.get("ch", ""))
    except ValueError:
        ch = 0
    if not C.CHANNEL_MIN <= ch <= C.CHANNEL_MAX:
        return JsonResponse({"ok": False, "error": "no such channel"}, status=400)
    return JsonResponse(capture.lookup(ch))


@require_POST
def capture_save(request):
    """The sandheads page's "Save readings and graph" button: JSON in, JSON out.
    Django's CSRF check applies (the page sends X-CSRFToken)."""
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return JsonResponse({"ok": False, "error": "not a readings message"}, status=400)
    try:
        out = capture.save(data)
    except capture.CaptureError as e:
        return JsonResponse({"ok": False, "error": str(e)}, status=e.status)
    return JsonResponse(out)


@uk_time
def image_page(request, pk):
    image = get_object_or_404(HeadImage.objects.defer("png").select_related("head", "reading"), pk=pk)
    return render(request, "heads/image.html", {"image": image, "head": image.head,
                                                "reading": image.reading})


@cache_control(private=True, max_age=C.IMAGE_CACHE_SECONDS)
def image_png(request, pk):
    image = get_object_or_404(HeadImage, pk=pk)
    return HttpResponse(bytes(image.png), content_type=C.IMAGE_MIME)

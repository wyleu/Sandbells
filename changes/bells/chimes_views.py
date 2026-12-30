"""Chimes pages: a side menu of handbell tunes and the chosen tune's sheet,
fitted to the screen.  The page images are made once at upload
(bells/chimes.py); these views only pick and send them."""

import json
from pathlib import Path

from django.contrib.admin.views.decorators import staff_member_required

from django.contrib import messages
from django.http import FileResponse, Http404, HttpResponseNotAllowed, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.cache import patch_cache_control
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from bells import bell_map, channel_mapping, midi_vol, patchbay
from bells import chime_player, chime_ringing, chime_styles
from bells import chimes as chime_files
from bells.controls import client_ip, is_local
from bells.models import ChimeTune, ChimePage

FIRST_PAGE = 1
PAGE_PLACEHOLDER = 999999          # replaced by the page number in chime_player.js
STATE_POLL_MS = 1000               # how often the page asks whether the player runs
BELL_PROBLEMS_SHOWN = 20          # in the warning's tooltip; the admin lists more
LY_CONTENT_TYPE = "text/plain; charset=utf-8"   # a .ly is plain text
DOT_TICK_MS = 50                   # how often the dot moves (from the clock, not the poll)


def _menu():
    return ChimeTune.objects.filter(enable=True).order_by("order", "title")


def _requested_style(tune):
    """The saved sheet style if this tune has it, otherwise the coloured sheet."""
    wanted = chime_styles.normalise_style(chime_player.outputs().sheet_style)
    have = tune.available_styles()
    if wanted in have:
        return wanted
    if chime_styles.SHEET_STYLE_FALLBACK in have:
        return chime_styles.SHEET_STYLE_FALLBACK
    return have[0] if have else chime_styles.SHEET_STYLE_FALLBACK


def _image_url(tune, number, style):
    """Cache-safe address of one page image: style in the query and in v=."""
    style = chime_styles.normalise_style(style)
    sha = (tune.source_sha256 or "")[:12]
    return "%s?style=%s&v=%s-%s" % (
        reverse("chime_image", args=[tune.slug, number]), style, sha, style)


def _pdf_url(tune, style):
    """Cache-safe address of one style's PDF, for Print sheet."""
    style = chime_styles.normalise_style(style)
    sha = (tune.source_sha256 or "")[:12]
    return "%s?style=%s&v=%s-%s" % (
        reverse("chime_pdf", args=[tune.slug]), style, sha, style)


def _page_context(tune, number):
    style = _requested_style(tune)
    page = tune.page_for(number, style)
    if page is None:
        raise Http404("page image missing; re-make it in the admin")
    prev_n = number - 1 if number > FIRST_PAGE else None
    next_n = number + 1 if number < tune.page_count else None
    return {
        "tune": tune,
        "page": page,
        "sheet_style": style,
        "image_url": _image_url(tune, number, style),
        "prev_url": reverse("chime_page", args=[tune.slug, prev_n]) if prev_n else "",
        "next_url": reverse("chime_page", args=[tune.slug, next_n]) if next_n else "",
        "full_url": reverse("chime_full", args=[tune.slug, number]),
        "prev_full_url": reverse("chime_full", args=[tune.slug, prev_n]) if prev_n else "",
        "next_full_url": reverse("chime_full", args=[tune.slug, next_n]) if next_n else "",
        "back_url": reverse("chime_page", args=[tune.slug, number]),
        "screen_w": chime_files.SCREEN_WIDTH_PX,
        "screen_h": chime_files.SCREEN_HEIGHT_PX,
        "player": _player_context(tune),
    }


def _player_context(tune):
    """What the Play / Stop / tempo bar and the dot need (None: no MIDI)."""
    if not tune.midi:
        return None
    problems = (tune.check_bells() or "").splitlines()
    return {
        "state_url": reverse("chime_player_state"),
        "play_url": reverse("chime_player_play"),
        "stop_url": reverse("chime_player_stop"),
        "outputs_url": reverse("chime_player_outputs"),
        "ports_url": reverse("chime_player_ports"),
        "outputs": chime_player.outputs().as_dict(),
        "sheet_styles": [
            {"id": s, "label": chime_styles.SHEET_STYLE_LABELS[s],
             "available": s in tune.available_styles()}
            for s in chime_styles.SHEET_STYLES
        ],
        "style_note": chime_styles.missing_styles_note(tune.available_styles()),
        "image_url_template": "%s?style=__STYLE__&v=%s-__STYLE__" % (
            reverse("chime_image", args=[tune.slug, PAGE_PLACEHOLDER]
                    ).replace(str(PAGE_PLACEHOLDER), "__PAGE__"),
            (tune.source_sha256 or "")[:12]),
        "print_url_template": "%s?style=__STYLE__&v=%s-__STYLE__" % (
            reverse("chime_pdf", args=[tune.slug]),
            (tune.source_sha256 or "")[:12]),
        "print_url": _pdf_url(tune, _requested_style(tune)),
        "notemap_url": ("%s?v=%s" % (reverse("chime_notemap", args=[tune.slug]),
                                     tune.pub_date.strftime("%Y%m%d%H%M%S"))
                        if tune.notemap else ""),
        "page_url": reverse("chime_page", args=[tune.slug, PAGE_PLACEHOLDER]),
        "full_url": reverse("chime_full", args=[tune.slug, PAGE_PLACEHOLDER]),
        "page_placeholder": PAGE_PLACEHOLDER,
        "tempo_min": chime_player.TEMPO_PERCENT_MIN,
        "tempo_max": chime_player.TEMPO_PERCENT_MAX,
        "tempo_step": chime_player.TEMPO_PERCENT_STEP,
        "tempo_default": chime_player.TEMPO_PERCENT_DEFAULT,
        "state_poll_ms": STATE_POLL_MS,
        "dot_tick_ms": DOT_TICK_MS,
        "bell_problem_count": len(problems),
        "bell_problems": problems[:BELL_PROBLEMS_SHOWN],
    }


def chimes(request):
    """/chimes/ -- the menu, showing the first tune (or a note when there are none)."""
    tunes = _menu()
    first = next((t for t in tunes if t.page_count), None)
    context = {"tunes": tunes, "tune": None}
    if first:
        context.update(_page_context(first, FIRST_PAGE))
    return render(request, "bells/chimes.html", context)


def chime_page(request, slug, page=FIRST_PAGE):
    """/chimes/<slug>/[<page>/] -- the menu and that page of the tune."""
    tune = get_object_or_404(ChimeTune, slug=slug, enable=True)
    context = {"tunes": _menu()}
    context.update(_page_context(tune, page))
    return render(request, "bells/chimes.html", context)


def chime_full(request, slug, page=FIRST_PAGE):
    """/chimes/<slug>/<page>/full/ -- just the sheet, whole screen, black around it."""
    tune = get_object_or_404(ChimeTune, slug=slug, enable=True)
    return render(request, "bells/chime_full.html", _page_context(tune, page))


def chime_image(request, slug, page):
    """The PNG itself.  MEDIA is not served by nginx, so Django sends it; the
    ?v= in the address changes on re-upload, so it can be cached for long.
    ?style=coloured|black|numbers|ringing picks the sheet; missing styles fall back
    to the coloured page."""
    tune = get_object_or_404(ChimeTune, slug=slug)
    style = chime_styles.normalise_style(request.GET.get("style"))
    p = tune.page_for(page, style)
    if p is None or not p.image or not p.image.storage.exists(p.image.name):
        raise Http404("page image missing; re-make it in the admin")
    response = FileResponse(p.image.open("rb"), content_type="image/png")
    patch_cache_control(response, public=True, max_age=chime_files.IMAGE_CACHE_SECONDS)
    return response


PDF_CONTENT_TYPE = "application/pdf"


def chime_pdf(request, slug):
    """The style's PDF, for printing.  ?style= picks the sheet; missing
    styles fall back to the coloured score, the same way the picture does."""
    tune = get_object_or_404(ChimeTune, slug=slug)
    style = chime_styles.normalise_style(request.GET.get("style"))
    if style not in tune.available_styles():
        style = _requested_style(tune)
    field = tune.style_source(style)
    if not field or not field.name or not field.storage.exists(field.name):
        raise Http404("sheet PDF missing; rebuild the tune on the desk Pi")
    filename = chime_styles.print_pdf_name(tune.slug, style)
    response = FileResponse(field.open("rb"), content_type=PDF_CONTENT_TYPE,
                            as_attachment=False, filename=filename)
    patch_cache_control(response, public=True, max_age=chime_files.IMAGE_CACHE_SECONDS)
    return response


@staff_member_required
def chime_ly_file(request, slug, name):
    """The tune's LilyPond source, or a file it includes, as a download (the
    admin's link).  Only files in the tune's own ly/ folder."""
    tune = get_object_or_404(ChimeTune, slug=slug)
    if name not in tune.ly_files():
        raise Http404("no such LilyPond file for this tune")
    path = tune.ly_dir() / name
    download = "%s.ly" % tune.slug if name == Path(tune.ly.name).name else name
    return FileResponse(open(path, "rb"), as_attachment=True, filename=download,
                        content_type=LY_CONTENT_TYPE)


@staff_member_required
def chime_ly_version(request, slug, pk):
    """An earlier .ly of the tune, as a download (the admin's history list)."""
    from bells.models import ChimeLyVersion
    tune = get_object_or_404(ChimeTune, slug=slug)
    version = get_object_or_404(ChimeLyVersion, pk=pk, tune=tune)
    try:
        fh = version.file.open("rb")
    except OSError:
        raise Http404("that version's file is missing")
    return FileResponse(fh, as_attachment=True,
                        filename="%s-%s.ly" % (tune.slug, Path(version.file.name).stem),
                        content_type=LY_CONTENT_TYPE)


# ---------------------------------------------------------------------------
# Player: Play / Stop / state, and the note map the dot follows
# ---------------------------------------------------------------------------

NOTEMAP_CACHE_SECONDS = chime_files.IMAGE_CACHE_SECONDS   # ?v= changes with the file
HTTP_BAD_REQUEST = 400
HTTP_FORBIDDEN = 403
HTTP_OK = 200
HTTP_CONFLICT = 409
HTTP_NOT_FOUND = 404
HTTP_UNAVAILABLE = 503


def _compact_events(data):
    """[sec, page, fx, fy] per event: all the page needs to move the dot."""
    return [[ev["sec"], ev.get("page"), ev.get("fx"), ev.get("fy")]
            for ev in data.get("events", [])]


def chime_notemap_json(request, slug):
    tune = get_object_or_404(ChimeTune, slug=slug)
    data = tune.notemap_data()
    if data is None:
        raise Http404("no note map")
    payload = {"slug": tune.slug, "bpm": data.get("bpm"),
               "pages": tune.page_count, "events": _compact_events(data)}
    style_events = {}
    maps = data.get(chime_ringing.STYLE_MAPS_KEY) or {}
    if isinstance(maps, dict):
        for style, sub in maps.items():
            if isinstance(sub, dict) and sub.get("events"):
                style_events[style] = _compact_events(sub)
    if style_events:
        payload["style_events"] = style_events
    response = JsonResponse(payload)
    patch_cache_control(response, public=True, max_age=NOTEMAP_CACHE_SECONDS)
    return response


def _body(request):
    try:
        return json.loads(request.body or b"{}")
    except ValueError:
        return {}


def _local_only(request):
    if not is_local(client_ip(request)):
        return JsonResponse({"ok": False, "error": "only from this Pi or the LAN"},
                            status=HTTP_FORBIDDEN)
    return None


@require_POST
def chime_player_play(request):
    refused = _local_only(request)
    if refused:
        return refused
    body = _body(request)
    tune = ChimeTune.objects.filter(slug=body.get("slug", ""), enable=True).first()
    if tune is None:
        return JsonResponse({"ok": False, "error": "no such tune"}, status=HTTP_NOT_FOUND)
    try:
        state = chime_player.play(tune, body.get("tempo", chime_player.TEMPO_PERCENT_DEFAULT),
                                  body.get("from_sec", 0.0))
    except chime_player.PlayerError as e:
        return JsonResponse({"ok": False, "error": str(e)}, status=HTTP_UNAVAILABLE)
    return JsonResponse(dict(state, ok=True))


@require_POST
def chime_player_stop(request):
    refused = _local_only(request)
    if refused:
        return refused
    chime_player.stop()
    return JsonResponse({"ok": True, "playing": False})


@require_POST
def chime_player_outputs(request):
    """The MIDI out / HDMI audio switches, the MIDI port, and the sheet style, kept in the DB."""
    refused = _local_only(request)
    if refused:
        return refused
    body = _body(request)

    def flag(key):
        return bool(body[key]) if key in body else None

    try:
        outs = chime_player.set_outputs(midi_out=flag("midi_out"),
                                        hdmi_audio=flag("hdmi_audio"),
                                        midi_port=body.get("midi_port"),
                                        sheet_style=body.get("sheet_style"))
    except chime_player.PlayerError as e:
        return JsonResponse({"ok": False, "error": str(e)}, status=HTTP_BAD_REQUEST)
    return JsonResponse({"ok": True, "outputs": outs})


@require_GET
@never_cache
def chime_player_ports(request):
    """ALSA sequencer ports MIDI out can play to (aplaymidi -l), the Pico left out."""
    listing = chime_player.list_ports()
    return JsonResponse({"ports": listing["ports"], "left_out": len(listing["left_out"]),
                         "error": listing["error"],
                         "outputs": chime_player.outputs().as_dict()})


@require_GET
@never_cache
def chime_player_state(request):
    state = chime_player.status()
    events = None
    if state["playing"] and state["slug"]:
        tune = ChimeTune.objects.filter(slug=state["slug"]).first()
        data = tune.notemap_data() if tune else None
        events = data.get("events") if data else None
        state = chime_player.status(events, now=state["now"])
    return JsonResponse(state)


def _bells_page(request, state, status=HTTP_OK):
    """The Bells page: the Zynthian sound bar, and the channel mapping form for state
    (each row shows its bell's cable colour, note and MIDI note)."""
    from events import constants as C

    pico = channel_mapping.pico_readback(state)
    return render(request, "bells/bell_map.html", {
        "rows": channel_mapping.rows(state, pico=pico),
        "bell_choices": channel_mapping.bell_choices(),
        "head_choices": channel_mapping.head_choices(),
        "bell_data": channel_mapping.bell_data(),
        "pico": pico,
        "delay_min": channel_mapping.DELAY_MIN_MS,
        "delay_max": channel_mapping.DELAY_MAX_MS,
        "delay_step": channel_mapping.DELAY_SLIDER_STEP,
        "delay_fine_minus": -patchbay.DELAY_FINE_STEP_MS,
        "delay_fine_plus": patchbay.DELAY_FINE_STEP_MS,
        "delay_coarse_minus": -patchbay.DELAY_COARSE_STEP_MS,
        "delay_coarse_plus": patchbay.DELAY_COARSE_STEP_MS,
        "version": state.version,
        "version_field": channel_mapping.VERSION_FIELD,
        "shared": state.shared,
        "treble_note": bell_map.NAMES[channel_mapping.BELLS[0]],
        "tenor_note": bell_map.NAMES[channel_mapping.BELLS[-1]],
        "usb_channel": bell_map.USB_MIDI_CHANNEL,
        "tz_name": C.DISPLAY_TZ_NAME,
        "sound": midi_vol.sound_state(),
        "sound_default_percent": midi_vol.midi_to_percent(SOUND_DEFAULT_VOLUME),
        **patchbay.page_context(),
    }, status=status)


SOUND_DEFAULT_VOLUME = 100     # sandswing midi_ports.MIDI_VOLUME_DEFAULT (shown before the Pico reports)


@never_cache
def chime_bells_sound(request):
    """/chimes/bells/sound/ -- the Zynthian Sound bar on the Bells page.
    GET: the Pico's volume / mute from its serial heartbeat.
    POST (JSON {"percent": 0..100} and / or {"mute": true|false}, LAN only):
    {"cmd":"midi_vol",...} to the Pico through ingest_serial.  No database."""
    if request.method not in ("GET", "HEAD", "POST"):
        return HttpResponseNotAllowed(["GET", "HEAD", "POST"])
    if request.method != "POST":
        return JsonResponse(dict(midi_vol.sound_state(), ok=True))
    refused = _local_only(request)
    if refused:
        return refused
    try:
        doc = json.loads(request.body.decode("utf-8"))
        ok, why, cmd, _saved = midi_vol.apply_request(doc)
    except (ValueError, UnicodeDecodeError) as e:
        return JsonResponse({"ok": False, "error": str(e) or "bad json"}, status=HTTP_BAD_REQUEST)
    if not ok:
        return JsonResponse({"ok": False, "error": why}, status=503)
    return JsonResponse({"ok": True, "sent": cmd, "state": midi_vol.sound_state()})


def _patchbay_save(request):
    """The patchbay form: save ChannelMap + physical heads, push the map, send patch_guide."""
    try:
        result = patchbay.save(request.POST)
    except channel_mapping.StaleError as e:
        messages.error(request, str(e))
        return _bells_page(request, channel_mapping.current(), status=HTTP_CONFLICT)
    except channel_mapping.MappingError as e:
        messages.error(request, "Nothing was saved. %s" % e)
        return _bells_page(request, channel_mapping.current(), status=HTTP_BAD_REQUEST)
    changed = result["changed"]
    delays_changed = result.get("delays_changed", [])
    text = ("Saved." if (changed or delays_changed or result["heads_changed"])
            else "Saved. Nothing had changed.")
    if changed:
        text += " Channels changed: %s." % ", ".join(str(c) for c in changed)
    if delays_changed:
        text += " Delays changed: %s." % ", ".join(str(c) for c in delays_changed)
    ok, why = result["pushed"]
    if not ok:
        messages.warning(request, "The map was saved here but not sent to the concentrator (%s)." % why)
    if result["guides"]:
        text += (" Channels %s flash in the lead colour until unplugged and replugged."
                 % ", ".join(str(c) for c in sorted(result["guides"])))
        if result["guide_sent"] and not result["guide_sent"][0]:
            messages.warning(request, "The flash guide was not sent to the concentrator (%s)."
                             % result["guide_sent"][1])
    messages.success(request, text)
    return redirect("chime_bells")


def _json_body(request):
    """The request's JSON object, or {} for an empty body.  ValueError if not an object."""
    try:
        raw = request.body
    except Exception:          # RawPostDataException: a form POST already read the stream
        return {}
    if not raw:
        return {}
    doc = json.loads(raw.decode("utf-8"))
    if not isinstance(doc, dict):
        raise ValueError("expected a JSON object")
    return doc


def _channel_arg(doc):
    """doc["channel"] -> int 1..8.  ValueError otherwise."""
    ch = doc.get("channel")
    if isinstance(ch, bool) or not isinstance(ch, int) or ch not in patchbay.CHANNELS:
        raise ValueError("channel must be a whole number 1 to 8")
    return ch


@require_POST
def chime_bells_guide_clear(request):
    """POST /chimes/bells/guide-clear/ (LAN only): stop awaiting-replug flashes.
    JSON {"channel": k} (the channel's tick): clear only channel k,
    {"cmd":"patch_guide","clear":[k]} to the concentrator.
    Empty body, {} or the Clear flash form: every flash,
    {"cmd":"patch_guide","guides":{}} to the concentrator."""
    refused = _local_only(request)
    if refused:
        return refused
    if request.POST.get("back"):
        ok, why = patchbay.clear_all_guides()
        if ok:
            messages.success(request, "Flash cleared.")
        else:
            messages.warning(request, "Flash cleared here, but not sent to the concentrator (%s)." % why)
        return redirect("chime_bells")
    try:
        doc = _json_body(request)
        ch = _channel_arg(doc) if "channel" in doc else None
    except (ValueError, UnicodeDecodeError) as e:
        return JsonResponse({"ok": False, "error": str(e) or "bad json"}, status=HTTP_BAD_REQUEST)
    if ch is None:
        ok, why = patchbay.clear_all_guides()
        return JsonResponse({"ok": ok, "error": why, "guides": {}})
    ok, why = patchbay.clear_guide(ch)
    return JsonResponse({"ok": ok, "error": why, "channel": ch, "guides": patchbay.guides_load()})


@require_POST
def chime_bells_ring(request):
    """POST /chimes/bells/ring/ (LAN only), JSON {"channel": k} 1..8: one test strike on
    channel k, {"cmd":"test_strike","ch":k} to the concentrator through ingest_serial.
    JSON {"bell": b} 1..8 (the home page's clapper): the same, on the channel now patched
    to bell b."""
    refused = _local_only(request)
    if refused:
        return refused
    bell = None
    try:
        doc = _json_body(request)
        if "bell" in doc and "channel" not in doc:
            bell = doc.get("bell")
            if isinstance(bell, bool) or not isinstance(bell, int) or bell not in patchbay.BELLS:
                raise ValueError("bell must be a whole number 1 to 8")
        else:
            ch = _channel_arg(doc)
    except (ValueError, UnicodeDecodeError) as e:
        return JsonResponse({"ok": False, "error": str(e) or "bad json"}, status=HTTP_BAD_REQUEST)
    if bell is not None:
        ch = patchbay.ring_channel_for_bell(bell)
        if ch is None:
            return JsonResponse({"ok": False, "bell": bell, "error": "bell not patched"},
                                status=HTTP_CONFLICT)
    ok, why = patchbay.send_test_strike(ch)
    reply = {"ok": ok, "channel": ch}
    if bell is not None:
        reply["bell"] = bell
    if not ok:
        reply["error"] = "concentrator not reached (%s)" % why
        return JsonResponse(reply, status=503)
    return JsonResponse(reply)


def chime_bells(request):
    """/chimes/bells/ -- the 8 bells, and the channel mapping: which bell (and head) is on
    each concentrator channel.  POST saves it (channel_mapping.save)."""
    if request.method not in ("GET", "HEAD", "POST"):
        return HttpResponseNotAllowed(["GET", "HEAD", "POST"])
    if request.method != "POST":
        return _bells_page(request, channel_mapping.current())
    refused = _local_only(request)
    if refused:
        return refused
    if request.POST.get(patchbay.FORM_MARK):
        return _patchbay_save(request)
    try:
        changed = channel_mapping.save(request.POST)
    except channel_mapping.StaleError as e:
        messages.error(request, str(e))
        return _bells_page(request, channel_mapping.current(), status=HTTP_CONFLICT)
    except channel_mapping.MappingError as e:
        messages.error(request, "Nothing was saved. %s" % e)
        return _bells_page(request, channel_mapping.current(), status=HTTP_BAD_REQUEST)
    messages.success(request, "Saved." if changed else "Saved. Nothing had changed.")
    return redirect("chime_bells")

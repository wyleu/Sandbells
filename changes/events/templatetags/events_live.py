"""{% live_panel %} -- the live stroke list panel of the Strokes page (/events/strokes/).
{% live_panel ring %} -- the same panel showing one stored ring (the ring page)."""

from django import template
from django.urls import reverse

from events import constants as C

register = template.Library()


@register.inclusion_tag("events/live_panel.html")
def live_panel(ring=None):
    """ring (views.ring_page): that ring's strokes, drawn once, no polling."""
    from bells import bell_map      # here: bells imports events
    colours, _src = bell_map.colours()   # bell -> screen colour, from BELL_IDENTITY in bell_band.js
    return {
        "ring": ring,
        "bell_colours": {str(n): c for n, c in colours.items()},
        "since_url": reverse("events:api_since"),
        "link_url": reverse("events:api_link"),
        "link_poll_ms": C.LINK_POLL_MS,
        "leds_url": reverse("events:api_leds"),
        "led_poll_ms": C.LINK_LED_POLL_MS,
        "echo_max": C.SERIAL_LEDS_RECENT,
        "type": "",                     # every stored event: strokes + link/ingest
        "first_load": C.LIVE_FIRST_LOAD,
        "batch": C.LIVE_LIMIT_DEFAULT,
        "dom_rows": C.RING_TABLE_MAX_ROWS if ring else C.LIVE_DOM_ROWS,
        "poll_ms": C.LIVE_POLL_MS,
        "retry_max_ms": C.LIVE_RETRY_MAX_MS,
        "fails_warn": C.LIVE_FAILS_WARN,
        "idle_ms": C.LIVE_IDLE_NOTE_MS,
        "ring_gap_ms": C.RING_GAP_MS,
        "timeout_ms": C.LIVE_FETCH_TIMEOUT_MS,
        "tz": C.DISPLAY_TZ_NAME,
    }


@register.inclusion_tag("events/top_menu.html")
def top_menu(current=None):
    """{% top_menu current=<farm index> %} -- the shared menu of every top line:
    Sandbells, Strokes (when the farm has a concentrator), Rings by day, Ingest, Chimes, then
    on the right one button per farm device, Sandtest and sandheads (concentrator).
    current is the farm page index, or "heads", "strokes", "days", "ingest",
    "chimes" or "bells-map" on those pages."""
    from bells.views import load_farm_instances      # here: bells imports events
    instances = load_farm_instances()
    devices = [{"index": i, "name": d["name"], "on": current == i}
               for i, d in enumerate(instances)]
    conc = next((i for i, d in enumerate(instances)
                 if d.get("family") == C.CONCENTRATOR_FAMILY), None)
    return {"devices": devices, "days_on": current == "days",
            "days_url": reverse("events:days"),
            # the sandheads tab, for the first concentrator (none: no button)
            "heads_url": "" if conc is None else reverse("farm_heads_index", args=[conc]),
            "heads_on": current == "heads",
            # the Strokes page: the live stroke list, full width (none: no button)
            "strokes_url": "" if conc is None else reverse("events:strokes"),
            "strokes_on": current == "strokes",
            # the Ingest page: is the event ingest there, running, set up right
            "ingest_url": reverse("events:ingest"),
            "ingest_on": current == "ingest",
            # the Chimes page: handbell tune sheets (bells/chimes_views.py)
            "chimes_url": reverse("chimes"),
            "chimes_on": current == "chimes",
            "bells_map_url": reverse("chime_bells"),
            "bells_map_on": current == "bells-map"}

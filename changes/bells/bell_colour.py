"""One rule that turns a bell's identity (its cable colour) into a colour for each medium.

A bell's identity is a name and a hue, with a saturation and a lightness where the
colour needs them (grey has saturation 0 and so no hue; pink is a light red-magenta).
The identity table is BELL_IDENTITY in changes/bells/static/js/bell_band.js, the one
place it is written (the front page needs it at once, in the browser).  bell_map.py
reads it from there; IDENTITY_FALLBACK below is a copy for when that file is not
found, and a test holds the two together.

From an identity, three small pure functions give the colour for:

  screen_hex(identity)   the front page, the heads graph, the /bell_map page
  print_hex(identity)    LilyPond noteheads on white paper: the screen colour darkened
                         step by step until it has PRINT_MIN_CONTRAST against white
  led_rgb(identity)      an RGB LED (sandswing's WS2813 pixels): (r, g, b) integers,
                         at most LED_PEAK, gamma corrected because an LED is linear

The same rule is in bell_band.js (screen colour only; the browser draws nothing else).
tests_bell_colour.py runs that file under node and compares.

Plain arithmetic only, no imports: this file is meant to be copied to the Pico
(CircuitPython) unchanged, so sandswing's LEDs use the same rule.
"""

# ---- the colour model: HSL, hue in degrees, saturation and lightness in percent ----
HUE_TURN = 360                 # degrees in a full turn of the colour wheel
HUE_SECTOR = 60                # degrees per sector of the wheel
PERCENT = 100
CHANNEL_MAX = 255              # an 8 bit colour channel
LIGHT_FULL = 50                # lightness of a fully bright colour (an identity may give its own)

# ---- print: WCAG contrast of a notehead against white paper ----
PRINT_MIN_CONTRAST = 3.0       # WCAG 2 for graphical objects (a notehead is one)
PRINT_LIGHT_STEP = 1           # lightness points taken off at a time
SRGB_LINEAR_BELOW = 0.04045    # sRGB to linear light (IEC 61966-2-1)
SRGB_LINEAR_SLOPE = 12.92
SRGB_OFFSET = 0.055
SRGB_SCALE = 1.055
SRGB_GAMMA = 2.4
LUMA_RED = 0.2126              # relative luminance weights (WCAG)
LUMA_GREEN = 0.7152
LUMA_BLUE = 0.0722
CONTRAST_FLARE = 0.05
WHITE_LUMINANCE = 1.0

# ---- LED ----
LED_PEAK = 48                  # brightest channel value; sandswing panel.py colours top out at 48
LED_GAMMA = 2.2                # an LED's light is linear in its value, a screen's is not

# ---- the identity's own fields ----
KEY_NAME = "name"
KEY_HUE = "hue"
KEY_SAT = "sat"
KEY_LIGHT = "light"            # optional: LIGHT_FULL when missing

# Copy of BELL_IDENTITY in bell_band.js, used only if that file is not found.
IDENTITY_FALLBACK = {
    1: {"name": "red", "hue": 0, "sat": 100},
    2: {"name": "orange", "hue": 35, "sat": 100},
    3: {"name": "yellow", "hue": 55, "sat": 100},
    4: {"name": "green", "hue": 120, "sat": 100},
    5: {"name": "blue", "hue": 225, "sat": 100},
    6: {"name": "purple", "hue": 285, "sat": 100},
    7: {"name": "pink", "hue": 335, "sat": 100, "light": 72},
    8: {"name": "grey", "hue": 0, "sat": 0, "light": 63},
}


def _light(identity):
    return identity.get(KEY_LIGHT, LIGHT_FULL)


def _round(x):
    """Round half up (the same as JavaScript's Math.round for these non-negative numbers)."""
    return int(x + 0.5)


def hsl_to_rgb(hue, sat, light):
    """-> (r, g, b), 0..255 integers.  hue in degrees, sat and light in percent."""
    s = sat / PERCENT
    l = light / PERCENT
    chroma = (1 - abs(2 * l - 1)) * s
    h = (hue % HUE_TURN) / HUE_SECTOR
    x = chroma * (1 - abs(h % 2 - 1))
    m = l - chroma / 2
    sector = int(h)
    r, g, b = ((chroma, x, 0), (x, chroma, 0), (0, chroma, x),
               (0, x, chroma), (x, 0, chroma), (chroma, 0, x))[sector]
    return (_round((r + m) * CHANNEL_MAX), _round((g + m) * CHANNEL_MAX),
            _round((b + m) * CHANNEL_MAX))


def rgb_hex(rgb):
    return "#%02x%02x%02x" % tuple(rgb)


def screen_rgb(identity):
    return hsl_to_rgb(identity[KEY_HUE], identity[KEY_SAT], _light(identity))


def screen_hex(identity):
    return rgb_hex(screen_rgb(identity))


def _linear(channel):
    c = channel / CHANNEL_MAX
    if c <= SRGB_LINEAR_BELOW:
        return c / SRGB_LINEAR_SLOPE
    return ((c + SRGB_OFFSET) / SRGB_SCALE) ** SRGB_GAMMA


def luminance(rgb):
    """WCAG relative luminance, 0 (black) .. 1 (white)."""
    r, g, b = (_linear(c) for c in rgb)
    return LUMA_RED * r + LUMA_GREEN * g + LUMA_BLUE * b


def contrast_with_white(rgb):
    """WCAG contrast ratio against white paper, 1 (none) .. 21 (black)."""
    return (WHITE_LUMINANCE + CONTRAST_FLARE) / (luminance(rgb) + CONTRAST_FLARE)


def print_rgb(identity):
    """The screen colour, darkened a lightness step at a time until it reads on white paper."""
    light = _light(identity)
    rgb = hsl_to_rgb(identity[KEY_HUE], identity[KEY_SAT], light)
    while light > 0 and contrast_with_white(rgb) < PRINT_MIN_CONTRAST:
        light -= PRINT_LIGHT_STEP
        rgb = hsl_to_rgb(identity[KEY_HUE], identity[KEY_SAT], light)
    return rgb


def print_hex(identity):
    return rgb_hex(print_rgb(identity))


def led_rgb(identity, peak=LED_PEAK, gamma=LED_GAMMA):
    """(r, g, b) for an RGB LED: the screen colour in linear light, scaled so the
    brightest possible channel is `peak`."""
    return tuple(_round(peak * (c / CHANNEL_MAX) ** gamma) for c in screen_rgb(identity))

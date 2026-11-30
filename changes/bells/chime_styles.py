"""Sheet styles for Chimes: coloured notes, black notes, numbers only, or a ringing sheet.

Used by chime-build (desk Pi) and by Sandbells.  Stdlib only, no Django.
The staff styles (coloured, black, numbers) share one dancing-dot map, taken
from the coloured engraving; the black run is checked against that table.
The ringing sheet is a different layout (large numbers, no staff), so it has
its own map, anchored on the visible numbers and checked against the
coloured run (one event per chord).
"""

SHEET_STYLE_COLOURED = "coloured"
SHEET_STYLE_BLACK = "black"
SHEET_STYLE_NUMBERS = "numbers"
SHEET_STYLE_RINGING = "ringing"
STAFF_STYLES = (SHEET_STYLE_COLOURED, SHEET_STYLE_BLACK, SHEET_STYLE_NUMBERS)
SHEET_STYLES = STAFF_STYLES + (SHEET_STYLE_RINGING,)
# First value for a new ChimeOutputs row (settings may override).  A tune
# that has not been rebuilt has only the coloured sheet: the page falls
# back to that and says so.
SHEET_STYLE_DEFAULT = "numbers"
SHEET_STYLE_FALLBACK = SHEET_STYLE_COLOURED

STYLE_ENV = "SANDCHIME_SHEET_STYLE"          # lilypond: coloured | black | numbers

# Bundle / disk names (coloured keeps the v1 names so an old loader still works)
STYLE_PDF_NAME = {
    SHEET_STYLE_COLOURED: "score.pdf",
    SHEET_STYLE_BLACK: "score-black.pdf",
    SHEET_STYLE_NUMBERS: "score-numbers.pdf",
    SHEET_STYLE_RINGING: "score-ringing.pdf",
}
# Subfolder under pages/; coloured files sit directly in pages/ (v1 layout)
STYLE_PAGES_SUBDIR = {
    SHEET_STYLE_COLOURED: "",
    SHEET_STYLE_BLACK: "black",
    SHEET_STYLE_NUMBERS: "numbers",
    SHEET_STYLE_RINGING: "ringing",
}

# ChimeTune FileField names for the style PDFs (coloured is "source")
STYLE_SOURCE_FIELD = {
    SHEET_STYLE_COLOURED: "source",
    SHEET_STYLE_BLACK: "source_black",
    SHEET_STYLE_NUMBERS: "source_numbers",
    SHEET_STYLE_RINGING: "source_ringing",
}
STYLE_SOURCE_SHA_FIELD = {
    SHEET_STYLE_COLOURED: "source_sha256",
    SHEET_STYLE_BLACK: "source_black_sha256",
    SHEET_STYLE_NUMBERS: "source_numbers_sha256",
    SHEET_STYLE_RINGING: "source_ringing_sha256",
}

SHEET_STYLE_LABELS = {
    SHEET_STYLE_COLOURED: "Coloured notes",
    SHEET_STYLE_BLACK: "Black notes",
    SHEET_STYLE_NUMBERS: "Numbers only",
    SHEET_STYLE_RINGING: "Ringing sheet",
}

# Shown on the Chimes screen when a tune has only the coloured sheet (a v1 bundle).
V1_MISSING_STYLES_NOTE = (
    "Only the coloured sheet is loaded. Rebuild the tune on the desk Pi "
    "to use black notes, numbers only, or the ringing sheet."
)
# Shown when the staff styles are there but the ringing sheet is not (a v2 bundle).
MISSING_RINGING_NOTE = (
    "This tune has no ringing sheet yet. Rebuild it on the desk Pi to add it."
)

BUNDLE_VERSION_V1 = 1
BUNDLE_VERSION_STYLES = 2                    # three staff PDFs / page sets
BUNDLE_VERSION_RINGING = 3                   # plus the ringing sheet
BUNDLE_STYLES_KEY = "styles"


def normalise_style(value, default=SHEET_STYLE_FALLBACK) -> str:
    """A known style name, or default (unknown or blank)."""
    text = (value or "").strip()
    return text if text in SHEET_STYLES else default


def pages_relpath(style: str, filename: str) -> str:
    """Path of a page image inside the bundle's pages/ folder."""
    style = normalise_style(style)
    sub = STYLE_PAGES_SUBDIR[style]
    return "%s/%s" % (sub, filename) if sub else filename


def tsvs_identical(text_a: str, text_b: str) -> bool:
    """True when two note-head tables are the same (line endings ignored)."""
    def norm(text):
        return text.replace("\r\n", "\n").replace("\r", "\n")
    return norm(text_a) == norm(text_b)


def missing_styles_note(available) -> str:
    """The short on-screen note when this tune has not got every sheet, or ''."""
    have = [s for s in SHEET_STYLES if s in (available or [])]
    if len(have) >= len(SHEET_STYLES):
        return ""
    if have == [SHEET_STYLE_COLOURED] or not have:
        return V1_MISSING_STYLES_NOTE
    if SHEET_STYLE_RINGING not in have:
        return MISSING_RINGING_NOTE
    return V1_MISSING_STYLES_NOTE


def print_pdf_name(slug: str, style: str) -> str:
    """On-disk print copy: <slug>-coloured.pdf and so on."""
    return "%s-%s.pdf" % (slug, normalise_style(style))

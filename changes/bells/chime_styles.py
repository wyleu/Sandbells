"""Sheet styles for Chimes: coloured notes, black notes, or numbers only.

Used by chime-build (desk Pi) and by Sandbells.  Stdlib only, no Django.
The dancing-dot note map is always taken from the coloured engraving; the
black run is checked against that table so the positions stay the same.
"""

SHEET_STYLES = ("coloured", "black", "numbers")
SHEET_STYLE_COLOURED = "coloured"
SHEET_STYLE_BLACK = "black"
SHEET_STYLE_NUMBERS = "numbers"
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
}
# Subfolder under pages/; coloured files sit directly in pages/ (v1 layout)
STYLE_PAGES_SUBDIR = {
    SHEET_STYLE_COLOURED: "",
    SHEET_STYLE_BLACK: "black",
    SHEET_STYLE_NUMBERS: "numbers",
}

# ChimeTune FileField names for the style PDFs (coloured is "source")
STYLE_SOURCE_FIELD = {
    SHEET_STYLE_COLOURED: "source",
    SHEET_STYLE_BLACK: "source_black",
    SHEET_STYLE_NUMBERS: "source_numbers",
}

SHEET_STYLE_LABELS = {
    SHEET_STYLE_COLOURED: "Coloured notes",
    SHEET_STYLE_BLACK: "Black notes",
    SHEET_STYLE_NUMBERS: "Numbers only",
}

# Shown on the Chimes screen when a tune has only the coloured sheet (a v1 bundle).
V1_MISSING_STYLES_NOTE = (
    "Only the coloured sheet is loaded. Rebuild the tune on the desk Pi "
    "to use black notes or numbers only."
)

BUNDLE_VERSION_V1 = 1
BUNDLE_VERSION_STYLES = 2                    # three PDFs / three page sets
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

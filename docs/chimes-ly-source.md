# Chimes: the LilyPond source (.ly) is the master copy

Each tune's `.ly` is its master copy.  The sheet (PDF and page image), the
MIDI and the note map are all made from it by `tools/chimes/chime-build`.

## In the bundle

`chime-build TUNE.ly -o OUT` now also writes, in `OUT/<slug>/` and the
`.chime.zip`:

* `source.ly`: the tune's `.ly`, unchanged.
* the local files it `\include`s, side by side with it (for the house
  tunes that is `bell-colours.ily`).  LilyPond's own files (`english.ly`
  and so on) are not copied.
* in `tune.json`: `"ly": "source.ly"`, `"ly_sha256"` (its sha256) and
  `"ly_includes"` (the list of included files).

That folder rebuilds on its own with plain `lilypond source.ly`.  An
include with a folder in its name stops the build with a message: keep
included files in the same folder as the tune.

## In Sandbells (Django)

* `ChimeTune.ly` (with `ly_sha256`), migration `0008_chimetune_ly`.  The
  files are kept in `media/chimes/ly/<slug>/` (under the chimes folder,
  `SANDBELLS_CHIMES_ROOT` if set): `source.ly` and its includes.
* `manage.py chime_load <bundle>` stores them.  An older bundle without
  `source.ly` still loads, with a warning, and leaves any stored `.ly` as
  it was.  A `source.ly` that does not match its sha256 stops the load.
* The admin tune page has plain "Download <slug>.ly" links (and one for
  each included file).  No editing in the browser.  The links are
  `/chimes/<slug>/ly/<name>`, staff only.
* Deleting a tune removes its `ly/` folder.
* The `source` field (the PDF or image) means what it always did.

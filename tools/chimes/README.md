# tools/chimes: LilyPond tune -> Sandbells Chimes bundle

Runs on the desk Pi (LilyPond 2.24, poppler-utils), not on the kiosk.

    tools/chimes/chime-build ~/Documents/Sandbells-docs/Chimes/boars-head-carol.ly -o ~/chime-bundles
    tools/chimes/chime-build TUNE.ly -o OUT --overlay      # also draw the note map on the pages
    tools/chimes/chime-build TUNE.ly -o OUT --allow        # build even with notes off the bells
    tools/chimes/chime-build TUNE.ly -o OUT --pages-ok     # build even if the PDF is more than one page

Output: `OUT/<slug>/` (tune.json, score.pdf, tune.midi, notemap.json,
pages/page-NNN.png, overlay/ with --overlay) and `OUT/<slug>.chime.zip`.
On sandbells: `manage.py chime_load <slug>.chime.zip`.

* A tune colours its note heads by including `bell-colours.ily` (the eight cable
  colours: `BELL_IDENTITY` in `changes/bells/static/js/bell_band.js` gives each bell a
  name and hue, and `changes/bells/bell_colour.py` works the colour out; here the
  print version, darkened until it has 3:1 contrast with white paper; by sounding
  note so F4 and F3 differ).  Regenerate it with `zss2ly.bell_colours_ily_text()`;
  never edit the numbers.
  `chime-build` adds this folder to LilyPond's include path.  The copies in
  `tunes/ly/` also have a `bell-colours.ily` symlink, so Frescobaldi finds
  the include when you open a tune from that folder.
* The .ly is not edited.  `chime-notemap.ily` is loaded with
  `lilypond -dinclude-settings=...`: an engraver in every Voice records each
  note head's moment, bar, beat, pitch and tie, and the PostScript backend's
  `grob-cause` hook is wrapped to write each head's box on its page
  (`CHIME_NOTEMAP_OUT`).  Point-and-click is not changed.
* Pages are rendered like Sandbells does (pdftoppm, 1080 px tall); the note
  map stores positions as fractions of the page, so it fits any size.
* The MIDI is LilyPond's own (repeats unfolded in the `\midi` score); each
  played chord is matched to its printed chord, jumping back for repeats.
  Without a `\midi` block a MIDI file is made from the printed notes at
  `--tempo` (repeats then play once).
* **8-bell check (strict):** every sounding note must be one of F4 E4 D4 C4 Bb3 A3 G3 F3
  (the tower range, same MIDI as sandswing).  ly2chime folds a whole tune by
  octaves into that range first.  Older F5–F4 bundles read as out of set:
  rebuild with ly2chime.
  (bells 1-8, `BELLS_8` in `changes/bells/chime_notemap.py`).  Anything else is
  listed with bar, beat and pitch and nothing is written (exit 2) unless
  `--allow`.  Notes are never transposed or bent.
* **One-page check (strict):** a tune should be one page (`PAGE_LIMIT` in
  `chime-build`), so it can be read on the stand.  If the PDF has more pages
  the tune and the page count are printed, and nothing is written (exit 3)
  unless `--pages-ok` is given.
* The tune sources live in `tools/chimes/tunes/` (`ly/`, `zss/`, `midi/`).
  See `tunes/README.md` for the slug and the exact build command of each one.

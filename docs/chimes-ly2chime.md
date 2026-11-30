# Chimes: ly2chime, the Sandchime marker, and earlier .ly versions

## ly2chime: a plain .ly in, a coloured one-page sheet and a bundle out

`tools/chimes/ly2chime` takes a plain LilyPond tune, from the Zynthian
converter (zss2chime / zss2ly) or typed by hand, and makes the Sandbells sheet
from it: front-page bell colours, the bell number above every note, A4
landscape at staff size 48 on one page, tagline "Sandbells".  Then it runs
`chime-build`, which makes the `.chime.zip` for `manage.py chime_load`.

Run it on the desk Pi (raspberrypi), from the Sandbells folder.  It needs
LilyPond 2.24 and poppler-utils, like chime-build (`lilypond --version` says
which LilyPond is there).

On a kiosk such as sandbells2, the main way to remake the sheets is the
Django admin: **Rebuild all tunes** (and Rebuild this tune on a tune's
page) builds from each ChimeTune's stored .ly, keeps the short names, and
runs in the background so gunicorn is not blocked.  That needs LilyPond
2.24 and poppler-utils on the kiosk; install them with
`bash ~/Code/Sandbells/install-steps/22-lilypond.sh true` (Raspberry Pi OS
Bookworm or later; this step will not install Bullseye's LilyPond 2.22).
`manage.py chime_rebuild --all` is the same job from the command line.
The ly2chime-on-raspberrypi, copy, `chime_load` path remains a fallback.

    tools/chimes/ly2chime ~/tunes/little-donkey.ly --tempo 70
    tools/chimes/ly2chime TUNE.ly --check-only          # check only, write nothing
    tools/chimes/ly2chime TUNE.ly --no-build            # write the sheet, no bundle
    tools/chimes/ly2chime TUNE.ly --title "Little Donkey" --slug little-donkey -o ~/chime-bundles

`--tempo` wins everywhere: every `\tempo` mark in the music (e.g.
`\tempo 4 = 90`) is changed to `\tempo 4 = <tempo>`, so the printed mark,
the MIDI and the player all agree.  A text-only mark (`\tempo "Andante"`) is
left alone.  Without `--tempo`, the tempo is the file's `\midi` tempo, else
its first `\tempo 4 = N`, else 100.

It writes the sheet to `tools/chimes/tunes/ly/<slug>.ly` (or `--ly-out FILE`)
and the bundle to `~/chime-bundles/<slug>.chime.zip` (or `-o FOLDER`).
Then, on the kiosk: `manage.py chime_load <slug>.chime.zip`.

### The plain .ly it accepts

    \version "2.24.0"
    \language "english"
    \header { title = "Sandbach Example" }
    melody = \relative c'' {
      \key f \major
      \time 3/4
      f,4 a c | f2 e4 | d4 c bf | a2. |
    }

* `\version` is optional; it must not be newer than the LilyPond here (2.24).
* `\language "english"` if the notes use english names (bf = B flat).
* `\header` is optional; its title is the sheet title (or use `--title`).
* The music is one voice in a variable, best called `melody`: notes, chords
  `<f' f''>`, ties, rests, `\relative`, `\transpose`, `\repeat volta` /
  `unfold`, `\alternative`, `\time`, `\key`, `\tempo`, `\break`.  A single
  `{ ... }` with no name is taken as the melody too.  With several music
  variables, the one called `melody`, else `tune`, else the one the file's own
  `\score` uses, is taken; `--music NAME` picks another.
* No colours, bell numbers, `\paper` or `\score` are needed.  If the file
  already has them (zss2chime output, an older hand-made sheet), they are
  left out and listed, and only the music and the header are kept.  Words
  written under the notes in the old `\score` are not kept.

`tools/chimes/examples/example-minimal.ly` is a complete example.

### What it checks, and its answers

1. LilyPond reads the file: errors and bar-check warnings are shown with
   their line number, in plain words, then LilyPond's own words.
2. The whole tune is folded by whole octaves into the tower range (F4=1 E4=2
   D4=3 C4=4 Bb3=5 A3=6 G3=7 F3=8, the same MIDI notes as sandswing).  The
   shift applied is printed.  If no single shift puts every bell-class note
   in range, the leftovers are listed and no per-note guess is made.
   Accidentals off the F-major bell scale (B, C sharp, and so on) are never
   auto-changed: they keep their written pitch and duration, are marked with
   a grey cross and a "?", and stay in the MIDI and the note map so the
   player dot keeps time.  Each one is listed with bar, beat and line, and
   an advice line (nearest bell, or change it to a rest in Frescobaldi, or
   leave the placeholder).  chime-build then checks the sounding pitches.
   A bell note spelled another way (A# for Bb) is reported, because it would
   not be coloured.
3. chime-build checks again, and checks the sheet is one page.

| Exit | Meaning |
|---|---|
| 0 | done |
| 1 | LilyPond cannot read it, no music found, `\version` too new, or the sheet would replace a file edited by hand (`--force`) |
| 2 | notes not on the 8 bells after folding; nothing written (`--allow` goes on with marked placeholders) |
| 3 | more than one page (from chime-build; `--pages-ok` builds anyway) |

The same numbers as chime-build.

### The sheet it writes

The written sheet uses sounding pitches in the tower range F4..F3, with
`\clef "treble_8"` (sounds an octave below the written staff position) so
the heads sit where F5..F4 sat on concert treble.  Colouring, bell-number
lyrics and the note map all use that sounding pitch.  The bell numbers are
not typed in: a small Scheme function in the sheet works them out from the
notes when LilyPond runs, so they stay right when a note is changed in
Frescobaldi.  A chord shows e.g. `1/8`; a tied note and a grace note get no
number.  The final bar line is added unless the tune ends on a repeat sign.
`bell-colours.ily` must be next to the sheet to open it in Frescobaldi
(`tunes/ly/` has it).

Running ly2chime again on the same plain file leaves an unchanged sheet as it
is.  If the sheet was edited by hand since ly2chime made it, ly2chime will
not replace it without `--force`.

## The Sandchime marker

Every sheet ly2chime writes starts with:

    % SANDCHIME-LY v1
    % sandchime: made by tools/chimes/ly2chime v1 from little-donkey-min.ly
    % sandchime: source sha256 ...  (the file it was made from)
    % sandchime: date 2026-11-24 16:20 GMT
    % sandchime: body sha256 ...  (the rest of the file, as made)

`chime-build` and `chime_load` say whether a tune's .ly is made by Sandchime
or foreign.  A foreign .ly builds and loads the same; it is only reported.
tune.json records it (`sandchime_marker`, `sandchime_marker_version`), and the
admin tune page shows it under "Made by".  The marker is read by
`changes/bells/chime_marker.py`.

## Earlier .ly versions, and putting one back

When `chime_load` brings in a .ly that differs from the tune's current one,
the current one is kept as an earlier version first (migration 0009,
`ChimeLyVersion`; files in `ly-history/<tune id>/` under the chimes folder).

On the admin tune page, "Earlier versions of the .ly" lists them with a
Download link and a "Revert to this version" button.  Reverting makes that
version the current .ly again and keeps the one it replaced in the list, so
it can be undone.  The same from the command line:

    manage.py chime_ly_revert little-donkey          # list
    manage.py chime_ly_revert little-donkey 3        # put version 3 back

Reverting changes only the .ly.  The pictures, MIDI and note map are not
remade until you rebuild; the tune page says so in red.  On sandbells2,
use Rebuild this tune (or Rebuild all tunes on the tunes list) in the
Django admin, once LilyPond 2.24 is installed.  Or rebuild the bundle on
raspberrypi from the .ly and load it again.

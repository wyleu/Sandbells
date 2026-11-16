# Chimes: handbell tune sheets

A **Chimes** button on the shared top line (left group, after Ingest) and in
the home page's left column opens `/chimes/`: the chosen tune's sheet fitted
to the screen on black, with the tune menu on the right in the home menu's
style (red first letter).  Tunes with more than one page get Previous / Next.
Tap the sheet (or press `f` / Enter) for `/chimes/<slug>/<page>/full/`: only
the sheet, whole screen; tap or Escape to come back, arrows turn the page.

## Managing tunes

Admin → Bells → **Chime tunes**: title, order (lowest first), enable, notes,
and the source file: a **PDF** (each page becomes one screen) or a single
**image** (PNG, JPEG, GIF, WebP).  Saving makes the page images; the
"Re-make page images" action redoes them.  Deleting a tune removes its files.

From the shell:

    python manage.py chime_load                     # the sample: The Boars Head Carol
    python manage.py chime_load tune.pdf --title "Tune" --order 10

## How it works

* PDFs are rendered **once, at upload**, by `pdftoppm` (package
  `poppler-utils`) to PNGs 1080 px tall (`bells/chimes.py`,
  `PAGE_HEIGHT_PX`), aspect kept.  Images taller than that are scaled down.
  The browser never renders a PDF.
* Without `pdftoppm` a PDF upload is refused with "sudo apt install
  poppler-utils"; images still work.
* Files live in `changes/media/chimes/` (git-ignored): `sources/` and
  `pages/<tune id>/page-NNN.png`.  An optional `SANDBELLS_CHIMES_ROOT`
  setting moves them; `settings.py` is not changed.
* MEDIA is not configured and nginx does not serve it, so Django sends the
  page images (`/chimes/<slug>/<page>/image.png`) with a week-long cache
  header; the `?v=` in the address changes when the source changes.
* Models: `ChimeTune`, `ChimePage` (migration `bells/0005_chimetune`).
  Rollback: `python manage.py migrate bells 0004` before leaving the branch.

## Play and the dot (second patch)

A tune with a MIDI file gets **Play / Stop / Tempo** (50-150 %,
`chime_player.TEMPO_PERCENT_*`) on the Chimes page and in the full-screen
view.  The music plays on the Pi through fluidsynth; with a note map a red
dot follows it over the sheet and the page turns by itself.

* Build the files on the desk Pi with `tools/chimes/chime-build` (see
  `tools/chimes/README.md`), then `manage.py chime_load <slug>.chime.zip`.
  The admin also takes a MIDI file and a `notemap.json` per tune.
* **8 bells, strict:** a tune with notes other than F5 E5 D5 C5 Bb4 A4 G4 F4
  shows a warning in the admin (list column "8 bells", and the notes with
  bar and beat on the tune) and on the player bar.
* One player at a time: Play stops whatever is playing.  The driver
  (`bells/chime_driver.py`) runs detached in its own process group; Stop
  kills that group (fluidsynth included).  State: `media/chimes/player-state.json`.
* fluidsynth runs with `-n` (no MIDI input), so it never opens an ALSA MIDI
  port: the Pico's usb_midi port stays with ingest_midi.  Notes go to its
  stdin shell, timed by the driver; the tempo factor divides the times.
  MIDI program changes are ignored (a bell soundfont has one preset) unless
  `"program_changes": true`.

Settings (optional; nothing is written to any settings file): in
`/etc/sandbells/settings.json`

    "chimes": {"soundfont": "/usr/local/share/sounds/sf2/sandbach_bells_8.sf2",
               "audio_device": "hw:CARD=sndrpihifiberry", "gain": 0.6}

or Django settings `SANDBELLS_CHIMES_SOUNDFONT`, `SANDBELLS_CHIMES_AUDIO_DEVICE`,
`SANDBELLS_CHIMES_GAIN`.  Default soundfont: `/usr/local/share/sounds/sf2/sandbach_bells_8.sf2`
if present, else `/usr/share/sounds/sf2/FluidR3_GM.sf2`.  The 12-note font
(`Sandbach Bells_n_12.sf2`) is used only when named in a setting; spaces in
the path are fine.

Rollback of this part: `python manage.py migrate bells 0005`.

% bell-colours.ily -- Sandbells front-page colours for the 8 bells
%
% Source: changes/bells/static/js/bell_band.js  BELL_COLOURS
% (the front page, blank.html, loads that file).
% Colour by sounding MIDI note, so F4 (bell 1) and F3 (bell 8)
% are different.  Do not edit the numbers by hand; copy them from
% that file, or regenerate with colours_ily / bell_colours_ily_text.
%
% In a tune, replace the old note-name x11-color block with:
%   \include "bell-colours.ily"
% chime-build puts this folder on LilyPond's include path.  For Frescobaldi,
% copy this file next to the tune (or add tools/chimes to the include path).

% Coloured by sounding MIDI note (not pitch class), so F4 (bell 1)
% and F3 (bell 8) differ.  Tower range, same as bells.bell_map.
#(define sandchime-color-by-midi
   (list
    (cons 65 (rgb-color (/ 255 255) (/ 32 255) (/ 32 255))) ; bell 1 F4 #ff2020
    (cons 64 (rgb-color (/ 255 255) (/ 140 255) (/ 0 255))) ; bell 2 E4 #ff8c00
    (cons 62 (rgb-color (/ 255 255) (/ 208 255) (/ 0 255))) ; bell 3 D4 #ffd000
    (cons 60 (rgb-color (/ 34 255) (/ 192 255) (/ 34 255))) ; bell 4 C4 #22c022
    (cons 58 (rgb-color (/ 0 255) (/ 212 255) (/ 212 255))) ; bell 5 Bb3 #00d4d4
    (cons 57 (rgb-color (/ 32 255) (/ 80 255) (/ 255 255))) ; bell 6 A3 #2050ff
    (cons 55 (rgb-color (/ 224 255) (/ 0 255) (/ 224 255))) ; bell 7 G3 #e000e0
    (cons 53 (rgb-color (/ 139 255) (/ 0 255) (/ 0 255))) ; bell 8 F3 #8b0000
    ))
#(define (sandchime-midi-of p) (+ 60 (ly:pitch-semitones p)))
#(define (pitch-to-color pitch)
   (let ((color (assv (sandchime-midi-of pitch) sandchime-color-by-midi)))
     (if color (cdr color))))

#(define (color-notehead grob)
   (pitch-to-color
    (ly:event-property (event-cause grob) 'pitch)))

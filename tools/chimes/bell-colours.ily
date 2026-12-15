% bell-colours.ily -- the 8 cable colours of the bells, as note head colours for paper
%
% Source: changes/bells/static/js/bell_band.js  BELL_IDENTITY (name and hue
% of each bell; the front page draws the screen colour from it).  Here the
% same colour is darkened until it has bell_colour.PRINT_MIN_CONTRAST against
% white paper (bell_colour.print_hex), so yellow and grey stay readable.
% Colour by sounding MIDI note, so F4 (bell 1) and F3 (bell 8)
% are different.  Do not edit the numbers by hand: regenerate with
% zss2ly.bell_colours_ily_text() (tests_chimes_ly.py checks this file).
%
% In a tune, replace the old note-name x11-color block with:
%   \include "bell-colours.ily"
% chime-build puts this folder on LilyPond's include path.  For Frescobaldi,
% copy this file next to the tune (or add tools/chimes to the include path).

% Coloured by sounding MIDI note (not pitch class), so F4 (bell 1)
% and F3 (bell 8) differ.  Tower range, same as bells.bell_map.
#(define sandchime-color-by-midi
   (list
    (cons 65 (rgb-color (/ 255 255) (/ 0 255) (/ 0 255))) ; bell 1 F4 red #ff0000
    (cons 64 (rgb-color (/ 214 255) (/ 125 255) (/ 0 255))) ; bell 2 E4 orange #d67d00
    (cons 62 (rgb-color (/ 163 255) (/ 150 255) (/ 0 255))) ; bell 3 D4 yellow #a39600
    (cons 60 (rgb-color (/ 0 255) (/ 173 255) (/ 0 255))) ; bell 4 C4 green #00ad00
    (cons 58 (rgb-color (/ 0 255) (/ 64 255) (/ 255 255))) ; bell 5 Bb3 blue #0040ff
    (cons 57 (rgb-color (/ 191 255) (/ 0 255) (/ 255 255))) ; bell 6 A3 purple #bf00ff
    (cons 55 (rgb-color (/ 255 255) (/ 82 255) (/ 154 255))) ; bell 7 G3 pink #ff529a
    (cons 53 (rgb-color (/ 148 255) (/ 148 255) (/ 148 255))) ; bell 8 F3 grey #949494
    ))
#(define (sandchime-midi-of p) (+ 60 (ly:pitch-semitones p)))
#(define (pitch-to-color pitch)
   (let ((color (assv (sandchime-midi-of pitch) sandchime-color-by-midi)))
     (if color (cdr color))))

#(define (color-notehead grob)
   (pitch-to-color
    (ly:event-property (event-cause grob) 'pitch)))

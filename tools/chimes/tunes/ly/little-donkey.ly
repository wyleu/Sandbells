\version "2.24.1"
\language "english"
#(set-global-staff-size 48)
% First drafted by zss2ly.py from little-donkey-a.zss (sequences 0,32,64,96,128);
% durations and bars then corrected by hand to match the printed sheet.
% This file is now the source: do not regenerate it from the .zss.
% Bell numbers: F4=1 E4=2 D4=3 C4=4 Bb3=5 A3=6 G3=7 F3=8 (written an octave up, treble_8).

\header {
    title = "Little Donkey"
    tagline = "Sandbells"
}
% Bell colours: the cable colours of the bells, from the front page's BELL_IDENTITY,
% as print colours (bell-colours.ily, next to this file).  They go by sounding MIDI note
% (F4 = bell 1 .. F3 = bell 8), so the tune below sounds in the tower range: written
% in the treble_8 clef and \transpose c c, it prints where it always did.
\include "bell-colours.ily"

\paper {
  #(set-paper-size "a4landscape")
  page-count = 1
  ragged-bottom = ##f
  ragged-last-bottom = ##f
}

tune = {
  \override NoteHead.color = #color-notehead
  \clef "treble_8"
  \key f \major
  \numericTimeSignature \time 4/4
  \transpose c c, {
  % Rhythm from the printed sheet (C major, transposed up a fourth onto the bells):
  % each verse bar is quaver, quaver, minim, crotchet.  Play order A1 A2 B B A1 A2
  % (the chorus, B, is a repeat: printed once, played twice).
    a'8 a'8 c''2 a'4 |
    bf'8 bf'8 d''2 bf'4 |
    a'8 a'8 c''2 a'4 |
    g'1 | \break
    a'8 a'8 c''2 a'4 |
    bf'8 bf'8 d''2 bf'4 |
    c''8 c''8 e''2 c''4 |
    <f' f''>1 | \break
    \repeat volta 2 {
      f''2 f''4 f''4 |
      e''4 d''4 c''2 |
      d''4 e''8 d''8 c''2 |
      d''4 e''8 d''8 c''2 |
    }
    \break
    a'8 a'8 c''2 a'4 |
    bf'8 bf'8 d''2 bf'4 |
    a'8 a'8 c''2 a'4 |
    g'1 | \break
    a'8 a'8 c''2 a'4 |
    bf'8 bf'8 d''2 bf'4 |
    c''8 c''8 e''2 c''4 |
    <f' f''>1 |
  \bar "|."
  }
}

\score {
  <<
  \new Staff = "bells" \with {
  instrumentName = "Bells"
  midiInstrument = "tubular bells"
  }
  \new Voice = "bells" \tune
  \new Lyrics \with { alignAboveContext = "bells" } {
    \lyricsto "bells" {
      "6" "6" "4" "6" "5" "5" "3" "5" "6" "6" "4" "6" "7" "6" "6" "4" "6" "5" "5" "3" "5" "4" "4" "2" "4" "1/8" "1" "1" "1" "2" "3" "4" "3" "2" "3" "4" "3" "2" "3" "4" "6" "6" "4" "6" "5" "5" "3" "5" "6" "6" "4" "6" "7" "6" "6" "4" "6" "5" "5" "3" "5" "4" "4" "2" "4" "1/8"
    }
  }
  >>
  \layout { }
}
\score {
  \unfoldRepeats { \tune }
  \midi {
    \tempo 4=70
  }
}

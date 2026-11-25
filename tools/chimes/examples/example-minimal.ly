\version "2.24.0"
\language "english"

\header {
  title = "Sandbach Example"
}

% The tune: one voice, english note names (bf = B flat).
% Written an octave above the tower range (f''..f' for F5..F4).  ly2chime
% folds it down to F4..F3 and sets \clef "treble_8" so the heads sit on
% the staff where F5..F4 sat on concert treble.  Sounding MIDI is 65..53.
melody = \relative c'' {
  \key f \major
  \time 3/4
  \tempo 4 = 90
  f,4 a c | f2 e4 | d4 c bf | a2. |
  \repeat volta 2 {
    c4 d e | f2 c4 |
  }
  \alternative {
    { a4 bf g | f2. | }
    { bf4 g e' | <f f,>2.~ | q2. | }
  }
}

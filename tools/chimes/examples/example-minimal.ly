\version "2.24.0"
\language "english"

\header {
  title = "Sandbach Example"
}

% The tune: one voice, english note names (bf = B flat).
% The 8 bells: f'' e'' d'' c'' bf' a' g' f'  (bell 1 down to bell 8).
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

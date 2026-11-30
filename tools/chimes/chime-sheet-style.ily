%% chime-sheet-style.ily -- colour / black / numbers-only at engraving time
%%
%% Loaded by chime-build together with chime-notemap.ily
%% (lilypond -dinclude-settings).  The tune's .ly is not edited.
%%
%% Style from the environment variable SANDCHIME_SHEET_STYLE:
%%   coloured  (default)  leave the sheet as written
%%   black                paint each bell note head black
%%   numbers              hide the note graphics, keep rests, bar lines,
%%                        the staff, clef, key, time and the bell numbers
%%
%% Off-bell grey crosses (style = 'cross', from color-notehead) stay grey
%% in the black style, and are hidden in the numbers style like other heads.
%%
%% The numbers style makes those grobs transparent (not white, which would
%% cut the staff lines, and not stencil ##f, which can move the layout).
%% A transparent NoteHead is not written by the notemap hook, so chime-build
%% takes the note map from the coloured run.

#(define sandchime-sheet-style
   (let ((s (getenv "SANDCHIME_SHEET_STYLE")))
     (if (and s (not (string-null? s))) s "coloured")))

%% Tower F4..F3, same MIDI as bells.bell_map.  Used only when the sheet
%% has not defined sandchime-bell-of-midi (a foreign .ly).
#(define sandchime-style-bell-midi '(65 64 62 60 58 57 55 53))

#(define (sandchime-style-hide grob)
   (ly:grob-set-property! grob 'transparent #t))

#(define (sandchime-style-hide-if-numbers grob)
   (if (string=? sandchime-sheet-style "numbers")
       (sandchime-style-hide grob)))

#(define (sandchime-style-midi-of grob)
   (let* ((cause (ly:grob-property grob 'cause))
          (pitch (and (ly:stream-event? cause)
                      (ly:event-property cause 'pitch #f))))
     (and (ly:pitch? pitch) (+ 60 (ly:pitch-semitones pitch)))))

#(define (sandchime-style-is-bell? midi)
   (if (defined? 'sandchime-bell-of-midi)
       (assv midi sandchime-bell-of-midi)
       (memv midi sandchime-style-bell-midi)))

#(define (sandchime-style-engraver context)
   (make-engraver
    (acknowledgers
     ((note-head-interface engraver grob source-engraver)
      (cond
       ((string=? sandchime-sheet-style "numbers")
        (sandchime-style-hide grob))
       ((string=? sandchime-sheet-style "black")
        ;; Paint bell heads black by pitch.  Do not run color-notehead
        ;; here: that would set style = 'cross on an off-bell head before
        ;; layout, and the box would no longer match the coloured sheet.
        (let ((m (sandchime-style-midi-of grob)))
          (if (and m (sandchime-style-is-bell? m))
              (ly:grob-set-property! grob 'color black))))))
     ((stem-interface engraver grob source-engraver)
      (sandchime-style-hide-if-numbers grob))
     ((beam-interface engraver grob source-engraver)
      (sandchime-style-hide-if-numbers grob))
     ((flag-interface engraver grob source-engraver)
      (sandchime-style-hide-if-numbers grob))
     ((accidental-interface engraver grob source-engraver)
      (sandchime-style-hide-if-numbers grob))
     ((dots-interface engraver grob source-engraver)
      (sandchime-style-hide-if-numbers grob))
     ((tie-interface engraver grob source-engraver)
      (sandchime-style-hide-if-numbers grob))
     ((slur-interface engraver grob source-engraver)
      (sandchime-style-hide-if-numbers grob))
     ((phrasing-slur-interface engraver grob source-engraver)
      (sandchime-style-hide-if-numbers grob))
     ((ledger-line-spanner-interface engraver grob source-engraver)
      (sandchime-style-hide-if-numbers grob))
     ((script-interface engraver grob source-engraver)
      (sandchime-style-hide-if-numbers grob)))))

\layout {
  \context {
    \Voice
    \consists #sandchime-style-engraver
  }
}

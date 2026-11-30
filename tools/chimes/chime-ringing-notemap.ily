%% chime-ringing-notemap.ily -- record where each ringing-sheet number lands.
%%
%% Loaded only by the generated ringing-sheet .ly (not the tune's master).
%% The PostScript grob-cause hook writes one line per LyricText (bell number,
%% chord label, or rest dash).  chime-build keeps the numbered marks, in
%% order, and places the dancing dot on them.

#(set-object-property! 'chime-ringing-index 'backend-type? integer?)
#(set-object-property! 'chime-ringing-index 'backend-doc
  "Index of this ringing-sheet bell number, matching the printed chord.")

#(define chime-ringing-columns
   '("index" "text" "page" "paper_w" "paper_h" "x1" "x2" "y1" "y2"))

#(define chime-ringing-out
   (let ((env (getenv "CHIME_NOTEMAP_OUT")))
     (if (and env (not (string-null? env)))
         env
         (string-append (ly:parser-output-name) ".notemap.tsv"))))

#(define chime-ringing-port #f)
#(define chime-ringing-seq 0)

#(define (chime-ringing-text grob)
   (let ((t (ly:grob-property grob 'text)))
     (cond
      ((string? t) t)
      ((markup? t) "")
      (else ""))))

#(define (chime-ringing-write grob offset)
   (if (grob::has-interface grob 'lyric-syllable-interface)
       (let* ((layout (ly:grob-layout grob))
              (system (ly:grob-system grob))
              (page (if (ly:grob? system)
                        (ly:grob-property system 'page-number 0)
                        0))
              (x-ext (ly:grob-extent grob grob X))
              (y-ext (ly:grob-extent grob grob Y))
              (idx (ly:grob-property grob 'chime-ringing-index #f))
              (text (chime-ringing-text grob)))
         (if (not (ly:grob? system))
             #f
             (begin
               (if (not chime-ringing-port)
                   (begin
                     (set! chime-ringing-port (open-output-file chime-ringing-out))
                     (display (string-join chime-ringing-columns "\t")
                              chime-ringing-port)
                     (newline chime-ringing-port)))
               (if (not (integer? idx))
                   (begin
                     (set! idx chime-ringing-seq)
                     (set! chime-ringing-seq (1+ chime-ringing-seq))))
               (display
                (string-join
                 (map (lambda (v) (if (string? v) v (format #f "~a" v)))
                      (list idx
                            text
                            page
                            (ly:output-def-lookup layout 'paper-width)
                            (ly:output-def-lookup layout 'paper-height)
                            (+ (car offset) (car x-ext))
                            (+ (car offset) (cdr x-ext))
                            (+ (cdr offset) (car y-ext))
                            (+ (cdr offset) (cdr y-ext))))
                 "\t")
                chime-ringing-port)
               (newline chime-ringing-port)
               (force-output chime-ringing-port))))))

#(let* ((mod (resolve-module '(lily output-ps)))
        (alist (module-ref mod 'stencil-dispatch-alist))
        (original (assq-ref alist 'grob-cause)))
   (module-set! mod 'stencil-dispatch-alist
                (assq-set! (alist-copy alist) 'grob-cause
                           (lambda (offset grob)
                             (chime-ringing-write grob offset)
                             (original offset grob)))))

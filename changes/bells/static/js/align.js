/**
 * align.js -- the Alignment page.
 * Talks to the concentrator Pico's /ws directly (its own socket, like the farm
 * page; Django is not in the path).  A row of head buttons (one per channel
 * the survey reports; inactive ones are selectable but marked) and ONE head's
 * panel at a time.  The Pico scopes ONE head at a time, so only the selected
 * head is watched (switching stops the old scope and starts the new one; an
 * inactive head is not watched at all): the rolling comparator trace (a
 * canvas, no libraries), fresh readouts and the nudge buttons.  The selected
 * head is kept in the URL hash (#head=2) and sessionStorage, so it survives
 * a reload and coming back from another tab.  Adjustments are live only: the Pico never
 * writes them to settings.json.  Protocol: sandswing docs/align-scope.md.
 *
 * Over USB (CFG.via "serial": the concentrator's USB is on this Pi, e.g.
 * link.ring_send "off", no Wi-Fi): the same commands are POSTed to Django
 * (CFG.serial.cmdUrl), which hands them to ingest_serial for the data port;
 * the Pico's readings and acks come back as MIDI CC, decoded by ingest_midi
 * into the same align / align_ack docs, and the page polls them
 * (CFG.serial.pollUrl, with the head kinds from the serial heartbeat).
 *
 * Lasers: "All lasers OFF" / "All lasers ON" above the head buttons, and a
 * "Turn laser OFF / ON" button on each head (sandswing align "lasers" /
 * "laser"; on puts back the drive the head had).  Live only, like the
 * nudges: a reboot of the concentrator lights every head again.  Which
 * lasers are off comes from the acks and the heartbeat's lasers_off.
 * The graph (one per head, under a rotating reflector too): the comparator
 * as a band along the top, and over the same last 2 s / 10 s / 1 min the
 * threshold (target and GP28 readback) and the PT level (Orange/White,
 * channel 1 only) as stepped lines on a volts scale, and the laser current
 * (when it was measured: not while strokes are in progress) on an mA scale.
 * Every frame's values are kept in the page for the longest window; the big
 * Stop button freezes the drawing and the kept history (the Pico carries on),
 * Run carries on.  Over USB a report comes about once a second while strokes
 * are in progress, so the lines are coarse then; over /ws they are finer.
 * MIDI marks (over /ws: sandswing midi_marks.py, in each frame's "mk"; over USB MIDI: ingest_midi's
 * "align_mark" docs, one per bell note, each with its age in ms when the poll is answered): each note ON and note
 * OFF the concentrator sent for the head on show is drawn on the graph, ON as
 * a lime filled triangle pointing up on a solid line, OFF as a white outlined
 * triangle pointing down on a dashed line, with a big plain key under the graph
 * and a "Last MIDI note" readout.  A mark is placed by when its frame arrived
 * minus its age (ms before the frame was made), exactly as the comparator
 * samples are, so the two line up; the marker is where the note was handed to
 * MIDI, and in the 2 s view the ms after the beam change is written beside it.
 * Marks are kept and frozen with the rest of the graph.  Each mark carries its note name
 * (CFG.notes, from Django's bell_map: F4 = bell 1 ... F3 = bell 8) written in that bell's colour, with a
 * halo of the opposite lightness so every colour can be read; it is part of the canvas, so it is in
 * the saved picture too.  Over USB a report or a mark is placed by Date.now() minus its rx_age_ms.
 * Save readings and graph (needs CFG.heads, from Django): the card says which physical head
 * the Head records put in this channel ("Head 7 (from records)"; "No head recorded in channel 1"
 * with a link when none; a plain message when two claim it).  ONE big button posts what the card
 * shows (drive %, laser mA, threshold; PT lit = lowest PT in the graph window, dark = highest)
 * and a PNG of the graph with a title and its key to Django (/heads/capture/, with the CSRF
 * token): a HeadReading and a HeadImage on that head.  Works the same over /ws or USB, running or stopped.
 * Bench override (sandswing "bench"): the big button "Ignore tower (bench)" /
 * "Listen to tower" under a rotating reflector, which always reads live and so
 * would refuse every adjustment.  While the Pico holds the lease it is in
 * every frame and ack as "bench"; the pill "BENCH: tower ignored" and the
 * adjust buttons follow that, not the click.  It ends with the button, or by
 * itself a few seconds after this page is left (the scope keep-alive stops).
 * Bench only: the laser current is then measured during strokes.
 * Plain ES5 for Luakit/WebKit on a Pi 3.
 */
(function () {
  "use strict";

  var SCHEMA = "sand.panel/v1";
  var ACTIVE = ["head_new", "head_old", "head_laser"];
  var NO_THRESHOLD = ["head_old", "head_laser"];
  var LASER_TEST = ["head_laser"];  // laser side only: laser current and drive, nothing else
  var LASER_TEST_HINT = "Laser test: this head has only its laser side built. " +
    "Laser current and drive (\u2212 / +) work here; it gives no strokes.";
  var HELLO_MS = 5000;           // a plain frame so the Pico knows we are alive
  var SILENT_MS = 20000;         // heartbeats heard, then nothing: dead link
  var CONNECT_MS = 5000;         // an address that never opens: try the next
  var DRAW_MS = 100;             // trace redraw (10 per second)
  // the graph's time windows (plain words on the buttons) and what is kept
  var GRAPH_WINDOWS = [[2000, "2 s"], [10000, "10 s"], [60000, "1 min"]];
  var GRAPH_MS = 10000;          // shown at first (CFG.graphMs)
  var HIST_KEEP_MS = 65000;      // the longest window, and a little over
  var HIST_MAX = 600;            // frames kept at most (a frame every 200 ms for 65 s is 325)
  var EDGES_MAX = 3000;          // comparator changes kept at most
  var MARKS_MAX = 400;           // MIDI marks kept at most (a head gives a few a second at most)
  // the order in one frame's "mk" record (sandswing midi_marks.MK_*)
  var MK_AGE = 0, MK_ON = 1, MK_NOTE = 2, MK_VEL = 3, MK_LAG = 4, MK_WENT = 5;
  var MARK_ON_COLOUR = "#b6ff3d";    // note ON: lime, filled triangle up, solid line
  var MARK_OFF_COLOUR = "#f2f2f2";   // note OFF: white, outlined triangle down, dashed line
  var MARK_HALF = 8;             // half the width of a marker triangle, px (big, plain)
  var MARK_LINE_DASH = [5, 4];
  var MARK_UNSENT_ALPHA = 0.45;  // a note no MIDI port took is drawn faint
  var MARK_TEXT_MAX_MS = 2000;   // the ms-after-the-beam-change text only in the 2 s view
  var MARK_ON_KEY = "\u25B2 MIDI note ON";
  var MARK_OFF_KEY = "\u25BD MIDI note OFF";
  var MARK_OLD_TEXT = "MIDI marks: this Pico has no marks yet (needs the newer sandswing)";
  var MARK_LINK_TEXT = "MIDI marks: this link has none (they come with USB MIDI or the Wi-Fi link)";
  var MARK_TYPE = "align_mark";      // events.constants.HEADS_MARK_TYPE: one bell note from ingest_midi
  var AGE_KEY = "rx_age_ms";         // events.constants.HEADS_AGE_KEY
  var VIA_MIDI = "midi";             // a frame or mark that came by USB MIDI
  var MARK_NAME_FONT = "bold 13px system-ui, sans-serif";
  var MARK_NAME_GAP = 3;         // px between a triangle and its note name
  var MARK_NAME_DROP = 8;        // the name's baseline, px below the triangle's centre
  var MARK_NAME_HALO = 3;        // px: the outline that keeps a dark or a light colour readable
  var MARK_HALO_LIGHT = "#f6ecd2", MARK_HALO_DARK = "#17130c";
  var MARK_DARK_LUMA = 110;      // a bell colour darker than this (0-255) gets the light halo
  var LUMA_R = 0.299, LUMA_G = 0.587, LUMA_B = 0.114;
  var HEX_RADIX = 16, HEX_DIGITS = 2, RGB_MAX = 255;
  var HOLD_MAX_MS = 5000;        // a value is held on the graph this long; then the line ends (no data)
  var VOLT_MIN_SPAN = 0.4;       // the volts scale is never narrower than this
  var MA_STEP = 5;               // the mA scale tops out at a whole multiple of this
  var MA_MIN_TOP = 5;
  var GRID_EVERY_MS = { 2000: 500, 10000: 2000, 60000: 10000 };
  var MARGIN_L = 54, MARGIN_R = 50, MARGIN_B = 16, MARGIN_T = 4;
  var PRESS_LOCK_MS = 260;       // the Pico takes one step per head per 200 ms
  var VREF = 3.3;
  var STORE_KEY = "sandheadsHead";   // sessionStorage; the URL hash is #head=N
  var MAX_HEADS = 16;
  // an on / off just acked wins over a heartbeat older than this (the
  // serial heartbeat comes every 10 s; sandswing serial_status.SERIAL_PERIOD_S)
  var LASER_HB_GRACE_MS = 15000;
  var BENCH_PILL = "BENCH: tower ignored";
  var BENCH_ON_WORD = "Ignore tower (bench)";
  var BENCH_OFF_WORD = "Listen to tower";
  var BENCH_HELD_HINT = "The tower is being ignored: adjusting and measuring go on while strokes " +
    "are in progress. For the bench only. It ends with \u201c" + BENCH_OFF_WORD + "\u201d or when this page is left.";
  var BENCH_ACK_MS = 5000;       // a "bad" ack this soon after the bench press is about it
  var BENCH_TOWER_TEXT = "strokes in progress (tower ignored: bench)";
  var ALL_ACK_MS = 5000;         // a refusal this soon after an all on / off press is about it
  var OFF_WORD = "OFF";
  var BIG_STEP_LABEL = "10 %";   // sandswing tune.LASER_BIG_STEP_PCT / THR_BIG_STEP_PCT (align "drive10" / "thr10")

  /* "Save readings and graph": the head recorded in this channel (Django, /heads/), one reading
     and one picture of the graph saved against it.  Needs CFG.heads (channelUrl, captureUrl, recordsUrl). */
  var CAP_RECHECK_MS = 15000;    // ask the records again which head is in the channel
  var CAP_LABEL = "Save readings and graph";
  var CAP_PNG = "image/png";
  var CAP_CAPTION_MAX = 200;     // heads/constants.py IMAGE_CAPTION_MAX_LEN
  var CAP_BG = "#17130c", CAP_TEXT = "#f1e3c2";
  var CAP_FONT = "12px system-ui, sans-serif", CAP_FONT_BIG = "bold 15px system-ui, sans-serif";
  var CAP_PAD = 8, CAP_HEAD_H = 46, CAP_ROW_H = 20, CAP_GAP = 18, CAP_SWATCH_W = 18, CAP_TRI = 6;
  var CAP_PT_DP = 2, CAP_MA_DP = 1, CAP_DRIVE_DP = 1;   // as the page shows them
  var CAP_NUMBER_WORDS = { 2: "Two", 3: "Three", 4: "Four" };
  var KEY_COLOURS = { thr: "#ff9f43", rb: "#fff0c8", pt: "#5cc8ff", ma: "#ff8bd0",
                      high: "#6fdc7f", low: "#b48cff" };    // the graph's line colours (css .graphkey)

  var CFG = { wsUrls: [], keepAliveMs: 2000, via: "ws" };
  var S = {
    sock: null, urlIx: 0, rd: window.ReconnectDelay.create(), connectTimer: null, keepTimer: null,
    helloAt: 0, lastRx: 0, heardHb: 0,
    kinds: [], tower: "", gotInfo: false, ptCh: 0,
    sel: 0,                      // the head on show (1-based), active or not
    want: 0,                     // the head being watched: sel when it is active, else none
    shown: 0, cards: {},
    off: {}, offAt: {},          // ch -> laser switched off; when an ack last said so
    allMsg: null, allState: null, allAt: 0, graphMs: GRAPH_MS,
    bench: false,                // the Pico's bench lease, as it last reported it
    benchBtn: null, benchMsg: null, benchAt: 0,
    after: 0, midiAfter: 0, pollTimer: null, polling: false, serialUp: false
  };

  function $(id) { return document.getElementById(id); }

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }

  function inList(v, list) {
    for (var i = 0; i < list.length; i++) if (list[i] === v) return true;
    return false;
  }

  /* a note's bell, name and colour (CFG.notes: Django's bell_map); unknown notes are the number, in the ON / OFF colour */
  function noteInfo(note) {
    var n = (CFG.notes || {})[String(note)];
    return n && n.name ? n : null;
  }

  function noteName(note) { var n = noteInfo(note); return n ? n.name : String(note); }

  function lumaOf(hex) {            // "#rrggbb" -> 0..255
    var c = /^#([0-9a-f]{6})$/i.exec(hex || "");
    if (!c) return RGB_MAX;
    var v = parseInt(c[1], HEX_RADIX), step = HEX_DIGITS * 4;
    return LUMA_R * ((v >> (2 * step)) & RGB_MAX) + LUMA_G * ((v >> step) & RGB_MAX) + LUMA_B * (v & RGB_MAX);
  }

  function pct(v) { return v === null || v === undefined ? "—" : (v * 100 / 65535).toFixed(1) + " %"; }
  function volts(v) { return v === null || v === undefined ? "" : (v * VREF / 65535).toFixed(2) + " V"; }
  function duty2v(v) { return v === null || v === undefined ? null : v * VREF / 65535; }
  function isNum(v) { return typeof v === "number" && isFinite(v); }

  /* ---- decoding ---------------------------------------------------------- */

  /* hex string, oldest sample first, MSB first -> runs [from, to, bit] */
  function decodeRuns(hex, n) {
    var runs = [];
    var from = 0, cur = -1;
    for (var j = 0; j < n; j++) {
      var byte = parseInt(hex.substr((j >> 3) * 2, 2), 16) || 0;
      var bit = (byte >> (7 - (j & 7))) & 1;
      if (j === 0) {
        cur = bit;
      } else if (bit !== cur) {
        runs.push([from, j - 1, cur]);
        from = j;
        cur = bit;
      }
    }
    if (n > 0) runs.push([from, n - 1, cur]);
    return runs;
  }

  /* ---- heads: a selector and ONE panel ------------------------------------ */

  function kindOf(ch) { return S.kinds[ch - 1] || ""; }

  function isActive(ch) { return inList(kindOf(ch), ACTIVE); }

  /* ChannelMap channel -> bell, PhysicalHead on that bell (events.ptsample.declared) */
  function mapLabel(ch) {
    var m = (CFG.mapping || {})[String(ch)] || {};
    var text = "Ch " + ch;
    if (m.head !== null && m.head !== undefined) {
      return text + " · Head " + m.head + (m.bell !== null && m.bell !== undefined ? " · Bell " + m.bell : "");
    }
    text += " · no head";
    if (m.bell !== null && m.bell !== undefined) text += " · Bell " + m.bell;
    return text;
  }
  function kindWord(kind) {
    if (kind === "head_new") return "new head";
    if (kind === "head_old") return "old head";
    if (kind === "head_laser") return "laser test";
    if (kind === "trigger") return "trigger plug";
    if (kind === "loopback") return "loopback plug";
    if (kind === "no_board" || kind === "unknown" || kind === "") return "nothing found";
    return kind;                                   // empty, fault
  }

  function kindShort(kind) {
    if (kind === "head_new") return "new";
    if (kind === "head_old") return "old";
    if (kind === "head_laser") return "laser";
    if (kind === "no_board" || kind === "unknown" || kind === "") return "?";
    return kind;
  }

  function firstActive() {
    for (var i = 1; i <= S.kinds.length; i++) if (isActive(i)) return i;
    return 0;
  }

  function readout(label) {
    var d = el("div");
    d.appendChild(el("span", "lab", label));
    var v = el("span", "val", "—");
    var s = el("span", "sub", "");
    d.appendChild(v);
    d.appendChild(s);
    return { box: d, val: v, sub: s };
  }

  function pair(card, key, name, bigKey) {
    var box = el("div", "pair");
    box.appendChild(el("span", "name", name));
    var dn = el("button", "nudge", "−");
    var up = el("button", "nudge", "+");
    var p = { box: box, dn: dn, up: up, bigDn: null, bigUp: null };
    dn.type = up.type = "button";
    dn.title = name + " down";
    up.title = name + " up";
    dn.addEventListener("click", function () { nudge(card, key, -1, dn, up); });
    up.addEventListener("click", function () { nudge(card, key, 1, dn, up); });
    if (bigKey) {                                 // −10 %  −  +  +10 %
      p.bigDn = el("button", "nudge big", "−" + BIG_STEP_LABEL);
      p.bigUp = el("button", "nudge big", "+" + BIG_STEP_LABEL);
      p.bigDn.type = p.bigUp.type = "button";
      p.bigDn.title = name + " down to the next 10 %";
      p.bigUp.title = name + " up to the next 10 %";
      p.bigDn.addEventListener("click", function () { nudge(card, bigKey, -1); });
      p.bigUp.addEventListener("click", function () { nudge(card, bigKey, 1); });
      box.appendChild(p.bigDn);
    }
    box.appendChild(dn);
    box.appendChild(up);
    if (bigKey) box.appendChild(p.bigUp);
    return p;
  }

  function makeCard(ch) {
    var card = { ch: ch, thr: null, drv: null, locked: false };
    resetGraph(card);
    card.frozen = false;
    card.frozenAt = 0;
    var root = el("section", "card off");
    root.setAttribute("data-ch", String(ch));
    var h = el("h2");
    h.appendChild(el("span", "", mapLabel(ch)));
    card.kindEl = el("span", "kind", "");
    h.appendChild(card.kindEl);
    card.stateEl = el("span", "state", "");
    h.appendChild(card.stateEl);
    root.appendChild(h);

    var body = el("div", "body");
    var left = el("div", "left");
    // Stop / Run, the time window, the graph, and what each line is
    var bar = el("div", "graphbar ptside");
    card.stopB = el("button", "graphbtn running", "Stop");
    card.stopB.type = "button";
    card.stopB.title = "Freeze the graph so you can look at it (the head carries on)";
    card.stopB.addEventListener("click", function () { toggleFreeze(card); });
    bar.appendChild(card.stopB);
    card.freezeNote = el("span", "freezenote", "");
    bar.appendChild(card.freezeNote);
    var wins = el("span", "graphwins");
    wins.appendChild(el("span", "winlab", "Show the last"));
    card.winB = [];
    for (var w = 0; w < GRAPH_WINDOWS.length; w++) {
      (function (ms, word) {
        var wb = el("button", "winbtn", word);
        wb.type = "button";
        wb.addEventListener("click", function () { setGraphMs(ms); });
        wb._ms = ms;
        wins.appendChild(wb);
        card.winB.push(wb);
      })(GRAPH_WINDOWS[w][0], GRAPH_WINDOWS[w][1]);
    }
    bar.appendChild(wins);
    left.appendChild(bar);
    card.canvas = el("canvas", "scope ptside");
    card.canvas.setAttribute("aria-label", "comparator, threshold, PT level, laser current and MIDI notes over time");
    left.appendChild(card.canvas);
    var key = el("div", "graphkey ptside");
    card.keyThr = el("span", "key key-thr", "Threshold wanted");
    card.keyRb = el("span", "key key-rb", "Threshold read back");
    card.keyPt = el("span", "key key-pt", "PT level (Orange/White)");
    card.keyMa = el("span", "key key-ma", "Laser current (when measured)");
    card.keyOn = el("span", "key key-mk-on", MARK_ON_KEY);
    card.keyOff = el("span", "key key-mk-off", MARK_OFF_KEY);
    card.keyMk = el("span", "key key-mk-note", "");
    key.appendChild(card.keyThr);
    key.appendChild(card.keyRb);
    key.appendChild(card.keyPt);
    key.appendChild(card.keyMa);
    key.appendChild(card.keyOn);
    key.appendChild(card.keyOff);
    key.appendChild(card.keyMk);
    left.appendChild(key);
    if (CFG.heads) {                              // which head is here, and the Save readings and graph button
      card.cap = makeCapture(card);
      left.appendChild(card.cap.box);
    }
    refreshGraphBar(card);
    card.hint = el("div", "hint", "");
    left.appendChild(card.hint);
    card.msg = el("div", "msg", "");
    left.appendChild(card.msg);
    body.appendChild(left);

    var right = el("div", "right");
    var r = el("div", "readouts");
    card.ma = readout("Laser current (average)");
    card.rb = readout("Threshold readback");
    card.thrR = readout("Threshold duty");
    card.drvR = readout("Laser drive duty");
    card.pt = readout("PT level (Orange/White)");
    card.midiR = readout("Last MIDI note");
    card.rb.box.className = card.thrR.box.className = card.pt.box.className = "ptside";
    card.midiR.box.className = "ptside";
    r.appendChild(card.ma.box);
    r.appendChild(card.rb.box);
    r.appendChild(card.thrR.box);
    r.appendChild(card.drvR.box);
    r.appendChild(card.pt.box);
    r.appendChild(card.midiR.box);
    right.appendChild(r);

    var n = el("div", "nudges");
    card.thrB = pair(card, "thr", "Threshold", "thr10");
    card.midB = el("button", "nudge mid", "mid");
    card.midB.type = "button";
    card.midB.title = "Threshold to mid-range (32768 with the default limits)";
    card.midB.addEventListener("click", function () { nudge(card, "thr_mid", true); });
    card.thrB.box.appendChild(card.midB);
    card.thrB.box.className += " ptside";
    card.drvB = pair(card, "drive", "Laser drive", "drive10");
    // this head's laser off / back on (on: the drive it had)
    card.laserB = el("button", "laserbtn turn-off", "Turn laser " + OFF_WORD);
    card.laserB.type = "button";
    card.laserB.addEventListener("click", function () { laserPress(card); });
    n.appendChild(card.thrB.box);
    n.appendChild(card.drvB.box);
    n.appendChild(card.laserB);
    right.appendChild(n);
    body.appendChild(right);
    root.appendChild(body);
    card.root = root;
    return card;
  }

  function cardFor(ch) {
    if (!S.cards[ch]) S.cards[ch] = makeCard(ch);
    return S.cards[ch];
  }

  /* the row of head buttons: one per channel the survey reports */
  function renderTabs() {
    var bar = $("align-heads");
    if (!bar) return;
    bar.innerHTML = "";
    for (var ch = 1; ch <= S.kinds.length; ch++) {
      (function (ch) {
        var act = isActive(ch);
        var b = el("button", "headtab " + (act ? "act" : "inact") + (ch === S.sel ? " sel" : ""));
        b.type = "button";
        b.setAttribute("data-ch", String(ch));
        b.setAttribute("role", "tab");
        b.setAttribute("aria-selected", ch === S.sel ? "true" : "false");
        b.title = mapLabel(ch) + ": " + kindWord(kindOf(ch)) + (act ? "" : " (not active)");
        b.appendChild(el("span", "dot", ""));
        b.appendChild(el("span", "num", mapLabel(ch)));
        b.appendChild(el("span", "kw", kindShort(kindOf(ch))));
        if (act && S.off[ch]) {
          b.className += " laseroff";
          b.title += ": laser off";
          b.appendChild(el("span", "offw", OFF_WORD));
        }
        b.addEventListener("click", function () { select(ch, true); });
        bar.appendChild(b);
      })(ch);
    }
    showOffState();
  }

  /* the one panel on show */
  function renderPanel() {
    var main = $("align-main");
    if (!main) return;
    main.innerHTML = "";
    S.shown = 0;
    if (!S.kinds.length || !S.sel) {
      var p = el("p", "", S.gotInfo ? "No heads reported by this concentrator yet." : "Asking the concentrator which heads are fitted…");
      p.id = "align-wait";
      main.appendChild(p);
      return;
    }
    var card = cardFor(S.sel);
    main.appendChild(card.root);
    S.shown = S.sel;
    refreshCard(card);
    capLookup(card);                              // which head the records put in this channel
  }

  function refreshCard(card) {
    var kind = kindOf(card.ch);
    var active = inList(kind, ACTIVE);
    var watching = S.want === card.ch;
    card.kindEl.textContent = kindWord(kind);
    var laserTest = inList(kind, LASER_TEST);
    var dark = active && !!S.off[card.ch];
    card.root.className = "card" + (watching ? " watching" : " off") + (active ? "" : " inactive") +
      (laserTest ? " lasertest" : "") + (dark ? " laseroff" : "");
    card.stateEl.textContent = !active ? "not active" : (watching ? "watching" : "not watching");
    card.hint.textContent = laserTest ? LASER_TEST_HINT : active ? "" :
      "Nothing to watch or adjust: this channel is " + kindWord(kind) + ". Pick a head marked with a green dot.";
    var quiet = S.tower === "inactive" || S.bench;   // the bench lease lifts the tower's refusal
    var noThr = inList(kind, NO_THRESHOLD);
    var busy = card.locked || !quiet || !active;
    card.thrB.dn.disabled = card.thrB.up.disabled = card.midB.disabled = busy || noThr;
    card.thrB.bigDn.disabled = card.thrB.bigUp.disabled = busy || noThr;
    // a laser that is off takes no drive change (the Pico says "laser is off")
    card.drvB.dn.disabled = card.drvB.up.disabled = busy || dark;
    card.drvB.bigDn.disabled = card.drvB.bigUp.disabled = busy || dark;
    // off always goes through; on waits for a quiet tower on the Pico, which says so
    card.laserB.disabled = card.locked || !active;
    card.laserB.textContent = "Turn laser " + (dark ? "ON" : OFF_WORD);
    card.laserB.className = "laserbtn " + (dark ? "turn-on" : "turn-off");
    refreshCapture(card);
    card.thrB.box.title = noThr ? "old heads have no threshold" : "";
    card.thrR.val.textContent = noThr ? "n/a" : (active ? pct(card.thr) : "—");
    card.thrR.sub.textContent = card.thr === null || noThr || !active ? "" : String(card.thr);
    card.drvR.val.textContent = !active ? "—" : (dark ? OFF_WORD : pct(card.drv));
    card.drvR.sub.textContent = card.drv === null || !active || dark ? "" : String(card.drv);
  }

  function refreshAll() {
    for (var k in S.cards) if (S.cards.hasOwnProperty(k)) refreshCard(S.cards[k]);
  }

  /* ---- which head, and keeping it across reloads -------------------------- */

  function parseHash(h) {
    var m = /(?:^#|[#&])head=(\d+)/.exec(h || "");
    return m ? parseInt(m[1], 10) : 0;
  }

  function storedHead() {
    var n = 0;
    try { n = parseHash(window.location.hash); } catch (e) {}
    if (!n) {
      try { n = parseInt(window.sessionStorage.getItem(STORE_KEY), 10) || 0; } catch (e) {}
    }
    return n > 0 && n <= MAX_HEADS ? n : 0;
  }

  function storeHead(ch) {
    try { window.sessionStorage.setItem(STORE_KEY, String(ch)); } catch (e) {}
    try {
      if (window.history && window.history.replaceState) window.history.replaceState(null, "", "#head=" + ch);
      else window.location.hash = "head=" + ch;
    } catch (e) {}
  }

  function validHead(ch) {
    return ch >= 1 && (S.kinds.length ? ch <= S.kinds.length : ch <= MAX_HEADS);
  }

  /* the head to show: the stored one if the survey has it, else the first active head */
  function select(ch, user) {
    if (!validHead(ch)) return;
    S.sel = ch;
    if (user) storeHead(ch);
    renderTabs();
    if (S.shown !== ch) renderPanel();
    sync();
  }

  /* watch the selected head (if it is active) and nothing else: stop the old
     one, start the new one */
  function sync() {
    var want = S.sel && isActive(S.sel) ? S.sel : 0;
    if (want !== S.want) {
      var old = S.want;
      S.want = want;
      if (old) send({ cmd: "align", ch: old, scope: false });
      if (!want && S.bench) send({ cmd: "align", bench: false });   // nothing watched: no keep-alive for the lease
      if (want) {
        var c = cardFor(want);
        resetGraph(c);                           // a new watch: a new graph, running
        c.frozen = false;
        refreshGraphBar(c);
        send({ cmd: "align", ch: want, scope: true });
      }
    }
    refreshAll();
  }

  function kindsChanged() {
    S.gotInfo = true;
    if (!S.sel || !validHead(S.sel)) S.sel = firstActive() || (S.kinds.length ? 1 : 0);
    renderTabs();
    if (S.shown !== S.sel || !S.sel) renderPanel();
    sync();
  }

  function setMsg(card, text, refused) {
    card.msg.textContent = text;
    card.msg.className = "msg" + (refused ? " refused" : "");
  }

  function setTower(t) {
    if (!t) return;
    S.tower = t;
    var pill = $("align-tower");
    if (!pill) return;
    if (t === "inactive") {
      pill.className = "pill pill-ok";
      pill.textContent = "tower quiet";
    } else if (S.bench) {
      pill.className = "pill pill-busy";
      pill.textContent = BENCH_TOWER_TEXT;
    } else {
      pill.className = "pill pill-busy";
      pill.textContent = "strokes in progress: adjusting paused";
    }
  }

  /* the lease as the Pico reports it (frames, acks, info); anything else
     (no link, page hidden) means we do not know: not shown as held */
  function setBench(v) {
    v = !!v;
    var changed = S.bench !== v;
    S.bench = v;
    var pill = $("align-benchpill");
    if (pill) {
      pill.className = v ? "pill pill-bench" : "pill";
      pill.textContent = v ? BENCH_PILL : "";
    }
    if (S.benchBtn) {
      S.benchBtn.textContent = v ? BENCH_OFF_WORD : BENCH_ON_WORD;
      S.benchBtn.className = "benchbtn " + (v ? "bench-off" : "bench-on");
    }
    if (S.benchMsg && changed) {
      S.benchMsg.textContent = v ? BENCH_HELD_HINT : "";
      S.benchMsg.className = "benchmsg";
    }
    if (changed) {
      setTower(S.tower);                         // its pill says whether the strokes are being ignored
      refreshAll();
    }
  }

  function takeBench(b) {
    if (typeof b.bench === "boolean") setBench(b.bench);
  }

  function setLink(cls, text) {
    if (cls !== "pill-ok") setBench(false);
    var p = $("align-link");
    if (!p) return;
    p.className = "pill " + cls;
    p.textContent = text;
  }

  /* ---- talking to the Pico ------------------------------------------------ */

  function csrfToken() {
    var m = /(?:^|; )csrftoken=([^;]*)/.exec(document.cookie || "");
    return m ? decodeURIComponent(m[1]) : "";
  }

  /* USB: one command to Django -> ingest_serial -> the Pico's data port */
  function post(obj) {
    var sc = CFG.serial || {};
    if (!sc.cmdUrl || !S.serialUp) return false;
    try {
      var x = new window.XMLHttpRequest();
      x.open("POST", sc.cmdUrl, true);
      x.setRequestHeader("Content-Type", "application/json");
      x.setRequestHeader("X-CSRFToken", csrfToken());
      x.onload = function () {
        if (x.status !== 200) setLink("pill-busy", "USB: command not sent (" + x.status + ")");
      };
      x.send(JSON.stringify(obj));
    } catch (e) { return false; }
    return true;
  }

  function send(obj) {
    if (CFG.via === "serial") return post(obj);
    var sock = S.sock;
    if (!sock || sock.readyState !== 1) return false;
    try { sock.send(JSON.stringify(obj)); } catch (e) { return false; }
    return true;
  }

  function nudge(card, key, dir, dn, up) {
    var cmd = { cmd: "align", ch: card.ch };
    cmd[key] = dir;
    if (!send(cmd)) {
      setMsg(card, "Not connected to the concentrator.", true);
      return;
    }
    card.locked = true;
    refreshCard(card);
    setTimeout(function () { card.locked = false; refreshCard(card); }, PRESS_LOCK_MS);
  }

  /* ---- lasers off / on ----------------------------------------------------- */

  function setOff(ch, v) {
    S.off[ch] = !!v;
    S.offAt[ch] = Date.now();
  }

  /* the Pico's list of switched-off lasers (heartbeat / align_info); absent:
     older firmware, nothing known.  A channel acked lately keeps its ack. */
  function takeOffList(list) {
    if (!list || typeof list.length !== "number") return;
    var now = Date.now(), changed = false;
    for (var ch = 1; ch <= MAX_HEADS; ch++) {
      if (now - (S.offAt[ch] || 0) < LASER_HB_GRACE_MS) continue;
      var v = inList(ch, list);
      if (!!S.off[ch] !== v) { S.off[ch] = v; changed = true; }
    }
    if (changed) { renderTabs(); refreshAll(); }
  }

  function showOffState() {
    if (!S.allState) return;
    var offs = [];
    for (var ch = 1; ch <= S.kinds.length; ch++) if (S.off[ch] && isActive(ch)) offs.push(ch);
    S.allState.textContent = offs.length ? "Laser off on head " + offs.join(", ") : "";
  }

  function allMsg(text, refused) {
    if (!S.allMsg) return;
    S.allMsg.textContent = text;
    S.allMsg.className = "allmsg" + (refused ? " refused" : "");
  }

  function allPress(on) {
    if (!send({ cmd: "align", lasers: on })) {
      allMsg("Not connected to the concentrator.", true);
      return;
    }
    S.allAt = Date.now();
    allMsg(on ? "Turning every laser on…" : "Turning every laser off…", false);
  }

  function laserPress(card) {
    var on = !!S.off[card.ch];                   // off now: this press turns it on
    if (!send({ cmd: "align", ch: card.ch, laser: on })) {
      setMsg(card, "Not connected to the concentrator.", true);
      return;
    }
    setMsg(card, on ? "Turning the laser on…" : "Turning the laser off…", false);
    card.locked = true;
    refreshCard(card);
    setTimeout(function () { card.locked = false; refreshCard(card); }, PRESS_LOCK_MS);
  }

  /* the two big buttons above the head buttons (#align-lasers) */
  function makeLasersBar() {
    var bar = $("align-lasers");
    if (!bar) return;
    bar.innerHTML = "";
    var off = el("button", "allbtn all-off", "All lasers " + OFF_WORD);
    var on = el("button", "allbtn all-on", "All lasers ON");
    off.type = on.type = "button";
    off.title = "Every laser off now (live, not saved: a reboot turns them on)";
    on.title = "Every laser that was switched off back on, each at the drive it had";
    off.addEventListener("click", function () { allPress(false); });
    on.addEventListener("click", function () { allPress(true); });
    S.allState = el("span", "allstate", "");
    S.allMsg = el("span", "allmsg", "");
    bar.appendChild(off);
    bar.appendChild(on);
    bar.appendChild(S.allState);
    bar.appendChild(S.allMsg);
  }

  function onLasersAck(b) {
    var allOff = b.what === "lasers_off";
    if (b.ok) {
      for (var ch = 1; ch <= S.kinds.length; ch++) setOff(ch, allOff);
      allMsg(allOff ? "Every laser is off (live, not saved: a reboot turns them on)." :
             "Every laser is back on, each at the drive it had.", false);
    } else {
      allMsg("Not changed: " + b.why, true);
    }
    renderTabs();
    refreshAll();
  }

  function onLaserAck(card, b) {
    if (b.ok) {
      setOff(card.ch, b.what === "laser_off");
      setMsg(card, b.what === "laser_off" ? "Laser off (live, not saved)." :
             "Laser on at " + pct(b.drv) + " (live, not saved).", false);
    } else {
      setMsg(card, "Not changed: " + b.why, true);
    }
    renderTabs();
    refreshCard(card);
  }

  /* the button above the head buttons (#align-bench): one big toggle */
  function makeBenchBar() {
    var bar = $("align-bench");
    if (!bar) return;
    bar.innerHTML = "";
    var b = el("button", "benchbtn bench-on", BENCH_ON_WORD);
    b.type = "button";
    b.title = "Bench only: adjust and measure even though the tower reads live (a rotating reflector)";
    b.addEventListener("click", benchPress);
    S.benchBtn = b;
    S.benchMsg = el("span", "benchmsg", "");
    bar.appendChild(b);
    bar.appendChild(S.benchMsg);
  }

  function benchMsg(text, refused) {
    if (!S.benchMsg) return;
    S.benchMsg.textContent = text;
    S.benchMsg.className = "benchmsg" + (refused ? " refused" : "");
  }

  function benchPress() {
    // a lease needs a head being watched (it rides on that keep-alive); giving it back always works
    if (!S.bench && !S.want) {
      benchMsg("Pick a head marked with a green dot first: the lease goes with the watching.", true);
      return;
    }
    if (!send({ cmd: "align", bench: !S.bench })) {
      benchMsg("Not connected to the concentrator.", true);
      return;
    }
    S.benchAt = Date.now();
    benchMsg(S.bench ? "Listening to the tower again…" : "Asking the concentrator to ignore the tower…", false);
  }

  function onBenchAck(b) {
    if (b.ok) {
      setBench(b.bench);
      benchMsg(b.bench ? BENCH_HELD_HINT : "Listening to the tower again.", false);
    } else {
      benchMsg("Not changed: " + (b.why || "refused"), true);
    }
  }

  function keepAlive() {
    var now = Date.now();
    if (S.want) {
      send({ cmd: "align", ch: S.want, scope: true });
    }
    if (CFG.via === "serial") return;            // no socket: nothing else to keep
    if (now - S.helloAt >= HELLO_MS) {
      S.helloAt = now;
      send({ schema: "sand.hello/v1", type: "heartbeat", src: "sandbells-align" });
    }
    if (S.heardHb && now - S.lastRx > SILENT_MS && S.sock) {
      try { S.sock.close(); } catch (e) {}
    }
  }

  function ageOf(b) { return isNum(b[AGE_KEY]) && b[AGE_KEY] > 0 ? b[AGE_KEY] : 0; }

  /* One bell note from ingest_midi (USB MIDI): a mark on the graph of the head on show, at the
     time it happened.  The Pi worked out its age when it answered the poll, so Date.now() minus
     that is the same axis the comparator is on. */
  function onMark(m) {
    var b = m.body || {};
    var card = S.cards[b.ch];
    if (!card || b.ch !== S.want || !isNum(b.note)) return;
    var mk = { t: Date.now() - ageOf(b), on: b.on === true, note: b.note, vel: b.vel, lag: 0, went: true, usb: true };
    if (!card.frozen) {                         // Stop: nothing new is kept
      var i = card.marks.length;
      while (i > 0 && card.marks[i - 1].t > mk.t) i--;      // notes can arrive out of order (an ON waits for its stamp)
      card.marks.splice(i, 0, mk);
      trimMarks(card, Date.now() - HIST_KEEP_MS);
    }
    card.midiR.val.textContent = (mk.on ? "ON " : "OFF ") + noteName(mk.note);
    var info = noteInfo(mk.note);
    card.midiR.sub.textContent = "USB MIDI" + (info ? ", bell " + info.bell : "");
  }

  function onFrame(m) {
    var b = m.body || {};
    var card = S.cards[b.ch];
    setTower(b.tower);
    takeBench(b);
    if (!card || b.ch !== S.want) return;       // a late frame of a head we stopped watching
    var rx = Date.now();
    if (b.via === VIA_MIDI) rx = Math.max(card.cmpRx || 0, rx - ageOf(b));   // a USB report: when it was made, not when polled
    if (!card.frozen) recordFrame(card, b, rx);   // Stop: nothing new is kept
    refreshKey(card, b);
    card.thr = b.thr === undefined ? null : b.thr;
    card.drv = b.drv === undefined ? null : b.drv;
    card.last = { ma: isNum(b.ma) ? b.ma : null, maOld: !!b.busy, pt: isNum(b.pt) ? b.pt : null };   // for Save readings and graph
    card.ma.val.textContent = b.ma === null || b.ma === undefined ? "—" : b.ma.toFixed(1) + " mA";
    // the current while the laser is on (average / drive duty): compare with the survey
    card.ma.sub.textContent = (b.ma_on === null || b.ma_on === undefined ? "" :
      "while on " + b.ma_on.toFixed(1) + " mA") +
      (b.busy && isNum(b.ma) ? (b.ma_on === null || b.ma_on === undefined ? "" : " · ") +
        "last reading (strokes in progress)" : "");
    card.rb.val.textContent = b.rb === null || b.rb === undefined ? "—" : String(b.rb);
    card.rb.sub.textContent = volts(b.rb);
    showPt(card, b);
    showMidi(card, b);
    // only the laser current is old while strokes are in progress (no mux then);
    // the threshold readback and the PT level are read live
    card.ma.val.className = "val" + (b.busy ? " stale" : "");
    card.rb.val.className = card.pt.val.className = "val";
    refreshCard(card);
  }

  /* the raw PT level (sandswing pt_level.py: GP27, one channel only).  null:
     no wire on this channel; absent: firmware without it.  A head without
     the Orange/White wire leaves the pin floating, which the Pico cannot
     tell, so the reading is labelled, never trusted blindly. */
  function showPt(card, b) {
    if (!("pt" in b)) {
      card.pt.val.textContent = "—";
      card.pt.sub.textContent = "";
    } else if (b.pt === null) {
      card.pt.val.textContent = "not wired";
      card.pt.sub.textContent = "PT level (Orange/White)";
    } else {
      card.pt.val.textContent = b.pt.toFixed(2) + " V";
      card.pt.sub.textContent = (b.pt_span === null || b.pt_span === undefined ? "" :
        "spread " + b.pt_span.toFixed(2) + " V · ") + "real only with the Orange/White wire";
    }
  }

  function onAck(m) {
    var b = m.body || {};
    var card = S.cards[b.ch];
    setTower(b.tower);
    if (b.what === "bench") {
      onBenchAck(b);
      return;
    }
    if (b.what === "bad") {
      // firmware without the lease answers the command as unknown
      if (Date.now() - S.benchAt < BENCH_ACK_MS) benchMsg("Not changed: this concentrator has no bench override (update its firmware).", true);
      // an all on / off the concentrator did not take (older firmware) must not vanish
      if (Date.now() - S.allAt < ALL_ACK_MS) allMsg("Not changed: " + (b.why || "refused"), true);
      return;
    }
    if (b.what === "lasers_off" || b.what === "lasers_on") {
      onLasersAck(b);
      return;
    }
    if (!card) return;
    if (b.thr !== undefined) card.thr = b.thr;
    if (b.drv !== undefined) card.drv = b.drv;
    if (b.what === "scope") {
      if (!b.ok && S.want === card.ch) setMsg(card, "Scope off: " + b.why, true);
      refreshCard(card);
      return;
    }
    if (b.what === "laser_on" || b.what === "laser_off") {
      onLaserAck(card, b);
      return;
    }
    var isThr = b.what === "thr" || b.what === "thr_mid" || b.what === "thr10";
    var name = isThr ? "Threshold" : "Laser drive";
    if (b.ok) {
      setMsg(card, name + " now " + pct(isThr ? b.thr : b.drv) + " (live, not saved)", false);
    } else {
      setMsg(card, "Not changed: " + b.why, true);
    }
    refreshCard(card);
  }

  function onInfo(m) {
    var b = m.body || {};
    S.kinds = b.kinds || [];
    S.ptCh = b.pt && b.pt.ch ? b.pt.ch : 0;
    setTower(b.tower);
    takeBench(b);
    takeOffList(b.lasers_off);
    kindsChanged();
  }

  function onHeartbeat(m) {
    var b = m.body || {};
    S.heardHb = 1;
    setTower(b.tower);
    if (b.chan && b.chan.length) {
      var kinds = [];
      for (var i = 0; i < b.chan.length; i++) kinds.push(b.chan[i][0]);
      var same = kinds.length === S.kinds.length;
      for (var j = 0; same && j < kinds.length; j++) if (kinds[j] !== S.kinds[j]) same = false;
      if (!same) {
        S.kinds = kinds;
        kindsChanged();
      }
    }
    takeOffList(b.lasers_off);
  }

  function onMessage(ev) {
    S.lastRx = Date.now();
    var text = ev.data;
    if (typeof text !== "string" || text.indexOf(SCHEMA) < 0) return;
    var m;
    try { m = JSON.parse(text); } catch (e) { return; }
    dispatch(m);
  }

  function dispatch(m) {
    if (!m || m.schema !== SCHEMA) return;
    if (m.type === "align") onFrame(m);
    else if (m.type === MARK_TYPE) onMark(m);
    else if (m.type === "align_ack") onAck(m);
    else if (m.type === "align_info") onInfo(m);
    else if (m.type === "heartbeat") onHeartbeat(m);
  }

  function stopTimers() {
    if (S.connectTimer) clearTimeout(S.connectTimer);
    if (S.keepTimer) clearInterval(S.keepTimer);
    if (S.pollTimer) clearInterval(S.pollTimer);
    S.connectTimer = S.keepTimer = S.pollTimer = null;
  }

  /* ---- USB: poll Django for the decoded readings ---------------------------- */

  function takeItems(r, key) {
    if (!r) return;
    if (typeof r.n === "number" && r.n < S[key]) S[key] = 0;   // ingest restarted: count again
    var items = r.items || [];
    for (var i = 0; i < items.length; i++) dispatch(items[i]);
    if (typeof r.n === "number") S[key] = r.n;
  }

  function onPoll(r) {
    var was = S.serialUp;
    S.serialUp = !!(r && r.running && r.connected);
    if (S.serialUp && !was) {                    // (re)connected: ask again
      send({ cmd: "align", info: true });
      if (S.want) send({ cmd: "align", ch: S.want, scope: true });
    }
    if (r && r.heartbeat) onHeartbeat(r.heartbeat);
    takeItems(r, "after");
    takeItems(r && r.midi, "midiAfter");
    if (!r || !r.running) setLink("pill-busy", "USB: ingest_serial not running");
    else if (!r.connected) setLink("pill-busy", "USB: concentrator not plugged in here");
    else if (S.want && (!r.midi || r.midi.age_ms === null ||
                        r.midi.age_ms > ((CFG.serial || {}).liveMs || 3000)) &&
             (r.age_ms === null || r.age_ms > ((CFG.serial || {}).liveMs || 3000)))
      setLink("pill-wait", "USB: no readings yet");
    else setLink("pill-ok", "live (USB)");
  }

  function poll() {
    var sc = CFG.serial || {};
    if (!sc.pollUrl || S.polling) return;
    S.polling = true;
    try {
      var x = new window.XMLHttpRequest();
      x.open("GET", sc.pollUrl + "?after=" + S.after + "&midi_after=" + S.midiAfter, true);
      x.onload = function () {
        S.polling = false;
        var r = null;
        try { r = JSON.parse(x.responseText); } catch (e) {}
        if (x.status === 200) onPoll(r);
        else setLink("pill-busy", "USB: poll failed (" + x.status + ")");
      };
      x.onerror = function () { S.polling = false; setLink("pill-busy", "USB: Sandbells not answering"); };
      x.send(null);
    } catch (e) { S.polling = false; }
  }

  function startSerial() {
    stopTimers();
    S.serialUp = false;
    setLink("pill-wait", "USB: connecting…");
    S.pollTimer = setInterval(poll, (CFG.serial || {}).pollMs || 400);
    S.keepTimer = setInterval(keepAlive, CFG.keepAliveMs || 2000);
    poll();
  }

  function connect() {
    if (document.visibilityState === "hidden") return;
    if (CFG.via === "serial") { startSerial(); return; }
    var urls = CFG.wsUrls || [];
    if (!urls.length) { setLink("pill-busy", "no address for this device"); return; }
    stopTimers();
    try { if (S.sock) S.sock.close(); } catch (e) {}
    var url = urls[S.urlIx % urls.length];
    var sock;
    try { sock = new WebSocket(url); } catch (e) { retry(); return; }
    S.sock = sock;
    setLink("pill-wait", "connecting…");
    S.connectTimer = setTimeout(function () {
      if (sock.readyState !== 1) { try { sock.close(); } catch (e) {} }
    }, CONNECT_MS);
    sock.onopen = function () {
      if (S.connectTimer) clearTimeout(S.connectTimer);
      S.connectTimer = null;
      S.rd.opened();                           // reconnect_delay.js: resets only after 30 s up
      S.lastRx = Date.now();
      S.heardHb = 0;
      setLink("pill-ok", "live");
      send({ cmd: "align", info: true });
      if (S.want) send({ cmd: "align", ch: S.want, scope: true });
      S.keepTimer = setInterval(keepAlive, CFG.keepAliveMs || 2000);
    };
    sock.onmessage = onMessage;
    sock.onclose = function () {
      if (sock !== S.sock) return;            // an older socket we replaced
      stopTimers();
      retry();
    };
  }

  function retry() {
    setLink("pill-wait", "retrying…");
    S.urlIx += 1;                              // the other address (home / tower) next time
    if (document.visibilityState === "hidden") return;
    setTimeout(connect, S.rd.closed());
  }

  /* ---- Save readings and graph -------------------------------------------- */

  function round(v, dp) { return isNum(v) ? Number(v.toFixed(dp)) : null; }
  function two(n) { return (n < 10 ? "0" : "") + n; }
  function stamp(d) {
    return d.getFullYear() + "-" + two(d.getMonth() + 1) + "-" + two(d.getDate()) + " " +
      two(d.getHours()) + ":" + two(d.getMinutes()) + ":" + two(d.getSeconds());
  }
  function headWords(heads) {
    var w = [];
    for (var i = 0; i < heads.length; i++) w.push("head " + heads[i].label);
    return w.length < 2 ? w.join("") : w.slice(0, -1).join(", ") + " and " + w[w.length - 1];
  }

  function makeCapture(card) {
    var box = el("div", "capture");
    var cap = { box: box, state: "", heads: [], seq: 0, saving: false, maxImage: 0, stages: [] };
    cap.who = el("div", "capwho", "");
    cap.link = el("a", "caplink gone", "");
    cap.row = el("div", "caprow");
    cap.stage = el("select", "capstage");
    cap.stage.title = "What kind of readings these are";
    cap.caption = el("input", "capcaption");
    cap.caption.type = "text";
    cap.caption.maxLength = CAP_CAPTION_MAX;
    cap.caption.placeholder = "Caption for the picture (optional)";
    cap.btn = el("button", "savebtn", CAP_LABEL);
    cap.btn.type = "button";
    cap.btn.addEventListener("click", function () { savePress(card); });
    cap.why = el("div", "capwhy", "");
    cap.result = el("div", "capresult", "");
    box.appendChild(cap.who);
    box.appendChild(cap.link);
    cap.row.appendChild(cap.stage);
    cap.row.appendChild(cap.caption);
    box.appendChild(cap.row);
    box.appendChild(cap.btn);
    box.appendChild(cap.why);
    box.appendChild(cap.result);
    return cap;
  }

  /* which head do the records say is in this channel? */
  function capLookup(card) {
    var cap = card.cap;
    if (!cap || !CFG.heads || !CFG.heads.channelUrl) return;
    var seq = ++cap.seq;
    if (!cap.state) { cap.state = "loading"; refreshCapture(card); }
    function fail(why) { if (seq === cap.seq) { cap.state = "error"; cap.error = why; refreshCapture(card); } }
    try {
      var x = new window.XMLHttpRequest();
      x.open("GET", CFG.heads.channelUrl + "?ch=" + card.ch, true);
      x.onload = function () {
        if (seq !== cap.seq) return;                    // an older answer
        var r = null;
        try { r = JSON.parse(x.responseText); } catch (e) {}
        if (x.status === 200 && r && r.heads && r.heads.length !== undefined) capGot(card, r);
        else fail("the head records answered " + x.status);
      };
      x.onerror = function () { fail("no answer from the head records"); };
      x.send(null);
    } catch (e) { fail("the head records could not be asked"); }
  }

  function capGot(card, r) {
    var cap = card.cap;
    cap.heads = r.heads;
    cap.state = r.heads.length === 0 ? "none" : r.heads.length === 1 ? "one" : "many";
    cap.maxImage = isNum(r.max_image_bytes) ? r.max_image_bytes : 0;
    if (r.records_url) CFG.heads.recordsUrl = r.records_url;
    if (r.stages && r.stages.length && cap.stages.length !== r.stages.length) {
      var keep = cap.stage.value;
      cap.stage.innerHTML = "";
      for (var i = 0; i < r.stages.length; i++) {
        var o = el("option", "", r.stages[i][1]);
        o.value = r.stages[i][0];
        cap.stage.appendChild(o);
      }
      cap.stages = r.stages;
      cap.stage.value = keep || r.stages[0][0];
    }
    refreshCapture(card);
  }

  function capSetLink(cap, href, text) {
    cap.link.href = href || "";
    cap.link.textContent = text || "";
    cap.link.className = href ? "caplink" : "caplink gone";
  }

  function refreshCapture(card) {
    var cap = card.cap;
    if (!cap) return;
    var ch = card.ch, why = "", who = "", n = cap.heads.length;
    if (cap.state === "one") {
      who = "Head records: Head " + cap.heads[0].label;
      capSetLink(cap, cap.heads[0].url, "Open head " + cap.heads[0].label + "'s records");
    } else if (cap.state === "none") {
      who = "No head recorded in channel " + ch;
      capSetLink(cap, CFG.heads.recordsUrl, "Head records: say which head is in channel " + ch);
      why = "Not available: no head is recorded in channel " + ch + ".";
    } else if (cap.state === "many") {
      who = (CAP_NUMBER_WORDS[n] || String(n)) + " heads are recorded in channel " + ch + ": " + headWords(cap.heads);
      capSetLink(cap, CFG.heads.recordsUrl, "Head records: leave one head in channel " + ch);
      why = "Not available: only one head can be in a channel.";
    } else if (cap.state === "error") {
      who = "Could not ask the head records which head is in channel " + ch;
      capSetLink(cap, CFG.heads.recordsUrl, "Head records");
      why = "Not available: " + cap.error + ".";
    } else {
      who = "Looking up which head is in channel " + ch + "…";
      capSetLink(cap, "", "");
      why = "Not available yet.";
    }
    if (cap.state === "one") {
      if (!isActive(ch)) why = "Not available: channel " + ch + " is not an active head, so there is nothing to save.";
      else if (!card.last) why = "Not available yet: waiting for the first reading from this head.";
    }
    cap.who.textContent = who;
    cap.why.textContent = cap.saving ? "" : why;
    cap.btn.disabled = cap.saving || !!why;
    cap.btn.textContent = cap.saving ? "Saving…" :
      (cap.state === "one" ? CAP_LABEL + " to head " + cap.heads[0].label : CAP_LABEL);
    cap.btn.className = "savebtn" + (cap.btn.disabled ? " idle" : "");
  }

  function capRecheck() {
    var card = S.shown ? S.cards[S.shown] : null;
    if (card && card.cap && !card.cap.saving) capLookup(card);
  }

  /* what the card shows now, and the graph's window: lit = the lowest PT in the window
     (the mirror reflects: PT low), dark = the highest */
  function snapshot(card) {
    var now = Date.now();
    var end = card.frozen ? card.frozenAt : now;
    var t0 = end - S.graphMs, lo = null, hi = null, any = {};
    for (var i = 0; i < card.hist.length; i++) {
      var h = card.hist[i];
      if (h.t < t0 || h.t > end) continue;
      var keys = ["thr", "rb", "pt", "ma"];
      for (var k = 0; k < keys.length; k++) if (h[keys[k]] !== null) any[keys[k]] = true;
      if (h.pt !== null) {
        if (lo === null || h.pt < lo) lo = h.pt;
        if (hi === null || h.pt > hi) hi = h.pt;
      }
    }
    var L = card.last || {};
    var dark = !!S.off[card.ch];
    return {
      at: new Date(now), window_ms: S.graphMs, stopped: !!card.frozen, any: any,
      drive_pct: dark || !isNum(card.drv) ? null : round(card.drv * 100 / 65535, CAP_DRIVE_DP),
      laser_ma: round(L.ma, CAP_MA_DP), ma_old: !!L.maOld,
      threshold: isNum(card.thr) && !inList(kindOf(card.ch), NO_THRESHOLD) ? card.thr : null,
      pt_now: round(L.pt, CAP_PT_DP), pt_min: round(lo, CAP_PT_DP), pt_max: round(hi, CAP_PT_DP)
    };
  }

  function legendItems(card, snap) {
    var a = snap.any, out = [
      { text: "Comparator high", colour: KEY_COLOURS.high, shape: "line" },
      { text: "Comparator low", colour: KEY_COLOURS.low, shape: "line" }];
    if (a.thr) out.push({ text: "Threshold wanted", colour: KEY_COLOURS.thr, shape: "line" });
    if (a.rb) out.push({ text: "Threshold read back", colour: KEY_COLOURS.rb, shape: "line" });
    if (a.pt) out.push({ text: "PT level", colour: KEY_COLOURS.pt, shape: "line" });
    if (a.ma) out.push({ text: "Laser current (mA)", colour: KEY_COLOURS.ma, shape: "line" });
    if (card.marks.length) {
      out.push({ text: "MIDI note ON", colour: MARK_ON_COLOUR, shape: "on" });
      out.push({ text: "MIDI note OFF", colour: MARK_OFF_COLOUR, shape: "off" });
    }
    return out;
  }

  function wide(g, text) { return g.measureText ? g.measureText(text).width : text.length * 7; }

  /* the card's graph with a title above and its key below, as a PNG data URL ("" if the canvas will not) */
  function makePicture(card, snap, head) {
    var src = card.canvas;
    if (!src || !src.width || !src.height) return "";
    var c = document.createElement("canvas");
    var g = c.getContext("2d");
    var items = legendItems(card, snap), W = src.width;
    c.width = W;
    c.height = 1;
    g.font = CAP_FONT;
    var rows = [[]], x = CAP_PAD;                     // lay the key out in rows that fit
    for (var i = 0; i < items.length; i++) {
      var iw = CAP_SWATCH_W + 6 + wide(g, items[i].text) + CAP_GAP;
      if (x + iw > W && rows[rows.length - 1].length) { rows.push([]); x = CAP_PAD; }
      items[i].x = x;
      rows[rows.length - 1].push(items[i]);
      x += iw;
    }
    var legendT = CAP_HEAD_H + src.height + CAP_PAD;
    c.width = W;
    c.height = legendT + rows.length * CAP_ROW_H + CAP_PAD;
    g.fillStyle = CAP_BG;
    g.fillRect(0, 0, W, c.height);
    g.fillStyle = CAP_TEXT;
    g.textAlign = "left";
    g.font = CAP_FONT_BIG;
    g.fillText("Head " + head.label + " · channel " + card.ch + " · " + stamp(snap.at), CAP_PAD, CAP_PAD + 14, W - 2 * CAP_PAD);
    g.font = CAP_FONT;
    var bits = ["last " + snap.window_ms / 1000 + " s, graph " + (snap.stopped ? "stopped" : "running")];
    if (snap.drive_pct !== null) bits.push("drive " + snap.drive_pct.toFixed(CAP_DRIVE_DP) + " %");
    if (snap.laser_ma !== null) bits.push("laser " + snap.laser_ma.toFixed(CAP_MA_DP) + " mA");
    if (snap.threshold !== null) bits.push("threshold " + snap.threshold);
    if (snap.pt_now !== null) bits.push("PT now " + snap.pt_now.toFixed(CAP_PT_DP) + " V");
    if (snap.pt_min !== null) bits.push("PT lowest " + snap.pt_min.toFixed(CAP_PT_DP) + " V, highest " + snap.pt_max.toFixed(CAP_PT_DP) + " V");
    g.fillText(bits.join(" · "), CAP_PAD, CAP_PAD + 14 + CAP_ROW_H + 4, W - 2 * CAP_PAD);
    g.drawImage(src, 0, CAP_HEAD_H);
    for (var r = 0; r < rows.length; r++) {
      var y = legendT + r * CAP_ROW_H + CAP_ROW_H / 2;
      for (var j = 0; j < rows[r].length; j++) {
        var it = rows[r][j], sx = it.x, mid = sx + CAP_SWATCH_W / 2;
        g.fillStyle = it.colour;
        g.strokeStyle = it.colour;
        if (it.shape === "line") {
          g.fillRect(sx, y - 2, CAP_SWATCH_W, 4);
        } else {
          var up = it.shape === "on";
          g.beginPath();
          g.moveTo(mid - CAP_TRI, up ? y + CAP_TRI : y - CAP_TRI);
          g.lineTo(mid + CAP_TRI, up ? y + CAP_TRI : y - CAP_TRI);
          g.lineTo(mid, up ? y - CAP_TRI : y + CAP_TRI);
          g.closePath();
          if (up) g.fill(); else g.stroke();
        }
        g.fillStyle = CAP_TEXT;
        g.fillText(it.text, sx + CAP_SWATCH_W + 6, y + 4);
      }
    }
    var url = c.toDataURL(CAP_PNG);
    return typeof url === "string" && url.indexOf("data:" + CAP_PNG) === 0 ? url : "";
  }

  function savePress(card) {
    var cap = card.cap;
    if (!cap || cap.saving || cap.state !== "one" || !card.last) return;
    var head = cap.heads[0];
    try { drawCard(card, Date.now()); } catch (e) {}          // the picture is of what is on the screen now
    var snap = snapshot(card), image = "", imageNote = "";
    try { image = makePicture(card, snap, head); } catch (e) { image = ""; }
    if (!image) imageNote = "this browser could not make the picture";
    else if (cap.maxImage && image.length * 3 / 4 > cap.maxImage) {
      image = "";
      imageNote = "the picture was too big to keep";
    }
    var body = {
      ch: card.ch, head: head.label, stage: cap.stage.value, caption: cap.caption.value,
      drive_pct: snap.drive_pct, laser_ma: snap.laser_ma, ma_old: snap.ma_old, threshold: snap.threshold,
      pt_now: snap.pt_now, pt_min: snap.pt_min, pt_max: snap.pt_max,
      window_ms: snap.window_ms, stopped: snap.stopped, image: image
    };
    cap.saving = true;
    cap.result.className = "capresult";
    cap.result.innerHTML = "";
    cap.result.appendChild(el("span", "", "Saving…"));
    refreshCapture(card);
    function done(status, r) { capDone(card, snap, imageNote, status, r); }
    try {
      var x = new window.XMLHttpRequest();
      x.open("POST", CFG.heads.captureUrl, true);
      x.setRequestHeader("Content-Type", "application/json");
      x.setRequestHeader("X-CSRFToken", csrfToken());
      x.onload = function () {
        var r = null;
        try { r = JSON.parse(x.responseText); } catch (e) {}
        done(x.status, r);
      };
      x.onerror = function () { done(0, null); };
      x.send(JSON.stringify(body));
    } catch (e) { done(0, null); }
  }

  function capLinkTo(cap, href, text) {
    var a = el("a", "caplink", text);
    a.href = href;
    cap.result.appendChild(a);
  }

  function capDone(card, snap, imageNote, status, r) {
    var cap = card.cap;
    cap.saving = false;
    cap.result.innerHTML = "";
    if (status === 200 && r && r.ok) {
      cap.result.className = "capresult saved";
      var text = "Saved to head " + r.head + " at " + stamp(new Date()) + ": the readings" +
        (r.image_saved ? " and the graph picture." : ".");
      var missed = r.image_problem || imageNote;
      if (!r.image_saved && missed) text += " The graph picture was NOT saved: " + missed + ".";
      cap.result.appendChild(el("span", "", text));
      capLinkTo(cap, r.reading_url, "See the saved readings");
      if (r.image_saved && r.image_url) capLinkTo(cap, r.image_url, "See the saved picture");
    } else {
      cap.result.className = "capresult refused";
      var why = r && r.error ? r.error :
        status === 403 ? "the page's security check failed: reload this page and try again" :
        status ? "the head records answered " + status : "no answer from the head records";
      cap.result.appendChild(el("span", "", "Nothing saved: " + why + "."));
      if (status === 409) capLookup(card);                    // the records changed: look again
    }
    refreshCapture(card);
  }

  /* ---- what the graph keeps ---------------------------------------------- */

  function resetGraph(card) {
    card.hist = [];          // one per frame: {t, thr, rb, pt (volts), ma (mA), brk}; null: none
    card.edges = [];         // the comparator: {t, bit} = the level from t on (bit -1: no data)
    card.marks = [];         // the MIDI notes: {t, on, note, vel, lag, went}
    card.cmpRx = 0;          // when the last frame came in
    card.cmpT = 0;           // the time of the newest comparator sample kept
    card.cmpBit = -1;
    card.cmpFresh = true;    // the next frame starts afresh (new watch, or Run after Stop)
    card.brk = true;         // ... and its lines start there, not joined to older ones
  }

  function bitOf(hex, j) {
    var byte = parseInt(hex.substr((j >> 3) * 2, 2), 16) || 0;
    return (byte >> (7 - (j & 7))) & 1;
  }

  /* One frame -> the history.  A /ws frame carries the last ~2 s of comparator
     samples (n of them, dt ms apart, the newest at the moment it came in), so
     only the ones since the last frame are new.  A USB report (via "midi")
     is ONE sample: the last. */
  function recordFrame(card, b, rx) {
    var n = b.n || 0, dt = b.dt || 0, hex = b.bits || "";
    var fresh = card.cmpFresh || rx - card.cmpRx > HOLD_MAX_MS;
    if (n > 0 && hex) {
      var take;
      if (b.via === "midi") take = fresh ? n : 1;
      else if (fresh || dt <= 0) take = n;
      else take = Math.max(0, Math.min(n, Math.round((rx - card.cmpRx) / dt)));
      var first = rx - (n - 1 - (n - take)) * dt;
      if (fresh && card.cmpRx && card.cmpBit !== -1) {   // a hole in the data: the old level ends
        card.edges.push({ t: Math.max(card.cmpT, Math.min(card.cmpRx + HOLD_MAX_MS, first)), bit: -1 });
        card.cmpBit = -1;
      }
      for (var j = n - take; j < n; j++) {
        var t = rx - (n - 1 - j) * dt;
        if (fresh && card.cmpT && t <= card.cmpT) continue;   // already kept
        if (t < card.cmpT) t = card.cmpT;
        var bit = bitOf(hex, j);
        if (bit !== card.cmpBit) {
          card.edges.push({ t: t, bit: bit });
          card.cmpBit = bit;
        }
        card.cmpT = t;
      }
    }
    card.cmpRx = rx;
    card.cmpFresh = false;
    card.hist.push({
      t: rx, thr: isNum(b.thr) ? duty2v(b.thr) : null, rb: isNum(b.rb) ? duty2v(b.rb) : null,
      pt: isNum(b.pt) ? b.pt : null,
      ma: isNum(b.ma) && !b.busy ? b.ma : null,            // only a reading taken now
      brk: card.brk
    });
    card.brk = false;
    var cut = rx - HIST_KEEP_MS;
    recordMarks(card, b, rx, cut);
    while (card.hist.length > 1 && (card.hist[1].t < cut || card.hist.length > HIST_MAX)) card.hist.shift();
    while (card.edges.length > 1 && (card.edges[1].t < cut || card.edges.length > EDGES_MAX)) card.edges.shift();
  }

  /* The MIDI notes in one frame ("mk": [age ms, on, note, velocity, lag ms,
     went]): placed by when the frame came in minus the age, as the comparator
     samples are, so a note lines up with the edge that made it. */
  function recordMarks(card, b, rx, cut) {
    var mk = b.mk;
    if (mk && mk.length) {
      for (var i = 0; i < mk.length; i++) {
        var m = mk[i];
        if (!m || !isNum(m[MK_AGE]) || !isNum(m[MK_NOTE])) continue;
        card.marks.push({
          t: rx - m[MK_AGE], on: m[MK_ON] === 1, note: m[MK_NOTE], vel: m[MK_VEL],
          lag: isNum(m[MK_LAG]) ? m[MK_LAG] : 0, went: m[MK_WENT] === 1
        });
      }
    }
    trimMarks(card, cut);
  }

  function trimMarks(card, cut) {
    while (card.marks.length && (card.marks[0].t < cut || card.marks.length > MARKS_MAX)) card.marks.shift();
  }

  /* Stop freezes the drawing and the history (the head carries on); Run
     starts a new line from the next frame */
  function toggleFreeze(card) {
    if (card.frozen) {
      card.frozen = false;
      card.cmpFresh = true;
      card.brk = true;
    } else {
      card.frozen = true;
      card.frozenAt = Date.now();
    }
    refreshGraphBar(card);
    try { drawCard(card, Date.now()); } catch (e) {}
  }

  function setGraphMs(ms) {
    S.graphMs = ms;
    for (var k in S.cards) if (S.cards.hasOwnProperty(k)) refreshGraphBar(S.cards[k]);
    drawAll();
  }

  function refreshGraphBar(card) {
    card.stopB.textContent = card.frozen ? "Run" : "Stop";
    card.stopB.className = "graphbtn " + (card.frozen ? "stopped" : "running");
    card.stopB.title = card.frozen ? "Carry on drawing the graph" :
      "Freeze the graph so you can look at it (the head carries on)";
    card.freezeNote.textContent = card.frozen ? "Graph stopped. Press Run to carry on." : "Graph running.";
    for (var i = 0; i < card.winB.length; i++) {
      card.winB[i].className = "winbtn" + (card.winB[i]._ms === S.graphMs ? " sel" : "");
    }
  }

  /* what each line is; a head without the wire says so */
  function refreshKey(card, b) {
    var hasThr = isNum(b.thr) || isNum(b.rb);
    card.keyThr.className = hasThr ? "key key-thr" : "key key-thr off";
    card.keyRb.className = hasThr ? "key key-rb" : "key key-rb off";
    card.keyThr.textContent = hasThr ? "Threshold wanted" : "Threshold: none on this head";
    card.keyRb.textContent = hasThr ? "Threshold read back" : "";
    var pt = isNum(b.pt);
    card.keyPt.className = pt ? "key key-pt" : "key key-pt off";
    card.keyPt.textContent = "PT level (Orange/White)";
    var mk = Array.isArray(b.mk) || b.via === VIA_MIDI;     // marks come in /ws frames, and as USB MIDI marks
    card.keyOn.className = mk ? "key key-mk-on" : "key key-mk-on off";
    card.keyOff.className = mk ? "key key-mk-off" : "key key-mk-off off";
    card.keyMk.textContent = mk ? "" : (CFG.via === "serial" ? MARK_LINK_TEXT : MARK_OLD_TEXT);
  }

  /* the newest note this frame brought, in words (it keeps moving while the graph is stopped) */
  function showMidi(card, b) {
    var mk = b.mk, m = null;
    if (!mk || !mk.length) return;
    for (var i = mk.length - 1; i >= 0 && !m; i--) {
      if (mk[i] && isNum(mk[i][MK_NOTE])) m = mk[i];
    }
    if (!m) return;
    card.midiR.val.textContent = (m[MK_ON] === 1 ? "ON " : "OFF ") + noteName(m[MK_NOTE]);
    card.midiR.sub.textContent = m[MK_WENT] === 1 ?
      "handed to MIDI " + (isNum(m[MK_LAG]) ? m[MK_LAG] : 0) + " ms after the beam change" :
      "no MIDI port took it";
  }

  /* ---- the graph ----------------------------------------------------------- */

  function sizeCanvas(c) {
    var w = c.clientWidth, h = c.clientHeight;
    if (w && (c.width !== w || c.height !== h)) { c.width = w; c.height = h; }
  }

  /* a stepped line: each value is held until the next frame; a hole (no
     value, a new start, or HOLD_MAX_MS without a frame) ends the line */
  function drawSteps(g, hist, key, end, xOf, yOf) {
    g.beginPath();
    var open = false, px = 0, py = 0, pt = 0;
    function hold(until) {
      g.lineTo(xOf(Math.min(until, pt + HOLD_MAX_MS)), py);
      open = false;
    }
    for (var i = 0; i < hist.length; i++) {
      var s = hist[i];
      if (s.t > end) break;
      var v = s[key];
      if (v === null) {
        if (open) hold(s.t);
        continue;
      }
      var x = xOf(s.t), y = yOf(v);
      if (open && (s.brk || s.t - pt > HOLD_MAX_MS)) hold(s.t);
      if (open) {
        g.lineTo(x, py);
        g.lineTo(x, y);
      } else {
        g.moveTo(x, y);
      }
      open = true;
      px = x; py = y; pt = s.t;
    }
    if (open) hold(end);
    g.stroke();
  }

  function range(hist, keys, t0, end) {
    var lo = null, hi = null;
    for (var i = 0; i < hist.length; i++) {
      var s = hist[i];
      if (s.t < t0 - HOLD_MAX_MS || s.t > end) continue;
      for (var k = 0; k < keys.length; k++) {
        var v = s[keys[k]];
        if (v === null) continue;
        if (lo === null || v < lo) lo = v;
        if (hi === null || v > hi) hi = v;
      }
    }
    return lo === null ? null : [lo, hi];
  }

  /* the MIDI notes: a line up the graph and a big triangle at the foot, ON
     lime / filled / up / solid, OFF white / outlined / down / dashed */
  function drawMarks(g, card, t0, end, xOf, laneT, plotB, plotR) {
    var yTri = plotB - MARK_HALF - 3, last = { l: 0, r: 0 };
    var text = S.graphMs <= MARK_TEXT_MAX_MS;
    for (var i = 0; i < card.marks.length; i++) {
      var m = card.marks[i];
      if (m.t < t0 || m.t > end) continue;
      var x = Math.round(xOf(m.t)) + 0.5;
      var col = m.on ? MARK_ON_COLOUR : MARK_OFF_COLOUR;
      g.globalAlpha = m.went ? 1 : MARK_UNSENT_ALPHA;
      g.strokeStyle = col;
      g.fillStyle = col;
      g.lineWidth = 1.5;
      g.setLineDash(m.on ? [] : MARK_LINE_DASH);
      g.beginPath();
      g.moveTo(x, laneT);
      g.lineTo(x, yTri - MARK_HALF);
      g.stroke();
      g.setLineDash([]);
      g.lineWidth = 2;
      g.beginPath();
      if (m.on) {                                   // pointing up, filled
        g.moveTo(x, yTri - MARK_HALF);
        g.lineTo(x + MARK_HALF, yTri + MARK_HALF);
        g.lineTo(x - MARK_HALF, yTri + MARK_HALF);
      } else {                                      // pointing down, outline only
        g.moveTo(x, yTri + MARK_HALF);
        g.lineTo(x + MARK_HALF, yTri - MARK_HALF);
        g.lineTo(x - MARK_HALF, yTri - MARK_HALF);
      }
      g.closePath();
      if (m.on) g.fill();
      g.stroke();
      if (text && m.lag > 0) {
        g.font = "11px system-ui, sans-serif";
        g.fillText("+" + m.lag + " ms", x + MARK_HALF + 2, yTri - 2);
      }
      markName(g, m, x, yTri, plotR, last);
    }
    g.globalAlpha = 1;
  }

  /* the note's name beside its triangle, in the bell's colour with a halo; on its left when there
     is no room on the right (the newest notes); skipped when it would sit on the last name written
     (an OFF a few ms after its ON), so the names stay readable.  last {l, r}: that name's extent. */
  function markName(g, m, x, yTri, plotR, last) {
    var info = noteInfo(m.note);
    var name = info ? info.name : String(m.note);
    var col = info && info.colour ? info.colour : (m.on ? MARK_ON_COLOUR : MARK_OFF_COLOUR);
    g.font = MARK_NAME_FONT;
    var w = wide(g, name), left = x + MARK_HALF + MARK_NAME_GAP;
    if (left + w > plotR) left = x - MARK_HALF - MARK_NAME_GAP - w;      // no room on the right: write it on the left
    if (left < last.r && left + w > last.l) return;
    g.textAlign = "left";
    g.lineJoin = "round";
    g.lineWidth = MARK_NAME_HALO;
    g.strokeStyle = lumaOf(col) < MARK_DARK_LUMA ? MARK_HALO_LIGHT : MARK_HALO_DARK;
    g.strokeText(name, left, yTri + MARK_NAME_DROP);
    g.fillStyle = col;
    g.fillText(name, left, yTri + MARK_NAME_DROP);
    last.l = left;
    last.r = left + w;
  }

  function drawCard(card, now) {
    var c = card.canvas;
    sizeCanvas(c);
    var W = c.width, H = c.height;
    if (!W || !H) return;
    var g = c.getContext("2d");
    var win = S.graphMs;
    var end = card.frozen ? card.frozenAt : now;
    var t0 = end - win;
    var xa = MARGIN_L, xb = W - MARGIN_R, pw = xb - xa;
    function xOf(t) { return xa + Math.max(0, Math.min(1, (t - t0) / win)) * pw; }   // never outside the plot
    var laneT = MARGIN_T, laneH = Math.round(H * 0.17);
    var plotT = laneT + laneH + 8, plotB = H - MARGIN_B;
    g.fillStyle = "#17130c";
    g.fillRect(0, 0, W, H);

    // time grid, scrolling with the data, labelled in seconds back from now
    g.strokeStyle = "#3b3223";
    g.lineWidth = 1;
    g.beginPath();
    var step = GRID_EVERY_MS[win] || win / 4;
    var ticks = [];
    for (var t = Math.floor(end / step) * step; t > t0; t -= step) {
      var gx = Math.round(xOf(t)) + 0.5;
      g.moveTo(gx, laneT);
      g.lineTo(gx, plotB);
      ticks.push([gx, Math.round((end - t) / 1000)]);
    }
    g.stroke();
    g.fillStyle = "#b9a56f";
    g.font = "11px system-ui, sans-serif";
    g.textAlign = "center";
    for (var q = 0; q < ticks.length; q++) {
      if (ticks[q][1] === 0 || ticks[q][0] > xb - 22) continue;   // "now" is written at the end
      g.fillText("-" + ticks[q][1] + " s", ticks[q][0], H - 3);
    }
    g.fillText(card.frozen ? "stopped" : "now", xb - 12, H - 3);
    g.textAlign = "left";

    var yHi = laneT + Math.round(laneH * 0.22), yLo = laneT + Math.round(laneH * 0.82);
    g.fillStyle = "#b9a56f";
    g.fillText("high", 4, yHi + 4);
    g.fillText("low", 4, yLo + 4);

    if (S.want !== card.ch || (!card.edges.length && !card.hist.length)) {
      g.fillStyle = "#d9c9a0";
      g.font = "13px system-ui, sans-serif";
      var why = S.want === card.ch ? "waiting for samples…" :
        (isActive(card.ch) ? "scope off" : "not an active head: nothing to show");
      g.fillText(why, W / 2 - 70, H / 2 + 4);
      return;
    }

    // the comparator: a band along the top; where it is low, a tint right down the graph
    var segEnd = Math.min(end, card.cmpRx + HOLD_MAX_MS);
    var prevY = null, prevT = null;
    for (var r = 0; r < card.edges.length; r++) {
      var e = card.edges[r];
      var eEnd = r + 1 < card.edges.length ? card.edges[r + 1].t : segEnd;
      if (e.bit === -1 || eEnd < t0 || e.t > end) { prevY = null; continue; }
      var x0 = xOf(Math.max(e.t, t0)), x1 = xOf(Math.min(eEnd, end));
      var high = e.bit === 1;
      var y = high ? yHi : yLo;
      if (!high) {                                  // beam broken / comparator low
        g.fillStyle = "rgba(150, 110, 220, 0.2)";
        g.fillRect(x0, laneT, Math.max(1, x1 - x0), plotB - laneT);
      }
      if (prevY !== null && prevT === e.t) {        // the edge
        g.strokeStyle = "#ffd978";
        g.lineWidth = 1.5;
        g.beginPath();
        g.moveTo(x0, prevY);
        g.lineTo(x0, y);
        g.stroke();
      }
      g.strokeStyle = high ? "#6fdc7f" : "#b48cff";
      g.lineWidth = 2.5;
      g.beginPath();
      g.moveTo(x0, y);
      g.lineTo(Math.max(x1, x0 + 1), y);
      g.stroke();
      prevY = y;
      prevT = eEnd;
    }

    // threshold and PT level share one volts scale (the comparator compares them)
    var vr = range(card.hist, ["thr", "rb", "pt"], t0, end);
    if (vr) {
      var span = Math.max(vr[1] - vr[0], VOLT_MIN_SPAN);
      var mid = (vr[1] + vr[0]) / 2;
      var vlo = mid - span * 0.6, vhi = mid + span * 0.6;
      if (vlo < 0) { vhi -= vlo; vlo = 0; }
      var pad = 6, ph = plotB - plotT - 2 * pad;
      var yV = function (v) { return plotB - pad - (v - vlo) / (vhi - vlo) * ph; };
      g.strokeStyle = "#3b3223";
      g.lineWidth = 1;
      g.beginPath();
      g.moveTo(xa, plotT);
      g.lineTo(xb, plotT);
      g.moveTo(xa, plotB);
      g.lineTo(xb, plotB);
      g.stroke();
      g.fillStyle = "#d9c9a0";
      g.font = "11px system-ui, sans-serif";
      g.fillText(vhi.toFixed(2) + " V", 4, plotT + 10);
      g.fillText(((vhi + vlo) / 2).toFixed(2) + " V", 4, (plotT + plotB) / 2 + 4);
      g.fillText(vlo.toFixed(2) + " V", 4, plotB - 2);
      g.strokeStyle = "#ff9f43"; g.lineWidth = 3.5;
      drawSteps(g, card.hist, "thr", end, xOf, yV);
      g.strokeStyle = "#fff0c8"; g.lineWidth = 1.5;
      drawSteps(g, card.hist, "rb", end, xOf, yV);
      g.strokeStyle = "#5cc8ff"; g.lineWidth = 2.5;
      drawSteps(g, card.hist, "pt", end, xOf, yV);
    }

    // the laser current, only where it was measured, on its own scale (right)
    var mr = range(card.hist, ["ma"], t0, end);
    if (mr) {
      var top = Math.max(MA_MIN_TOP, Math.ceil(mr[1] * 1.1 / MA_STEP) * MA_STEP);
      var yM = function (v) { return plotB - 6 - v / top * (plotB - plotT - 12); };
      g.fillStyle = "#ff8bd0";
      g.font = "11px system-ui, sans-serif";
      g.fillText(top + " mA", xb + 4, plotT + 10);
      g.fillText("0 mA", xb + 4, plotB - 2);
      g.strokeStyle = "#ff8bd0"; g.lineWidth = 2;
      drawSteps(g, card.hist, "ma", end, xOf, yM);
    }

    drawMarks(g, card, t0, end, xOf, laneT, plotB, xb);

    if (card.frozen) {
      g.fillStyle = "#ffd978";
      g.font = "bold 16px system-ui, sans-serif";
      g.fillText("STOPPED", xa + 8, plotT + 20);
    }
  }

  function drawAll() {
    var now = Date.now();
    var card = S.shown ? S.cards[S.shown] : null;      // only the head on show
    if (card) {
      try { drawCard(card, now); } catch (e) {}
    }
  }

  /* ---- start / visibility ------------------------------------------------- */

  function start(cfg) {
    for (var k in cfg) if (cfg.hasOwnProperty(k)) CFG[k] = cfg[k];
    if (CFG.activeKinds) ACTIVE = CFG.activeKinds;
    if (CFG.laserTestKinds) LASER_TEST = CFG.laserTestKinds;
    if (CFG.graphMs) S.graphMs = CFG.graphMs;
    S.sel = storedHead();                       // #head=N, else sessionStorage, else the first active head
    makeLasersBar();
    makeBenchBar();
    setInterval(drawAll, DRAW_MS);
    if (CFG.heads) setInterval(capRecheck, CAP_RECHECK_MS);
    window.addEventListener("hashchange", function () {
      var n = 0;
      try { n = parseHash(window.location.hash); } catch (e) {}
      if (n && n !== S.sel && validHead(n)) select(n, false);
    });
    document.addEventListener("visibilitychange", function () {
      if (document.visibilityState === "hidden") {
        if (S.want) send({ cmd: "align", ch: S.want, scope: false });
        if (S.bench) send({ cmd: "align", bench: false });   // leaving: give the lease back at once
        setBench(false);
        stopTimers();
        try { if (S.sock) S.sock.close(); } catch (e) {}
        S.sock = null;
      } else {
        S.rd.reset();
        connect();
        capRecheck();
      }
    });
    window.addEventListener("beforeunload", function () {
      if (S.want) send({ cmd: "align", ch: S.want, scope: false });
      if (S.bench) send({ cmd: "align", bench: false });
    });
    connect();
  }

  window.Align = {
    start: start, decodeRuns: decodeRuns, parseHash: parseHash,
    kept: function (ch) {                       // what the graph holds (tests)
      var c = S.cards[ch];
      return c ? { frames: c.hist.length, edges: c.edges.length, marks: c.marks.length, frozen: !!c.frozen } : null;
    }
  };
})();

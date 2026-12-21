/* home_sound.js -- the home page's Zynthian sound controls beside the bell display:
 * a big Mute / Unmute button in the middle of the bell display, and a vertical Volume
 * slider (0-100 %) to its right, as tall as the bell display.  Both use the same endpoint
 * as the Bells page's sound bar, /chimes/bells/sound/ (midi_vol.js): POST JSON
 * {"percent": 0..100} or {"mute": true|false} goes to the Pico as {"cmd":"midi_vol",...};
 * GET reads the Pico's own state back (heartbeat mv / mm) every few seconds, unless the
 * slider is being moved or a change was sent a moment ago.
 */
(function () {
  "use strict";

  var POLL_MS = 5000;              // read the Pico's state back this often
  var SEND_DELAY_MS = 250;         // slider: send this long after the last move
  var HOLD_AFTER_SEND_MS = 12000;  // do not overwrite the controls from a heartbeat older than this

  function csrfToken(doc) {
    var m = /(?:^|; )csrftoken=([^;]*)/.exec(doc.cookie || "");
    if (m) { return decodeURIComponent(m[1]); }
    var el = doc.getElementById("home-sound-csrf");
    return el ? el.value : "";
  }

  function init(doc) {
    var box = doc.getElementById("bell-sound");
    if (!box) { return null; }
    var url = box.getAttribute("data-url");
    var btn = doc.getElementById("home-mute");
    var range = doc.getElementById("home-vol-range");
    var pct = doc.getElementById("home-vol-pct");
    var state = doc.getElementById("home-sound-state");
    if (!btn || !range) { return null; }
    var muted = btn.getAttribute("aria-pressed") === "true";
    var dragging = false;
    var lastSent = 0;
    var sendTimer = null;

    function showMute() {
      // the button shows a loudspeaker icon (slashed when muted); no text is written into it
      var label = muted ? "Unmute sound" : "Mute sound";
      btn.setAttribute("aria-pressed", muted ? "true" : "false");
      btn.setAttribute("aria-label", label);
      btn.setAttribute("title", label);
      btn.className = "home-mute" + (muted ? " is-muted" : "");
    }

    function showPercent() {
      if (pct) { pct.textContent = String(range.value) + "%"; }
    }

    function say(text) {
      if (state) { state.textContent = text; }
    }

    function post(body) {
      lastSent = Date.now();
      var x = new XMLHttpRequest();
      x.open("POST", url, true);
      x.setRequestHeader("Content-Type", "application/json");
      x.setRequestHeader("X-CSRFToken", csrfToken(doc));
      x.onreadystatechange = function () {
        if (x.readyState !== 4) { return; }
        var reply = null;
        try { reply = JSON.parse(x.responseText); } catch (e) { reply = null; }
        if (x.status === 200 && reply && reply.ok) {
          say("");
        } else {
          say("Sound not changed: " + ((reply && reply.error) || ("error " + x.status)));
        }
      };
      x.send(JSON.stringify(body));
    }

    btn.addEventListener("click", function (ev) {
      if (ev && ev.stopPropagation) { ev.stopPropagation(); }
      muted = !muted;
      showMute();
      post({ mute: muted });
    });

    range.addEventListener("input", function () {
      dragging = true;
      showPercent();
      if (sendTimer) { clearTimeout(sendTimer); }
      sendTimer = setTimeout(function () {
        sendTimer = null;
        post({ percent: parseInt(range.value, 10) });
      }, SEND_DELAY_MS);
    });
    range.addEventListener("change", function () {
      dragging = false;
      showPercent();
    });

    function poll() {
      var x = new XMLHttpRequest();
      x.open("GET", url, true);
      x.onreadystatechange = function () {
        if (x.readyState !== 4 || x.status !== 200) { return; }
        var s = null;
        try { s = JSON.parse(x.responseText); } catch (e) { return; }
        if (!s || !s.available || s.stale || dragging || sendTimer) { return; }
        if (Date.now() - lastSent < HOLD_AFTER_SEND_MS) { return; }
        muted = !!s.mute;
        showMute();
        range.value = String(s.percent);
        showPercent();
      };
      x.send();
    }

    showMute();
    showPercent();
    poll();
    if (window.setInterval) { window.setInterval(poll, POLL_MS); }
    return { poll: poll };
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { init: init, csrfToken: csrfToken };
  }
  if (typeof document !== "undefined") {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", function () { init(document); });
    } else {
      init(document);
    }
  }
}());

/* midi_vol.js -- the Zynthian Sound bar on /chimes/bells/: a big Mute /
 * Unmute button and a Volume slider (0-100 %).  Sends JSON to
 * /chimes/bells/sound/, which passes {"cmd":"midi_vol",...} to the Pico;
 * the Pico sends MIDI CC 102 (mute) and CC 7 (volume) on its 5-pin DIN.
 * Every few seconds it reads the Pico's own state back (heartbeat mv / mm),
 * unless the user is moving the slider or a change was sent a moment ago.
 */
(function () {
  "use strict";

  var POLL_MS = 5000;          // read the Pico's state back this often
  var SEND_DELAY_MS = 250;     // slider: send this long after the last move
  var HOLD_AFTER_SEND_MS = 12000;  // do not overwrite the controls from a heartbeat older than this

  function percentToMidi(pct) {
    pct = Math.max(0, Math.min(100, Math.round(pct)));
    return Math.round(pct * 127 / 100);
  }

  function midiToPercent(v) {
    v = Math.max(0, Math.min(127, Math.round(v)));
    return Math.round(v * 100 / 127);
  }

  function csrfToken() {
    var m = /(?:^|; )csrftoken=([^;]*)/.exec(document.cookie || "");
    if (m) { return decodeURIComponent(m[1]); }
    var el = document.querySelector("#channel-map-form input[name=csrfmiddlewaretoken]");
    return el ? el.value : "";
  }

  function init(doc) {
    var bar = doc.getElementById("sound-bar");
    if (!bar) { return null; }
    var url = bar.getAttribute("data-url");
    var btn = doc.getElementById("sound-mute");
    var range = doc.getElementById("sound-range");
    var pct = doc.getElementById("sound-pct");
    var state = doc.getElementById("sound-state");
    var muted = btn.getAttribute("aria-pressed") === "true";
    var dragging = false;
    var lastSent = 0;
    var sendTimer = null;

    function showMute() {
      btn.textContent = muted ? "Unmute" : "Mute";
      btn.setAttribute("aria-pressed", muted ? "true" : "false");
      btn.className = "sound-mute" + (muted ? " is-muted" : "");
    }

    function showPercent() {
      pct.textContent = String(range.value) + " %";
    }

    function say(text) {
      if (state) { state.textContent = text; }
    }

    function post(body) {
      lastSent = Date.now();
      var x = new XMLHttpRequest();
      x.open("POST", url, true);
      x.setRequestHeader("Content-Type", "application/json");
      x.setRequestHeader("X-CSRFToken", csrfToken());
      x.onreadystatechange = function () {
        if (x.readyState !== 4) { return; }
        var reply = null;
        try { reply = JSON.parse(x.responseText); } catch (e) { reply = null; }
        if (x.status === 200 && reply && reply.ok) {
          say("Sent to the Pico.");
        } else {
          say("Not sent: " + ((reply && reply.error) || ("error " + x.status)));
        }
      };
      x.send(JSON.stringify(body));
    }

    btn.addEventListener("click", function () {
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
        if (s.canonical && s.in_sync === false) {
          say("Saved: volume " + s.percent + " %" + (muted ? ", muted" : "") + " (re-syncing Pico).");
        } else {
          say("Pico: volume " + s.percent + " %" + (muted ? ", muted" : "") + ".");
        }
      };
      x.send();
    }

    showMute();
    showPercent();
    if (window.setInterval) { window.setInterval(poll, POLL_MS); }
    return { poll: poll };
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { percentToMidi: percentToMidi, midiToPercent: midiToPercent, init: init };
  }
  if (typeof document !== "undefined") {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", function () { init(document); });
    } else {
      init(document);
    }
  }
}());

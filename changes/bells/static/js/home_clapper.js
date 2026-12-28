/* home_clapper.js -- the home page only: each bell's centre clapper circle rings that bell.
 * The clapper swings at once (BellBand.settleDemo, the same movement as a live stroke), even
 * when muted or offline, and POST {"bell": n} to /chimes/bells/ring/ sends a test strike to the
 * concentrator channel patched to that bell.  The concentrator keeps to its volume and mute.
 * The live stroke that comes back for that tap does not restart the movement.
 * The central volume/mute knob is outside #bell-circle and is not touched. */
(function (root) {
  "use strict";

  var NS = "http://www.w3.org/2000/svg";
  var BELL_FIRST = 1;
  var BELL_LAST = 8;
  var HIT_SCALE = 1.5;             // the touch target is this much wider than the clapper, still inside the bell
  var ECHO_POLLS = 3;              // live strokes arrive with the feed's polls
  var ECHO_DELAY_MS = 2000;        // the largest channel delay (events.constants DELAY_MS_MAX)
  var DEFAULT_POLL_MS = 1000;
  var MESSAGE_MS = 4000;

  function init(doc, win) {
    var box = doc.getElementById("bell-display");
    var host = doc.getElementById("bell-circle");
    if (!box || !host || !win.BellBand) return null;
    var url = box.getAttribute("data-ring-url");
    if (!url) return null;
    var status = doc.getElementById("home-clapper-state");
    var pollMs = +host.getAttribute("data-feed-poll-ms") || DEFAULT_POLL_MS;
    var echoMs = pollMs * ECHO_POLLS + ECHO_DELAY_MS;
    var pending = {};
    var messageTimer = null;

    function now() { return win.Date.now(); }

    function csrfToken() {
      var m = /(?:^|; )csrftoken=([^;]*)/.exec(doc.cookie || "");
      if (m) return decodeURIComponent(m[1]);
      var el = doc.getElementById("home-sound-csrf");
      return el ? el.value : "";
    }

    function show(text) {
      if (!status) return;
      if (messageTimer !== null) win.clearTimeout(messageTimer);
      messageTimer = null;
      status.textContent = text;
      if (text) {
        messageTimer = win.setTimeout(function () {
          messageTimer = null;
          status.textContent = "";
        }, MESSAGE_MS);
      }
    }

    function forget(bell, entry) {
      var list = pending[bell] || [];
      var i = list.indexOf(entry);
      if (i >= 0) list.splice(i, 1);
    }

    // bell_motion.js asks this before it moves a bell for a live stroke: true = already shown
    host.clapperEcho = function (bell) {
      var t = now();
      var list = (pending[bell] || []).filter(function (e) { return t - e.at <= echoMs; });
      pending[bell] = list;
      if (!list.length) return false;
      list.shift();
      return true;
    };

    function failed(bell, entry, reply) {
      forget(bell, entry);
      if (reply && reply.error === "bell not patched") show("Bell " + bell + " is not patched to a channel");
      else show("Bell " + bell + ": concentrator not reached");
    }

    function ring(bell) {
      if (!(bell >= BELL_FIRST && bell <= BELL_LAST && bell === Math.floor(bell))) return;
      var entry = { at: now() };
      (pending[bell] = pending[bell] || []).push(entry);
      win.BellBand.settleDemo(host, bell);
      show("");
      try {
        win.fetch(url, {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
          body: JSON.stringify({ bell: bell })
        }).then(function (r) {
          return r.json().catch(function () { return null; }).then(function (reply) {
            if (!r.ok || !reply || !reply.ok) failed(bell, entry, reply);
          });
        }).catch(function () { failed(bell, entry, null); });
      } catch (e) {
        failed(bell, entry, null);
      }
    }

    function attach() {
      var pads = host.querySelectorAll(".bell-pad");
      for (var i = 0; i < pads.length; i++) {
        var pad = pads[i];
        var bell = Number(pad.getAttribute("data-bell"));
        var clap = pad.querySelector(".bell-clapper");
        if (!clap || !(bell >= BELL_FIRST && bell <= BELL_LAST)) continue;
        if (pad.querySelector(".bell-clapper-hit")) continue;

        // a fixed target at the bell's centre, so the swinging clapper does not move it away
        var hit = doc.createElementNS(NS, "circle");
        hit.setAttribute("class", "bell-clapper-hit");
        hit.setAttribute("data-ring-bell", String(bell));
        hit.setAttribute("cx", "0");
        hit.setAttribute("cy", "0");
        hit.setAttribute("r", String(Number(clap.getAttribute("r")) * HIT_SCALE));
        hit.setAttribute("fill", "transparent");
        hit.setAttribute("pointer-events", "all");
        hit.setAttribute("role", "button");
        hit.setAttribute("tabindex", "0");
        hit.setAttribute("aria-label", "Ring bell " + bell);
        var title = doc.createElementNS(NS, "title");
        title.textContent = "Ring bell " + bell;
        hit.appendChild(title);
        hit.style.cursor = "pointer";
        hit.style.touchAction = "manipulation";
        clap.style.cursor = "pointer";
        clap.style.touchAction = "manipulation";

        (function (b, target, clapper) {
          function click(ev) {
            ev.stopPropagation();
            ring(b);
          }
          target.addEventListener("click", click);
          clapper.addEventListener("click", click);
          target.addEventListener("keydown", function (ev) {
            if (ev.key === "Enter" || ev.key === " " || ev.key === "Spacebar") {
              ev.preventDefault();
              ev.stopPropagation();
              if (!ev.repeat) ring(b);
            }
          });
        })(bell, hit, clap);

        // under the bell's number, over the clapper
        pad.insertBefore(hit, pad.querySelector(".bell-num"));
      }
    }

    // kiosk_bells.js draws the bells after the page loads
    attach();
    if (win.MutationObserver) {
      new win.MutationObserver(attach).observe(host, { childList: true });
    }
    return { ring: ring, attach: attach };
  }

  var api = { init: init };
  if (typeof module === "object" && module.exports) { module.exports = api; return; }
  root.HomeClapper = api;
  if (root.document) {
    if (root.document.readyState === "loading") {
      root.document.addEventListener("DOMContentLoaded", function () { init(root.document, root); });
    } else {
      init(root.document, root);
    }
  }
})(typeof window !== "undefined" ? window : this);

/* home_sound.js -- the home page's Zynthian sound control: a rotary volume knob in the
 * middle of the 250 x 250 bell display.  The pointer on the knob's outer ring shows the
 * volume (0 % at -135 deg, about 7:30, through 12 o'clock at 50 % to +135 deg, about 4:30,
 * at 100 %).  Turning the ring, the mouse wheel or the arrow keys changes the volume; a
 * short press (no drag) on the centre, with the loudspeaker icon, mutes or unmutes.
 * Plain SVG and pointer events (no library).  Same endpoint as the Bells page's sound bar,
 * /chimes/bells/sound/ (midi_vol.js): POST JSON {"percent": 0..100, "mute": true|false} goes
 * to the Pico as {"cmd":"midi_vol",...}; GET reads the Pico's own state back (heartbeat
 * mv / mm) every few seconds, unless the knob is being turned or a change was sent a moment ago.
 */
(function () {
  "use strict";

  var POLL_MS = 5000;              // read the Pico's state back this often
  var SEND_DELAY_MS = 250;         // while turning: send at most this often, and after the last move
  var HOLD_AFTER_SEND_MS = 12000;  // do not overwrite the knob from a heartbeat older than this
  var MIN_ANGLE = -135;            // pointer angle at 0 %
  var MAX_ANGLE = 135;             // pointer angle at 100 %
  var DRAG_THRESHOLD_PX = 6;       // a press that moves less than this is a click, not a turn
  var CENTRE_FRACTION = 0.62;      // inside this fraction of the knob's radius is the mute centre
  var WHEEL_STEP = 2;              // percent per mouse wheel notch
  var KEY_STEP = 2;                // percent per arrow key press

  function clampPercent(p) {
    p = Math.round(Number(p));
    if (!isFinite(p)) { return 0; }
    return Math.max(0, Math.min(100, p));
  }

  // volume 0..100 -> pointer angle in degrees, clockwise from 12 o'clock
  function percentToAngle(p) {
    return MIN_ANGLE + (clampPercent(p) / 100) * (MAX_ANGLE - MIN_ANGLE);
  }

  // pointer angle (degrees, clockwise from 12 o'clock) -> volume 0..100; the bottom gap clamps
  function angleToPercent(a) {
    a = Number(a);
    if (!isFinite(a)) { return 0; }
    while (a > 180) { a -= 360; }
    while (a < -180) { a += 360; }
    // the bottom gap (135..180 and -180..-135): clamp to the nearer end
    var gapMid = (180 + MAX_ANGLE) / 2;          // 157.5 deg
    if (a > MAX_ANGLE) { a = a >= gapMid ? MIN_ANGLE : MAX_ANGLE; }
    if (a < MIN_ANGLE) { a = a <= -gapMid ? MAX_ANGLE : MIN_ANGLE; }
    return clampPercent(((a - MIN_ANGLE) / (MAX_ANGLE - MIN_ANGLE)) * 100);
  }

  // angle of a point around the knob centre, degrees clockwise from 12 o'clock (-180..180)
  function pointAngle(dx, dy) {
    return Math.atan2(dx, -dy) * 180 / Math.PI;
  }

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
    var knob = doc.getElementById("home-knob");
    var pointer = doc.getElementById("home-knob-pointer");
    var btn = doc.getElementById("home-mute");
    var state = doc.getElementById("home-sound-state");
    if (!knob || !pointer || !btn) { return null; }
    var muted = btn.getAttribute("aria-pressed") === "true";
    var percent = clampPercent(box.getAttribute("data-percent") || knob.getAttribute("aria-valuenow") || 0);
    var lastSent = 0;
    var sendTimer = null;
    var pendingVolume = false;
    var drag = null;               // the pointer press in progress, or null
    var win = doc.defaultView || window;

    function label() {
      return "Volume " + percent + "%" + (muted ? " (muted)" : "") +
        " \u2014 turn the ring to change it, click the centre to " + (muted ? "unmute" : "mute");
    }

    function show() {
      pointer.setAttribute("transform", "rotate(" + percentToAngle(percent).toFixed(1) + " 50 50)");
      knob.setAttribute("aria-valuenow", String(percent));
      knob.setAttribute("aria-valuetext", percent + "%" + (muted ? ", muted" : ""));
      knob.setAttribute("aria-label", label());
      knob.setAttribute("title", label());
      knob.className = "home-knob" + (muted ? " is-muted" : "") + (drag && drag.turning ? " is-turning" : "");
      var muteLabel = muted ? "Unmute sound" : "Mute sound";
      btn.setAttribute("aria-pressed", muted ? "true" : "false");
      btn.setAttribute("aria-label", muteLabel);
      btn.setAttribute("title", muteLabel);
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

    // while turning, volume changes go out at most once every SEND_DELAY_MS
  function sendVolumeSoon() {
    pendingVolume = true;
    if (sendTimer) { return; }
    sendTimer = setTimeout(function () {
      sendTimer = null;
      if (pendingVolume) {
        pendingVolume = false;
        post({ percent: percent, mute: muted });
      }
    }, SEND_DELAY_MS);
  }

  // the final value when the turn (or wheel / key run) ends
  function flushVolume() {
    if (sendTimer) { clearTimeout(sendTimer); sendTimer = null; }
    if (pendingVolume) {
      pendingVolume = false;
      post({ percent: percent, mute: muted });
    }
  }

  function setPercent(p, send) {
      p = clampPercent(p);
      if (p === percent) { return; }
      percent = p;
      show();
      if (send) { sendVolumeSoon(); }
    }

    function toggleMute() {
      muted = !muted;
      show();
      post({ mute: muted });
    }

    function centre(ev) {
      var r = knob.getBoundingClientRect();
      return { cx: r.left + r.width / 2, cy: r.top + r.height / 2, radius: r.width / 2,
               dx: ev.clientX - (r.left + r.width / 2), dy: ev.clientY - (r.top + r.height / 2) };
    }

    function onDown(ev) {
      if (ev.button != null && ev.button !== 0) { return; }
      var c = centre(ev);
      drag = {
        id: ev.pointerId,
        x0: ev.clientX, y0: ev.clientY,
        inCentre: Math.sqrt(c.dx * c.dx + c.dy * c.dy) <= c.radius * CENTRE_FRACTION,
        turning: false,
        startPercent: percent,
        startPointerAngle: pointAngle(c.dx, c.dy)
      };
      try { knob.setPointerCapture(ev.pointerId); } catch (e) { /* older browsers */ }
      if (ev.preventDefault) { ev.preventDefault(); }
    }

    function onMove(ev) {
      if (!drag || (ev.pointerId != null && drag.id != null && ev.pointerId !== drag.id)) { return; }
      var mx = ev.clientX - drag.x0, my = ev.clientY - drag.y0;
      if (!drag.turning) {
        if (Math.sqrt(mx * mx + my * my) < DRAG_THRESHOLD_PX) { return; }
        drag.turning = true;
        show();
      }
      var c = centre(ev);
      if (Math.sqrt(c.dx * c.dx + c.dy * c.dy) < 4) { return; }   // too near the centre: angle is jumpy
      if (drag.inCentre) {
        // started in the centre: a relative turn, so the volume does not jump to the finger
        var d = pointAngle(c.dx, c.dy) - drag.startPointerAngle;
        while (d > 180) { d -= 360; }
        while (d < -180) { d += 360; }
        setPercent(drag.startPercent + d / (MAX_ANGLE - MIN_ANGLE) * 100, true);
      } else {
        // started on the ring: the pointer follows the finger round the knob
        setPercent(angleToPercent(pointAngle(c.dx, c.dy)), true);
      }
      if (ev.preventDefault) { ev.preventDefault(); }
    }

    function onUp(ev) {
      if (!drag || (ev.pointerId != null && drag.id != null && ev.pointerId !== drag.id)) { return; }
      var wasTurning = drag.turning, inCentre = drag.inCentre;
      drag = null;
      try { knob.releasePointerCapture(ev.pointerId); } catch (e) { /* ignore */ }
      show();
      if (wasTurning) {
        flushVolume();
      } else if (inCentre && ev.type !== "pointercancel") {
        toggleMute();
      }
      // a short press on the ring does nothing: only the centre mutes
    }

    knob.addEventListener("pointerdown", onDown);
    knob.addEventListener("pointermove", onMove);
    knob.addEventListener("pointerup", onUp);
    knob.addEventListener("pointercancel", onUp);

    // the centre button: the pointer press is handled by the knob; a keyboard press
    // (Enter / Space) or an assistive click arrives as a click with detail 0
    btn.addEventListener("click", function (ev) {
      if (ev && ev.stopPropagation) { ev.stopPropagation(); }
      if (ev && ev.detail === 0) { toggleMute(); }
    });

    knob.addEventListener("wheel", function (ev) {
      var dy = ev.deltaY || 0;
      if (!dy) { return; }
      if (ev.preventDefault) { ev.preventDefault(); }
      setPercent(percent + (dy < 0 ? WHEEL_STEP : -WHEEL_STEP), true);
      flushVolumeSoonAfterWheel();
    }, { passive: false });

    var wheelTimer = null;
    function flushVolumeSoonAfterWheel() {
      if (wheelTimer) { clearTimeout(wheelTimer); }
      wheelTimer = setTimeout(function () { wheelTimer = null; flushVolume(); }, SEND_DELAY_MS + 50);
    }

    knob.addEventListener("keydown", function (ev) {
      var k = ev.key, step = 0;
      if (k === "ArrowUp" || k === "ArrowRight") { step = KEY_STEP; }
      else if (k === "ArrowDown" || k === "ArrowLeft") { step = -KEY_STEP; }
      else if (k === "Home") { step = -percent; if (!step) { step = 0; } }
      else if (k === "End") { step = 100 - percent; }
      else { return; }
      if (ev.preventDefault) { ev.preventDefault(); }
      if (k === "Home") { setPercent(0, true); } else if (k === "End") { setPercent(100, true); }
      else { setPercent(percent + step, true); }
      flushVolumeSoonAfterWheel();
    });

    function poll() {
      var x = new XMLHttpRequest();
      x.open("GET", url, true);
      x.onreadystatechange = function () {
        if (x.readyState !== 4 || x.status !== 200) { return; }
        var s = null;
        try { s = JSON.parse(x.responseText); } catch (e) { return; }
        if (!s || !s.available || s.stale || drag || sendTimer || pendingVolume || wheelTimer) { return; }
        if (Date.now() - lastSent < HOLD_AFTER_SEND_MS) { return; }
        muted = !!s.mute;
        percent = clampPercent(s.percent);
        show();
      };
      x.send();
    }

    show();
    poll();
    if (win.setInterval) { win.setInterval(poll, POLL_MS); }
    return { poll: poll, get: function () { return { percent: percent, mute: muted }; } };
  }

  var api = { init: init, csrfToken: csrfToken, percentToAngle: percentToAngle,
              angleToPercent: angleToPercent, pointAngle: pointAngle, clampPercent: clampPercent };
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
  if (typeof window !== "undefined") { window.HomeSound = api; }
  if (typeof document !== "undefined") {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", function () { init(document); });
    } else {
      init(document);
    }
  }
}());

/* bell_patchbay.js -- the Bells page patchbay (Option A): drag or tap a bell's plug onto a
 * concentrator channel.  Pointer Events only (no HTML5 drag and drop), one live SVG path
 * updated in requestAnimationFrame.  The plain state functions (patch, unplug, setHead,
 * cycleLead, isDefault) are also run under node by js_tests/bell_patchbay.test.js.
 *
 * state = { chan: {bell: channel|null}, head: {bell: head|null}, lead: {head: colour} }
 */
(function (global) {
  "use strict";
  var BELLS = [1, 2, 3, 4, 5, 6, 7, 8];
  var CHANNELS = [1, 2, 3, 4, 5, 6, 7, 8];
  var TAP_SLOP_PX = 6;          // a press that moves less than this is a tap
  var SVGNS = "http://www.w3.org/2000/svg";

  function copy(state) {
    return { chan: Object.assign({}, state.chan), head: Object.assign({}, state.head),
             lead: Object.assign({}, state.lead) };
  }

  function bellOn(state, ch) {
    for (var i = 0; i < BELLS.length; i++) {
      if (state.chan[BELLS[i]] === ch) return BELLS[i];
    }
    return null;
  }

  /* Patch bell onto ch.  Whatever was on ch is unplugged; the channel bell had is vacated. */
  function patch(state, bell, ch) {
    var s = copy(state);
    var other = bellOn(s, ch);
    if (other !== null && other !== bell) s.chan[other] = null;
    s.chan[bell] = ch;
    return s;
  }

  function unplug(state, bell) {
    var s = copy(state);
    s.chan[bell] = null;
    return s;
  }

  /* Put head (or null) on bell.  A head that was on another bell moves. */
  function setHead(state, bell, head) {
    var s = copy(state);
    if (head !== null) {
      for (var i = 0; i < BELLS.length; i++) {
        if (BELLS[i] !== bell && s.head[BELLS[i]] === head) s.head[BELLS[i]] = null;
      }
    }
    s.head[bell] = head;
    return s;
  }

  function cycleLead(state, head, order) {
    var s = copy(state);
    var i = order.indexOf(s.lead[head]);
    s.lead[head] = order[(i + 1) % order.length];
    return s;
  }

  function oneToOne(state) {
    var s = copy(state);
    BELLS.forEach(function (b) { s.chan[b] = b; });
    return s;
  }

  function same(a, b) {
    return JSON.stringify([a.chan, a.head, a.lead]) === JSON.stringify([b.chan, b.head, b.lead]);
  }

  var api = { patch: patch, unplug: unplug, setHead: setHead, cycleLead: cycleLead,
              oneToOne: oneToOne, bellOn: bellOn, same: same, copy: copy };
  global.BellPatchbay = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (typeof document === "undefined") return;

  function start() {
    var form = document.getElementById("patchbay-form");
    var dataEl = document.getElementById("patchbay-data");
    if (!form || !dataEl) return;
    var data = JSON.parse(dataEl.textContent);
    var LEAD_HEX = data.leadHex, ORDER = data.leadOrder;
    var saved = { chan: {}, head: {}, lead: {} };
    BELLS.forEach(function (b) {
      var d = data.bells[String(b)];
      saved.chan[b] = d.channel || null;
      saved.head[b] = d.head || null;
    });
    Object.keys(data.heads).forEach(function (h) { saved.lead[h] = data.heads[h].lead; });
    var state = copy(saved);
    var selected = null;

    var $ = function (id) { return document.getElementById(id); };
    var lane = $("pb-lane"), svg = $("pb-svg"), saveBtn = $("pb-save"), hint = $("pb-hint");

    function bellColour(b) { return data.bells[String(b)].colour; }
    function bellInk(b) { return data.bells[String(b)].ink; }
    function leadOf(b) {
      var h = state.head[b];
      return h ? state.lead[h] : null;
    }
    function cordColour(b) {
      var l = leadOf(b);
      return l ? LEAD_HEX[l] : bellColour(b);
    }
    function name(c) { return c.charAt(0).toUpperCase() + c.slice(1); }

    function el(tag, attrs, parent) {
      var e = document.createElementNS(SVGNS, tag);
      for (var k in attrs) e.setAttribute(k, attrs[k]);
      if (parent) parent.appendChild(e);
      return e;
    }

    function rel(node, edge) {
      var r = node.getBoundingClientRect(), l = lane.getBoundingClientRect();
      var y = edge === "top" ? r.top : edge === "bottom" ? r.bottom : (r.top + r.bottom) / 2;
      return { x: (r.left + r.right) / 2 - l.left, y: y - l.top };
    }

    function curve(x1, y1, x2, y2) {
      var dy = y2 - y1;
      return "M " + x1 + " " + y1 + " C " + x1 + " " + (y1 + dy * 0.55) + ", " + x2 + " " +
             (y2 - dy * 0.55) + ", " + x2 + " " + y2;
    }

    function cord(x1, y1, x2, y2, colour, dashed) {
      var d = curve(x1, y1, x2, y2);
      if (dashed) {
        el("path", { d: d, fill: "none", stroke: "#ffffff", "stroke-width": 9, "stroke-linecap": "round" }, svg);
        el("path", { d: d, fill: "none", stroke: colour, "stroke-width": 5, "stroke-dasharray": "12 9",
                     "stroke-linecap": "round" }, svg);
        return;
      }
      el("path", { d: d, fill: "none", stroke: "rgba(0,0,0,0.25)", "stroke-width": 11,
                   transform: "translate(2.5,4)" }, svg);
      el("path", { d: d, fill: "none", stroke: colour, "stroke-width": 8, "stroke-linecap": "round" }, svg);
    }

    var live = null;   // the one path drawn while dragging
    function drawLive(x1, y1, x2, y2, colour) {
      if (!live) {
        live = el("path", { fill: "none", "stroke-width": 8, "stroke-linecap": "round",
                            "stroke-dasharray": "12 9" }, svg);
      }
      live.setAttribute("d", curve(x1, y1, x2, y2));
      live.setAttribute("stroke", colour);
    }
    function clearLive() { if (live) { live.remove(); live = null; } }

    function drawCords() {
      while (svg.firstChild) svg.removeChild(svg.firstChild);
      live = null;
      BELLS.forEach(function (b) {
        var ch = state.chan[b];
        if (!ch) return;
        var top = rel($("pb-jack-" + ch), "bottom");
        var bot = rel($("pb-stub-" + b), "top");
        cord(top.x, top.y, bot.x, bot.y, cordColour(b), false);
      });
    }

    function render() {
      CHANNELS.forEach(function (ch) {
        var b = bellOn(state, ch);
        var jack = $("pb-jack-" + ch), empty = $("pb-empty-" + ch), un = $("pb-unplug-" + ch);
        if (b) {
          var c = cordColour(b), h = state.head[b];
          jack.hidden = false;
          jack.textContent = "B" + b + (h ? " · H" + h : "");
          jack.style.background = c;
          jack.style.color = (leadOf(b) === "yellow" || leadOf(b) === "white") ? "#1c1c1c" : bellInk(b);
          if (!leadOf(b)) jack.style.color = bellInk(b);
          jack.setAttribute("data-bell", b);
          empty.hidden = true;
          un.hidden = false;
        } else {
          jack.hidden = true;
          jack.removeAttribute("data-bell");
          empty.hidden = false;
          un.hidden = true;
        }
      });
      BELLS.forEach(function (b) {
        var stub = $("pb-stub-" + b);
        stub.style.background = cordColour(b);

        stub.classList.toggle("selected", selected === b);
        var sel = $("pb-head-" + b);
        sel.value = state.head[b] ? String(state.head[b]) : "";
        var lead = $("pb-lead-" + b), l = leadOf(b);
        if (l) {
          lead.className = "pb-lead";
          lead.innerHTML = "";
          var sw = document.createElement("button");
          sw.type = "button";
          sw.className = "pb-sw";
          sw.style.background = LEAD_HEX[l];
          sw.title = "Change lead colour";
          sw.setAttribute("data-lead-head", state.head[b]);
          lead.appendChild(sw);
          lead.appendChild(document.createTextNode(name(l) + " lead"));
        } else {
          lead.className = "pb-lead none";
          lead.textContent = state.head[b] ? "" : "No lead";
        }
        $("pb-chan-" + b).value = state.chan[b] ? String(state.chan[b]) : "";
      });
      Object.keys(state.lead).forEach(function (h) { $("pb-leadval-" + h).value = state.lead[h]; });
      var tray = $("pb-tray");
      Array.prototype.slice.call(tray.querySelectorAll(".pb-chip")).forEach(function (c) { c.remove(); });
      var fitted = 0;
      Object.keys(state.lead).map(Number).sort(function (a, b) { return a - b; }).forEach(function (h) {
        var on = BELLS.some(function (b) { return state.head[b] === h; });
        if (on) { fitted++; return; }
        var chip = document.createElement("div");
        chip.className = "pb-chip";
        var sw = document.createElement("button");
        sw.type = "button";
        sw.className = "pb-sw";
        sw.style.background = LEAD_HEX[state.lead[h]];
        sw.title = "Change lead colour";
        sw.setAttribute("data-lead-head", h);
        chip.appendChild(sw);
        chip.appendChild(document.createTextNode("H" + h + " "));
        var nm = document.createElement("span");
        nm.className = "nm";
        nm.textContent = name(state.lead[h]);
        chip.appendChild(nm);
        tray.appendChild(chip);
      });
      $("pb-fitted").textContent = fitted + " of " + Object.keys(state.lead).length + " fitted";
      saveBtn.classList.toggle("dirty", !same(state, saved));
      drawCords();
    }

    function say(t) { if (hint) hint.textContent = t; }

    function socketAt(x, y) {
      var node = document.elementFromPoint(x, y);
      var sock = node && node.closest ? node.closest(".pb-sock") : null;
      return sock ? Number(sock.getAttribute("data-ch")) : null;
    }

    function markTarget(ch) {
      CHANNELS.forEach(function (c) { $("pb-sock-" + c).classList.toggle("target", c === ch); });
    }

    function doPatch(bell, ch) {
      var was = bellOn(state, ch);
      state = patch(state, bell, ch);
      selected = null;
      render();
      say("Bell " + bell + " patched to CH " + ch +
          (was && was !== bell ? " (bell " + was + " unplugged)" : "") + ". Press Save & Push to Pico.");
    }

    function doUnplug(bell) {
      var ch = state.chan[bell];
      state = unplug(state, bell);
      selected = null;
      render();
      if (ch) say("Bell " + bell + " unplugged from CH " + ch + ". Press Save & Push to Pico.");
    }

    /* ---- pointer drag / tap ---- */
    var drag = null, raf = 0;
    function onDown(ev) {
      var t = ev.target;
      var stub = t.closest ? t.closest(".pb-stub") : null;
      var jack = t.closest ? t.closest(".pb-jack") : null;
      if (!stub && !jack) return;
      if (ev.button !== undefined && ev.button !== 0) return;
      var bell = stub ? Number(stub.getAttribute("data-stub")) : Number(jack.getAttribute("data-bell"));
      if (!bell) return;
      drag = { bell: bell, fromJack: !!jack, x0: ev.clientX, y0: ev.clientY,
               x: ev.clientX, y: ev.clientY, moved: false, id: ev.pointerId };
      try { (stub || jack).setPointerCapture(ev.pointerId); } catch (e) {}
      ev.preventDefault();
    }

    function frame() {
      raf = 0;
      if (!drag || !drag.moved) return;
      var l = lane.getBoundingClientRect();
      var from = rel($("pb-stub-" + drag.bell), "top");
      drawLive(drag.x - l.left, drag.y - l.top, from.x, from.y, cordColour(drag.bell));
      markTarget(socketAt(drag.x, drag.y));
    }

    function onMove(ev) {
      if (!drag || ev.pointerId !== drag.id) return;
      drag.x = ev.clientX;
      drag.y = ev.clientY;
      if (!drag.moved && Math.abs(drag.x - drag.x0) + Math.abs(drag.y - drag.y0) > TAP_SLOP_PX) drag.moved = true;
      if (drag.moved && !raf) raf = requestAnimationFrame(frame);
      if (drag.moved) ev.preventDefault();
    }

    function onUp(ev) {
      if (!drag || ev.pointerId !== drag.id) return;
      var d = drag;
      drag = null;
      if (raf) { cancelAnimationFrame(raf); raf = 0; }
      clearLive();
      markTarget(null);
      var ch = socketAt(ev.clientX, ev.clientY);
      if (!d.moved) {                       // a tap
        if (d.fromJack) { doUnplug(d.bell); return; }
        selected = selected === d.bell ? null : d.bell;
        render();
        say(selected ? "Bell " + selected + " selected: tap a channel to patch it." : "");
        return;
      }
      if (ch) { doPatch(d.bell, ch); return; }
      if (d.fromJack) { doUnplug(d.bell); return; }
      render();
    }

    form.addEventListener("pointerdown", onDown);
    form.addEventListener("pointermove", onMove);
    form.addEventListener("pointerup", onUp);
    form.addEventListener("pointercancel", function () { drag = null; clearLive(); markTarget(null); });

    /* tap a socket while a bell is selected */
    $("pb-rack").addEventListener("click", function (ev) {
      var un = ev.target.closest(".pb-unplug");
      if (un) {
        var b = bellOn(state, Number(un.getAttribute("data-unplug")));
        if (b) doUnplug(b);
        return;
      }
      if (selected === null) return;
      var sock = ev.target.closest(".pb-sock");
      if (sock && !ev.target.closest(".pb-jack")) doPatch(selected, Number(sock.getAttribute("data-ch")));
    });

    form.addEventListener("keydown", function (ev) {
      var stub = ev.target.closest && ev.target.closest(".pb-stub");
      if (stub && (ev.key === "Enter" || ev.key === " ")) {
        var b = Number(stub.getAttribute("data-stub"));
        selected = selected === b ? null : b;
        render();
        ev.preventDefault();
      }
    });

    form.addEventListener("change", function (ev) {
      var sel = ev.target;
      if (!sel.classList || !sel.classList.contains("pb-head")) return;
      var bell = Number(sel.id.replace("pb-head-", ""));
      state = setHead(state, bell, sel.value ? Number(sel.value) : null);
      render();
    });

    form.addEventListener("click", function (ev) {
      var sw = ev.target.closest && ev.target.closest("[data-lead-head]");
      if (!sw) return;
      state = cycleLead(state, sw.getAttribute("data-lead-head"), ORDER);
      render();
    });

    $("pb-default").addEventListener("click", function () {
      state = oneToOne(state);
      selected = null;
      render();
      say("Every bell on its own channel number. Press Save & Push to Pico.");
    });

    window.addEventListener("resize", drawCords);
    window.addEventListener("load", drawCords);
    render();

    /* ---- live status and mimic LEDs ---- */
    function status() {
      fetch("/api/serial-status/", { cache: "no-store" }).then(function (r) { return r.json(); })
        .then(function (d) {
          var hb = (d.heartbeat || {}).body || {};
          $("pb-uid").textContent = hb.uid ? String(hb.uid).slice(-6) : "–";
          $("pb-live-map").textContent = (hb.bm || []).join(", ") || "–";
          var ok = d.connected !== false && !d.stale && !!d.heartbeat;
          $("pb-usb").textContent = ok ? "USB OK" : "USB –";
        }).catch(function () {});
    }
    status();
    setInterval(status, 3000);

    function cssColour(rgb) {
      var m = Math.max(rgb[0], rgb[1], rgb[2]);
      if (m <= 0) return "#222";
      var k = 255 / m;
      return "rgb(" + Math.round(rgb[0] * k) + "," + Math.round(rgb[1] * k) + "," + Math.round(rgb[2] * k) + ")";
    }
    function leds() {
      fetch("/events/api/leds/", { cache: "no-store" }).then(function (r) { return r.json(); })
        .then(function (d) {
          var liveOn = !!(d && d.live && d.panel);
          $("pb-live").classList.toggle("on", liveOn);
          if (!liveOn) return;
          var p = d.panel;
          /* panel: [link, ch1, ch2, ..., heartbeat]; channel k is index k when it is there */
          var nch = p.length - 2;
          if (nch >= 1) $("pb-nch").textContent = String(nch);
          CHANNELS.forEach(function (ch) {
            var dot = $("pb-led-" + ch);
            if (ch <= nch && p[ch]) dot.style.background = cssColour(p[ch]);
            else dot.style.background = "#3a3f44";
          });
        })
        .catch(function () {})
        .then(function () { setTimeout(leds, 250); });
    }
    leds();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})(typeof window !== "undefined" ? window : globalThis);

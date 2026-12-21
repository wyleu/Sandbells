/* channel_map.js -- the Bells page's channel mapping form: picking a bell or head that another row
 * already has swaps the two rows, and a row's colour swatch, cable name, note, MIDI note
 * and the colour of its bell picker follow its bell.  The view does the
 * same swap again if this does not run (bells/channel_mapping.py resolve_swaps).
 * applyPick is plain, so js_tests/channel_map.test.js runs it under node. */
(function (global) {
  var NONE = "";

  /* values: the picker values of every row, in row order.  row has just been given value, and had
   * previous.  -> the new values: when another row already has value, it takes previous. */
  function applyPick(values, row, value, previous) {
    var out = values.slice();
    out[row] = value;
    if (value === NONE) return { values: out, swapped: -1 };
    for (var i = 0; i < out.length; i++) {
      if (i !== row && out[i] === value) {
        out[i] = previous;
        return { values: out, swapped: i };
      }
    }
    return { values: out, swapped: -1 };
  }

  function wire(doc) {
    var form = doc.getElementById("channel-map-form");
    if (!form) return;
    var data = JSON.parse(doc.getElementById("bell-data").textContent);
    var rows = Array.prototype.slice.call(form.querySelectorAll(".map-row"));
    var note = doc.getElementById("swap-note");

    function show(kind, text) { if (note) note.textContent = text; }

    function paint(row) {
      var bell = row.querySelector("select.bell-pick").value;
      var swatch = row.querySelector(".swatch");
      var cable = row.querySelector(".cable");
      var pitch = row.querySelector(".pitch");
      var sel = row.querySelector("select.bell-pick");
      var d = data[bell];
      swatch.style.background = d ? d.colour : "transparent";
      cable.textContent = d ? d.cable : "no bell";
      if (pitch) pitch.textContent = d ? d.note + ", MIDI " + d.midi : "";
      sel.style.background = d ? d.colour : "";
      sel.style.color = d ? d.ink : "";
    }

    function remember(kind) {
      rows.forEach(function (row) {
        var sel = row.querySelector("select." + kind + "-pick");
        sel.setAttribute("data-prev", sel.value);
      });
    }

    function onChange(kind, index) {
      var sels = rows.map(function (r) { return r.querySelector("select." + kind + "-pick"); });
      var values = sels.map(function (s) { return s.value; });
      var previous = sels[index].getAttribute("data-prev") || NONE;
      var r = applyPick(values, index, values[index], previous);
      r.values.forEach(function (v, i) { sels[i].value = v; });
      remember(kind);
      rows.forEach(paint);
      show(kind, r.swapped < 0 ? "" :
        "Swapped with channel " + (r.swapped + 1) + ": it now has the " + kind + " this row had.");
    }

    function syncDelay(row) {
      var range = row.querySelector("input.delay-range");
      var num = row.querySelector("input.delay-num");
      if (!range || !num) return;
      range.addEventListener("input", function () { num.value = range.value; });
      num.addEventListener("input", function () {
        var v = parseInt(num.value, 10);
        if (!isNaN(v)) {
          var min = parseInt(range.min || "0", 10);
          var max = parseInt(range.max || "2000", 10);
          if (v < min) v = min;
          if (v > max) v = max;
          range.value = String(v);
        }
      });
    }

    ["bell", "head"].forEach(function (kind) {
      remember(kind);
      rows.forEach(function (row, i) {
        row.querySelector("select." + kind + "-pick").addEventListener("change", function () { onChange(kind, i); });
      });
    });
    rows.forEach(function (row) {
      paint(row);
      syncDelay(row);
    });
  }

  global.ChannelMap = { applyPick: applyPick, wire: wire, NONE: NONE };
  if (typeof document !== "undefined" && document.getElementById) {
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", function () { wire(document); });
    else wire(document);
  }
})(typeof window !== "undefined" ? window : this);

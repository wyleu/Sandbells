// node --test changes/bells/js_tests/  -- channel_map.js: picking a bell or head that another row has swaps the two rows.
// The view does the same swap again (bells/channel_mapping.py resolve_swaps; tests_channel_mapping.py).
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function load() {
  const win = {};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "..", "static", "js", "channel_map.js"), "utf8"), { window: win });
  return win.ChannelMap;
}

test("channel_map.js: a bell another row has is swapped, not duplicated", () => {
  const CM = load();
  // rows 1..4 hold bells 8, 1, 2, none; row 1 is given bell 2 (it had 8)
  const r = CM.applyPick(["2", "1", "2", ""], 0, "2", "8");
  assert.deepEqual(r.values, ["2", "1", "8", ""]);
  assert.equal(r.swapped, 2);
});

test("channel_map.js: a free bell just moves; the row it left is not touched", () => {
  const CM = load();
  const r = CM.applyPick(["5", "1", "2", ""], 0, "5", "8");
  assert.deepEqual(r.values, ["5", "1", "2", ""]);
  assert.equal(r.swapped, -1);
});

test("channel_map.js: none is never a clash, and the same value picked again changes nothing", () => {
  const CM = load();
  assert.deepEqual(CM.applyPick(["", "", "3"], 0, "", "4").values, ["", "", "3"]);
  assert.equal(CM.applyPick(["", "", "3"], 0, "", "4").swapped, -1);
  const again = CM.applyPick(["3", "1"], 0, "3", "3");
  assert.deepEqual(again.values, ["3", "1"]);
});

test("channel_map.js: a swap with a row holding none gives that row none", () => {
  const CM = load();
  const r = CM.applyPick(["1", "1"], 0, "1", "");
  assert.deepEqual(r.values, ["1", ""]);
});

test("channel_map.js: loading it without a page does nothing", () => {
  assert.equal(typeof load().wire, "function");
});

// A very small stand-in for the page: enough to see the swatch and cable name follow the bell picker.
function fakePage(initialBells, initialHeads) {
  const handlers = [];
  const mkSelect = (value) => {
    const attrs = {};
    const s = { value, style: {}, listeners: {},
      getAttribute: (k) => (k in attrs ? attrs[k] : null), setAttribute: (k, v) => { attrs[k] = v; },
      addEventListener: (ev, fn) => { s.listeners[ev] = fn; } };
    return s;
  };
  const rows = initialBells.map((b, i) => {
    const row = { bell: mkSelect(b), head: mkSelect(initialHeads[i]), swatch: { style: {} }, cable: { textContent: "" } };
    row.querySelector = (sel) => ({ "select.bell-pick": row.bell, "select.head-pick": row.head,
                                     ".swatch": row.swatch, ".cable": row.cable })[sel];
    return row;
  });
  const note = { textContent: "" };
  const data = { textContent: JSON.stringify({ 1: { colour: "#ff0000", cable: "red" }, 8: { colour: "#a0a0a0", cable: "grey" } }) };
  const form = { querySelectorAll: () => rows };
  const doc = { getElementById: (id) => ({ "channel-map-form": form, "bell-data": data, "swap-note": note })[id] || null };
  return { rows, note, doc, handlers };
}

test("channel_map.js: the swatch and cable name follow the bell picker, and a clash swaps live", () => {
  const CM = load();
  const p = fakePage(["8", "1", ""], ["11", "12", ""]);
  CM.wire(p.doc);
  assert.equal(p.rows[0].swatch.style.background, "#a0a0a0");
  assert.equal(p.rows[0].cable.textContent, "grey");
  assert.equal(p.rows[2].swatch.style.background, "transparent");
  assert.equal(p.rows[2].cable.textContent, "no bell");
  // row 3 is given bell 1, which row 2 has: row 2 gets what row 3 had (none)
  p.rows[2].bell.value = "1";
  p.rows[2].bell.listeners.change();
  assert.equal(p.rows[1].bell.value, "");
  assert.equal(p.rows[1].cable.textContent, "no bell");
  assert.equal(p.rows[2].swatch.style.background, "#ff0000");
  assert.match(p.note.textContent, /Swapped with channel 2/);
  // heads swap too
  p.rows[0].head.value = "12";
  p.rows[0].head.listeners.change();
  assert.equal(p.rows[1].head.value, "11");
});

test("channel_map.js: delay slider and number input stay in sync", () => {
  const CM = load();
  const mkInput = (value, extra = {}) => {
    const inp = Object.assign({ value: String(value), listeners: {} }, extra);
    inp.addEventListener = (ev, fn) => { inp.listeners[ev] = fn; };
    return inp;
  };
  const p = fakePage(["8", "1"], ["11", "12"]);
  p.rows.forEach((row) => {
    row.range = mkInput("0", { min: "0", max: "2000" });
    row.num = mkInput("0");
    const orig = row.querySelector;
    row.querySelector = (sel) => {
      if (sel === "input.delay-range") return row.range;
      if (sel === "input.delay-num") return row.num;
      return orig(sel);
    };
  });
  CM.wire(p.doc);
  // Dragging slider updates numeric input
  p.rows[0].range.value = "175";
  p.rows[0].range.listeners.input();
  assert.equal(p.rows[0].num.value, "175");
  // Typing exact ms updates slider
  p.rows[1].num.value = "423";
  p.rows[1].num.listeners.input();
  assert.equal(p.rows[1].range.value, "423");
});

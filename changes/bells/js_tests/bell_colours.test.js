// node --test changes/bells/js_tests/  -- bell_band.js: the colours of the eight bells are worked out
// from BELL_IDENTITY (name, hue, saturation, lightness), not listed.  Python's bell_colour.py has the same
// rule; tests_bell_colour.py runs this file under node and compares the two.
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const CABLE_ORDER = ["red", "orange", "yellow", "green", "blue", "purple", "pink", "grey"];
const HEX = /^#[0-9a-f]{6}$/;
const MIN_CHANNEL_GAP = 40;           // pink and red, or two neighbours on the wheel, differ by this much in some channel

function load() {
  const win = {};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "..", "static", "js", "bell_band.js"), "utf8"),
    { window: win, document: {}, requestAnimationFrame: () => 0 });
  return win.BellBand;
}
const rgb = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));

test("bell_band.js: the eight bells are the eight cables, in order", () => {
  const BB = load();
  assert.deepEqual([1, 2, 3, 4, 5, 6, 7, 8].map((n) => BB.BELL_IDENTITY[n].name), CABLE_ORDER);
  assert.deepEqual(Object.keys(BB.BELL_COLOURS).map(Number), [1, 2, 3, 4, 5, 6, 7, 8]);
});

test("bell_band.js: every bell's colour is a hex colour made from its identity", () => {
  const BB = load();
  for (let n = 1; n <= 8; n++) assert.match(BB.BELL_COLOURS[n], HEX, "bell " + n);
  // the three corners of the wheel are exact whatever the rounding
  assert.equal(BB.BELL_COLOURS[1], "#ff0000", "hue 0, full saturation, half lightness is red");
  assert.equal(BB.BELL_COLOURS[4], "#00ff00", "hue 120 is green");
});

test("bell_band.js: grey has no hue, so red = green = blue; the others do not", () => {
  const BB = load();
  const [r, g, b] = rgb(BB.BELL_COLOURS[8]);
  assert.equal(BB.BELL_IDENTITY[8].sat, 0);
  assert.ok(r === g && g === b, "grey is grey");
  for (let n = 1; n <= 7; n++) {
    const c = rgb(BB.BELL_COLOURS[n]);
    assert.ok(Math.max(...c) - Math.min(...c) > 0, "bell " + n + " is a colour");
  }
});

test("bell_band.js: pink is lighter than red and differs from it; no two bells are the same colour", () => {
  const BB = load();
  const red = rgb(BB.BELL_COLOURS[1]), pink = rgb(BB.BELL_COLOURS[7]);
  assert.ok(Math.min(...pink) > Math.min(...red), "pink has some of every channel: light");
  assert.equal(new Set(Object.values(BB.BELL_COLOURS)).size, 8);
  for (let a = 1; a <= 8; a++) for (let b = a + 1; b <= 8; b++) {
    const gap = Math.max(...rgb(BB.BELL_COLOURS[a]).map((v, i) => Math.abs(v - rgb(BB.BELL_COLOURS[b])[i])));
    assert.ok(gap >= MIN_CHANNEL_GAP, BB.BELL_IDENTITY[a].name + " and " + BB.BELL_IDENTITY[b].name);
  }
});

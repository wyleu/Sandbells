// node --test changes/bells/js_tests/  -- midi_vol.js: the Zynthian Sound bar's 0-100 % <-> MIDI 0-127 mapping
// (the same rounding as bells/midi_vol.py percent_to_midi / midi_to_percent).
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const MV = require(path.join(__dirname, "..", "static", "js", "midi_vol.js"));

test("percent to MIDI ends and middle", () => {
  assert.equal(MV.percentToMidi(0), 0);
  assert.equal(MV.percentToMidi(100), 127);
  assert.equal(MV.percentToMidi(50), 64);
  assert.equal(MV.percentToMidi(150), 127);
  assert.equal(MV.percentToMidi(-3), 0);
});

test("MIDI to percent", () => {
  assert.equal(MV.midiToPercent(0), 0);
  assert.equal(MV.midiToPercent(127), 100);
  assert.equal(MV.midiToPercent(64), 50);
});

test("every percent survives the round trip", () => {
  for (let p = 0; p <= 100; p++) {
    assert.equal(MV.midiToPercent(MV.percentToMidi(p)), p);
  }
});

// node --test changes/bells/js_tests/  -- home_sound.js: the home page rotary volume knob's
// volume <-> pointer angle mapping (0 % at -135 deg, 50 % at 0 deg, 100 % at +135 deg).
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const H = require(path.join(__dirname, "..", "static", "js", "home_sound.js"));

test("percent to pointer angle", () => {
  assert.equal(H.percentToAngle(0), -135);
  assert.equal(H.percentToAngle(25), -67.5);
  assert.equal(H.percentToAngle(50), 0);
  assert.equal(H.percentToAngle(75), 67.5);
  assert.equal(H.percentToAngle(100), 135);
  assert.equal(H.percentToAngle(140), 135);
  assert.equal(H.percentToAngle(-5), -135);
});

test("pointer angle to percent", () => {
  assert.equal(H.angleToPercent(-135), 0);
  assert.equal(H.angleToPercent(0), 50);
  assert.equal(H.angleToPercent(135), 100);
  assert.equal(H.angleToPercent(67.5), 75);
});

test("the bottom gap clamps to the nearer end", () => {
  assert.equal(H.angleToPercent(150), 100);
  assert.equal(H.angleToPercent(170), 0);
  assert.equal(H.angleToPercent(180), 0);
  assert.equal(H.angleToPercent(-150), 0);
  assert.equal(H.angleToPercent(-170), 100);
  assert.equal(H.angleToPercent(-180), 100);
  assert.equal(H.angleToPercent(360 - 90), 17);     // wrapped angles are normalised
});

test("every percent survives the round trip", () => {
  for (let p = 0; p <= 100; p++) {
    assert.equal(H.angleToPercent(H.percentToAngle(p)), p);
  }
});

test("point angle around the knob centre, clockwise from 12 o'clock", () => {
  assert.equal(H.pointAngle(0, -10), 0);
  assert.equal(H.pointAngle(10, 0), 90);
  assert.equal(H.pointAngle(-10, 0), -90);
  assert.equal(Math.abs(H.pointAngle(0, 10)), 180);
});

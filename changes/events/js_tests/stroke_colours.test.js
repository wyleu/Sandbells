// node --test: the Strokes page beat marks take the colour of the bell that rang (stroke_colours.js)
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const sc = require(path.join(__dirname, "..", "templates", "events", "stroke_colours.js"));

// stand-in colours: the rule is tested, not the real hex values
const COLOURS = { "1": "colour-of-bell-1", "2": "colour-of-bell-2", "8": "colour-of-bell-8" };
const el = () => ({ className: "", style: {} });

test("a stroke takes the colour of its bell, by number or as the JSON key", () => {
  assert.equal(sc.colourFor(1, COLOURS), COLOURS["1"]);
  assert.equal(sc.colourFor("2", COLOURS), COLOURS["2"]);
  assert.equal(sc.colourFor(8, COLOURS), COLOURS["8"]);
});

test("a stroke with no known bell gets no colour", () => {
  assert.equal(sc.colourFor(null, COLOURS), null);
  assert.equal(sc.colourFor(undefined, COLOURS), null);
  assert.equal(sc.colourFor(3, COLOURS), null);          // a bell the table does not have
  assert.equal(sc.colourFor(1, null), null);             // no colours on the page
});

test("paint: mark and bar get the bell's colour; the bar keeps its CSS opacity", () => {
  const mark = el(), bar = el();
  mark.className = "beat-mark"; bar.className = "beat-bar";
  assert.equal(sc.paint(mark, bar, 2, COLOURS), COLOURS["2"]);
  assert.equal(mark.style.background, COLOURS["2"]);
  assert.equal(bar.style.background, COLOURS["2"]);
  assert.equal(bar.style.opacity, undefined);
  assert.equal(mark.className, "beat-mark");
});

test("paint: no known bell -> both marked unknown, nothing filled in", () => {
  const mark = el(), bar = el();
  mark.className = "beat-mark"; bar.className = "beat-bar";
  assert.equal(sc.paint(mark, bar, null, COLOURS), null);
  assert.equal(mark.className, "beat-mark " + sc.UNKNOWN);
  assert.equal(bar.className, "beat-bar " + sc.UNKNOWN);
  assert.deepEqual(mark.style, {});
  assert.deepEqual(bar.style, {});
});

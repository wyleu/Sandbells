// node --test: bell_patchbay.js state rules for the Bells page patchbay.
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function load() {
  const win = {};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "..", "static", "js", "bell_patchbay.js"), "utf8"),
                     { window: win });
  return win.BellPatchbay;
}

function base() {
  return {
    chan: { 1: 1, 2: null, 3: null, 4: 2, 5: 3, 6: 4, 7: null, 8: null },
    head: { 1: 4, 2: null, 3: null, 4: 6, 5: 7, 6: 5, 7: null, 8: 3 },
    lead: { 1: "red", 2: "orange", 3: "grey", 4: "red", 5: "purple", 6: "green", 7: "blue",
            8: "grey", 9: "black", 10: "white" },
  };
}

test("dropping a bell on an empty channel patches it and leaves the others", () => {
  const PB = load();
  const s = PB.patch(base(), 8, 5);
  assert.equal(s.chan[8], 5);
  assert.equal(s.chan[1], 1);
  assert.equal(PB.bellOn(s, 5), 8);
});

test("dropping on an occupied channel unplugs the bell that was there", () => {
  const PB = load();
  const s = PB.patch(base(), 8, 2);          // CH 2 had bell 4
  assert.equal(s.chan[8], 2);
  assert.equal(s.chan[4], null);
  assert.equal(PB.bellOn(s, 2), 8);
});

test("moving a patched bell vacates its old channel", () => {
  const PB = load();
  const s = PB.patch(base(), 6, 7);          // bell 6 was on CH 4
  assert.equal(s.chan[6], 7);
  assert.equal(PB.bellOn(s, 4), null);
});

test("moving onto an occupied channel does both: old channel vacated, occupant unplugged", () => {
  const PB = load();
  const s = PB.patch(base(), 1, 3);          // bell 1 on CH 1 -> CH 3, which had bell 5
  assert.equal(PB.bellOn(s, 1), null);
  assert.equal(s.chan[5], null);
  assert.equal(s.chan[1], 3);
});

test("dropping a bell back on its own channel changes nothing", () => {
  const PB = load();
  const b = base();
  assert.ok(PB.same(PB.patch(b, 4, 2), b));
});

test("unplug returns the bell's plug to its card", () => {
  const PB = load();
  const s = PB.unplug(base(), 5);
  assert.equal(s.chan[5], null);
  assert.equal(PB.bellOn(s, 3), null);
});

test("a head picked for another bell moves there", () => {
  const PB = load();
  const s = PB.setHead(base(), 2, 3);        // head 3 was on bell 8
  assert.equal(s.head[2], 3);
  assert.equal(s.head[8], null);
  const t = PB.setHead(s, 2, null);
  assert.equal(t.head[2], null);
});

test("lead colour cycles through the 10-colour pack and wraps", () => {
  const PB = load();
  const order = ["red", "orange", "yellow", "green", "blue", "purple", "pink", "grey", "black", "white"];
  let s = base();
  s = PB.cycleLead(s, 10, order);
  assert.equal(s.lead[10], "red");
  s = PB.cycleLead(s, 1, order);
  assert.equal(s.lead[1], "orange");
});

test("1:1 Default puts every bell on its own channel number", () => {
  const PB = load();
  const s = PB.oneToOne(base());
  for (let b = 1; b <= 8; b++) assert.equal(s.chan[b], b);
  assert.equal(JSON.stringify(s.head), JSON.stringify(base().head));
});

test("state functions do not change the state they are given", () => {
  const PB = load();
  const b = base();
  const before = JSON.stringify(b);
  PB.patch(b, 8, 2); PB.unplug(b, 1); PB.setHead(b, 2, 3); PB.oneToOne(b);
  assert.equal(JSON.stringify(b), before);
});

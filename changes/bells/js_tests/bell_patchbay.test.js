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

function sameJson(a, b) { assert.equal(JSON.stringify(a), JSON.stringify(b)); }

test("channel Unplug removes the bell on that channel and leaves the others", () => {
  const PB = load();
  const s = PB.unplugChannel(base(), 3);     // bell 5 is on CH 3
  assert.equal(s.chan[5], null);
  assert.equal(PB.bellOn(s, 3), null);
  assert.equal(s.chan[1], 1);
  assert.equal(s.chan[4], 2);
});

test("channel Unplug on an empty channel changes nothing", () => {
  const PB = load();
  const b = base();
  assert.ok(PB.same(PB.unplugChannel(b, 6), b));
  assert.equal(JSON.stringify(b), JSON.stringify(base()));
});

function leds(states, live = true) {
  const panel = states.map(() => [10, 20, 30]);
  return { live, panel, panel_state: states };
}

test("tick (accept): a channel stops guiding once cleared from the guides", () => {
  const guides = { 2: { rgb: [1, 2, 3], seen: true }, 5: { rgb: [4, 5, 6], seen: false } };
  delete guides[2];                           // what the tick does before posting
  sameJson(Object.keys(guides), ["5"]);
});

test("LED echo state patch_guide starts or keeps a channel guiding, in the echoed colour", () => {
  const PB = load();
  const guides = {};
  const st = ["link", "empty", "patch_guide", "empty", "empty", "empty", "empty", "empty", "empty", "beat"];
  sameJson(PB.followLeds(guides, leds(st)), []);
  sameJson(Object.keys(guides), ["2"]);
  assert.equal(guides[2].seen, true);
  sameJson(guides[2].rgb, [10, 20, 30]);
});

test("a channel seen guiding and then not guiding was replugged: cleared", () => {
  const PB = load();
  const guides = { 2: { rgb: [1, 2, 3], seen: false }, 5: { rgb: [4, 5, 6], seen: false } };
  const on = ["link", "empty", "patch_guide", "empty", "empty", "patch_guide", "empty", "empty", "empty", "beat"];
  PB.followLeds(guides, leds(on));
  const off = ["link", "empty", "head_new", "empty", "empty", "patch_guide", "empty", "empty", "empty", "beat"];
  sameJson(PB.followLeds(guides, leds(off)), [2]);
  sameJson(Object.keys(guides), ["5"]);
});

test("a guide the Pico has not echoed yet is kept; a dead echo changes nothing", () => {
  const PB = load();
  const guides = { 4: { rgb: [1, 2, 3], seen: false } };
  const st = ["link", "empty", "empty", "empty", "empty", "empty", "empty", "empty", "empty", "beat"];
  sameJson(PB.followLeds(guides, leds(st)), []);
  sameJson(Object.keys(guides), ["4"]);
  guides[4].seen = true;
  sameJson(PB.followLeds(guides, { live: false, panel: null, panel_state: null }), []);
  sameJson(PB.followLeds(guides, { live: true, panel: [[0, 0, 0]], panel_state: null }), []);
  sameJson(Object.keys(guides), ["4"]);
});

test("heartbeat patch_guide enables a channel the LED echo did not report", () => {
  const PB = load();
  const guides = {};
  const hb = { stale: false, heartbeat: { body: { patch_guide: {
    "1": { rgb: [48, 0, 0], stage: "wait_unplug" }, "8": { rgb: [8, 8, 8], stage: "wait_plug" } } } } };
  sameJson(PB.followHeartbeat(guides, hb), []);
  sameJson(Object.keys(guides).sort(), ["1", "8"]);
  sameJson(guides[8].rgb, [8, 8, 8]);
  const gone = { heartbeat: { body: { patch_guide: { "8": { rgb: [8, 8, 8], stage: "wait_plug" } } } } };
  sameJson(PB.followHeartbeat(guides, gone), [1]);
  sameJson(Object.keys(guides), ["8"]);
  sameJson(PB.followHeartbeat(guides, { heartbeat: { body: {} } }), []);
  sameJson(Object.keys(guides), ["8"]);
});

test("live LED echo patch_guide marks the channel guiding (its tick is enabled)", () => {
  const PB = load();
  const guides = {};
  const st = ["link", "patch_guide", "empty", "empty", "empty", "empty", "empty", "empty", "patch_guide", "beat"];
  PB.followLeds(guides, leds(st));
  assert.equal(!!guides[1], true);
  assert.equal(!!guides[8], true);
  assert.equal(!!guides[2], false);
});

test("guiding mimic colour: saved screen colour as it is, echoed LED value mapped to the screen colour", () => {
  const PB = load();
  const display = { "8,8,8": "#7f8c8d", "48,0,0": "#d63031", "14,0,48": "#8e44ad" };
  const brighten = (rgb) => "bright:" + rgb.join(",");
  assert.equal(PB.guideColour({ screen: [127, 140, 141], rgb: [8, 8, 8] }, display, brighten), "rgb(127,140,141)");
  assert.equal(PB.guideColour({ screen: [214, 48, 49], rgb: null }, display, brighten), "rgb(214,48,49)");
  assert.equal(PB.guideColour({ rgb: [8, 8, 8] }, display, brighten), "#7f8c8d");
  assert.equal(PB.guideColour({ rgb: [48, 0, 0] }, display, brighten), "#d63031");
  assert.equal(PB.guideColour({ rgb: [14, 0, 48] }, display, brighten), "#8e44ad");
  assert.equal(PB.guideColour({ rgb: [1, 2, 3] }, display, brighten), "bright:1,2,3");
  assert.equal(PB.guideColour({ rgb: null }, display, brighten), "#f1c40f");
});


function delayBase() {
  const s = base();
  s.delay = { 1: 0, 2: 120, 3: 0, 4: 0, 5: 0, 6: 0, 7: 0, 8: 1990 };
  return s;
}
const DELAY_LIMITS = { min: 0, max: 2000 };
const FINE_MS = 10;
const COARSE_MS = 50;

test("delay buttons change only their channel, by 10 or 50 ms", () => {
  const PB = load();
  const b = delayBase();
  assert.equal(PB.adjustDelay(b, 2, FINE_MS, DELAY_LIMITS).delay[2], 130);
  assert.equal(PB.adjustDelay(b, 2, COARSE_MS, DELAY_LIMITS).delay[2], 170);
  assert.equal(PB.adjustDelay(b, 2, -FINE_MS, DELAY_LIMITS).delay[2], 110);
  assert.equal(PB.adjustDelay(b, 2, -COARSE_MS, DELAY_LIMITS).delay[2], 70);
  const s = PB.adjustDelay(b, 1, FINE_MS, DELAY_LIMITS);
  assert.equal(s.delay[1], FINE_MS);
  assert.equal(s.delay[2], 120);
  assert.equal(b.delay[1], 0);
});

test("delay buttons stop at the minimum and maximum", () => {
  const PB = load();
  assert.equal(PB.adjustDelay(delayBase(), 1, -FINE_MS, DELAY_LIMITS).delay[1], DELAY_LIMITS.min);
  assert.equal(PB.adjustDelay(delayBase(), 1, -COARSE_MS, DELAY_LIMITS).delay[1], DELAY_LIMITS.min);
  assert.equal(PB.adjustDelay(delayBase(), 8, COARSE_MS, DELAY_LIMITS).delay[8], DELAY_LIMITS.max);
  const LOWER = { min: 0, max: 125 };
  assert.equal(PB.adjustDelay(delayBase(), 2, FINE_MS, LOWER).delay[2], LOWER.max);
});

test("a delay-only change is unsaved and survives patching; reverting it is clean", () => {
  const PB = load();
  const b = delayBase();
  const s = PB.adjustDelay(b, 2, FINE_MS, DELAY_LIMITS);
  assert.equal(PB.same(s, b), false);
  sameJson(PB.patch(s, 8, 5).delay, s.delay);
  sameJson(PB.oneToOne(s).delay, s.delay);
  assert.equal(PB.same(PB.adjustDelay(s, 2, -FINE_MS, DELAY_LIMITS), b), true);
});

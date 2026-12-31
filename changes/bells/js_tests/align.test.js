// node --test changes/bells/js_tests/  -- align.js (the sandheads page) against a fake DOM and a fake WebSocket
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const SRC = fs.readFileSync(path.join(__dirname, "..", "static", "js", "align.js"), "utf8");
const RECONNECT_SRC = fs.readFileSync(path.join(__dirname, "..", "static", "js", "reconnect_delay.js"), "utf8");
const SCHEMA = "sand.panel/v1";

class Ctx {                       // canvas 2d recorder
  constructor() { this.calls = []; }
}
for (const m of ["fillRect", "moveTo", "lineTo", "beginPath", "closePath", "setLineDash", "drawImage"]) {
  Ctx.prototype[m] = function (...a) { this.calls.push([m, ...a]); };
}
// text keeps the colour it was drawn in as a last item: fillText [.., fillStyle], strokeText [.., strokeStyle (the halo)]
Ctx.prototype.fillText = function (...a) { this.calls.push(["fillText", ...a, this.fillStyle]); };
Ctx.prototype.strokeText = function (...a) { this.calls.push(["strokeText", ...a, this.strokeStyle]); };
Ctx.prototype.stroke = function () { this.calls.push(["stroke", this.strokeStyle]); };   // with the colour it was drawn in
Ctx.prototype.fill = function () { this.calls.push(["fill", this.fillStyle]); };
Ctx.prototype.measureText = function (t) { return { width: String(t).length * 6 }; };

class El {
  constructor(tag) {
    this.tag = tag; this.children = []; this.className = ""; this.textContent = "";
    this.attrs = {}; this.handlers = {}; this.disabled = false; this.id = "";
    this.clientWidth = 400; this.clientHeight = 80; this.width = 0; this.height = 0;
    this.ctx = new Ctx(); this.title = "";
  }
  appendChild(c) { this.children.push(c); return c; }
  setAttribute(k, v) { this.attrs[k] = v; }
  addEventListener(ev, fn) { (this.handlers[ev] = this.handlers[ev] || []).push(fn); }
  click() { for (const f of this.handlers.click || []) f(); }
  toDataURL(type) { return this.dataUrl !== undefined ? this.dataUrl : "data:" + type + ";base64,PNG-" + this.width + "x" + this.height; }
  getContext() { return this.ctx; }
  set innerHTML(v) { this.children = []; }
  find(pred, out = []) {
    if (pred(this)) out.push(this);
    for (const c of this.children) c.find(pred, out);
    return out;
  }
}

function rig(cfg, opts) {
  opts = opts || {};
  const ids = {};
  for (const id of ["align-main", "align-heads", "align-link", "align-tower", "align-lasers", "align-bench", "align-benchpill"]) { ids[id] = new El("x"); ids[id].id = id; }
  const store = Object.assign({}, opts.store || {});
  const location = { hash: opts.hash || "" };
  const winListeners = {};
  const xhrs = [];
  class XHR {                     // the USB transport's requests, answered by the test
    constructor() { this.headers = {}; xhrs.push(this); }
    open(method, url) { this.method = method; this.url = url; }
    setRequestHeader(k, v) { this.headers[k] = v; }
    send(body) { this.body = body == null ? null : JSON.parse(body); }
    reply(status, obj) { this.status = status; this.responseText = JSON.stringify(obj); this.onload(); }
  }
  const win = {
    XMLHttpRequest: XHR,
    addEventListener(ev, fn) { winListeners[ev] = fn; },
    location,
    sessionStorage: { getItem: (k) => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); } },
    history: { replaceState(a, b, url) { location.hash = url; } },
  };
  const sockets = [];
  class WS {
    constructor(url) { this.url = url; this.readyState = 0; this.sent = []; sockets.push(this); }
    send(t) { this.sent.push(JSON.parse(t)); }
    close() { if (this.readyState === 3) return; this.readyState = 3; if (this.onclose) this.onclose(); }
    open() { this.readyState = 1; this.onopen(); }
    recv(obj) { this.onmessage({ data: typeof obj === "string" ? obj : JSON.stringify(obj) }); }
  }
  const timers = [];
  const listeners = {};
  const made = [];                // canvases the page made for itself (the saved picture)
  const document = {
    visibilityState: "visible", cookie: "a=1; csrftoken=tok%2Ben",
    getElementById: (id) => ids[id] || null,
    createElement: (t) => { const e = new El(t); if (t === "canvas") made.push(e); return e; },
    addEventListener: (ev, fn) => { listeners[ev] = fn; },
  };
  const sandbox = {
    window: win, document, WebSocket: WS, console,
    setInterval: (fn, ms) => { timers.push({ fn, ms, kind: "i" }); return timers.length; },
    setTimeout: (fn, ms) => { timers.push({ fn, ms, kind: "t" }); return timers.length; },
    clearTimeout() {}, clearInterval() {}, Date, JSON, Math, parseInt, String,
  };
  vm.createContext(sandbox);
  vm.runInContext(RECONNECT_SRC, sandbox);       // the page loads reconnect_delay.js first
  vm.runInContext(SRC, sandbox);
  const Align = sandbox.window.Align;
  Align.start(Object.assign({ wsUrls: ["ws://home/ws", "ws://tower/ws"], keepAliveMs: 2000,
                              windowMs: 2000, activeKinds: ["head_new", "head_old"] }, cfg || {}));
  const kinds = ["head_new", "head_old", "empty", "trigger", "fault", "loopback", "unknown", "empty"];
  const msg = (type, body) => ({ schema: SCHEMA, type, src: "sandswing", seq: 1, body });
  return { ids, sockets, timers, xhrs, made, document, listeners, Align, kinds, msg, store, location, winListeners,
           cards: () => ids["align-main"].find((e) => e.tag === "section"),
           tabs: () => ids["align-heads"].children,
           sel: () => ids["align-heads"].children.filter((t) => / sel\b/.test(t.className)).map((t) => t.attrs["data-ch"]),
           scopes: (s) => s.sent.filter((m) => m.cmd === "align" && "scope" in m).map((m) => m.ch + ":" + m.scope),
           buttons: (card, label) => card.find((e) => e.tag === "button" && e.textContent === label),
           text: (card, cls) => card.find((e) => e.className.split(" ")[0] === cls) };
}

test("decodeRuns: oldest first, MSB first", () => {
  const { Align } = rig();
  const j = (x) => JSON.parse(JSON.stringify(x));      // arrays from the vm have another prototype
  assert.deepEqual(j(Align.decodeRuns("f81f", 16)), [[0, 4, 1], [5, 10, 0], [11, 15, 1]]);
  assert.deepEqual(j(Align.decodeRuns("80", 3)), [[0, 0, 1], [1, 2, 0]]);
  assert.deepEqual(j(Align.decodeRuns("", 0)), []);
});

const tick = (r) => r.timers.filter((t) => t.kind === "i" && t.ms === 100).forEach((t) => t.fn());
const pressLockOver = (r) => r.timers.filter((t) => t.kind === "t" && t.ms < 1000).forEach((t) => t.fn());

test("connects to the first address, asks for info, a button per channel and ONE panel", () => {
  const r = rig();
  assert.equal(r.sockets[0].url, "ws://home/ws");
  r.sockets[0].open();
  assert.deepEqual(r.sockets[0].sent[0], { cmd: "align", info: true });
  r.sockets[0].recv(r.msg("align_info", { kinds: r.kinds, active: [1, 2], tower: "inactive" }));
  const tabs = r.tabs();
  assert.equal(tabs.length, 8);                        // every channel the survey reports
  assert.deepEqual(tabs.map((t) => /\bact\b/.test(t.className)), [true, true, false, false, false, false, false, false]);
  assert.match(tabs[2].className, /inact/);            // inactive ones are marked, and are still buttons
  assert.equal(tabs[0].tag, "button");
  assert.deepEqual(r.sel(), ["1"]);                    // the first active head is on show
  const cards = r.cards();
  assert.equal(cards.length, 1);                       // one head's panel, not a card each
  assert.equal(cards[0].attrs["data-ch"], "1");
  // only the selected head is watched
  assert.deepEqual(r.scopes(r.sockets[0]), ["1:true"]);
  assert.match(cards[0].className, /watching/);
  assert.equal(r.ids["align-link"].textContent, "live");
  assert.equal(r.ids["align-tower"].textContent, "tower quiet");
});

test("a frame fills the readouts and draws the trace", () => {
  const r = rig();
  r.sockets[0].open();
  r.sockets[0].recv(r.msg("align_info", { kinds: r.kinds, tower: "inactive" }));
  r.sockets[0].recv(r.msg("align", { ch: 1, n: 16, dt: 20, gap: 20, bits: "f81f", ma: 4.9,
                                     rb: 23500, thr: 23500, drv: 63000, tower: "inactive", busy: false }));
  const card = r.cards()[0];
  const vals = r.text(card, "val").map((e) => e.textContent);
  assert.deepEqual(vals, ["4.9 mA", "23500", "35.9 %", "96.1 %", "—", "—"]);   // no pt key: older firmware; no MIDI note yet
  assert.deepEqual(r.text(card, "sub").map((e) => e.textContent), ["", "1.18 V", "23500", "63000", "", ""]);
  const canvas = card.find((e) => e.tag === "canvas")[0];
  tick(r);
  const fills = canvas.ctx.calls.filter((c) => c[0] === "fillRect");
  assert.ok(fills.length >= 2, "background + a low run");
  assert.ok(canvas.ctx.calls.some((c) => c[0] === "lineTo"));
  // a stale reading is dimmed, not hidden
  r.sockets[0].recv(r.msg("align", { ch: 1, n: 16, dt: 20, bits: "f81f", ma: 4.9, rb: 1, thr: null,
                                     drv: 65535, tower: "active", busy: true }));
  assert.match(r.text(card, "val")[0].className, /stale/);
  assert.equal(r.text(card, "val")[2].textContent, "—");
  assert.equal(r.ids["align-tower"].textContent, "strokes in progress: adjusting paused");
});

test("the laser current: average, and the current while on", () => {
  const r = rig();
  r.sockets[0].open();
  r.sockets[0].recv(r.msg("align_info", { kinds: r.kinds, tower: "inactive" }));
  r.sockets[0].recv(r.msg("align", { ch: 1, n: 16, dt: 20, bits: "f81f", ma: 7.4, ma_on: 29.6,
                                     rb: 1, thr: 1, drv: 16384, tower: "inactive", busy: false }));
  const card = r.cards()[0];
  assert.equal(r.text(card, "val")[0].textContent, "7.4 mA");
  assert.equal(r.text(card, "sub")[0].textContent, "while on 29.6 mA");
  r.sockets[0].recv(r.msg("align", { ch: 1, n: 16, dt: 20, bits: "f81f", ma: 0, ma_on: null,
                                     rb: 1, thr: 1, drv: 0, tower: "inactive", busy: false }));
  assert.equal(r.text(card, "sub")[0].textContent, "");
});

test("the PT level: volts with its spread and a label on the wired head, 'not wired' elsewhere", () => {
  const r = rig();
  r.sockets[0].open();
  r.sockets[0].recv(r.msg("align_info", { kinds: r.kinds, tower: "inactive", pt: { ch: 1, gp: 27 } }));
  r.sockets[0].recv(r.msg("align", { ch: 1, n: 16, dt: 20, bits: "f81f", ma: 4.9, rb: 1, thr: 1,
                                     drv: 65535, pt: 1.562, pt_span: 0.004, tower: "inactive", busy: false }));
  const card = r.cards()[0];
  assert.equal(r.text(card, "val")[4].textContent, "1.56 V");
  assert.equal(r.text(card, "sub")[4].textContent, "spread 0.00 V · real only with the Orange/White wire");
  r.tabs()[1].click();                                 // head 2: no PT wire
  r.sockets[0].recv(r.msg("align", { ch: 2, n: 16, dt: 20, bits: "ffff", ma: 4.9, rb: null, thr: null,
                                     drv: 65535, pt: null, pt_span: null, tower: "inactive", busy: true }));
  const card2 = r.cards()[0];
  assert.equal(card2.attrs["data-ch"], "2");
  assert.equal(r.text(card2, "val")[4].textContent, "not wired");
  assert.equal(r.text(card2, "sub")[4].textContent, "PT level (Orange/White)");
  assert.doesNotMatch(r.text(card2, "val")[4].className, /stale/);    // the PT level is read live, busy or not
  assert.match(r.text(card2, "val")[0].className, /stale/);           // only the laser current is an old reading
});

test("the buttons send the commands; paused while strokes are in progress; old head has no threshold", () => {
  const r = rig();
  const s = r.sockets[0];
  s.open();
  s.recv(r.msg("align_info", { kinds: r.kinds, tower: "inactive" }));
  const c1 = r.cards()[0];
  r.buttons(c1, "−")[0].click();                       // threshold -
  assert.deepEqual(s.sent.pop(), { cmd: "align", ch: 1, thr: -1 });
  pressLockOver(r);
  r.buttons(c1, "+")[1].click();                       // drive +
  assert.deepEqual(s.sent.pop(), { cmd: "align", ch: 1, drive: 1 });
  pressLockOver(r);
  s.recv(r.msg("align_ack", { what: "thr", ch: 1, ok: true, thr: 33423, drv: 65535, tower: "active" }));
  assert.equal(r.buttons(c1, "−")[0].disabled, true);  // strokes in progress
  assert.equal(r.buttons(c1, "+")[1].disabled, true);
  s.recv(r.msg("align_ack", { what: "drive", ch: 1, ok: true, thr: 33423, drv: 65535, tower: "inactive" }));
  r.tabs()[1].click();                                 // head 2: an old head
  const c2 = r.cards()[0];
  assert.equal(c2.attrs["data-ch"], "2");
  assert.equal(r.buttons(c2, "−")[0].disabled, true);  // old head: no threshold
  assert.equal(r.buttons(c2, "−")[1].disabled, false);
  r.buttons(c2, "+")[1].click();
  assert.deepEqual(s.sent.pop(), { cmd: "align", ch: 2, drive: 1 });   // the nudge goes to the head on show
});

test("acks: a change says live and not saved; a refusal says why, in the gold, never red", () => {
  const r = rig();
  const s = r.sockets[0];
  s.open();
  s.recv(r.msg("align_info", { kinds: r.kinds, tower: "inactive" }));
  const c1 = r.cards()[0];
  const msg = () => r.text(c1, "msg")[0];
  s.recv(r.msg("align_ack", { what: "drive", ch: 1, ok: true, thr: null, drv: 63689, tower: "inactive" }));
  assert.match(msg().textContent, /Laser drive now 97\.2 %.*not saved/);
  assert.doesNotMatch(msg().className, /refused/);
  s.recv(r.msg("align_ack", { what: "thr", ch: 1, ok: false, why: "tower not quiet (active): strokes in progress",
                              thr: null, drv: 63689, tower: "active" }));
  assert.match(msg().textContent, /Not changed: tower not quiet/);
  assert.match(msg().className, /refused/);
});

test("keep-alive every 2 s asks for the selected head only", () => {
  const r = rig();
  const s = r.sockets[0];
  s.open();
  s.recv(r.msg("align_info", { kinds: r.kinds, tower: "inactive" }));
  const keep = r.timers.find((t) => t.kind === "i" && t.ms === 2000);
  assert.ok(keep);
  s.sent.length = 0;
  keep.fn();
  assert.deepEqual(s.sent[0], { cmd: "align", ch: 1, scope: true });
  s.sent.length = 0;
  r.tabs()[1].click();
  s.sent.length = 0;
  keep.fn();
  assert.deepEqual(s.sent.filter((m) => m.scope !== undefined), [{ cmd: "align", ch: 2, scope: true }]);
});

test("selecting a head: stops watching the old one, watches the new one, one panel, one selected button", () => {
  const r = rig();
  const s = r.sockets[0];
  s.open();
  s.recv(r.msg("align_info", { kinds: r.kinds, tower: "inactive" }));
  s.sent.length = 0;
  r.tabs()[1].click();                                  // head 2
  assert.deepEqual(r.scopes(s), ["1:false", "2:true"]); // old off first, then the new one on
  assert.deepEqual(r.sel(), ["2"]);
  assert.equal(r.cards().length, 1);
  assert.equal(r.cards()[0].attrs["data-ch"], "2");
  assert.match(r.cards()[0].className, /watching/);
  assert.equal(r.tabs()[1].attrs["aria-selected"], "true");
  assert.equal(r.tabs()[0].attrs["aria-selected"], "false");
  // a late frame of the head we left is ignored; the new head's frame is used
  s.recv(r.msg("align", { ch: 1, n: 16, dt: 20, bits: "f81f", ma: 9.9, rb: 1, thr: 1, drv: 1, tower: "inactive" }));
  s.recv(r.msg("align", { ch: 2, n: 16, dt: 20, bits: "f81f", ma: 3.2, rb: 500, thr: null, drv: 65535, tower: "inactive" }));
  assert.equal(r.text(r.cards()[0], "val")[0].textContent, "3.2 mA");
  // back to head 1: its trace starts afresh, 2 stops
  s.sent.length = 0;
  r.tabs()[0].click();
  assert.deepEqual(r.scopes(s), ["2:false", "1:true"]);
  // clicking the head already on show does not send a thing
  s.sent.length = 0;
  r.tabs()[0].click();
  assert.deepEqual(s.sent, []);
});

test("an inactive head can be selected: marked, nothing is watched, nothing can be nudged", () => {
  const r = rig();
  const s = r.sockets[0];
  s.open();
  s.recv(r.msg("align_info", { kinds: r.kinds, tower: "inactive" }));
  s.sent.length = 0;
  r.tabs()[2].click();                                  // head 3: empty
  assert.deepEqual(r.sel(), ["3"]);
  assert.deepEqual(r.scopes(s), ["1:false"]);           // the old scope stops, none starts
  const c3 = r.cards()[0];
  assert.equal(c3.attrs["data-ch"], "3");
  assert.match(c3.className, /inactive/);
  assert.match(c3.className, /off/);
  assert.equal(r.text(c3, "state")[0].textContent, "not active");
  assert.match(r.text(c3, "hint")[0].textContent, /Nothing to watch or adjust/);
  for (const b of [...r.buttons(c3, "−"), ...r.buttons(c3, "+")]) assert.equal(b.disabled, true);
  s.sent.length = 0;
  r.timers.find((t) => t.kind === "i" && t.ms === 2000).fn();
  assert.deepEqual(r.scopes(s), []);                    // the keep-alive has nothing to keep alive
  tick(r);                                              // the trace draws its "not active" note, no crash
  const canvas = c3.find((e) => e.tag === "canvas")[0];
  assert.ok(canvas.ctx.calls.some((c) => c[0] === "fillText" && /not an active head/.test(c[1])));
  r.tabs()[1].click();                                  // on to head 2: watched again
  assert.deepEqual(r.scopes(s), ["2:true"]);
});

test("the selection is in the URL hash and sessionStorage, and a reload comes back to it", () => {
  const r = rig();
  const s = r.sockets[0];
  s.open();
  s.recv(r.msg("align_info", { kinds: r.kinds, tower: "inactive" }));
  assert.equal(r.location.hash, "");                    // the default is not written down
  r.tabs()[1].click();
  assert.equal(r.location.hash, "#head=2");
  assert.equal(r.store.sandheadsHead, "2");
  // reload with the hash
  const r2 = rig(null, { hash: r.location.hash });
  r2.sockets[0].open();
  r2.sockets[0].recv(r2.msg("align_info", { kinds: r2.kinds, tower: "inactive" }));
  assert.deepEqual(r2.sel(), ["2"]);
  assert.deepEqual(r2.scopes(r2.sockets[0]), ["2:true"]);   // head 1 is never asked for
  // or with only sessionStorage (coming back from another tab, no hash)
  const r3 = rig(null, { store: r.store });
  r3.sockets[0].open();
  r3.sockets[0].recv(r3.msg("align_info", { kinds: r3.kinds, tower: "inactive" }));
  assert.deepEqual(r3.sel(), ["2"]);
  // the hash wins over the storage; an inactive head survives a reload too
  const r4 = rig(null, { hash: "#head=5", store: r.store });
  r4.sockets[0].open();
  r4.sockets[0].recv(r4.msg("align_info", { kinds: r4.kinds, tower: "inactive" }));
  assert.deepEqual(r4.sel(), ["5"]);
  assert.deepEqual(r4.scopes(r4.sockets[0]), []);        // nothing watched for an inactive head
  assert.equal(r4.cards()[0].attrs["data-ch"], "5");
});

test("a stored head the survey does not have falls back to the first active head", () => {
  const r = rig(null, { hash: "#head=12", store: { sandheadsHead: "9" } });
  r.sockets[0].open();
  r.sockets[0].recv(r.msg("align_info", { kinds: r.kinds.slice(0, 4), tower: "inactive" }));
  assert.deepEqual(r.sel(), ["1"]);
  assert.equal(r.tabs().length, 4);
  const junk = rig(null, { hash: "#head=banana", store: { sandheadsHead: "-3" } });
  junk.sockets[0].open();
  junk.sockets[0].recv(junk.msg("align_info", { kinds: junk.kinds, tower: "inactive" }));
  assert.deepEqual(junk.sel(), ["1"]);
  // no head fitted at all: head 1 is shown, marked, nothing is watched
  const none = rig();
  none.sockets[0].open();
  none.sockets[0].recv(none.msg("align_info", { kinds: ["empty", "empty", "empty", "empty"], tower: "inactive" }));
  assert.deepEqual(none.sel(), ["1"]);
  assert.deepEqual(none.scopes(none.sockets[0]), []);
});

test("changing the hash by hand (hashchange) selects that head", () => {
  const r = rig();
  const s = r.sockets[0];
  s.open();
  s.recv(r.msg("align_info", { kinds: r.kinds, tower: "inactive" }));
  s.sent.length = 0;
  r.location.hash = "#head=2";
  r.winListeners.hashchange();
  assert.deepEqual(r.sel(), ["2"]);
  assert.deepEqual(r.scopes(s), ["1:false", "2:true"]);
  r.location.hash = "#head=99";                          // not a head: ignored
  r.winListeners.hashchange();
  assert.deepEqual(r.sel(), ["2"]);
});

test("a reconnect asks again for the selected head only; hidden stops it", () => {
  const r = rig(null, { hash: "#head=2" });
  r.sockets[0].open();
  r.sockets[0].recv(r.msg("align_info", { kinds: r.kinds, tower: "inactive" }));
  r.sockets[0].close();
  r.timers.filter((t) => t.kind === "t").pop().fn();
  const s = r.sockets[1];
  s.open();
  assert.deepEqual(r.scopes(s), ["2:true"]);
  s.recv(r.msg("align_info", { kinds: r.kinds, tower: "inactive" }));
  assert.deepEqual(r.sel(), ["2"]);
  r.document.visibilityState = "hidden";
  r.listeners.visibilitychange();
  assert.deepEqual(r.scopes(s), ["2:true", "2:false"]);
});

test("heartbeat chan kinds update the buttons when a head appears or goes; the selection stays", () => {
  const r = rig();
  const s = r.sockets[0];
  s.open();
  s.recv(r.msg("align_info", { kinds: r.kinds, tower: "inactive" }));
  r.tabs()[2].click();                                  // head 3, empty, on show
  s.sent.length = 0;
  const chan = r.kinds.map((k) => [k, null]);
  chan[2] = ["head_new", null];                         // ch3 plugged in
  s.recv(r.msg("heartbeat", { chan, tower: "inactive" }));
  assert.deepEqual(r.tabs().map((t) => /\bact\b/.test(t.className)),
                   [true, true, true, false, false, false, false, false]);
  assert.deepEqual(r.sel(), ["3"]);
  assert.deepEqual(r.scopes(s), ["3:true"]);            // now it can be watched
  s.sent.length = 0;
  chan[2] = ["fault", "why"];                           // and it breaks
  s.recv(r.msg("heartbeat", { chan, tower: "inactive" }));
  assert.deepEqual(r.sel(), ["3"]);                     // still on show, now marked
  assert.deepEqual(r.scopes(s), ["3:false"]);
  assert.match(r.cards()[0].className, /inactive/);
});

test("a lost socket retries on the other address; hidden stops the scope and closes", () => {
  const r = rig();
  r.sockets[0].open();
  r.sockets[0].recv(r.msg("align_info", { kinds: r.kinds, tower: "inactive" }));
  r.sockets[0].close();
  const retry = r.timers.filter((t) => t.kind === "t").pop();
  retry.fn();
  assert.equal(r.sockets[1].url, "ws://tower/ws");     // alt address
  assert.equal(r.ids["align-link"].textContent, "connecting…");
  r.sockets[1].open();
  r.sockets[1].recv(r.msg("align_info", { kinds: r.kinds, tower: "inactive" }));
  r.document.visibilityState = "hidden";
  r.listeners.visibilitychange();
  assert.ok(r.sockets[1].sent.some((m) => m.scope === false && m.ch === 1));
  assert.equal(r.sockets[1].readyState, 3);
});

test("a Pico that keeps dropping the page is retried more and more slowly", () => {
  const r = rig();
  const waits = [];
  for (let i = 0; i < 6; i++) {
    const s = r.sockets[r.sockets.length - 1];
    s.open();                                           // opens, is dropped within a second
    s.close();
    const t = r.timers.filter((x) => x.kind === "t").pop();
    waits.push(t.ms);
    t.fn();
  }
  const exp = [1000, 2000, 4000, 8000, 15000, 15000];   // 1, 2, 4, 8, 15 s cap, jitter cuts up to 30 %
  waits.forEach((w, i) => assert.ok(w >= exp[i] * 0.7 - 1 && w <= exp[i], `${i}: ${w}`));
});

test("frames for a head that is not on show, junk and foreign schemas are ignored", () => {
  const r = rig();
  const s = r.sockets[0];
  s.open();
  s.recv(r.msg("align_info", { kinds: r.kinds, tower: "inactive" }));
  s.recv("not json sand.panel/v1");
  s.recv({ schema: "sand.event/v1", type: "stroke" });
  s.recv(r.msg("align", { ch: 7, n: 1, bits: "80", tower: "inactive" }));
  s.recv(r.msg("align", { ch: 2, n: 1, bits: "80", ma: 8, tower: "inactive" }));
  assert.equal(r.cards().length, 1);
  assert.equal(r.text(r.cards()[0], "val")[0].textContent, "—");
});

test("before the survey answers: no buttons, a waiting line; a stored head waits for the survey", () => {
  const r = rig(null, { hash: "#head=3" });
  assert.equal(r.tabs().length, 0);
  r.sockets[0].open();
  assert.deepEqual(r.scopes(r.sockets[0]), []);          // nothing asked for before we know the head is active
});


/* ---- USB (CFG.via "serial"): POST commands, poll the MIDI-decoded readings ---- */
const SERIAL = { via: "serial", serial: { cmdUrl: "/farm/heads/serial/cmd/", pollUrl: "/farm/heads/serial/",
                                          logUrl: "/farm/heads/pt-log.csv", pollMs: 400, liveMs: 3000 } };
const HB_CHAN = [["head_new"], ["head_old"], ["empty"], ["empty"]];

function serialUp(r, extra) {
  const polls = r.xhrs.filter((x) => x.method === "GET");
  polls[polls.length - 1].reply(200, Object.assign({
    running: true, connected: true, n: 0, items: [],
    heartbeat: { schema: SCHEMA, type: "heartbeat", body: { tower: "inactive", chan: HB_CHAN } },
    midi: { running: true, connected: true, n: 0, items: [], age_ms: 100 } }, extra || {}));
}
const posts = (r) => r.xhrs.filter((x) => x.method === "POST");

test("USB: no socket; polls, takes the kinds from the heartbeat, POSTs info and scope with the CSRF token", () => {
  const r = rig(SERIAL);
  assert.equal(r.sockets.length, 0);
  assert.equal(r.xhrs[0].url, "/farm/heads/serial/?after=0&midi_after=0");
  assert.ok(r.timers.some((t) => t.kind === "i" && t.ms === 400));
  serialUp(r);
  assert.deepEqual(posts(r).map((x) => x.body), [{ cmd: "align", info: true }, { cmd: "align", ch: 1, scope: true }]);
  assert.equal(posts(r)[0].headers["X-CSRFToken"], "tok+en");
  assert.equal(posts(r)[0].url, "/farm/heads/serial/cmd/");
  assert.equal(r.tabs().length, 4);
  assert.equal(r.ids["align-link"].textContent, "live (USB)");
  assert.equal(r.ids["align-tower"].textContent, "tower quiet");
});

test("USB: MIDI frames and acks reach the panel; cursors follow n and reset when ingest restarts", () => {
  const r = rig(SERIAL);
  serialUp(r);
  const frame = r.msg("align", { ch: 1, n: 3, dt: 500, gap: 500, bits: "a0", ma: 4.9, rb: 32768, thr: 32768,
                                 drv: 65535, pt: 1.18, pt_span: 0.05, tower: "inactive", busy: false, via: "midi" });
  r.timers.filter((t) => t.ms === 400)[0].fn();
  serialUp(r, { midi: { running: true, connected: true, n: 7, items: [frame], age_ms: 50 } });
  const card = r.cards()[0];
  assert.equal(r.text(card, "val")[0].textContent, "4.9 mA");
  r.timers.filter((t) => t.ms === 400)[0].fn();
  const polls = r.xhrs.filter((x) => x.method === "GET");
  assert.match(polls[polls.length - 1].url, /after=0&midi_after=7$/);
  serialUp(r, { midi: { running: true, connected: true, n: 2, items: [], age_ms: 50 } });
  r.timers.filter((t) => t.ms === 400)[0].fn();
  assert.match(r.xhrs.filter((x) => x.method === "GET").pop().url, /midi_after=2$/);
});

test("USB: the mid button sends thr_mid; its ack reads as a threshold change", () => {
  const r = rig(SERIAL);
  serialUp(r);
  const card = r.cards()[0];
  const mid = r.buttons(card, "mid")[0];
  assert.equal(mid.disabled, false);
  mid.click();
  assert.deepEqual(posts(r).pop().body, { cmd: "align", ch: 1, thr_mid: true });
  r.timers.filter((t) => t.ms === 400)[0].fn();
  serialUp(r, { midi: { running: true, connected: true, n: 1, age_ms: 10, items: [
    r.msg("align_ack", { what: "thr_mid", ch: 1, ok: true, why: null, thr: 32768, drv: 65535, tower: "inactive" })] } });
  assert.match(r.text(card, "msg")[0].textContent, /Threshold now 50\.0 %.*not saved/);
});

test("USB: says what is missing; no commands go out until the port is there", () => {
  const r = rig(SERIAL);
  r.xhrs[0].reply(200, { running: false, connected: false, n: 0, items: [], heartbeat: null,
                         midi: { running: false, connected: false, n: 0, items: [], age_ms: null } });
  assert.match(r.ids["align-link"].textContent, /ingest_serial not running/);
  assert.equal(posts(r).length, 0);
  r.timers.filter((t) => t.ms === 400)[0].fn();
  r.xhrs[1].reply(200, { running: true, connected: false, n: 0, items: [], heartbeat: null, midi: null });
  assert.match(r.ids["align-link"].textContent, /not plugged in/);
  r.timers.filter((t) => t.ms === 400)[0].fn();
  r.xhrs[2].reply(500, {});
  assert.match(r.ids["align-link"].textContent, /poll failed \(500\)/);
});

test("a laser test head (laser side only): a plain word, laser current and drive, nothing that needs the PT", () => {
  const r = rig({ activeKinds: ["head_new", "head_old", "head_laser"], laserTestKinds: ["head_laser"] });
  const s = r.sockets[0];
  s.open();
  const kinds = ["head_laser", "head_new", "empty", "empty"];
  s.recv(r.msg("align_info", { kinds, tower: "inactive", pt: { ch: 1, gp: 27 } }));
  assert.deepEqual(r.sel(), ["1"]);                    // it is an active head: on show and watched
  assert.deepEqual(r.scopes(s), ["1:true"]);
  const card = r.cards()[0];
  assert.match(card.className, /\blasertest\b/);
  assert.equal(r.text(card, "kind")[0].textContent, "laser test");
  assert.match(r.text(card, "hint")[0].textContent, /^Laser test: /);
  s.recv(r.msg("align", { ch: 1, n: 16, dt: 20, bits: "ffff", ma: 6.2, ma_on: 24.8,
                          rb: null, thr: null, drv: 16384, pt: null, tower: "inactive", busy: false }));
  assert.equal(r.text(card, "val")[0].textContent, "6.2 mA");
  assert.equal(r.text(card, "sub")[0].textContent, "while on 24.8 mA");
  assert.equal(r.text(card, "val")[3].textContent, "25.0 %");        // drive duty
  // the trace, threshold readouts and buttons and the PT level are marked PT-side (hidden by the CSS)
  const pts = card.find((e) => / ?ptside\b/.test(e.className));
  assert.ok(pts.some((e) => e.tag === "canvas"), "trace");
  assert.equal(pts.filter((e) => e.tag === "div").length, 7,
               "Stop / Run bar, graph key, readback, threshold duty, PT level, last MIDI note, threshold buttons");
  assert.equal(r.buttons(card, "+")[0].disabled, true);              // threshold + (and hidden)
  const drvUp = r.buttons(card, "+")[1];
  assert.equal(drvUp.disabled, false);
  drvUp.click();
  assert.deepEqual(s.sent.pop(), { cmd: "align", ch: 1, drive: 1 });
  // a full head on ch2 is unchanged
  r.tabs()[1].click();
  const c2 = r.cards().find((c) => c.attrs["data-ch"] === "2");
  assert.doesNotMatch(c2.className, /lasertest/);
  assert.equal(r.text(c2, "kind")[0].textContent, "new head");
});

/* ---- lasers: every laser off / on, one head's laser off / on, 10 % steps ---- */

const allBtn = (r, label) => r.ids["align-lasers"].find((e) => e.tag === "button" && e.textContent === label)[0];
const allText = (r, cls) => r.ids["align-lasers"].find((e) => e.className.split(" ")[0] === cls)[0].textContent;
const laserBtn = (card) => card.find((e) => e.tag === "button" && /\blaserbtn\b/.test(e.className))[0];
const offTabs = (r) => r.tabs().filter((t) => /\blaseroff\b/.test(t.className)).map((t) => t.attrs["data-ch"]);

function laserRig(cfg) {
  const r = rig(Object.assign({ activeKinds: ["head_new", "head_old", "head_laser"], laserTestKinds: ["head_laser"] },
                              cfg || {}));
  const s = r.sockets[0];
  s.open();
  s.recv(r.msg("align_info", { kinds: ["head_new", "head_laser", "head_laser", "empty"], tower: "inactive",
                               lasers_off: [] }));
  return { r, s };
}

test("lasers: two big buttons above the heads send every laser off / on; the acks mark every head", () => {
  const { r, s } = laserRig();
  assert.ok(allBtn(r, "All lasers OFF") && allBtn(r, "All lasers ON"));
  allBtn(r, "All lasers OFF").click();
  assert.deepEqual(s.sent.pop(), { cmd: "align", lasers: false });
  assert.match(allText(r, "allmsg"), /Turning every laser off/);
  s.recv(r.msg("align_ack", { what: "lasers_off", ch: null, ok: true, why: null, thr: null, drv: null,
                              tower: "inactive" }));
  assert.deepEqual(offTabs(r), ["1", "2", "3"]);       // the active heads (the empty socket has no laser to show)
  assert.equal(r.tabs()[1].find((e) => e.className === "offw")[0].textContent, "OFF");
  assert.equal(allText(r, "allstate"), "Laser off on head 1, 2, 3");
  assert.match(allText(r, "allmsg"), /Every laser is off.*not saved/);
  const c1 = r.cards()[0];
  assert.equal(r.text(c1, "val")[3].textContent, "OFF");            // the drive readout
  assert.equal(laserBtn(c1).textContent, "Turn laser ON");
  assert.match(laserBtn(c1).className, /turn-on/);
  for (const b of ["−", "+", "−10 %", "+10 %"]) {
    const btns = r.buttons(c1, b);
    assert.equal(btns[btns.length - 1].disabled, true, b + " (a laser that is off takes no drive change)");
  }
  allBtn(r, "All lasers ON").click();
  assert.deepEqual(s.sent.pop(), { cmd: "align", lasers: true });
  s.recv(r.msg("align_ack", { what: "lasers_on", ch: null, ok: true, why: null, tower: "inactive" }));
  assert.deepEqual(offTabs(r), []);
  assert.equal(allText(r, "allstate"), "");
  assert.equal(laserBtn(c1).textContent, "Turn laser OFF");
  const big = r.buttons(c1, "+10 %");
  assert.equal(big[big.length - 1].disabled, false);   // the drive row's (the threshold row has its own)
});

test("lasers: a refused all-on says why in the gold, nothing changes", () => {
  const { r, s } = laserRig();
  s.recv(r.msg("align_ack", { what: "lasers_off", ch: null, ok: true, tower: "active" }));
  allBtn(r, "All lasers ON").click();
  s.recv(r.msg("align_ack", { what: "lasers_on", ch: null, ok: false,
                              why: "tower not quiet (active): strokes in progress", tower: "active" }));
  assert.match(allText(r, "allmsg"), /^Not changed: tower not quiet/);
  assert.match(r.ids["align-lasers"].find((e) => /\ballmsg\b/.test(e.className))[0].className, /refused/);
  assert.deepEqual(offTabs(r), ["1", "2", "3"]);
  // an older concentrator that does not know the command answers "bad"
  allBtn(r, "All lasers OFF").click();
  s.recv(r.msg("align_ack", { what: "bad", ch: null, ok: false, why: "unknown key", tower: "inactive" }));
  assert.equal(allText(r, "allmsg"), "Not changed: unknown key");
});

test("lasers: each head's own button turns its laser off and back on at the drive it had", () => {
  const { r, s } = laserRig();
  const c1 = r.cards()[0];
  assert.equal(laserBtn(c1).textContent, "Turn laser OFF");
  laserBtn(c1).click();
  assert.deepEqual(s.sent.pop(), { cmd: "align", ch: 1, laser: false });
  assert.equal(laserBtn(c1).disabled, true);           // one press at a time
  pressLockOver(r);
  s.recv(r.msg("align_ack", { what: "laser_off", ch: 1, ok: true, thr: 32768, drv: 0, tower: "inactive" }));
  assert.equal(r.text(c1, "msg")[0].textContent, "Laser off (live, not saved).");
  assert.deepEqual(offTabs(r), ["1"]);
  assert.equal(laserBtn(c1).textContent, "Turn laser ON");
  laserBtn(c1).click();
  assert.deepEqual(s.sent.pop(), { cmd: "align", ch: 1, laser: true });
  pressLockOver(r);
  s.recv(r.msg("align_ack", { what: "laser_on", ch: 1, ok: true, thr: 32768, drv: 39321, tower: "inactive" }));
  assert.equal(r.text(c1, "msg")[0].textContent, "Laser on at 60.0 % (live, not saved).");
  assert.equal(r.text(c1, "val")[3].textContent, "60.0 %");
  assert.deepEqual(offTabs(r), []);
  // refused on: says why, stays off
  s.recv(r.msg("align_ack", { what: "laser_off", ch: 1, ok: true, drv: 0, tower: "active" }));
  s.recv(r.msg("align_ack", { what: "laser_on", ch: 1, ok: false, why: "tower not quiet (active): strokes in progress",
                              drv: 0, tower: "active" }));
  assert.match(r.text(c1, "msg")[0].textContent, /^Not changed: tower not quiet/);
  assert.equal(laserBtn(c1).textContent, "Turn laser ON");
  assert.equal(laserBtn(c1).disabled, false);          // off / on is never greyed by the tower
});

test("lasers: the laser test heads have the same laser button and 10 % steps", () => {
  const { r, s } = laserRig();
  r.tabs()[1].click();                                 // head 2: a laser test head
  const c2 = r.cards()[0];
  assert.match(c2.className, /lasertest/);
  laserBtn(c2).click();
  assert.deepEqual(s.sent.pop(), { cmd: "align", ch: 2, laser: false });
  pressLockOver(r);
  const drvBig = (label) => { const b = r.buttons(c2, label); return b[b.length - 1]; };   // the drive row's
  drvBig("−10 %").click();
  assert.deepEqual(s.sent.pop(), { cmd: "align", ch: 2, drive10: -1 });
  pressLockOver(r);
  drvBig("+10 %").click();
  assert.deepEqual(s.sent.pop(), { cmd: "align", ch: 2, drive10: 1 });
  s.recv(r.msg("align_ack", { what: "drive10", ch: 2, ok: true, thr: null, drv: 52428, tower: "inactive" }));
  assert.match(r.text(c2, "msg")[0].textContent, /^Laser drive now 80\.0 %/);
  // the order on the row: −10 %  −  +  +10 %
  const row = c2.find((e) => e.className === "pair").pop();
  assert.deepEqual(row.children.map((e) => e.textContent), ["Laser drive", "−10 %", "−", "+", "+10 %"]);
  // the 10 % steps wait for a quiet tower, like − / +
  s.recv(r.msg("align_ack", { what: "drive10", ch: 2, ok: true, drv: 52428, tower: "active" }));
  assert.equal(drvBig("+10 %").disabled, true);
});

test("lasers: the heartbeat's list marks heads off; a fresh ack wins over an older heartbeat", () => {
  const { r, s } = laserRig();
  s.recv(r.msg("heartbeat", { tower: "inactive", chan: [["head_new"], ["head_laser"], ["head_laser"], ["empty"]],
                              lasers_off: [2, 3] }));
  assert.deepEqual(offTabs(r), ["2", "3"]);
  const c1 = r.cards()[0];
  s.recv(r.msg("align_ack", { what: "laser_off", ch: 1, ok: true, drv: 0, tower: "inactive" }));
  s.recv(r.msg("heartbeat", { tower: "inactive", chan: [["head_new"], ["head_laser"], ["head_laser"], ["empty"]],
                              lasers_off: [2, 3] }));      // sent before the press
  assert.deepEqual(offTabs(r), ["1", "2", "3"]);
  assert.equal(laserBtn(c1).textContent, "Turn laser ON");
  // a heartbeat without the list (older firmware) changes nothing
  s.recv(r.msg("heartbeat", { tower: "inactive", chan: [["head_new"], ["head_laser"], ["head_laser"], ["empty"]] }));
  assert.deepEqual(offTabs(r), ["1", "2", "3"]);
});

test("lasers over USB: the commands are POSTed; the poll's heartbeat carries the list", () => {
  const r = rig(Object.assign({}, SERIAL, { activeKinds: ["head_new", "head_old", "head_laser"] }));
  serialUp(r, { heartbeat: { schema: SCHEMA, type: "heartbeat",
                             body: { tower: "inactive", chan: HB_CHAN, lasers_off: [1] } } });
  assert.deepEqual(offTabs(r), ["1"]);
  allBtn(r, "All lasers ON").click();
  assert.deepEqual(posts(r).pop().body, { cmd: "align", lasers: true });
  allBtn(r, "All lasers OFF").click();
  assert.deepEqual(posts(r).pop().body, { cmd: "align", lasers: false });
  laserBtn(r.cards()[0]).click();
  assert.deepEqual(posts(r).pop().body, { cmd: "align", ch: 1, laser: true });
});

// ---- the graph over time: threshold, PT level, laser current, comparator; Stop / Run ----

function withClock(t0, fn) {                   // Date.now() is ours for the length of fn
  const real = Date.now;
  let t = t0;
  Date.now = () => t;
  try { return fn({ at: () => t, set: (v) => { t = v; }, adv: (d) => { t += d; } }); } finally { Date.now = real; }
}
const graphRig = (cfg) => {
  const r = rig(cfg);
  r.sockets[0].open();
  r.sockets[0].recv(r.msg("align_info", { kinds: r.kinds, tower: "inactive", pt: { ch: 1, gp: 27 } }));
  return r;
};
const frame = (r, over) => r.sockets[0].recv(r.msg("align", Object.assign(
  { ch: 1, n: 16, dt: 20, gap: 20, bits: "ffff", ma: 4.9, ma_on: 4.9, rb: 32768, thr: 32768, drv: 65535,
    pt: 1.95, pt_span: 0.01, tower: "inactive", busy: false }, over || {})));
const texts = (ctx) => ctx.calls.filter((c) => c[0] === "fillText").map((c) => c[1]);
const strokesIn = (ctx, colour) => ctx.calls.filter((c) => c[0] === "stroke" && c[1] === colour).length;

test("the graph has a big plain Stop button that becomes Run, and says so", () => {
  const r = graphRig();
  const card = r.cards()[0];
  const stop = r.buttons(card, "Stop")[0];
  assert.ok(stop, "a button that says Stop");
  assert.match(stop.className, /graphbtn/);
  assert.equal(r.text(card, "freezenote")[0].textContent, "Graph running.");
  assert.match(stop.className, /\bptside\b|graphbtn/);
  stop.click();
  assert.equal(stop.textContent, "Run");
  assert.equal(r.text(card, "freezenote")[0].textContent, "Graph stopped. Press Run to carry on.");
  assert.equal(r.buttons(card, "Stop").length, 0);
  stop.click();
  assert.equal(stop.textContent, "Stop");
  assert.equal(r.text(card, "freezenote")[0].textContent, "Graph running.");
  // it lives in the bar that is hidden on a laser test head, with the graph itself
  const bar = card.find((e) => /\bgraphbar\b/.test(e.className) && /\bptside\b/.test(e.className));
  assert.equal(bar.length, 1);
});

test("threshold (wanted and read back), PT level and the comparator are drawn together, each scale labelled", () => {
  withClock(100000, (clk) => {
    const r = graphRig();
    const card = r.cards()[0];
    const canvas = card.find((e) => e.tag === "canvas")[0];
    frame(r, { bits: "f81f" });
    clk.adv(200);
    frame(r, { thr: 40000, rb: 39000, pt: 1.2, bits: "ffff" });
    clk.adv(200);
    frame(r, { thr: 40000, rb: 40000, pt: 2.0, bits: "ffff" });
    canvas.ctx.calls = [];
    tick(r);
    const c = canvas.ctx;
    assert.ok(strokesIn(c, "#ff9f43") >= 1, "threshold wanted");
    assert.ok(strokesIn(c, "#fff0c8") >= 1, "threshold read back");
    assert.ok(strokesIn(c, "#5cc8ff") >= 1, "PT level");
    assert.ok(strokesIn(c, "#6fdc7f") >= 1, "comparator high");
    assert.ok(c.calls.some((x) => x[0] === "fillRect" && x[3] < 40 && x[2] > 0), "comparator low tints the graph");
    const t = texts(c);
    // volts scale: values 0.5..2.0 V... thr 32768 = 1.65 V, 40000 = 2.01 V, PT 1.2 .. 2.0
    assert.ok(t.some((x) => /^\d\.\d\d V$/.test(x)), "volts labels: " + t);
    assert.ok(t.includes("high") && t.includes("low"));
    assert.ok(t.includes("now"));
    assert.ok(t.some((x) => /^-\d+ s$/.test(x)), "time labels in seconds back");
    // the stepped lines: a vertical step where a value changed
    const lines = c.calls.filter((x) => x[0] === "lineTo");
    assert.ok(lines.some((x, i) => i > 0 && lines[i - 1][1] === x[1] && lines[i - 1][2] !== x[2]), "a vertical step");
    // no laser current line is a laser current that was measured: here it was (not busy)
    assert.ok(t.includes("10 mA") && t.includes("0 mA"), "the mA scale: " + t);
    assert.ok(strokesIn(c, "#ff8bd0") >= 1, "laser current");
  });
});

test("laser current is drawn only where it was measured, not from the old reading kept while strokes are in progress", () => {
  withClock(50000, (clk) => {
    const r = graphRig();
    const canvas = r.cards()[0].find((e) => e.tag === "canvas")[0];
    frame(r, { tower: "active", busy: true });
    clk.adv(1000);
    frame(r, { tower: "active", busy: true });
    canvas.ctx.calls = [];
    tick(r);
    assert.equal(strokesIn(canvas.ctx, "#ff8bd0"), 0);
    assert.ok(!texts(canvas.ctx).some((x) => / mA$/.test(x)), "no mA scale: nothing was measured");
    assert.ok(strokesIn(canvas.ctx, "#5cc8ff") >= 1, "the PT level is still drawn while strokes are in progress");
    assert.ok(strokesIn(canvas.ctx, "#ff9f43") >= 1, "and the threshold");
  });
});

test("Stop freezes the drawing and what is kept; the head carries on; Run starts a new line", () => {
  withClock(200000, (clk) => {
    const r = graphRig();
    const card = r.cards()[0];
    const canvas = card.find((e) => e.tag === "canvas")[0];
    for (let i = 0; i < 5; i++) { frame(r, { pt: 1.5 + i * 0.1 }); clk.adv(200); }
    const before = r.Align.kept(1);
    assert.equal(before.frames, 5);
    r.buttons(card, "Stop")[0].click();
    assert.equal(r.Align.kept(1).frozen, true);
    canvas.ctx.calls = [];
    tick(r);
    const frozenDraw = JSON.stringify(canvas.ctx.calls);
    assert.ok(texts(canvas.ctx).includes("STOPPED") && texts(canvas.ctx).includes("stopped"));
    // frames keep arriving (and the numbers on the right keep moving) but nothing is kept
    for (let i = 0; i < 10; i++) { clk.adv(200); frame(r, { pt: 0.4, thr: 1000, rb: 1000 }); }
    assert.equal(r.Align.kept(1).frames, 5, "history frozen");
    assert.equal(r.text(card, "val")[4].textContent, "0.40 V", "the readouts are live");
    canvas.ctx.calls = [];
    tick(r);
    assert.equal(JSON.stringify(canvas.ctx.calls), frozenDraw, "the picture does not move, whatever the time");
    // the scope keep-alive goes on, so the Pico keeps sending
    const ka = r.timers.find((t) => t.kind === "i" && t.ms === 2000);
    ka.fn();
    assert.ok(r.sockets[0].sent.filter((m) => m.scope === true).length >= 2, "still asking for the scope");
    // Run
    r.buttons(card, "Run")[0].click();
    assert.equal(r.Align.kept(1).frozen, false);
    clk.adv(200);
    frame(r, { pt: 1.0 });
    assert.equal(r.Align.kept(1).frames, 6, "kept again");
    canvas.ctx.calls = [];
    tick(r);
    assert.ok(!texts(canvas.ctx).includes("STOPPED"));
    assert.notEqual(JSON.stringify(canvas.ctx.calls), frozenDraw);
  });
});

test("the comparator history takes only the new samples from each overlapping frame", () => {
  withClock(1000, (clk) => {
    const r = graphRig();
    frame(r, { n: 16, dt: 20, bits: "f81f" });             // high, low, high: three levels
    assert.equal(r.Align.kept(1).edges, 3);
    clk.adv(200);
    frame(r, { n: 100, dt: 20, bits: "ffffffffffffffffffffffffff" });   // 10 new samples, all high
    assert.equal(r.Align.kept(1).edges, 3);
    clk.adv(200);
    frame(r, { n: 100, dt: 20, bits: "ffffffffffffffffffffffff00" });   // the newest samples low
    assert.equal(r.Align.kept(1).edges, 4);
  });
});

test("over USB each report is one comparator sample, and several in one poll all count", () => {
  withClock(1000, (clk) => {
    const r = graphRig();
    const usb = (bit, extra) => frame(r, Object.assign({ n: 1, dt: 0, bits: bit ? "80" : "00", via: "midi" }, extra || {}));
    usb(1); usb(0); usb(0); usb(1);                          // one poll, same moment
    assert.equal(r.Align.kept(1).frames, 4);
    assert.equal(r.Align.kept(1).edges, 3);                  // high, low, high
    clk.adv(1000);
    usb(1, { tower: "active", busy: true });
    assert.equal(r.Align.kept(1).edges, 3);
  });
});

test("a hole in the data ends the line instead of joining across it", () => {
  withClock(1000, (clk) => {
    const r = graphRig();
    const canvas = r.cards()[0].find((e) => e.tag === "canvas")[0];
    frame(r, { bits: "ffff" });
    clk.adv(20000);                                           // twenty seconds of nothing
    frame(r, { bits: "ffff", pt: 1.0 });
    assert.equal(r.Align.kept(1).edges, 3, "a high, a 'no data', a high");
    canvas.ctx.calls = [];
    tick(r);
    // the PT line is two separate pieces: two moveTo in the PT colour
    const calls = canvas.ctx.calls;
    let ptPieces = 0, inPt = false;
    for (let i = 0; i < calls.length; i++) {
      if (calls[i][0] === "moveTo") ptPieces++;
      if (calls[i][0] === "stroke") { inPt = calls[i][1] === "#5cc8ff"; if (!inPt) ptPieces = 0; else break; }
    }
    assert.equal(ptPieces, 2, "PT drawn as two pieces");
  });
});

test("only the longest window's worth is kept", () => {
  withClock(0, (clk) => {
    const r = graphRig();
    for (let i = 0; i < 100; i++) { clk.adv(1000); frame(r); }
    const k = r.Align.kept(1);
    assert.ok(k.frames >= 60 && k.frames <= 67, "frames kept: " + k.frames);
  });
});

test("the time window: 2 s, 10 s or 1 min, a plain button each", () => {
  withClock(300000, () => {
    const r = graphRig();
    const card = r.cards()[0];
    const canvas = card.find((e) => e.tag === "canvas")[0];
    assert.deepEqual(card.find((e) => /\bwinbtn\b/.test(e.className)).map((e) => e.textContent), ["2 s", "10 s", "1 min"]);
    assert.match(r.buttons(card, "10 s")[0].className, /\bsel\b/, "10 s at first");
    frame(r);
    r.buttons(card, "1 min")[0].click();
    assert.match(r.buttons(card, "1 min")[0].className, /\bsel\b/);
    assert.doesNotMatch(r.buttons(card, "10 s")[0].className, /\bsel\b/);
    canvas.ctx.calls = [];
    tick(r);
    assert.ok(texts(canvas.ctx).includes("-10 s") && texts(canvas.ctx).includes("-50 s"), texts(canvas.ctx).join("|"));
  });
});

test("the key names each line, and says plainly when a head has no PT wire or no threshold", () => {
  const r = graphRig();
  const card = r.cards()[0];
  frame(r);
  assert.deepEqual(r.text(card, "key").map((e) => e.textContent),
    ["Threshold wanted", "Threshold read back", "PT level (Orange/White)", "Laser current (when measured)",
     "\u25B2 MIDI note ON", "\u25BD MIDI note OFF",
     "MIDI marks: this Pico has no marks yet (needs the newer sandswing)"]);
  r.tabs()[1].click();                                      // head 2: old head, no threshold, no PT
  r.sockets[0].recv(r.msg("align", { ch: 2, n: 16, dt: 20, bits: "ffff", ma: 4.9, rb: null, thr: null,
                                     drv: 65535, pt: null, pt_span: null, tower: "inactive", busy: false }));
  const card2 = r.cards()[0];
  const keys = r.text(card2, "key").map((e) => e.textContent);
  assert.equal(keys[0], "Threshold: none on this head");
  assert.equal(keys[2], "PT level (Orange/White)");
});

test("changing head starts a fresh, running graph", () => {
  withClock(10000, (clk) => {
    const r = graphRig();
    const card = r.cards()[0];
    frame(r);
    r.buttons(card, "Stop")[0].click();
    r.tabs()[1].click();                                    // head 2
    r.tabs()[0].click();                                    // and back to head 1
    const back = r.cards()[0];
    assert.equal(back.attrs["data-ch"], "1");
    assert.equal(r.Align.kept(1).frozen, false);
    assert.equal(r.Align.kept(1).frames, 0);
    assert.equal(r.buttons(back, "Stop").length, 1);
  });
});

test("over USB while strokes are in progress a slow, whole report a second is enough for the lines", () => {
  withClock(70000, (clk) => {
    const r = rig(SERIAL);
    serialUp(r);
    const canvas = r.cards()[0].find((e) => e.tag === "canvas")[0];
    for (let i = 0; i < 6; i++) {
      clk.adv(1000);
      const f = r.msg("align", { ch: 1, n: 1, dt: 0, gap: 0, bits: i % 2 ? "80" : "00", ma: 4.9, rb: 30000 + i * 1000,
                                 thr: 30000 + i * 1000, drv: 65535, pt: 1.9 + i * 0.01, pt_span: 0.01,
                                 tower: "active", busy: true, via: "midi" });
      r.timers.filter((t) => t.ms === 400)[0].fn();
      serialUp(r, { midi: { running: true, connected: true, n: i + 1, items: [f], age_ms: 50 } });
    }
    assert.equal(r.Align.kept(1).frames, 6);
    assert.equal(r.Align.kept(1).edges, 6);                  // low, high, low, ... one report each
    canvas.ctx.calls = [];
    tick(r);
    assert.ok(strokesIn(canvas.ctx, "#5cc8ff") >= 1 && strokesIn(canvas.ctx, "#ff9f43") >= 1);
    assert.equal(strokesIn(canvas.ctx, "#ff8bd0"), 0, "no laser current line: it was not measured");
    assert.equal(r.ids["align-tower"].textContent, "strokes in progress: adjusting paused");
  });
});

// ---- bench override: "Ignore tower (bench)" / "Listen to tower" ----

const benchBtn = (r) => r.ids["align-bench"].children[0];
const benchNote = (r) => r.ids["align-bench"].children[1];
const pillText = (r) => r.ids["align-benchpill"].textContent;
const benchRig = (cfg) => {
  const r = rig(cfg);
  const s = r.sockets[0];
  s.open();
  s.recv(r.msg("align_info", { kinds: r.kinds, tower: "active", bench: false }));
  return { r, s };
};
const benchFrame = (r, s, over) => s.recv(r.msg("align", Object.assign(
  { ch: 1, n: 16, dt: 20, gap: 20, bits: "ffff", ma: 4.9, ma_on: 4.9, rb: 32768, thr: 32768, drv: 65535,
    tower: "active", busy: true, bench: false }, over || {})));

test("bench: one big plain toggle; the pill and the buttons follow the Pico's report, not the click", () => {
  const { r, s } = benchRig();
  const b = benchBtn(r);
  assert.equal(b.textContent, "Ignore tower (bench)");
  assert.match(b.className, /benchbtn/);
  assert.equal(pillText(r), "");                              // nothing until the Pico says so
  const card = r.cards()[0];
  assert.equal(r.buttons(card, "+")[0].disabled, true);        // strokes in progress: adjusting paused
  b.click();
  assert.deepEqual(s.sent.pop(), { cmd: "align", bench: true });
  assert.equal(pillText(r), "");                              // clicked, not yet held
  assert.equal(b.textContent, "Ignore tower (bench)");
  s.recv(r.msg("align_ack", { what: "bench", ch: null, ok: true, why: null, tower: "active", bench: true }));
  assert.equal(pillText(r), "BENCH: tower ignored");
  assert.match(r.ids["align-benchpill"].className, /pill-bench/);
  assert.equal(b.textContent, "Listen to tower");
  assert.match(benchNote(r).textContent, /For the bench only/);
  // the tower still reads live, but the buttons work: the lease is what counts
  assert.equal(r.ids["align-tower"].textContent, "strokes in progress (tower ignored: bench)");
  assert.equal(r.buttons(card, "+")[0].disabled, false);
  b.click();
  assert.deepEqual(s.sent.pop(), { cmd: "align", bench: false });
  assert.equal(pillText(r), "BENCH: tower ignored");          // until the Pico says it let go
  benchFrame(r, s, { bench: false });
  assert.equal(pillText(r), "");
  assert.equal(b.textContent, "Ignore tower (bench)");
  assert.equal(r.buttons(card, "+")[0].disabled, true);
  assert.equal(r.ids["align-tower"].textContent, "strokes in progress: adjusting paused");   // the plain words are back
});

test("bench: the frames carry the truth: a lapse on the Pico shows at once", () => {
  const { r, s } = benchRig();
  benchFrame(r, s, { bench: true });
  assert.equal(pillText(r), "BENCH: tower ignored");
  assert.equal(r.buttons(r.cards()[0], "−")[0].disabled, false);
  benchFrame(r, s, { bench: false });                         // the keep-alive lapsed on the Pico
  assert.equal(pillText(r), "");
  assert.equal(r.buttons(r.cards()[0], "−")[0].disabled, true);
  // firmware without the lease: no field, never shown as held
  benchFrame(r, s, { bench: undefined });
  assert.equal(pillText(r), "");
});

test("bench: a refusal is said in words; firmware without it says so", () => {
  const { r, s } = benchRig();
  benchBtn(r).click();
  s.recv(r.msg("align_ack", { what: "bench", ch: null, ok: false, why: "scope not running", tower: "active", bench: false }));
  assert.equal(benchNote(r).textContent, "Not changed: scope not running");
  assert.match(benchNote(r).className, /refused/);
  assert.equal(pillText(r), "");
  benchBtn(r).click();
  s.recv(r.msg("align_ack", { what: "bad", ch: null, ok: false, why: "unknown key", tower: "active" }));
  assert.match(benchNote(r).textContent, /no bench override/);
});

test("bench: with no head being watched the button asks for one and sends nothing", () => {
  const r = rig();
  const s = r.sockets[0];
  s.open();
  s.recv(r.msg("align_info", { kinds: ["empty", "empty", "head_new"], tower: "active" }));
  r.tabs()[0].click();                                        // an inactive head: nothing watched
  const n = s.sent.length;
  benchBtn(r).click();
  assert.equal(s.sent.length, n);
  assert.match(benchNote(r).textContent, /Pick a head/);
});

test("bench: it is given back when the page stops watching, is hidden or is left; the pill goes with the link", () => {
  let { r, s } = benchRig();
  benchFrame(r, s, { bench: true });
  r.tabs()[2].click();                                        // an empty channel: no keep-alive for the lease
  assert.deepEqual(s.sent.filter((m) => "bench" in m), [{ cmd: "align", bench: false }]);
  ({ r, s } = benchRig());
  benchFrame(r, s, { bench: true });
  r.document.visibilityState = "hidden";
  r.listeners.visibilitychange();
  assert.deepEqual(s.sent.filter((m) => "bench" in m), [{ cmd: "align", bench: false }]);
  assert.equal(pillText(r), "");
  ({ r, s } = benchRig());
  benchFrame(r, s, { bench: true });
  r.winListeners.beforeunload();
  assert.deepEqual(s.sent.filter((m) => "bench" in m), [{ cmd: "align", bench: false }]);
  ({ r, s } = benchRig());
  benchFrame(r, s, { bench: true });
  s.close();                                                  // link lost: we do not know any more
  assert.equal(pillText(r), "");
});

test("bench: no lease is asked for, and nothing extra is sent, unless the button is pressed", () => {
  const { r, s } = benchRig();
  r.timers.filter((t) => t.kind === "i" && t.ms === 2000).forEach((t) => t.fn());
  assert.deepEqual(s.sent.filter((m) => "bench" in m), []);
});

test("bench over USB: POSTed with the CSRF token; the pill comes from the MIDI report", () => {
  const r = rig(SERIAL);
  serialUp(r);
  benchBtn(r).click();
  const p = posts(r).pop();
  assert.deepEqual(p.body, { cmd: "align", bench: true });
  assert.equal(p.headers["X-CSRFToken"], "tok+en");
  assert.equal(pillText(r), "");
  serialUp(r, { midi: { running: true, connected: true, n: 1, age_ms: 100, items: [
    { schema: SCHEMA, type: "align_ack", body: { what: "bench", ch: null, ok: true, why: null, thr: null, drv: null,
                                                  tower: "active", bench: true, via: "midi" } }] } });
  assert.equal(pillText(r), "BENCH: tower ignored");
  assert.equal(benchBtn(r).textContent, "Listen to tower");
});


// ---- the MIDI marks: note ON / OFF on the graph (sandswing midi_marks.py, "mk" in each /ws frame) ----

const ON_COL = "#b6ff3d", OFF_COL = "#f2f2f2";
// mk record: [age ms, on, note, velocity, lag ms, went]
const ON_65 = (age, lag) => [age, 1, 65, 100, lag === undefined ? 3 : lag, 1];
const OFF_65 = (age, lag) => [age, 0, 65, 0, lag === undefined ? 1 : lag, 1];
const markCols = [ON_COL, OFF_COL];
const lineXs = (ctx) => {                                   // the x of each vertical mark line (not the time grid)
  const xs = [];
  let path = [];
  for (const c of ctx.calls) {
    if (c[0] === "beginPath") path = [];
    else if (c[0] === "moveTo" || c[0] === "lineTo") path.push(c);
    else if (c[0] === "stroke" && markCols.includes(c[1]) && path.length === 2 &&
             path[0][1] === path[1][1] && path[1][2] > path[0][2]) xs.push(path[0][1]);
  }
  return xs;
};
const hasOff = (e) => e.className.split(" ").includes("off");
const drawn = (r, canvas) => { canvas.ctx.calls = []; tick(r); return canvas.ctx; };

test("MIDI marks: ON is a lime filled triangle on a solid line, OFF a white outlined one on a dashed line, with a key and a readout", () => {
  withClock(100000, () => {
    const r = graphRig();
    const card = r.cards()[0];
    const canvas = card.find((e) => e.tag === "canvas")[0];
    frame(r, { mk: [ON_65(600), OFF_65(300)] });
    assert.equal(r.Align.kept(1).marks, 2);
    const c = drawn(r, canvas);
    assert.ok(strokesIn(c, ON_COL) >= 2, "ON: its line and its triangle");
    assert.ok(c.calls.some((x) => x[0] === "fill" && x[1] === ON_COL), "ON is filled");
    assert.ok(strokesIn(c, OFF_COL) >= 2, "OFF: its line and its triangle");
    assert.ok(!c.calls.some((x) => x[0] === "fill" && x[1] === OFF_COL), "OFF is outlined only");
    const dashes = c.calls.filter((x) => x[0] === "setLineDash").map((x) => JSON.stringify(x[1]));
    assert.ok(dashes.includes("[5,4]"), "OFF's line is dashed");
    assert.ok(dashes.includes("[]"), "ON's line is solid, and the dash is put back");
    // the keys: big and plain, shown as live
    const keys = r.text(card, "key");
    const on = keys.find((e) => /key-mk-on/.test(e.className)), off = keys.find((e) => /key-mk-off/.test(e.className));
    assert.equal(on.textContent, "\u25B2 MIDI note ON");
    assert.equal(off.textContent, "\u25BD MIDI note OFF");
    assert.ok(!hasOff(on));
    assert.equal(keys.find((e) => /key-mk-note/.test(e.className)).textContent, "", "no 'old firmware' note");
    // the readout: the newest note, in words
    const midi = r.text(card, "val")[5], sub = r.text(card, "sub")[5];
    assert.equal(midi.textContent, "OFF 65");           // (no bell table in this rig: the number)
    assert.equal(sub.textContent, "handed to MIDI 1 ms after the beam change");
  });
});

test("MIDI marks line up with the comparator: both are placed from when the frame arrived", () => {
  withClock(100000, () => {
    const r = graphRig();
    const canvas = r.cards()[0].find((e) => e.tag === "canvas")[0];
    // 16 samples, the last one low: the low run starts at the frame's arrival; a note of age 0 is at the same x
    frame(r, { bits: "fffe", mk: [ON_65(0)] });
    const c = drawn(r, canvas);
    const lowX = c.calls.filter((x) => x[0] === "fillRect" && x[3] < 80 && x[2] > 0 && x[1] > 100).map((x) => x[1]);
    const markX = lineXs(c);
    assert.ok(markX.length === 1, "one mark line: " + markX);
    assert.ok(lowX.length >= 1 && Math.abs(lowX[lowX.length - 1] - markX[0]) <= 1.5, "same x: " + lowX + " vs " + markX);
    // and an age is time before that: 500 ms of a 10 s window is 5 % of the plot width back from 'now'
    const r2 = graphRig();
    const cv2 = r2.cards()[0].find((e) => e.tag === "canvas")[0];
    frame(r2, { mk: [ON_65(500)] });
    const x = lineXs(drawn(r2, cv2))[0];
    const W = 400, MARGIN_L = 54, MARGIN_R = 50;
    const want = MARGIN_L + (1 - 500 / 10000) * (W - MARGIN_L - MARGIN_R);
    assert.ok(Math.abs(x - want) <= 1, x + " vs " + want);
  });
});

test("MIDI marks follow the time window and the Stop / Run freeze", () => {
  withClock(500000, (clk) => {
    const r = graphRig();
    const card = r.cards()[0];
    const canvas = card.find((e) => e.tag === "canvas")[0];
    frame(r, { mk: [ON_65(100, 4)] });
    clk.adv(5000);                                         // the note is now 5.1 s old
    assert.equal(lineXs(drawn(r, canvas)).length, 1, "in the 10 s view");
    r.buttons(card, "2 s")[0].click();
    let c = drawn(r, canvas);
    assert.equal(lineXs(c).length, 0, "not in the 2 s view");
    assert.ok(!texts(c).some((x) => /ms$/.test(x)));
    r.buttons(card, "1 min")[0].click();
    assert.equal(lineXs(drawn(r, canvas)).length, 1, "in the 1 min view");
    // ms after the beam change is written only in the 2 s view
    r.buttons(card, "10 s")[0].click();
    assert.ok(!texts(drawn(r, canvas)).includes("+4 ms"));
    clk.adv(-4900);                                        // (the clock back: the note is 200 ms old)
    r.buttons(card, "2 s")[0].click();
    c = drawn(r, canvas);
    assert.equal(lineXs(c).length, 1);
    assert.ok(texts(c).includes("+4 ms"), texts(c).join("|"));
    // Stop: frames carry on but no note is added, and the picture keeps what it had
    r.buttons(card, "Stop")[0].click();
    const k = r.Align.kept(1).marks;
    clk.adv(200);
    frame(r, { mk: [ON_65(50)] });
    assert.equal(r.Align.kept(1).marks, k, "nothing new is kept while stopped");
    assert.equal(r.text(card, "val")[5].textContent, "ON 65", "but the readout is live");
    // Run keeps what was there and takes new notes again
    r.buttons(card, "Run")[0].click();
    frame(r, { mk: [OFF_65(10)] });
    assert.equal(r.Align.kept(1).marks, k + 1);
  });
});

test("MIDI marks are bounded: old ones go with the history, and never more than the limit", () => {
  withClock(900000, (clk) => {
    const r = graphRig();
    frame(r, { mk: [ON_65(0)] });
    clk.adv(70000);                                         // past what the longest window keeps
    frame(r, { mk: [OFF_65(0)] });
    assert.equal(r.Align.kept(1).marks, 1);
    for (let i = 0; i < 100; i++) {                         // 100 frames of 8 notes at once
      clk.adv(10);
      frame(r, { mk: [ON_65(70), OFF_65(60), ON_65(50), OFF_65(40), ON_65(30), OFF_65(20), ON_65(10), OFF_65(0)] });
    }
    assert.ok(r.Align.kept(1).marks <= 400, "kept " + r.Align.kept(1).marks);
  });
});

test("MIDI marks: a note no MIDI port took is still drawn (faint) and says so; junk in mk is ignored", () => {
  withClock(100000, () => {
    const r = graphRig();
    const card = r.cards()[0];
    const canvas = card.find((e) => e.tag === "canvas")[0];
    frame(r, { mk: [[200, 1, 65, 100, 2, 0], null, ["x"], [100]] });
    assert.equal(r.Align.kept(1).marks, 1, "only the real record");
    assert.equal(r.text(card, "sub")[5].textContent, "no MIDI port took it");
    assert.equal(lineXs(drawn(r, canvas)).length, 1);
  });
});

test("MIDI marks: the key says why there are none (older Pico, or USB), and the notes keys go faint", () => {
  const r = graphRig();
  const card = r.cards()[0];
  frame(r);                                                 // a frame with no "mk"
  const note = () => r.text(card, "key").find((e) => /key-mk-note/.test(e.className)).textContent;
  assert.match(note(), /no marks yet/);
  assert.ok(hasOff(r.text(card, "key").find((e) => /key-mk-on/.test(e.className))));
  frame(r, { mk: [] });                                      // marks supported, nothing sent
  assert.equal(note(), "");
  assert.ok(!hasOff(r.text(card, "key").find((e) => /key-mk-off/.test(e.className))));
  frame(r, { via: "midi" });                                 // a USB MIDI report: marks come as their own docs
  assert.equal(note(), "");
  assert.ok(!hasOff(r.text(card, "key").find((e) => /key-mk-on/.test(e.className))));
});

test("MIDI marks: no word says marks are missing over USB, and a link with none says so plainly", () => {
  assert.ok(!/not over USB/.test(SRC), "the old legend is gone");
  const r = rig(SERIAL);                                     // USB, but a Pico without USB MIDI (JSON lines on the data port)
  serialUp(r);
  const card = r.cards()[0];
  r.timers.filter((t) => t.ms === 400)[0].fn();
  serialUp(r, { n: 1, items: [r.msg("align", { ch: 1, n: 1, dt: 0, gap: 0, bits: "80", tower: "inactive", busy: false })] });
  const note = r.text(card, "key").find((e) => /key-mk-note/.test(e.className)).textContent;
  assert.match(note, /this link has none/);
  assert.ok(!/USB MIDI, not/.test(note));
});

test("MIDI marks: a new watch (another head) starts with none", () => {
  withClock(100000, () => {
    const r = graphRig();
    frame(r, { mk: [ON_65(100)] });
    assert.equal(r.Align.kept(1).marks, 1);
    r.tabs()[1].click();
    r.tabs()[0].click();
    assert.equal(r.Align.kept(1).marks, 0);
  });
});


// ---- the MIDI marks over USB MIDI (ingest_midi "align_mark" docs) and the note names in the bell's colour ----

const NOTES = {                                             // Django's bells.align.note_table()
  "65": { bell: 1, name: "F4", colour: "#ff2020" },         // dark enough for the light halo
  "62": { bell: 3, name: "D4", colour: "#ffd000" },         // light: the dark halo
  "53": { bell: 8, name: "F3", colour: "#8b0000" },
};
const HALO_LIGHT = "#f6ecd2", HALO_DARK = "#17130c";
const MARK_DOC = (ch, on, note, age) => ({ ch, on, note, vel: on ? 100 : 0, at_ms: 1, stamped: true, via: "midi", rx_age_ms: age });
const USB_FRAME = (age) => ({ ch: 1, n: 1, dt: 0, gap: 0, bits: "80", ma: 4.9, rb: 32768, thr: 32768, drv: 65535,
                              pt: 1.95, tower: "inactive", busy: false, via: "midi", rx_age_ms: age });
let usbN = 0;
function usbRig() {                                         // USB MIDI, the head on show watched
  const r = rig(Object.assign({ notes: NOTES }, SERIAL));
  serialUp(r);
  return r;
}
function usbPoll(r, docs) {                                 // one poll answered with these docs (frames and marks)
  r.timers.filter((t) => t.ms === 400)[0].fn();
  usbN += docs.length;
  serialUp(r, { midi: { running: true, connected: true, n: usbN, items: docs, age_ms: 50 } });
}
const usbMark = (r, o) => r.msg("align_mark", MARK_DOC(o.ch === undefined ? 1 : o.ch, o.on, o.note, o.age));
const nameCalls = (ctx, name) => ctx.calls.filter((c) => c[0] === "fillText" && c[1] === name);
const MARGIN_L = 54, MARGIN_R = 50, PLOT_W = 400 - MARGIN_L - MARGIN_R;
const xAtAge = (ms, win) => MARGIN_L + (1 - ms / (win || 10000)) * PLOT_W;

test("USB marks: a note ON from USB MIDI is a mark on the graph, placed by its age, named F4 in bell 1's colour", () => {
  withClock(700000, () => {
    const r = usbRig();
    const card = r.cards()[0];
    const canvas = card.find((e) => e.tag === "canvas")[0];
    usbPoll(r, [r.msg("align", USB_FRAME(0)), usbMark(r, { on: true, note: 65, age: 1500 })]);
    assert.equal(r.Align.kept(1).marks, 1);
    const c = drawn(r, canvas);
    const xs = lineXs(c);
    assert.equal(xs.length, 1);
    assert.ok(Math.abs(xs[0] - xAtAge(1500)) <= 1, xs[0] + " vs " + xAtAge(1500));
    assert.ok(c.calls.some((x) => x[0] === "fill" && x[1] === ON_COL), "ON is the filled lime triangle");
    const n = nameCalls(c, "F4");
    assert.equal(n.length, 1, "the name is written once");
    assert.equal(n[0][4], "#ff2020", "in bell 1's colour");
    const halo = c.calls.filter((x) => x[0] === "strokeText" && x[1] === "F4");
    assert.equal(halo[0][4], HALO_LIGHT, "a dark colour gets the light halo");
    assert.ok(n[0][2] > xs[0] && n[0][2] < xs[0] + 20, "beside its triangle");
    // the readout, and the key live
    assert.equal(r.text(card, "val")[5].textContent, "ON F4");
    assert.equal(r.text(card, "sub")[5].textContent, "USB MIDI, bell 1");
    const note = r.text(card, "key").find((e) => /key-mk-note/.test(e.className));
    assert.equal(note.textContent, "");
  });
});

test("USB marks: a light colour gets the dark halo; a note not in the bell table is its number", () => {
  withClock(700000, () => {
    const r = usbRig();
    const canvas = r.cards()[0].find((e) => e.tag === "canvas")[0];
    usbPoll(r, [r.msg("align", USB_FRAME(0)), usbMark(r, { on: true, note: 62, age: 2000 }), usbMark(r, { on: true, note: 99, age: 4000 })]);
    const c = drawn(r, canvas);
    assert.equal(nameCalls(c, "D4")[0][4], "#ffd000");
    assert.equal(c.calls.find((x) => x[0] === "strokeText" && x[1] === "D4")[4], HALO_DARK);
    assert.equal(nameCalls(c, "99")[0][4], ON_COL, "unknown: the number, in the ON colour");
  });
});

test("USB marks: the comparator and the mark are on one axis (both by their age), whatever the poll lag", () => {
  withClock(700000, () => {
    const r = usbRig();
    const canvas = r.cards()[0].find((e) => e.tag === "canvas")[0];
    // a report made 300 ms ago says the beam is low; the note ON came at the same moment
    usbPoll(r, [r.msg("align", Object.assign(USB_FRAME(300), { bits: "00" })), usbMark(r, { on: true, note: 65, age: 300 })]);
    const c = drawn(r, canvas);
    const low = c.calls.filter((x) => x[0] === "fillRect" && x[3] < 80 && x[2] > 0 && x[1] > 100).map((x) => x[1]);
    const mark = lineXs(c);
    assert.equal(mark.length, 1);
    assert.ok(low.length >= 1 && Math.abs(low[low.length - 1] - mark[0]) <= 1.5, "low band starts where the mark is: " + low + " vs " + mark);
    assert.ok(Math.abs(mark[0] - xAtAge(300)) <= 1);
  });
});

test("USB marks: out of order is fine (an ON waits for its stamp), each is kept, and an OFF on top of an ON is not named twice, but is when there is room", () => {
  withClock(700000, () => {
    const r = usbRig();
    const canvas = r.cards()[0].find((e) => e.tag === "canvas")[0];
    usbPoll(r, [r.msg("align", USB_FRAME(0)),
                usbMark(r, { on: false, note: 65, age: 3990 }), usbMark(r, { on: true, note: 65, age: 4000 })]);   // the OFF listed first
    assert.equal(r.Align.kept(1).marks, 2);
    const c = drawn(r, canvas);
    assert.equal(lineXs(c).length, 2);
    assert.equal(nameCalls(c, "F4").length, 1, "10 ms apart: one name, the ON's");
  });
  withClock(700000, () => {
    const r = usbRig();
    const canvas = r.cards()[0].find((e) => e.tag === "canvas")[0];
    usbPoll(r, [r.msg("align", USB_FRAME(0)), usbMark(r, { on: true, note: 65, age: 1500 }), usbMark(r, { on: false, note: 65, age: 700 })]);
    r.buttons(r.cards()[0], "2 s")[0].click();
    const c = drawn(r, canvas);
    assert.equal(nameCalls(c, "F4").length, 2, "far enough apart in the 2 s view: both named");
  });
});

test("USB marks: the newest note by the right edge is named on its left, inside the graph", () => {
  withClock(700000, () => {
    const r = usbRig();
    const canvas = r.cards()[0].find((e) => e.tag === "canvas")[0];
    usbPoll(r, [r.msg("align", USB_FRAME(0)), usbMark(r, { on: true, note: 65, age: 0 })]);
    const c = drawn(r, canvas), x = lineXs(c)[0];
    const n = nameCalls(c, "F4")[0];
    assert.ok(n[2] + 12 <= x, "written to the left of the line at " + x + ": " + n[2]);
  });
});

test("USB marks: only the head being watched, and Stop keeps the picture", () => {
  withClock(700000, () => {
    const r = usbRig();
    const card = r.cards()[0];
    usbPoll(r, [r.msg("align", USB_FRAME(0)), usbMark(r, { ch: 2, on: true, note: 64, age: 100 }), usbMark(r, { on: true, note: 65, age: 100 })]);
    assert.equal(r.Align.kept(1).marks, 1, "bell 2's note is not head 1's");
    r.buttons(card, "Stop")[0].click();
    usbPoll(r, [usbMark(r, { on: false, note: 65, age: 10 })]);
    assert.equal(r.Align.kept(1).marks, 1, "nothing new is kept while stopped");
    assert.equal(r.text(card, "val")[5].textContent, "OFF F4", "but the readout is live");
    r.buttons(card, "Run")[0].click();
    usbPoll(r, [usbMark(r, { on: false, note: 65, age: 10 })]);
    assert.equal(r.Align.kept(1).marks, 2);
  });
});

test("USB marks: bounded like the others, and junk is ignored", () => {
  withClock(700000, (clk) => {
    const r = usbRig();
    usbPoll(r, [r.msg("align", USB_FRAME(0))]);
    const docs = [];
    for (let i = 0; i < 450; i++) docs.push(usbMark(r, { on: i % 2 === 0, note: 65, age: 10 + i }));
    docs.push(r.msg("align_mark", { ch: 1, on: true, note: "x", rx_age_ms: 5 }), r.msg("align_mark", {}), r.msg("align_mark", { ch: 1, on: true, note: 65 }));
    usbPoll(r, docs);
    assert.ok(r.Align.kept(1).marks <= 400, "kept " + r.Align.kept(1).marks);
    clk.adv(70000);
    usbPoll(r, [usbMark(r, { on: true, note: 65, age: 0 })]);
    assert.equal(r.Align.kept(1).marks, 1, "the old ones went with the history");
  });
});

test("note names: over Wi-Fi too, a mark is named in its bell's colour", () => {
  withClock(100000, () => {
    const r = graphRig({ notes: NOTES });
    const canvas = r.cards()[0].find((e) => e.tag === "canvas")[0];
    frame(r, { mk: [ON_65(600), OFF_65(300)] });
    const c = drawn(r, canvas);
    assert.equal(nameCalls(c, "F4").length, 1);
    assert.equal(nameCalls(c, "F4")[0][4], "#ff2020");
  });
});

test("save: the note names are on the graph that goes in the saved picture", () => {
  withClock(500000, () => {
    const { r, card } = capRig([H7], { notes: NOTES });
    frame(r, { mk: [ON_65(1000), OFF_65(500)] });
    const scope = card.find((e) => e.tag === "canvas")[0];
    const n = r.made.length;
    saveBtn(card).click();
    const pic = r.made[n];
    const iDraw = pic.ctx.calls.findIndex((c) => c[0] === "drawImage" && c[1] === scope);
    assert.ok(iDraw >= 0, "the card's graph is in the picture");
    const names = nameCalls(scope.ctx, "F4");
    assert.ok(names.length >= 1 && names[names.length - 1][4] === "#ff2020", "and it has the note name in the bell's colour");
    assert.ok(pic.ctx.calls.every((c) => c[0] !== "fillText" || c[1] !== "F4"), "(the name is on the graph itself, drawn in once)");
  });
});

// ---- Save readings and graph: which head is in this channel, and one button to keep what the card shows ----

const HEADS = { channelUrl: "/heads/channel/", captureUrl: "/heads/capture/", recordsUrl: "/heads/" };
const STAGES = [["accept", "Acceptance test"], ["bench", "On the bench (building)"], ["tower", "In the tower"], ["check", "Re-check"]];
const H7 = { label: "7", url: "/heads/head/7/" };
const lookupReply = (heads, extra) => Object.assign({ ch: 1, heads, records_url: "/heads/", stages: STAGES, max_image_bytes: 1048576 }, extra || {});
const lookups = (r) => r.xhrs.filter((x) => x.method === "GET" && x.url.indexOf(HEADS.channelUrl) === 0);
const saves = (r) => r.xhrs.filter((x) => x.method === "POST" && x.url === HEADS.captureUrl);
const capBox = (card) => card.find((e) => /\bcapture\b/.test(e.className))[0];
const capText = (card, cls) => card.find((e) => e.className.split(" ")[0] === cls)[0];
const saveBtn = (card) => card.find((e) => e.tag === "button" && /\bsavebtn\b/.test(e.className))[0];
const links = (card, cls) => card.find((e) => e.tag === "a" && /\bcaplink\b/.test(e.className) && !/\bgone\b/.test(e.className));
const SAVED = { ok: true, head: "7", reading_id: 5, reading_url: "/heads/head/7/#reading-5", head_url: "/heads/head/7/",
                image_saved: true, image_url: "/heads/image/9/", image_problem: "" };

function capRig(heads, cfg, extra) {
  const r = graphRig(Object.assign({ heads: HEADS }, cfg || {}));
  const card = r.cards()[0];
  const x = lookups(r)[0];
  if (heads !== null) x.reply(200, lookupReply(heads, extra));
  return { r, card, x };
}

test("save: no head records in the page's config, no panel and no questions asked", () => {
  const r = graphRig();
  assert.equal(capBox(r.cards()[0]), undefined);
  assert.equal(r.xhrs.length, 0);
});

test("save: the card asks which head is in channel 1 and says so while it waits", () => {
  const { r, card, x } = capRig(null);
  assert.equal(x.url, "/heads/channel/?ch=1");
  assert.equal(capText(card, "capwho").textContent, "Looking up which head is in channel 1…");
  assert.equal(saveBtn(card).disabled, true);
  assert.equal(capText(card, "capwhy").textContent, "Not available yet.");
});

test("save: one head recorded: 'Head records: Head 7', a big button naming it, enabled once a reading is in", () => {
  const { r, card } = capRig([H7]);
  assert.equal(capText(card, "capwho").textContent, "Head records: Head 7");
  assert.equal(saveBtn(card).textContent, "Save readings and graph to head 7");
  assert.equal(saveBtn(card).disabled, true);
  assert.match(capText(card, "capwhy").textContent, /waiting for the first reading/);
  assert.deepEqual(links(card).map((a) => [a.href, a.textContent]), [["/heads/head/7/", "Open head 7's records"]]);
  frame(r);
  assert.equal(saveBtn(card).disabled, false);
  assert.equal(capText(card, "capwhy").textContent, "");
  assert.equal(capText(card, "capstage").children.length, 4);              // the kinds of reading, from Django
  assert.equal(capText(card, "capstage").value, "accept");
});

test("save: no head in the channel: plain words, a link to the Head records, a disabled button that says why", () => {
  const { r, card } = capRig([]);
  frame(r);
  assert.equal(capText(card, "capwho").textContent, "No head recorded in channel 1");
  assert.deepEqual(links(card).map((a) => a.href), ["/heads/"]);
  assert.equal(saveBtn(card).textContent, "Save readings and graph");
  assert.equal(saveBtn(card).disabled, true);
  assert.equal(capText(card, "capwhy").textContent, "Not available: no head is recorded in channel 1.");
  saveBtn(card).click();
  assert.equal(saves(r).length, 0);
});

test("save: two heads claim the channel: it says so plainly and will not save", () => {
  const { r, card } = capRig([{ label: "3", url: "/heads/head/3/" }, H7]);
  frame(r);
  assert.equal(capText(card, "capwho").textContent, "Two heads are recorded in channel 1: head 3 and head 7");
  assert.equal(saveBtn(card).disabled, true);
  assert.match(capText(card, "capwhy").textContent, /only one head can be in a channel/);
  assert.deepEqual(links(card).map((a) => a.href), ["/heads/"]);
});

test("save: the records cannot be reached: says so, button off", () => {
  const { r, card, x } = capRig(null);
  frame(r);
  x.reply(500, {});
  assert.match(capText(card, "capwho").textContent, /Could not ask the head records which head is in channel 1/);
  assert.match(capText(card, "capwhy").textContent, /the head records answered 500/);
  assert.equal(saveBtn(card).disabled, true);
});

test("save: a channel that is not an active head has nothing to save", () => {
  const { r, card } = capRig([H7]);
  frame(r);
  r.tabs()[2].click();                                          // channel 3: empty
  const c3 = r.cards()[0];
  lookups(r).pop().reply(200, lookupReply([{ label: "4", url: "/heads/head/4/" }], { ch: 3 }));
  assert.match(capText(c3, "capwhy").textContent, /channel 3 is not an active head/);
  assert.equal(saveBtn(c3).disabled, true);
});

test("save: the records are asked again from time to time, and a changed answer shows", () => {
  const { r, card } = capRig([H7]);
  frame(r);
  r.timers.filter((t) => t.kind === "i" && t.ms === 15000).forEach((t) => t.fn());
  assert.equal(lookups(r).length, 2);
  lookups(r)[1].reply(200, lookupReply([{ label: "9", url: "/heads/head/9/" }]));
  assert.equal(capText(card, "capwho").textContent, "Head records: Head 9");
});

test("save: one push sends what the card shows, with the PT lit = lowest and dark = highest in the window, and a picture", () => {
  withClock(500000, (clk) => {
    const { r, card } = capRig([H7]);
    frame(r, { pt: 2.11, ma: 7.6, drv: 19661, thr: 32768 });
    clk.adv(300);
    frame(r, { pt: 0.31, ma: 7.6, drv: 19661, thr: 32768 });
    clk.adv(300);
    frame(r, { pt: 1.7, ma: 7.6, drv: 19661, thr: 32768 });
    capText(card, "capcaption").value = "after the new PWM";
    capText(card, "capstage").value = "bench";
    saveBtn(card).click();
    assert.equal(saves(r).length, 1);
    const p = saves(r)[0];
    assert.equal(p.headers["X-CSRFToken"], "tok+en");
    assert.equal(p.headers["Content-Type"], "application/json");
    const b = p.body;
    assert.match(b.image, /^data:image\/png;base64,PNG-\d+x\d+$/);
    delete b.image;
    assert.deepEqual(b, { ch: 1, head: "7", stage: "bench", caption: "after the new PWM", drive_pct: 30,
                          laser_ma: 7.6, ma_old: false, threshold: 32768, pt_now: 1.7, pt_min: 0.31,
                          pt_max: 2.11, window_ms: 10000, stopped: false });
    assert.equal(saveBtn(card).disabled, true);                 // not twice by accident while it is away
    assert.equal(saveBtn(card).textContent, "Saving…");
    p.reply(200, SAVED);
    assert.match(capText(card, "capresult").className, /saved/);
    const spans = capText(card, "capresult").children;
    assert.match(spans[0].textContent, /^Saved to head 7 at \d{4}-\d\d-\d\d \d\d:\d\d:\d\d: the readings and the graph picture\.$/);
    assert.deepEqual(links(card).filter((a) => /^See/.test(a.textContent)).map((a) => [a.textContent, a.href]),
      [["See the saved readings", "/heads/head/7/#reading-5"], ["See the saved picture", "/heads/image/9/"]]);
    assert.equal(saveBtn(card).disabled, false);                // ready for another
  });
});

test("save: only what is in the window counts, and a stopped graph is saved as it stands", () => {
  withClock(500000, (clk) => {
    const { r, card } = capRig([H7]);
    frame(r, { pt: 0.2 });                                      // long ago
    clk.adv(5000);
    frame(r, { pt: 1.9 });
    frame(r, { pt: 1.2 });
    r.buttons(card, "2 s")[0].click();                          // the last 2 s only
    saveBtn(card).click();
    let b = saves(r)[0].body;
    assert.equal(b.window_ms, 2000);
    assert.equal(b.pt_min, 1.2);
    assert.equal(b.pt_max, 1.9);
    saves(r)[0].reply(200, SAVED);
    r.buttons(card, "Stop")[0].click();
    clk.adv(1000);
    frame(r, { pt: 0.05, ma: 9.9 });                            // the readouts move on, the stopped graph does not
    saveBtn(card).click();
    b = saves(r)[1].body;
    assert.equal(b.stopped, true);
    assert.equal(b.pt_now, 0.05);
    assert.equal(b.pt_min, 1.2);
    assert.equal(b.laser_ma, 9.9);
  });
});

test("save: a head with no PT wire sends no lit / dark; a laser mA from before strokes is flagged", () => {
  const { r, card } = capRig([H7]);
  frame(r, { pt: null, busy: true });
  saveBtn(card).click();
  const b = saves(r)[0].body;
  assert.equal(b.pt_min, null);
  assert.equal(b.pt_max, null);
  assert.equal(b.pt_now, null);
  assert.equal(b.ma_old, true);
});

test("save: the picture is the graph with a title and its key", () => {
  withClock(500000, (clk) => {
    const { r, card } = capRig([H7]);
    frame(r, { thr: 32768, rb: 32768, pt: 1.7, ma: 7.6, mk: [ON_65(100), OFF_65(50)] });
    const n = r.made.length;                                   // the card's own canvas is in there already
    saveBtn(card).click();
    assert.equal(r.made.length, n + 1);
    const pic = r.made[n], t = texts(pic.ctx);
    const scope = card.find((e) => e.tag === "canvas")[0];
    assert.ok(pic.ctx.calls.some((c) => c[0] === "drawImage" && c[1] === scope), "the card's own graph is in it");
    assert.ok(pic.height > scope.height, "room for the title and the key");
    assert.equal(pic.width, scope.width);
    assert.match(t[0], /^Head 7 · channel 1 · \d{4}-\d\d-\d\d \d\d:\d\d:\d\d$/);
    assert.match(t[1], /^last 10 s, graph running · drive 100\.0 % · laser 7\.6 mA · threshold 32768 · PT now 1\.70 V · PT lowest 1\.70 V, highest 1\.70 V$/);
    for (const w of ["Comparator high", "Comparator low", "Threshold wanted", "Threshold read back", "PT level",
                     "Laser current (mA)", "MIDI note ON", "MIDI note OFF"]) assert.ok(t.includes(w), w);
    assert.ok(saves(r)[0].body.image.length > 10);
  });
});

test("save: the key lists only what the graph has", () => {
  const { r, card } = capRig([H7]);
  frame(r, { thr: null, rb: null, pt: null, ma: null });
  const n = r.made.length;
  saveBtn(card).click();
  const t = texts(r.made[n].ctx);
  assert.ok(t.includes("Comparator high"));
  for (const w of ["Threshold wanted", "PT level", "Laser current (mA)", "MIDI note ON"]) assert.ok(!t.includes(w), w);
});

test("save: a picture that cannot be made, or is too big, is left out and the reading still goes", () => {
  const { r, card } = capRig([H7]);
  frame(r);
  const orig = r.document.createElement;
  r.document.createElement = (t) => { const e = orig(t); e.dataUrl = "data:,"; return e; };       // a canvas that will not make a PNG
  saveBtn(card).click();
  assert.equal(saves(r)[0].body.image, "");
  saves(r)[0].reply(200, Object.assign({}, SAVED, { image_saved: false, image_url: "" }));
  assert.match(capText(card, "capresult").children[0].textContent, /The graph picture was NOT saved: this browser could not make the picture\./);
  assert.deepEqual(links(card).filter((a) => /^See/.test(a.textContent)).map((a) => a.textContent), ["See the saved readings"]);
  // too big for the limit the server gave
  const big = capRig([H7], undefined, { max_image_bytes: 4 });
  frame(big.r);
  saveBtn(big.card).click();
  assert.equal(saves(big.r)[0].body.image, "");
  saves(big.r)[0].reply(200, Object.assign({}, SAVED, { image_saved: false, image_url: "" }));
  assert.match(capText(big.card, "capresult").children[0].textContent, /NOT saved: the picture was too big to keep/);
});

test("save: the server's reason for dropping the picture is shown", () => {
  const { r, card } = capRig([H7]);
  frame(r);
  saveBtn(card).click();
  saves(r)[0].reply(200, Object.assign({}, SAVED, { image_saved: false, image_url: "", image_problem: "the picture is too big (2048 KB; the limit is 1024 KB)" }));
  assert.match(capText(card, "capresult").children[0].textContent, /NOT saved: the picture is too big \(2048 KB/);
});

test("save: refusals say nothing was saved; a changed record makes the card look again", () => {
  const { r, card } = capRig([H7]);
  frame(r);
  saveBtn(card).click();
  saves(r)[0].reply(409, { ok: false, error: "The records now say head 3 is in channel 1, not head 7: nothing saved. Reload this page." });
  assert.match(capText(card, "capresult").className, /refused/);
  assert.equal(capText(card, "capresult").children[0].textContent,
    "Nothing saved: The records now say head 3 is in channel 1, not head 7: nothing saved. Reload this page..");
  assert.equal(lookups(r).length, 2, "asked the records again");
  assert.equal(saveBtn(card).disabled, false);
  saveBtn(card).click();
  saves(r)[1].reply(403, null);
  assert.match(capText(card, "capresult").children[0].textContent, /security check failed: reload this page/);
  saveBtn(card).click();
  saves(r)[2].onerror();
  assert.match(capText(card, "capresult").children[0].textContent, /no answer from the head records/);
  assert.equal(saveBtn(card).disabled, false);
});

test("save: over USB the readings and picture still go to Django, not to the Pico", () => {
  const r = rig(Object.assign({ heads: HEADS }, SERIAL));
  serialUp(r);
  const card = r.cards()[0];
  lookups(r)[0].reply(200, lookupReply([H7]));
  const usbFrame = r.msg("align", { ch: 1, n: 3, dt: 500, gap: 500, bits: "a0", ma: 4.9, rb: 32768, thr: 32768,
                                    drv: 65535, pt: 1.18, pt_span: 0.05, tower: "inactive", busy: false, via: "midi" });
  r.timers.filter((t) => t.ms === 400)[0].fn();
  const polls = r.xhrs.filter((x) => x.method === "GET" && x.url.indexOf("/farm/heads/serial/") === 0);
  polls[polls.length - 1].reply(200, { running: true, connected: true, n: 0, items: [],
    heartbeat: { schema: SCHEMA, type: "heartbeat", body: { tower: "inactive", chan: HB_CHAN } },
    midi: { running: true, connected: true, n: 1, items: [usbFrame], age_ms: 50 } });
  const before = posts(r).length;
  saveBtn(card).click();
  const p = saves(r)[0];
  assert.equal(p.url, "/heads/capture/");
  assert.equal(p.headers["X-CSRFToken"], "tok+en");
  assert.equal(posts(r).length, before + 1);
  assert.equal(p.body.laser_ma, 4.9);
  assert.equal(p.body.pt_now, 1.18);
});

test("threshold: the 10 % buttons send thr10, and a thr10 ack reads as a threshold change", () => {
  const { r, s } = laserRig();
  const c1 = r.cards()[0];                             // head 1: a new head
  const row = c1.find((e) => e.className.split(" ")[0] === "pair")[0];
  assert.deepEqual(row.children.map((e) => e.textContent), ["Threshold", "\u221210 %", "\u2212", "+", "+10 %", "mid"]);
  r.buttons(c1, "\u221210 %")[0].click();
  assert.deepEqual(s.sent.pop(), { cmd: "align", ch: 1, thr10: -1 });
  pressLockOver(r);
  r.buttons(c1, "+10 %")[0].click();
  assert.deepEqual(s.sent.pop(), { cmd: "align", ch: 1, thr10: 1 });
  s.recv(r.msg("align_ack", { what: "thr10", ch: 1, ok: true, thr: 39321, drv: 65535, tower: "inactive" }));
  assert.match(r.text(c1, "msg")[0].textContent, /^Threshold now 60\.0 %.*not saved/);
  s.recv(r.msg("align_ack", { what: "thr10", ch: 1, ok: false, why: "at limit", thr: 65535, drv: 65535, tower: "inactive" }));
  assert.match(r.text(c1, "msg")[0].textContent, /^Not changed: at limit/);
  // the drive row keeps its own 10 % buttons
  pressLockOver(r);
  r.buttons(c1, "\u221210 %")[1].click();
  assert.deepEqual(s.sent.pop(), { cmd: "align", ch: 1, drive10: -1 });
  // the threshold 10 % buttons wait for a quiet tower, like - / +
  s.recv(r.msg("align_ack", { what: "thr10", ch: 1, ok: true, thr: 39321, drv: 65535, tower: "active" }));
  assert.equal(r.buttons(c1, "+10 %")[0].disabled, true);
  pressLockOver(r);
  s.recv(r.msg("align_ack", { what: "thr10", ch: 1, ok: true, thr: 39321, drv: 65535, tower: "inactive" }));
  assert.equal(r.buttons(c1, "+10 %")[0].disabled, false);
  // an old head has no threshold: its 10 % buttons are greyed too
  r.tabs()[1].click();
  const c2 = r.cards()[0];
  assert.match(c2.className, /lasertest/);             // laser test head: no PT side
  assert.equal(r.buttons(c2, "\u221210 %")[0].disabled, true);
});

test("tabs and card title name the mapped head and bell", () => {
  const r = rig({ mapping: { "1": { head: 3, bell: 1 }, "2": { head: null, bell: 4 },
                             "3": { head: null, bell: null } } });
  r.sockets[0].open();
  r.sockets[0].recv(r.msg("align_info", { kinds: r.kinds, tower: "inactive" }));
  const want = ["Ch 1 · Head 3 · Bell 1", "Ch 2 · no head · Bell 4", "Ch 3 · no head"];
  want.forEach((label, i) => {
    assert.equal(r.text(r.tabs()[i], "num")[0].textContent, label);
    r.tabs()[i].click();
    const h = r.cards()[0].find((e) => e.tag === "h2")[0];
    assert.equal(h.children[0].textContent, label);
  });
  assert.equal(r.text(r.tabs()[0], "kw")[0].textContent, "new");
});

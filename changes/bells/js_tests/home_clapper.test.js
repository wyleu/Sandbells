// node --test changes/bells/js_tests/  -- home_clapper.js: the home page's clapper circles ring their bell
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const HC = require("../static/js/home_clapper.js");
const BM = require("../static/js/bell_motion.js");

function node(tag) {
  const n = {
    tag, attrs: {}, children: [], style: {}, listeners: {}, textContent: "", parent: null,
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; },
    appendChild(c) { c.parent = this; this.children.push(c); return c; },
    insertBefore(c, ref) {
      c.parent = this;
      const i = this.children.indexOf(ref);
      if (i < 0) this.children.push(c); else this.children.splice(i, 0, c);
      return c;
    },
    addEventListener(ev, fn) { (this.listeners[ev] = this.listeners[ev] || []).push(fn); },
    fire(ev, extra) {
      const e = Object.assign({ stopped: false, prevented: false,
        stopPropagation() { this.stopped = true; }, preventDefault() { this.prevented = true; } }, extra || {});
      (this.listeners[ev] || []).forEach((fn) => fn(e));
      return e;
    },
    set innerHTML(v) { this.children = []; },
    querySelectorAll(sel) {
      const out = [];
      const walk = (x) => x.children.forEach((c) => {
        if (matches(c, sel)) out.push(c);
        walk(c);
      });
      walk(this);
      return out;
    },
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
  };
  return n;
}

function matches(c, sel) {
  const parts = sel.trim().split(/\s+/);
  if (parts.length > 1) {
    if (!matches(c, parts[parts.length - 1])) return false;
    for (let p = c.parent; p; p = p.parent) {
      if (matches(p, parts.slice(0, -1).join(" "))) return true;
    }
    return false;
  }
  const m = /^\.([\w-]+)(?:\[data-bell="(\d+)"\])?$/.exec(sel);
  if (!m) throw new Error("unsupported selector " + sel);
  return c.attrs.class === m[1] && (m[2] === undefined || c.attrs["data-bell"] === m[2]);
}

const flush = () => new Promise((resolve) => setImmediate(resolve));

function rig(opts) {
  opts = opts || {};
  let clock = 100000;
  const box = node("div"), host = node("div"), status = node("span"), csrf = node("input");
  box.setAttribute("data-ring-url", "/chimes/bells/ring/");
  host.setAttribute("data-feed-poll-ms", "1000");
  csrf.value = "hidden-token";
  const doc = {
    cookie: opts.noCookie ? "" : "csrftoken=cookie-token",
    createElementNS: (ns, tag) => node(tag),
    getElementById: (id) => ({ "bell-display": box, "bell-circle": host,
      "home-clapper-state": status, "home-sound-csrf": csrf })[id] || null,
  };
  const win = { document: doc };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "..", "static", "js", "bell_band.js"), "utf8"),
    { window: win, document: doc, requestAnimationFrame: () => {}, Math });

  const shaken = [], posts = [];
  const settle = win.BellBand.settleDemo;
  win.BellBand.settleDemo = (el, bell) => { shaken.push(bell); return settle(el, bell); };
  win.Date = { now: () => clock };
  win.setTimeout = () => 1;
  win.clearTimeout = () => {};
  let reply = opts.reply || { status: 200, body: { ok: true } };
  win.fetch = (url, init) => {
    posts.push({ url, init, shakenBefore: shaken.length });
    if (reply.network) return Promise.reject(new Error("offline"));
    return Promise.resolve({
      ok: reply.status >= 200 && reply.status < 300,
      status: reply.status,
      json: () => Promise.resolve(reply.body),
    });
  };
  HC.init(doc, win);
  // kiosk_bells.js draws later; the observer (or attach) then adds the controls
  win.BellBand.draw(host, { width: 250, height: 250, bells: [1, 2, 3, 4, 5, 6, 7, 8] });
  const api = HC.init(doc, win);
  const move = BM.create(host, (bell) => win.BellBand.settleDemo(host, bell));
  const pad = (b) => host.querySelector('.bell-pad[data-bell="' + b + '"]');
  return {
    host, box, status, shaken, posts, pad, api,
    hit: (b) => pad(b).querySelector(".bell-clapper-hit"),
    live: (b) => move({ type: "stroke", bell: b, body: {} }),
    advance: (ms) => { clock += ms; },
    setReply: (r) => { reply = r; },
  };
}

test("each of the eight bells gets one accessible clapper control", () => {
  const r = rig();
  r.api.attach();
  assert.equal(r.host.querySelectorAll(".bell-clapper-hit").length, 8);
  for (let b = 1; b <= 8; b++) {
    const hit = r.hit(b);
    const clap = r.pad(b).querySelector(".bell-clapper");
    assert.equal(hit.getAttribute("role"), "button");
    assert.equal(hit.getAttribute("tabindex"), "0");
    assert.equal(hit.getAttribute("aria-label"), "Ring bell " + b);
    assert.equal(hit.style.cursor, "pointer");
    assert.ok(Number(hit.getAttribute("r")) > Number(clap.getAttribute("r")));
    assert.ok(Number(hit.getAttribute("r")) < r.host.__bellBand.mouthByBell[b]);
    assert.equal(r.pad(b).listeners.click, undefined);   // the rest of the pad stays display only
  }
});

test("a tap shakes that bell at once and posts the bell with the CSRF token", async () => {
  const r = rig();
  const e = r.hit(4).fire("click");
  assert.equal(e.stopped, true);
  assert.deepEqual(r.shaken, [4]);
  assert.equal(r.posts.length, 1);
  const p = r.posts[0];
  assert.equal(p.url, "/chimes/bells/ring/");
  assert.equal(p.init.method, "POST");
  assert.deepEqual(JSON.parse(p.init.body), { bell: 4 });
  assert.equal(p.init.headers["X-CSRFToken"], "cookie-token");
  assert.equal(p.shakenBefore, 1);
  await flush();
});

test("the live stroke that follows a tap does not restart the movement; later strokes do", async () => {
  const r = rig();
  r.hit(2).fire("click");
  await flush();
  r.advance(20);
  r.live(2);
  assert.deepEqual(r.shaken, [2]);
  r.live(3);
  r.live(2);
  assert.deepEqual(r.shaken, [2, 3, 2]);
  r.hit(5).fire("click");
  r.advance(60000);
  r.live(5);
  assert.deepEqual(r.shaken, [2, 3, 2, 5, 5]);
});

test("keyboard and the moving clapper ring too; the hidden input gives the token without a cookie", async () => {
  const r = rig({ noCookie: true });
  const e = r.hit(1).fire("keydown", { key: "Enter" });
  assert.equal(e.prevented, true);
  r.hit(1).fire("keydown", { key: "Enter", repeat: true });
  r.hit(1).fire("keydown", { key: "a" });
  r.pad(8).querySelector(".bell-clapper").fire("click");
  assert.deepEqual(r.posts.map((p) => JSON.parse(p.init.body).bell), [1, 8]);
  assert.equal(r.posts[0].init.headers["X-CSRFToken"], "hidden-token");
  await flush();
});

test("an unpatched bell or an offline concentrator still shakes and shows why", async () => {
  const r = rig({ reply: { status: 409, body: { ok: false, bell: 8, error: "bell not patched" } } });
  r.hit(8).fire("click");
  await flush();
  assert.deepEqual(r.shaken, [8]);
  assert.equal(r.status.textContent, "Bell 8 is not patched to a channel");
  r.live(8);                                  // nothing was sent: a real stroke still moves it
  assert.deepEqual(r.shaken, [8, 8]);
  r.setReply({ network: true });
  r.hit(3).fire("click");
  await flush();
  assert.deepEqual(r.shaken, [8, 8, 3]);
  assert.equal(r.status.textContent, "Bell 3: concentrator not reached");
});

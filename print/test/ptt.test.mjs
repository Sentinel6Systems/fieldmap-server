// The Push-to-Talk part of Comms as the page runs it (src/ptt.js): hidden while the server has Push-to-Talk off, nothing
// that makes sound or a connection before a press, listening only, and the recordings. A small stand-in for the page, the
// server, the WebSocket and Web Audio. Run: npm test. (Not tried in a real browser: see CHANGELOG.)
import { test, mock, beforeEach, afterEach } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const file = (p) => readFileSync(new URL(`../${p}`, import.meta.url));
const ME = "web-0011223344556677", BRAVO = "test-phone-0002";
const hex = (n) => n.toString(16).padStart(32, "0");
/** Until `done()`: the decoder is compiled off the main thread, so this takes a moment of real time. */
const until = async (done) => { for (let i = 0; i < 20000 && !done(); i++) await new Promise((r) => setImmediate(r)); assert.ok(done(), "it did not happen"); };
const flush = async () => { for (let i = 0; i < 5; i++) await new Promise((r) => setImmediate(r)); };

/* ---------- the page ---------- */
function element(id) {
  const el = {
    id, hidden: false, textContent: "", className: "", children: [], onclick: null, _classes: new Set(),
    classList: { toggle: (c, on) => (on ? el._classes.add(c) : el._classes.delete(c)), contains: (c) => el._classes.has(c) },
    append(...c) { el.children.push(...c); }, replaceChildren(...c) { el.children = c; },
  };
  return el;
}
const ids = ["ptt", "ptt-strip", "ptt-listen", "ptt-note", "ptt-clips"];
let page, server, sockets, contexts, asked, now;

class FakeSocket {
  constructor(url) { this.url = url; this.sent = []; sockets.push(this); }
  send(d) { this.sent.push(d); }
  close() { this.closed = true; }
  say(m) { this.onmessage({ data: JSON.stringify(m) }); }
}
class FakeContext {
  constructor(o) { this.options = o; this.currentTime = 0; this.state = "suspended"; this.destination = {}; this.started = []; contexts.push(this); }
  async resume() { this.state = "running"; }
  createBuffer(c, length) { return { length, getChannelData: () => new Float32Array(length) }; }
  createBufferSource() { const ctx = this; return { connect() {}, start(at) { ctx.started.push({ at, length: this.buffer.length }); }, stop() { if (this.onended) this.onended(); } }; }
}

beforeEach(() => {
  mock.timers.enable({ apis: ["setTimeout", "setInterval"] });
  page = Object.fromEntries(ids.map((i) => [i, element(i)]));
  page.ptt.hidden = true;
  sockets = []; contexts = []; asked = 0;
  server = { info: { code: 200, body: { version: 1, enabled: true, codecs: ["codec2-3200"] } }, clips: [], fetched: [] };
  globalThis.location = { protocol: "http:", host: "192.0.2.10" };
  globalThis.WebSocket = FakeSocket;
  globalThis.AudioContext = FakeContext;
  globalThis.document = { createElement: () => element("row") };
  globalThis.fetch = async (url) => {
    server.fetched.push(String(url));
    const reply = (code, body, bytes) => ({ ok: code === 200, status: code, json: async () => { if (body === undefined) throw new Error("no json"); return body; }, arrayBuffer: async () => bytes });
    if (url === "codec2.wasm") { const b = file("public/codec2.wasm"); return reply(200, undefined, b.buffer.slice(b.byteOffset, b.byteOffset + b.length)); }
    if (url === "/mapvoice/info") return server.info.code === 0 ? Promise.reject(new Error("down")) : reply(server.info.code, server.info.body);
    if (String(url).startsWith("/mapvoice/clips?")) return reply(200, { seq: 9, clips: server.clips });
    const m = /^\/mapvoice\/clips\/([0-9a-f]{32})$/.exec(url);
    if (m) { const b = file("test/vectors/3200.c2"); return reply(200, undefined, b.buffer.slice(b.byteOffset, b.byteOffset + b.length)); }
    return reply(404, { error: "no" });
  };
});
afterEach(() => { mock.timers.reset(); for (const k of ["location", "WebSocket", "AudioContext", "document", "fetch"]) delete globalThis[k]; });

async function open(name = "Alpha") {
  const { initPtt } = await import("../src/ptt.js");
  const ptt = initPtt({ $: (id) => page[id], uid: ME, name: () => name, askName: () => asked++, nameOf: (u) => (u === BRAVO ? "Bravo" : "Unknown") });
  ptt.show(true);
  await flush();
  return ptt;
}
const clip = { id: hex(1), seq: 5, from: BRAVO, name: "Bravo", to: "*", time: new Date().toISOString(), ms: 1600, codec: "codec2-3200" };

test("it is hidden while the server has Push-to-Talk off, has no such service, refuses, or does not answer", async () => {
  for (const info of [{ code: 200, body: { version: 1, enabled: false } }, { code: 404, body: undefined }, { code: 403, body: { error: "no" } }, { code: 0 }, { code: 200, body: { version: 2, enabled: true } }]) {
    server.info = info;
    const ptt = await open();
    assert.equal(page.ptt.hidden, true, JSON.stringify(info));
    assert.ok(!server.fetched.some((u) => u.startsWith("/mapvoice/clips")), "no recordings asked for");
    ptt.show(false);
  }
  assert.equal(sockets.length + contexts.length, 0);
});

test("it shows while the server has it on, with the recordings, and asks for nothing else", async () => {
  server.clips = [clip];
  const ptt = await open();
  assert.equal(page.ptt.hidden, false);
  assert.deepEqual(server.fetched, ["/mapvoice/info", `/mapvoice/clips?for=${ME}`]);
  assert.equal(page["ptt-clips"].children.length, 1);
  assert.equal(page["ptt-listen"].textContent, "Listen");
  assert.match(page["ptt-strip"].textContent, /^Not listening/);
  ptt.show(false);
});

test("nothing plays or connects before a press: not the sound context, not the decoder, not the socket", async () => {
  const ptt = await open();
  mock.timers.tick(120_000);
  await flush();
  assert.equal(contexts.length, 0);
  assert.equal(sockets.length, 0);
  assert.ok(!server.fetched.includes("codec2.wasm"));
  ptt.show(false);
});

test("Listen without a Display Name asks for one and does nothing else", async () => {
  const ptt = await open("");
  await page["ptt-listen"].onclick();
  await flush();
  assert.equal(asked, 1);
  assert.equal(contexts.length + sockets.length, 0);
  ptt.show(false);
});

test("Listen starts the sound, loads the decoder, connects, and sends the hello and only that", async () => {
  const ptt = await open();
  page["ptt-listen"].onclick();
  await until(() => sockets.length);
  assert.equal(contexts.length, 1);
  assert.equal(contexts[0].state, "running");
  assert.ok(server.fetched.includes("codec2.wasm"));
  assert.equal(sockets.length, 1);
  assert.equal(sockets[0].url, "ws://192.0.2.10/mapvoice/talk");
  sockets[0].onopen();
  sockets[0].say({ type: "welcome", version: 1, people: [{ uid: ME, name: "Alpha" }, { uid: BRAVO, name: "Bravo" }] });
  assert.match(page["ptt-strip"].textContent, /^Listening · 2 on Push-to-Talk/);
  assert.equal(page["ptt-listen"].textContent, "Stop Listening");
  sockets[0].say({ type: "start", stream: 3, id: hex(3), from: BRAVO, name: "Bravo", to: ME, time: "2026-11-28T17:40:35Z", codec: "codec2-3200" });
  const packet = file("test/vectors/3200.c2").subarray(7, 7 + 24 * 8);
  sockets[0].onmessage({ data: Uint8Array.from([3, ...packet]).buffer });
  assert.equal(contexts[0].started.length, 1, "the voice is played");
  assert.equal(page["ptt-strip"].textContent, "RX · Bravo (to you)");
  assert.equal(page["ptt-strip"].classList.contains("rx"), true);
  sockets[0].say({ type: "end", stream: 3, id: hex(3), ms: 480, reason: "released", codec: "codec2-3200" });
  assert.equal(page["ptt-strip"].textContent, "RX · Bravo (to you)", "the name stays");
  mock.timers.tick(9_000);
  assert.match(page["ptt-strip"].textContent, /^RX/);
  mock.timers.tick(2_000);
  assert.match(page["ptt-strip"].textContent, /^Listening/);
  assert.deepEqual(sockets[0].sent.map((x) => JSON.parse(x)), [{ type: "hello", version: 1, uid: ME, name: "Alpha" }]);
  page["ptt-listen"].onclick();
  assert.equal(sockets[0].closed, true);
  assert.equal(page["ptt-listen"].textContent, "Listen");
  ptt.show(false);
});

test("Play fetches the recording, decodes it and plays it; Stop cuts it", async () => {
  server.clips = [clip];
  const ptt = await open();
  const row = page["ptt-clips"].children[0];
  row.children[1].onclick();
  await until(() => contexts[0] && contexts[0].started.length);
  assert.ok(server.fetched.includes(`/mapvoice/clips/${hex(1)}`));
  assert.equal(contexts.length, 1);
  assert.equal(contexts[0].started.length, 1);
  assert.equal(contexts[0].started[0].length, 12800);
  assert.equal(sockets.length, 0, "a recording needs no connection");
  assert.equal(page["ptt-clips"].children[0].children[1].textContent, "Stop");
  page["ptt-clips"].children[0].children[1].onclick();
  assert.equal(page["ptt-clips"].children[0].children[1].textContent, "Play");
  ptt.show(false);
});

test("a recording that is gone says so", async () => {
  server.clips = [{ ...clip, id: hex(2) }];
  const orig = globalThis.fetch;
  globalThis.fetch = async (url, o) => (/clips\/[0-9a-f]{32}$/.test(url) ? { ok: false, status: 404 } : orig(url, o));
  const ptt = await open();
  page["ptt-clips"].children[0].children[1].onclick();
  await until(() => page["ptt-note"].textContent);
  assert.equal(page["ptt-note"].textContent, "That recording could not be played.");
  ptt.show(false);
});

test("the server switches it off: the part goes and the connection with it", async () => {
  const ptt = await open();
  page["ptt-listen"].onclick();
  await until(() => sockets.length);
  sockets[0].onopen();
  server.info = { code: 200, body: { version: 1, enabled: false } };
  mock.timers.tick(30_000);
  await until(() => page.ptt.hidden);
  assert.equal(page.ptt.hidden, true);
  assert.equal(sockets[0].closed, true);
  ptt.show(false);
});

test("it steps aside while a conversation is open, and looks at the server only while Comms is in view", async () => {
  const ptt = await open();
  ptt.suppress(true);
  assert.equal(page.ptt.hidden, true);
  ptt.suppress(false);
  assert.equal(page.ptt.hidden, false);
  ptt.show(false);
  const before = server.fetched.length;
  mock.timers.tick(300_000);
  await flush();
  assert.equal(server.fetched.length, before, "the map out of view asks nothing");
});

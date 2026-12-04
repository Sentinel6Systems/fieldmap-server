// Push-to-Talk in Comms (src/voice.js): what this page says to the server (only a hello), how it takes the
// voices the server sends (docs/push-to-talk.md), the recordings, and the sound queue. No browser needed: the WebSocket
// and Web Audio are small stand-ins here. Run: npm test.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { loadCodec2, parseC2, CODECS } from "../src/codec2.js";
import { Receiver, Speaker, listen, socketUrl, hello, closeAdvice, rxLine, clipTitle, clipDetail, mergeClips, splitFrame, RX_KEEP_MS } from "../src/voice.js";

const file = (p) => readFileSync(new URL(`../${p}`, import.meta.url));
const wasm = file("public/codec2.wasm");
const ME = "web-0011223344556677", BRAVO = "test-phone-0002", CHARLIE = "test-phone-0003";
const c2 = file("test/vectors/3200.c2"), clip = parseC2(c2);
const hex = (n) => n.toString(16).padStart(32, "0");

/** The sound of the vector as the server would send it: packets of 480 ms (24 frames), each behind its stream number. */
function frames(stream, codec = "codec2-3200", per = 24) {
  const out = [], { bytes } = CODECS[codec];
  for (let i = 0; i < clip.frames.length; i += per * bytes) {
    const packet = clip.frames.subarray(i, i + per * bytes);
    const f = new Uint8Array(packet.length + 1); f[0] = stream; f.set(packet, 1); out.push(f);
  }
  return out;
}
const start = (stream, extra = {}) => ({ type: "start", stream, id: hex(stream), from: BRAVO, name: "Bravo", to: "*", time: "2026-11-28T17:40:35Z", codec: "codec2-3200", ...extra });
const end = (stream) => ({ type: "end", stream, id: hex(stream), ms: 1600, reason: "released", codec: "codec2-3200" });

/** What Codec 2 makes of a recording, in a module of its own (Codec 2 draws random numbers from a state of its own, so that
 *  the same sound is the same only from the same start). */
const reference = async (bytes) => (await loadCodec2(wasm)).decodeFile(bytes);

async function receiver() {
  const codec2 = await loadCodec2(wasm);
  const got = { sound: [], talker: [], people: [], clips: [] };
  const r = new Receiver({ uid: ME, decoderFor: (c) => codec2.decoder(c),
    onSound: (p) => got.sound.push(p), onTalker: (t) => got.talker.push(t), onPeople: (p) => got.people.push(p), onClip: (c) => got.clips.push(c) });
  return { r, got, codec2 };
}
const joined = (parts) => { const o = new Int16Array(parts.reduce((n, p) => n + p.length, 0)); let at = 0; for (const p of parts) { o.set(p, at); at += p.length; } return o; };

test("the address is the page's own host, ws on http and wss on https", () => {
  assert.equal(socketUrl({ protocol: "http:", host: "192.0.2.10" }), "ws://192.0.2.10/mapvoice/talk");
  assert.equal(socketUrl({ protocol: "https:", host: "gateway.example.com:8443" }), "wss://gateway.example.com:8443/mapvoice/talk");
});

test("a voice to everybody is decoded to the sound the recording gives, and named while it lasts", async () => {
  const { r, got } = await receiver();
  r.text(start(7));
  for (const f of frames(7)) r.binary(f);
  r.text(end(7));
  assert.deepEqual(joined(got.sound), await reference(c2));
  assert.deepEqual(got.talker, [{ name: "Bravo", toMe: false, live: true }, { name: "Bravo", toMe: false, live: false }]);
  assert.equal(rxLine(got.talker[0]), "RX · Bravo");
  assert.equal(rxLine({ name: "Bravo", toMe: true, live: true }), "RX · Bravo (to you)");
  assert.equal(RX_KEEP_MS, 10000);
  assert.equal(r.streams.size, 0);
});

test("two voices at once: the one to this browser is heard, the one to everybody is muted", async () => {
  const { r, got } = await receiver();
  r.text(start(1));
  r.text(start(2, { from: CHARLIE, name: "Charlie", to: ME }));
  assert.deepEqual(got.talker.map((t) => t.name + (t.toMe ? "!" : "")), ["Bravo", "Charlie!"]);
  const a = frames(1)[0], b = frames(2)[0];
  r.binary(a);
  assert.equal(got.sound.length, 0, "the muted voice is not played");
  r.binary(b);
  assert.equal(got.sound.length, 1);
  r.text(end(2));
  assert.equal(got.talker.at(-1).name, "Bravo", "the voice to everybody is heard again");
  assert.equal(got.talker.at(-1).live, true);
});

test("what breaks the rules is dropped: unknown streams, half frames, too long, a codec this page cannot play, its own voice", async () => {
  const { r, got } = await receiver();
  r.binary(frames(9)[0]);                              // no start
  r.text(start(3));
  r.binary(new Uint8Array([3, 1, 2, 3]));              // not whole frames
  r.binary(new Uint8Array([3]));                       // no packet
  r.binary(new Uint8Array([3, ...new Uint8Array(8 * 51)]));  // more than a second
  r.binary(new Uint8Array(0));
  r.binary(new Uint8Array([0, ...new Uint8Array(8)]));  // stream 0 is none
  assert.equal(got.sound.length, 0);
  r.text(start(4, { codec: "opus" }));
  r.text(start(5, { from: ME, name: "Me" }));
  r.text(start(300));
  r.text(start(-1));
  // A voice in a codec it cannot play is only kept in mind, until its end: it is never the one heard.
  assert.deepEqual([...r.streams.keys()], [3, 4]);
  assert.equal(r.audible, 3);
  r.binary(frames(4, "codec2-3200")[0]);
  assert.equal(got.sound.length, 0);
});

test("the other codecs of the protocol decode too", async () => {
  for (const [name, codec] of [["1600", "codec2-1600"], ["700c", "codec2-700c"]]) {
    const { r, got } = await receiver();
    const f = parseC2(file(`test/vectors/${name}.c2`));
    r.text(start(1, { codec }));
    const n = CODECS[codec].bytes * 12;
    for (let i = 0; i < f.frames.length; i += n) { const p = f.frames.subarray(i, i + n), m = new Uint8Array(p.length + 1); m[0] = 1; m.set(p, 1); r.binary(m); }
    assert.deepEqual(joined(got.sound), await reference(file(`test/vectors/${name}.c2`)), codec);
  }
});

test("the connection ends: every voice ends with it", async () => {
  const { r, got } = await receiver();
  r.text(start(1));
  r.closed();
  assert.equal(r.streams.size, 0);
  assert.equal(got.talker.at(-1).live, false);
});

test("people and recordings are passed on; messages of a type nobody knows are ignored", async () => {
  const { r, got } = await receiver();
  r.text({ type: "welcome", version: 1, people: [{ uid: ME, name: "Alpha" }, { uid: BRAVO, name: "Bravo" }, { nope: 1 }] });
  assert.deepEqual(got.people[0].map((p) => p.name), ["Alpha", "Bravo"]);
  r.text({ type: "clip", clip: { id: hex(1), seq: 5 } });
  r.text({ type: "clip" });
  r.text({ type: "something-newer", x: 1 });
  r.text(null);
  r.text("text");
  assert.equal(got.clips.length, 1);
});

test("splitting a binary message: the stream number, then the packet", () => {
  assert.deepEqual(splitFrame(new Uint8Array([7, 1, 2])), { stream: 7, packet: new Uint8Array([1, 2]) });
  assert.equal(splitFrame(new Uint8Array([7])), null);
  assert.equal(splitFrame(new Uint8Array([0, 1])), null);
});

/* ---------- the socket ---------- */

class FakeSocket {
  static all = [];
  constructor(url) { this.url = url; this.sent = []; FakeSocket.all.push(this); }
  send(data) { this.sent.push(data); }
  close(code) { this.closed = code; }
  // the server's side
  open() { this.onopen(); }
  say(m) { this.onmessage({ data: typeof m === "string" ? m : JSON.stringify(m) }); }
  hear(bytes) { this.onmessage({ data: bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.length) }); }
  drop(code) { this.onclose({ code }); }
}
function link(extra = {}) {
  FakeSocket.all = [];
  const timers = [], states = [], calls = { sound: [], closed: 0 };
  const receiver = { text: (m) => calls.sound.push(m), binary: () => {}, closed: () => calls.closed++ };
  const l = listen({ url: "ws://192.0.2.10/mapvoice/talk", uid: ME, name: "Alpha", receiver, onStatus: (s) => states.push(s), WS: FakeSocket,
    later: (fn, ms) => (timers.push({ fn, ms }), timers.length), cancel: () => {}, ...extra });
  return { l, timers, states, calls, ws: () => FakeSocket.all.at(-1) };
}

test("listening says hello and nothing else: no talk, no sound, ever", () => {
  const { l, ws, states } = link();
  const s = ws();
  assert.equal(s.url, "ws://192.0.2.10/mapvoice/talk");
  assert.equal(s.binaryType, "arraybuffer");
  s.open();
  s.say({ type: "welcome", version: 1, people: [] });
  s.say(start(1));
  s.hear(frames(1)[0]);
  s.say(end(1));
  s.say({ type: "people", people: [] });
  assert.deepEqual(s.sent.map((x) => JSON.parse(x)), [hello(ME, "Alpha")]);
  assert.deepEqual(hello(ME, "Alpha"), { type: "hello", version: 1, uid: ME, name: "Alpha" });
  assert.deepEqual(states.map((x) => x.state), ["connecting", "listening"]);
  l.close();
  assert.deepEqual(s.sent.length, 1);
  assert.equal(s.closed, 1000);
});

test("the sound and the messages reach the receiver; a message that is not JSON is ignored", () => {
  const { ws, calls } = link();
  const s = ws();
  s.open(); s.say("{not json"); s.say({ type: "welcome", people: [] });
  assert.deepEqual(calls.sound, [{ type: "welcome", people: [] }]);
});

test("a break is tried again as the close code advises, and the voices end with it", () => {
  const { ws, timers, states, calls } = link();
  ws().open(); ws().say({ type: "welcome" });
  ws().drop(1006);
  assert.equal(calls.closed, 1);
  assert.equal(timers.at(-1).ms, 3000);
  assert.equal(states.at(-1).state, "waiting");
  timers.at(-1).fn();
  assert.equal(FakeSocket.all.length, 2);
  ws().drop(4002);
  assert.equal(timers.at(-1).ms, 0, "the device check is due: again at once");
  timers.at(-1).fn();
  ws().drop(1013);
  assert.equal(timers.at(-1).ms, 60000);
});

test("many failures in a row wait longer, to a minute; a welcome starts again", () => {
  const { ws, timers } = link();
  const waits = [];
  for (let i = 0; i < 8; i++) { ws().drop(1006); waits.push(timers.at(-1).ms / 1000); timers.at(-1).fn(); }
  assert.deepEqual(waits.slice(0, 3), [3, 3, 3]);
  assert.ok(waits.at(-1) <= 60 && waits.at(-1) > 3);
  ws().open(); ws().say({ type: "welcome" }); ws().drop(1006);
  assert.equal(timers.at(-1).ms, 3000);
});

test("it stops for a replacement, for switched off and for another version, and says why", () => {
  for (const [code, text] of [[4001, /another page/], [4003, /switched off/], [4004, /do not match/]]) {
    const { ws, states, timers } = link();
    ws().open(); ws().drop(code);
    assert.equal(states.at(-1).state, "stopped");
    assert.match(states.at(-1).text, text);
    assert.equal(timers.length, 0, "no new try");
    assert.equal(FakeSocket.all.length, 1);
  }
  assert.deepEqual(closeAdvice(1008), { retry: 30 });
});

test("stopping closes the socket and does not connect again", () => {
  const { l, ws, timers } = link();
  const s = ws();
  s.open();
  l.close();
  s.drop(1000);
  assert.equal(timers.length, 0);
  assert.equal(FakeSocket.all.length, 1);
});

/* ---------- recordings ---------- */

test("recordings: newest first, each once, the seq only grows", () => {
  const a = { id: hex(1), seq: 10, from: BRAVO, name: "Bravo", to: "*", time: "2026-11-28T17:40:35Z", ms: 4200 };
  const b = { id: hex(2), seq: 12, from: CHARLIE, name: "Charlie", to: ME, time: "2026-11-28T17:41:35Z", ms: 900 };
  let s = mergeClips({ list: [], seq: null }, { seq: 12, clips: [a, b, { id: "../x" }, null, { id: hex(3) + "0" }] });
  assert.deepEqual(s.list.map((c) => c.id), [hex(2), hex(1)]);
  s = mergeClips(s, { seq: 11, clips: [a] });
  assert.equal(s.seq, 12);
  assert.equal(s.list.length, 2);
  assert.equal(mergeClips(s, { clips: [] }).seq, 12, "an answer without a seq keeps the one before");
  assert.equal(mergeClips(s, {}).list.length, 2);
});

test("recordings read as in the app: who to whom, how long ago, how long", () => {
  const c = { from: BRAVO, name: "Bravo", to: "*", time: "2026-11-28T17:40:35Z", ms: 4200 };
  const at = Date.parse(c.time);
  assert.equal(clipTitle(c, ME), "Bravo to Team");
  assert.equal(clipTitle({ ...c, to: ME }, ME), "Bravo to you");
  assert.equal(clipTitle({ ...c, from: ME, to: BRAVO }, ME, (u) => (u === BRAVO ? "Bravo" : "x")), "You to Bravo");
  assert.equal(clipDetail(c, at + 20_000), "Just now · 4 s");
  assert.equal(clipDetail(c, at + 5 * 60_000), "5 min ago · 4 s");
  assert.equal(clipDetail(c, at + 3 * 3600_000), "3 h ago · 4 s");
  assert.equal(clipDetail({ ...c, ms: 100, time: "x" }, at), "1 s");
});

/* ---------- the sound queue ---------- */

class FakeContext {
  static made = [];
  constructor(options) { this.options = options; this.currentTime = 0; this.state = "suspended"; this.destination = {}; this.started = []; FakeContext.made.push(this); }
  async resume() { this.state = "running"; }
  createBuffer(channels, length, rate) { return { length, rate, getChannelData: () => new Float32Array(length) }; }
  createBufferSource() {
    const ctx = this;
    return { connect() {}, start(at) { ctx.started.push({ at, length: this.buffer.length }); }, stop() { this.stopped = true; if (this.onended) this.onended(); } };
  }
}

test("no sound context before the first press, and none that is not 8 kHz mono", async () => {
  FakeContext.made = [];
  const sp = new Speaker(FakeContext);
  assert.equal(FakeContext.made.length, 0);
  sp.push(new Int16Array(160));
  assert.equal(FakeContext.made.length, 0, "nothing plays before unlock()");
  await sp.unlock();
  assert.equal(FakeContext.made.length, 1);
  assert.deepEqual(FakeContext.made[0].options, { sampleRate: 8000 });
  assert.equal(FakeContext.made[0].state, "running");
  await assert.rejects(new Speaker(null).unlock(), /cannot play sound/);
});

test("a browser that refuses 8 kHz gets its own rate, and the buffers say 8 kHz", async () => {
  class Picky extends FakeContext { constructor(o) { if (o) throw new Error("rate"); super(); } }
  const sp = new Speaker(Picky);
  await sp.unlock();
  assert.equal(sp.ctx.options, undefined);
});

test("live sound is queued back to back after a short lead; running dry makes the lead longer", async () => {
  FakeContext.made = [];
  const sp = new Speaker(FakeContext);
  await sp.unlock();
  const ctx = sp.ctx;
  sp.push(new Int16Array(3840));                       // 480 ms
  sp.push(new Int16Array(3840));
  assert.deepEqual(ctx.started.map((s) => s.at), [0.3, 0.78]);
  ctx.currentTime = 2;                                  // the network was slow: nothing queued any more
  sp.push(new Int16Array(3840));
  assert.ok(Math.abs(ctx.started.at(-1).at - (2 + 0.45)) < 1e-9, "the lead grew from 0.3 s to 0.45 s");
  sp.reset();
  ctx.currentTime = 10;
  sp.push(new Int16Array(160));
  assert.ok(Math.abs(ctx.started.at(-1).at - 10.45) < 1e-9, "a new voice keeps what the link needed");
});

test("a recording plays now and can be stopped; stopping the live voice leaves it be", async () => {
  FakeContext.made = [];
  const sp = new Speaker(FakeContext);
  await sp.unlock();
  let ended = 0;
  const h = sp.play(new Int16Array(800), () => ended++);
  sp.push(new Int16Array(800));
  assert.equal(sp.ctx.started.length, 2);
  sp.stop(true);
  assert.equal(ended, 0, "the recording goes on");
  h.stop();
  assert.equal(ended, 1);
  sp.stop();
});

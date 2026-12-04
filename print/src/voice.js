// Push-to-Talk in Comms: this page LISTENS only. It hears what the devices say on the server (live, through the
// WebSocket of tools/voice-server.py at /mapvoice/talk) and plays the recordings the server keeps. Talking is
// done from the Fieldmap app. The protocol is docs/push-to-talk.md (version 1); the server never decodes: the
// sound is decoded here (codec2.js).
//
// What this page asks of the server is what the app asks, over the same web server: GET /mapvoice/info,
// the WebSocket /mapvoice/talk, GET /mapvoice/clips and GET /mapvoice/clips/<id>. No other address, no port.
//
// Listening only is in the code too: the one message this page sends is the hello. There is no talk message,
// no binary message and no microphone. Talking would be added here (a source of sound, an encoder from
// codec2.js, and the talk and release messages of the protocol), not somewhere else.

import { CODECS, RATE } from "./codec2.js";

export const BASE = "/mapvoice/";
export const VERSION = 1;
export const RX_KEEP_MS = 10_000;     // a voice stays named this long after it ended, as in the app
export const MAX_CLIPS = 30;          // recordings listed

/* ---------- pure parts (test/voice.test.mjs) ---------- */

/** The WebSocket's address for the page's own host: ws on http, wss on https. */
export const socketUrl = (loc) => `${loc.protocol === "https:" ? "wss:" : "ws:"}//${loc.host}${BASE}talk`;

/** The first message: who this browser is (its id and Display Name, as for messages). */
export const hello = (uid, name) => ({ type: "hello", version: VERSION, uid, name });

/** What a close code means: stop (with the words for the person) or try again after `retry` seconds. */
export function closeAdvice(code) {
  switch (code) {
    case 4001: return { stop: true, text: "Listening moved to another page of this browser." };
    case 4003: return { stop: true, text: "Push-to-Talk was switched off on the server." };
    case 4004: return { stop: true, text: "This page and the server do not match. Update the server." };
    case 4002: return { retry: 0 };                                   // the device check is due
    case 1013: return { retry: 60 };                                  // full, or too many connections
    case 1002: case 1003: case 1007: case 1008: case 1009: return { retry: 30 };
    default: return { retry: 3 };                                     // normal close, or the network broke
  }
}

/** The strip while a voice is heard, as in the app: "RX · Bravo", with "(to you)" when it is for this browser. */
export const rxLine = (t) => `RX · ${t.name}${t.toMe ? " (to you)" : ""}`;

/** A recording's title and detail, as the app lists them. uid: this browser's id; nameOf(uid): a person's name. */
export function clipTitle(c, uid, nameOf = () => "one person") {
  if (c.from === uid) return "You to " + (c.to === "*" ? "Team" : nameOf(c.to));
  return `${c.name} to ${c.to === "*" ? "Team" : "you"}`;
}
export function clipDetail(c, now = Date.now()) {
  const at = Date.parse(c.time);
  const age = Number.isFinite(at) ? Math.max(0, Math.floor((now - at) / 1000)) : null;
  const ago = age === null ? "" : (age < 60 ? "Just now" : age < 3600 ? `${Math.floor(age / 60)} min ago` : age < 86400 ? `${Math.floor(age / 3600)} h ago` : `${Math.floor(age / 86400)} d ago`) + " · ";
  return `${ago}${Math.max(1, Math.round((+c.ms || 0) / 1000))} s`;
}

/** The recordings after one answer of GET /clips: newest first, each id once, with the seq to ask from next. */
export function mergeClips(store, answer) {
  const by = new Map((store.list || []).map((c) => [c.id, c]));
  for (const c of answer.clips || []) if (c && typeof c.id === "string" && /^[0-9a-f]{32}$/.test(c.id)) by.set(c.id, c);
  const list = [...by.values()].sort((a, b) => (b.seq || 0) - (a.seq || 0)).slice(0, MAX_CLIPS * 2);
  return { list, seq: typeof answer.seq === "number" ? Math.max(answer.seq, store.seq || 0) : store.seq };
}

/** Where a live packet starts: a binary message is the stream number, then one packet. */
export function splitFrame(bytes) {
  return bytes.length >= 2 && bytes[0] >= 1 ? { stream: bytes[0], packet: bytes.subarray(1) } : null;
}

/**
 * What the server says, as it reaches the listener: the streams being heard and the one that is audible.
 * Messages come in through text(message) and binary(bytes); sound and who is talking go out:
 *   onSound(samples)         16-bit samples of the audible voice, at RATE
 *   onTalker(t | null)       { name, toMe, live }: a voice started (live), or ended (not live: the strip keeps the name
 *                            for RX_KEEP_MS); null: nobody
 *   onPeople(list)           everybody connected to Push-to-Talk, this browser included
 *   onClip(clip)             a recording was made that concerns this browser
 * Two voices at once (to everybody, and to this browser alone): the one to this browser is heard, the other muted
 * (it stays in the recordings).
 */
export class Receiver {
  constructor({ uid, decoderFor, onSound = () => {}, onTalker = () => {}, onPeople = () => {}, onClip = () => {} }) {
    Object.assign(this, { uid, decoderFor, onSound, onTalker, onPeople, onClip });
    this.streams = new Map();       // stream number -> { id, from, name, to, codec, decoder }
    this.audible = null;            // the stream number heard
    this.people = [];
  }
  text(m) {
    if (!m || typeof m !== "object") return;
    switch (m.type) {
      case "welcome": case "people":
        this.people = Array.isArray(m.people) ? m.people.filter((p) => p && typeof p.uid === "string").map((p) => ({ uid: p.uid, name: String(p.name || "") })) : [];
        this.onPeople(this.people);
        break;
      case "start": this.start(m); break;
      case "end": this.end(m.stream); break;
      case "clip": if (m.clip && typeof m.clip.id === "string") this.onClip(m.clip); break;
      default: break;               // pong, and what a newer server may say: ignored
    }
  }
  start(m) {
    const n = m.stream;
    if (!Number.isInteger(n) || n < 1 || n > 255 || m.from === this.uid) return;
    if (this.streams.has(n)) this.end(n);
    const decoder = CODECS[m.codec] ? this.decoderFor(m.codec) : null;
    // A codec this page cannot decode is not heard; the recording is there to see.
    this.streams.set(n, { id: m.id, from: m.from, name: String(m.name || ""), to: m.to, codec: m.codec, decoder });
    this.choose();
  }
  end(n) {
    const s = this.streams.get(n);
    if (!s) return;
    this.streams.delete(n);
    if (s.decoder) s.decoder.destroy();
    this.choose();
  }
  /** The voice heard: the one to this browser first, else the one to everybody. */
  choose() {
    const ok = [...this.streams.entries()].filter(([, s]) => s.decoder);
    const pick = ok.find(([, s]) => s.to === this.uid) || ok.find(([, s]) => s.to === "*") || null;
    const was = this.audible, now = pick ? pick[0] : null;
    this.audible = now;
    if (now === was) return;
    if (pick) { const s = pick[1]; this.last = { name: s.name, toMe: s.to === this.uid }; this.onTalker({ ...this.last, live: true }); }
    else if (this.last) { this.onTalker({ ...this.last, live: false }); }
  }
  binary(bytes) {
    const f = splitFrame(bytes);
    const s = f && this.streams.get(f.stream);
    if (!s || !s.decoder || f.stream !== this.audible) return;
    const c = CODECS[s.codec];
    // Whole frames, at most a second: anything else is not from a server that keeps the rules.
    if (f.packet.length % c.bytes !== 0 || f.packet.length / c.bytes > c.maxFrames) return;
    const pcm = s.decoder.decode(f.packet);
    if (pcm && pcm.length) this.onSound(pcm);
  }
  /** The connection ended: every voice with it. */
  closed() {
    for (const n of [...this.streams.keys()]) this.end(n);
    this.people = [];
  }
}

/* ---------- the WebSocket ---------- */

/**
 * Listens: opens the socket, says hello, and keeps listening (connecting again after a break, as close codes
 * advise) until close(). The only thing it sends is the hello.
 *   url, uid, name   where, and who this browser is
 *   receiver         a Receiver
 *   onStatus(s)      { state: "connecting" | "listening" | "waiting" | "stopped", text }
 * WS and later: the WebSocket class and the timer, for tests.
 */
export function listen({ url, uid, name, receiver, onStatus = () => {}, WS = globalThis.WebSocket, later = setTimeout, cancel = clearTimeout }) {
  let ws = null, timer = null, stopped = false, failures = 0;
  const status = (state, text = "") => onStatus({ state, text });

  function connect() {
    timer = null;
    status("connecting");
    let socket;
    try { socket = new WS(url); } catch { return retry(30); }
    ws = socket;
    socket.binaryType = "arraybuffer";
    socket.onopen = () => socket.send(JSON.stringify(hello(uid, name)));
    socket.onmessage = (e) => {
      if (typeof e.data === "string") {
        let m = null;
        try { m = JSON.parse(e.data); } catch { return; }
        if (m && m.type === "welcome") { failures = 0; status("listening"); }
        receiver.text(m);
      } else {
        receiver.binary(new Uint8Array(e.data));
      }
    };
    socket.onclose = (e) => {
      if (ws !== socket) return;
      ws = null;
      receiver.closed();
      if (stopped) return;
      const a = closeAdvice(e.code);
      if (a.stop) { stopped = true; status("stopped", a.text); return; }
      retry(a.retry);
    };
    socket.onerror = () => {};      // a close follows
  }
  function retry(seconds) {
    failures++;
    // A connection that does not come: slower and slower, up to a minute.
    const wait = seconds === 0 ? 0 : Math.min(60, Math.max(seconds, failures > 3 ? 2 ** Math.min(failures, 6) : 0));
    status("waiting", wait ? `No connection to Push-to-Talk. Trying again in ${wait} s.` : "");
    timer = later(connect, wait * 1000);
  }
  connect();
  return {
    close() {
      stopped = true;
      if (timer !== null) cancel(timer);
      const s = ws; ws = null;
      if (s) { try { s.close(1000); } catch { /* already closed */ } receiver.closed(); }
      status("stopped");
    },
  };
}

/* ---------- sound out ---------- */

/** Plays 16-bit samples at RATE through Web Audio. The context is made by unlock(), which the page calls from a press
 *  (a browser plays nothing before the person has pressed something). A live voice is queued back to back after a short
 *  lead; when the network lets it run dry, the lead grows (as in the app: 0.3 s up to 1.5 s). */
export class Speaker {
  constructor(Context = globalThis.AudioContext || globalThis.webkitAudioContext) {
    this.Context = Context; this.ctx = null; this.cursor = null; this.lead = 0.3; this.sources = new Set();
  }
  get available() { return !!this.Context; }
  async unlock() {
    if (!this.Context) throw new Error("This browser cannot play sound.");
    if (!this.ctx) {
      // 8 kHz where the browser allows it; else its own rate, and the buffers are resampled.
      try { this.ctx = new this.Context({ sampleRate: RATE }); } catch { this.ctx = new this.Context(); }
    }
    if (this.ctx.state === "suspended") await this.ctx.resume();
  }
  /** Queues samples of a live voice after what is queued. */
  push(pcm) {
    const ctx = this.ctx;
    if (!ctx || !pcm.length) return;
    const now = ctx.currentTime;
    if (this.cursor === null || this.cursor < now) {
      // Nothing queued: a voice starts, or the network was slower than the sound.
      if (this.cursor !== null && now - this.cursor < 5) this.lead = Math.min(1.5, this.lead * 1.5);
      this.cursor = now + this.lead;
    }
    this.cursor = this.start(pcm, this.cursor, null);
  }
  /** A new voice: forget the end of the one before (and keep the lead the link needed). */
  reset() { this.cursor = null; }
  /** Plays a whole recording now; onEnd() when it ended or stop() cut it. Returns { stop }. */
  play(pcm, onEnd = () => {}) {
    const ctx = this.ctx;
    const h = { stop: () => { for (const s of this.sources) if (s.owner === h) { try { s.stop(); } catch { /* ended */ } } } };
    if (!ctx || !pcm.length) { onEnd(); return h; }
    this.start(pcm, ctx.currentTime + 0.05, h, onEnd);
    return h;
  }
  start(pcm, at, owner, onEnd) {
    const ctx = this.ctx;
    const buffer = ctx.createBuffer(1, pcm.length, RATE);
    const data = buffer.getChannelData(0);
    for (let i = 0; i < pcm.length; i++) data[i] = pcm[i] / 32768;
    const src = ctx.createBufferSource();
    src.buffer = buffer;
    src.connect(ctx.destination);
    src.owner = owner;
    this.sources.add(src);
    src.onended = () => { this.sources.delete(src); if (onEnd) onEnd(); };
    src.start(at);
    return at + pcm.length / RATE;
  }
  /** Cuts the live voice that is queued, and a recording too unless `live` is true. */
  stop(live = false) {
    for (const s of [...this.sources]) if (!live || !s.owner) { try { s.stop(); } catch { /* ended */ } }
    this.cursor = null;
  }
}

/* ---------- what the server holds ---------- */

async function getJson(path) {
  try {
    const r = await fetch(BASE + path, { cache: "no-store" });
    let body = null;
    try { body = await r.json(); } catch { /* no JSON */ }
    return { code: r.status, body };
  } catch { return { code: 0, body: null }; }
}
/** Whether Push-to-Talk is on at this server, for this browser: false for off, no service, a refusal or no answer. */
export async function voiceOn() {
  const r = await getJson("info");
  return r.code === 200 && !!r.body && r.body.enabled === true && r.body.version === VERSION;
}
/** The recordings after `since` (a seq), or null when the server did not answer. */
export async function fetchClips(uid, since) {
  const r = await getJson(`clips?for=${encodeURIComponent(uid)}${since != null ? `&since=${since}` : ""}`);
  return r.code === 200 && r.body ? r.body : null;
}
/** One recording's .c2 file as bytes, or null. */
export async function fetchClip(id) {
  try {
    const r = await fetch(`${BASE}clips/${encodeURIComponent(id)}`, { cache: "no-store" });
    return r.ok ? new Uint8Array(await r.arrayBuffer()) : null;
  } catch { return null; }
}

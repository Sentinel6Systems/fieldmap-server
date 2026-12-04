// The Push-to-Talk part of Comms: the page around voice.js. It shows only while the server has Push-to-Talk on, and
// it only listens (see voice.js): a Listen button, who talks (the strip), and the recordings with Play. Sound starts
// from a press: Listen, or Play. The decoder (public/codec2.wasm) is fetched at the first press.

import { loadCodec2 } from "./codec2.js";
import { Receiver, Speaker, listen, socketUrl, voiceOn, fetchClips, fetchClip, mergeClips, rxLine, clipTitle, clipDetail, RX_KEEP_MS, MAX_CLIPS } from "./voice.js";

const REFRESH_EVERY = 30_000;         // ms between looks at the server while the Comms page is in view

/**
 * uid: this browser's id. name(): the Display Name (may be empty). askName(): asks for one. nameOf(uid): a person's name.
 * Returns { show(inView), suppress(bool), renamed() }.
 */
export function initPtt({ $, uid, name, askName, nameOf }) {
  const speaker = new Speaker();
  let available = false, suppressed = false, timer = null;
  let link = null, status = { state: "stopped", text: "" }, people = [], rx = null, rxTimer = null;
  let clips = { list: [], seq: null }, playing = null, note = "";
  let codec2 = null;

  /** The decoder, fetched at the first press and kept. */
  const decoder = () => codec2 || (codec2 = fetch("codec2.wasm", { cache: "no-cache" })
    .then((r) => { if (!r.ok) throw new Error(`codec2.wasm: ${r.status}`); return r.arrayBuffer(); })
    .then(loadCodec2)
    .catch((e) => { codec2 = null; throw e; }));

  const listening = () => !!link && status.state !== "stopped";

  function draw() {
    $("ptt").hidden = !available || suppressed;
    if (!available) return;
    const on = listening();
    $("ptt-listen").textContent = on ? "Stop Listening" : "Listen";
    $("ptt-listen").classList.toggle("primary", !on);
    $("ptt-listen").classList.toggle("secondary", on);
    const strip = $("ptt-strip");
    strip.classList.toggle("rx", !!rx);
    strip.textContent = rx ? rxLine(rx)
      : !on ? (status.text || "Not listening. Press Listen to hear voices as they are said.")
      : status.state === "listening" ? `Listening · ${people.length || 1} on Push-to-Talk`
      : status.state === "waiting" ? status.text || "Connecting…" : "Connecting…";
    $("ptt-note").textContent = note;
    const rows = clips.list.slice(0, MAX_CLIPS);
    $("ptt-clips").replaceChildren(...(rows.length ? rows.map((c) => {
      const d = document.createElement("div");
      d.className = "ptt-clip";
      const text = document.createElement("div");
      const b = document.createElement("b"); b.textContent = clipTitle(c, uid, nameOf);
      const s = document.createElement("small"); s.textContent = clipDetail(c);
      text.append(b, s);
      const play = document.createElement("button");
      play.className = "secondary compact";
      play.textContent = playing && playing.id === c.id ? "Stop" : "Play";
      play.onclick = () => togglePlay(c);
      d.append(text, play);
      return d;
    }) : [Object.assign(document.createElement("div"), { className: "hint", textContent: "No recordings." })]));
  }

  function setRx(t) {
    clearTimeout(rxTimer);
    rx = t ? { name: t.name, toMe: t.toMe } : null;
    // The voice stays named for 10 s after it ended, or until the next one starts.
    if (t && !t.live) rxTimer = setTimeout(() => { rx = null; draw(); }, RX_KEEP_MS);
    if (t && t.live) speaker.reset();
    draw();
  }

  async function start() {
    const me = name();
    if (!me) { askName(); return; }
    note = "";
    // The press: the sound is switched on here (a browser allows it only from a press), before anything is waited for.
    const unlocked = speaker.unlock();
    try { await unlocked; } catch (e) { note = e.message; draw(); return; }
    let codec;
    try { codec = await decoder(); } catch { note = "The voice decoder could not be loaded."; draw(); return; }
    if (listening()) return;
    const receiver = new Receiver({
      uid, decoderFor: (c) => codec.decoder(c),
      onSound: (pcm) => speaker.push(pcm),
      onTalker: setRx,
      onPeople: (list) => { people = list; draw(); },
      onClip: (c) => { clips = mergeClips(clips, { clips: [c] }); draw(); },
    });
    status = { state: "connecting", text: "" };
    link = listen({
      url: socketUrl(location), uid, name: me, receiver,
      onStatus: (s) => {
        status = s;
        if (s.state === "stopped") { link = null; setRx(null); }
        if (s.state === "listening") refreshClips();
        draw();
      },
    });
    draw();
  }

  function stop() {
    if (link) link.close();
    link = null; status = { state: "stopped", text: "" }; people = [];
    speaker.stop(true);
    setRx(null);
  }

  async function togglePlay(c) {
    const was = playing;
    if (was) { was.handle && was.handle.stop(); playing = null; }
    if (was && was.id === c.id) { draw(); return; }
    note = "";
    playing = { id: c.id, handle: null };
    draw();
    try {
      await speaker.unlock();
      const [bytes, codec] = await Promise.all([fetchClip(c.id), decoder()]);
      if (!playing || playing.id !== c.id) return;
      const pcm = bytes && codec.decodeFile(bytes);
      if (!pcm) throw new Error("not playable");
      playing.handle = speaker.play(pcm, () => { if (playing && playing.id === c.id) { playing = null; draw(); } });
    } catch {
      if (playing && playing.id === c.id) playing = null;
      note = "That recording could not be played.";
    }
    draw();
  }

  async function refreshClips() {
    const answer = await fetchClips(uid, clips.seq);
    if (answer) { clips = mergeClips(clips, answer); draw(); }
  }
  async function refresh() {
    const was = available;
    available = await voiceOn();
    if (!available) {
      if (was) { stop(); clips = { list: [], seq: null }; }
      draw();
      return;
    }
    draw();
    await refreshClips();
  }

  $("ptt-listen").onclick = () => (listening() ? stop() : start());

  return {
    /** The Comms page is in view (or not): look at the server now and every 30 s while it is. */
    show(visible) {
      clearInterval(timer);
      timer = null;
      if (visible) { refresh(); timer = setInterval(refresh, REFRESH_EVERY); }
      else if (playing) { playing.handle && playing.handle.stop(); playing = null; }
    },
    /** A conversation or the list of people is open in the Messages part: Push-to-Talk steps aside. */
    suppress(on) { if (suppressed !== on) { suppressed = on; draw(); } },
    /** The Display Name changed: a listening browser shows under the new one. */
    renamed() { if (listening()) { stop(); start(); } },
  };
}

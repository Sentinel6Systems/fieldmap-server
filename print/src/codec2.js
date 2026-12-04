// Codec 2 in the browser: the voice decoder for Comms' Push-to-Talk. The codec is Codec 2 1.2.0 (LGPL-2.1,
// the release the Android app uses too), built to WebAssembly from its own C sources: public/codec2.wasm,
// made by scripts/build-codec2-wasm.sh (print/codec2/README.md). This file loads it and decodes: packets
// from the live WebSocket (voice.js) and the .c2 recordings (docs/push-to-talk.md, "Sound").
//
// The module exports the encoder as well (codec2_encode): a microphone and an encoder would go here, beside
// Decoder, when this page talks. Nothing here encodes now.

export const RATE = 8000;           // samples a second, mono, 16 bit

/** The three codecs of the protocol: the mode number Codec 2 and the .c2 file's header use, the length of
 *  a frame, the bytes a frame packs into, and the most frames in one packet (1 s). */
export const CODECS = {
  "codec2-3200": { mode: 0, frameMs: 20, bytes: 8, maxFrames: 50 },
  "codec2-1600": { mode: 2, frameMs: 40, bytes: 8, maxFrames: 25 },
  "codec2-700c": { mode: 8, frameMs: 40, bytes: 4, maxFrames: 25 },
};
export const codecOfMode = (mode) => Object.keys(CODECS).find((k) => CODECS[k].mode === mode) || null;

const C2_MAGIC = [0xc0, 0xde, 0xc2];

/** A .c2 file: { codec, frames } (the packed frames), or null when it is not one of the three modes. Codec 2's own
 *  header: C0 DE C2, version 1.2 (01 02), the mode, flags 00. */
export function parseC2(bytes) {
  const b = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  if (b.length < 7 || C2_MAGIC.some((v, i) => b[i] !== v) || b[3] !== 1 || b[4] !== 2 || b[6] !== 0) return null;
  const codec = codecOfMode(b[5]);
  if (!codec) return null;
  const { bytes: n } = CODECS[codec];
  return { codec, frames: b.subarray(7, 7 + Math.floor((b.length - 7) / n) * n) };
}

/** The WebAssembly module of the decoder, loaded: Codec2.decoder(codec) gives one decoder. `bytes` is the
 *  file's content. The module wants three file functions of WASI (Codec 2's debug output) and gets
 *  ones that do nothing. */
export async function loadCodec2(bytes) {
  const quiet = () => 8;            // EBADF
  const { instance } = await WebAssembly.instantiate(bytes, { wasi_snapshot_preview1: { fd_close: quiet, fd_seek: quiet, fd_write: quiet } });
  instance.exports._initialize();
  return new Codec2(instance.exports);
}

export class Codec2 {
  constructor(x) { this.x = x; }
  /** A decoder for one codec ("codec2-3200", "codec2-1600" or "codec2-700c"), or null for another. One for each voice:
   *  it keeps what Codec 2 carries from one frame to the next. Free it with destroy(). */
  decoder(codec) { return CODECS[codec] ? new Decoder(this.x, CODECS[codec]) : null; }
  /** All of a .c2 file as 16-bit samples, or null when it is not one. */
  decodeFile(bytes) {
    const file = parseC2(bytes);
    if (!file) return null;
    const d = this.decoder(file.codec);
    try { return d.decode(file.frames) || new Int16Array(0); } finally { d.destroy(); }
  }
}

export class Decoder {
  constructor(x, codec) {
    this.x = x; this.codec = codec;
    this.handle = x.codec2_create(codec.mode);
    if (!this.handle) throw new Error("Codec 2 could not start");
    this.n = x.codec2_samples_per_frame(this.handle);
    this.input = x.malloc(codec.bytes);
    this.output = x.malloc(this.n * 2);
    if (!this.input || !this.output) throw new Error("Codec 2 is out of memory");
  }
  /** Whole frames (a live packet, or a recording's) to their samples; null for anything else. */
  decode(packet) {
    const { x, codec, n } = this;
    if (!this.handle || packet.length === 0 || packet.length % codec.bytes !== 0) return null;
    const frames = packet.length / codec.bytes, out = new Int16Array(frames * n);
    for (let f = 0; f < frames; f++) {
      // The memory may have grown (and moved its buffer) since the last frame: look at it each time.
      new Uint8Array(x.memory.buffer, this.input, codec.bytes).set(packet.subarray(f * codec.bytes, (f + 1) * codec.bytes));
      x.codec2_decode(this.handle, this.output, this.input);
      out.set(new Int16Array(x.memory.buffer, this.output, n), f * n);
    }
    return out;
  }
  destroy() {
    if (!this.handle) return;
    this.x.free(this.input); this.x.free(this.output); this.x.codec2_destroy(this.handle);
    this.handle = 0;
  }
}

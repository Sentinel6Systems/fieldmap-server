// The voice decoder (src/codec2.js, public/codec2.wasm): that the file in the repository is the one that was built and
// recorded, and that it decodes the way Codec 2 itself does. Run: npm test. (print/codec2/README.md says how it is built.)
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { loadCodec2, parseC2, CODECS, RATE } from "../src/codec2.js";

const file = (p) => readFileSync(new URL(`../${p}`, import.meta.url));
const wasm = file("public/codec2.wasm");

test("the decoder file is the one whose checksum is recorded", () => {
  const recorded = file("codec2/codec2.wasm.sha256").toString().trim().split(/\s+/)[0];
  assert.match(recorded, /^[0-9a-f]{64}$/);
  assert.equal(createHash("sha256").update(wasm).digest("hex"), recorded,
    "public/codec2.wasm is not what print/codec2/codec2.wasm.sha256 records: build it with scripts/build-codec2-wasm.sh");
});

test("the pinned Codec 2 release is the one the Android app builds", () => {
  const source = file("codec2/SOURCE").toString();
  assert.match(source, /^version=1\.2\.0$/m);
  assert.match(source, /^sha256=cbccae52b2c2ecc5d2757e407da567eb681241ff8dadce39d779a7219dbcf449$/m);
});

test("the module needs only three do-nothing file functions of WASI, and exports the codec", () => {
  const m = new WebAssembly.Module(wasm);
  assert.deepEqual(WebAssembly.Module.imports(m).map((i) => `${i.module}.${i.name}`).sort(),
    ["wasi_snapshot_preview1.fd_close", "wasi_snapshot_preview1.fd_seek", "wasi_snapshot_preview1.fd_write"]);
  const names = WebAssembly.Module.exports(m).map((e) => e.name);
  for (const n of ["memory", "_initialize", "malloc", "free", "codec2_create", "codec2_destroy", "codec2_samples_per_frame", "codec2_bytes_per_frame", "codec2_decode", "codec2_encode"]) assert.ok(names.includes(n), n);
});

test("the three modes have the frame sizes the protocol names", async () => {
  const codec2 = await loadCodec2(wasm);
  for (const [name, c] of Object.entries(CODECS)) {
    const d = codec2.decoder(name);
    assert.equal(d.n / RATE * 1000, c.frameMs, name);
    assert.equal(d.x.codec2_bytes_per_frame(d.handle), c.bytes, name);
    d.destroy();
  }
  assert.equal(codec2.decoder("opus"), null);
});

// Made-up sound, packed and unpacked by Codec 2 itself (built with gcc from the same source: print/codec2/make-vectors.sh).
// The browser build uses another math library, so the last bits differ: a few steps of 16 bits.
for (const [name, tolerance] of [["3200", 8], ["1600", 8], ["700c", 8]]) {
  test(`${name}: the decoder gives what Codec 2 gives, within ${tolerance} of 32768`, async () => {
    const c2 = file(`test/vectors/${name}.c2`), expected = file(`test/vectors/${name}.s16`);
    const want = new Int16Array(expected.buffer, expected.byteOffset, expected.length / 2);
    // A fresh module for each: Codec 2 draws its random numbers from a state of its own, which the vectors started from the first.
    const codec2 = await loadCodec2(wasm);
    const got = codec2.decodeFile(c2);
    assert.equal(got.length, want.length);
    let worst = 0, loud = 0;
    for (let i = 0; i < want.length; i++) { worst = Math.max(worst, Math.abs(got[i] - want[i])); loud = Math.max(loud, Math.abs(want[i])); }
    assert.ok(worst <= tolerance, `worst difference ${worst}`);
    assert.ok(loud > 3000, `the vector has sound in it (${loud})`);
  });
}

test("a recording of the three modes is read by its header, and anything else is not one", () => {
  for (const [name, codec] of [["3200", "codec2-3200"], ["1600", "codec2-1600"], ["700c", "codec2-700c"]]) {
    const f = parseC2(file(`test/vectors/${name}.c2`));
    assert.equal(f.codec, codec);
    assert.equal(f.frames.length % CODECS[codec].bytes, 0);
  }
  const good = new Uint8Array(file("test/vectors/3200.c2"));
  assert.equal(parseC2(good.subarray(0, 6)), null);
  for (const [i, v] of [[0, 0], [2, 0], [3, 2], [4, 1], [5, 9], [5, 1], [6, 1]]) { const bad = good.slice(); bad[i] = v; assert.equal(parseC2(bad), null, `byte ${i} = ${v}`); }
});

test("a packet of half a frame, or none, is not decoded", async () => {
  const codec2 = await loadCodec2(wasm);
  const d = codec2.decoder("codec2-3200");
  assert.equal(d.decode(new Uint8Array(0)), null);
  assert.equal(d.decode(new Uint8Array(12)), null);
  assert.equal(d.decode(new Uint8Array(16)).length, 2 * 160);
  d.destroy();
  assert.equal(d.decode(new Uint8Array(8)), null);
});

test("packets decoded one after the other give the same sound as the whole recording", async () => {
  const bytes = file("test/vectors/3200.c2"), f = parseC2(bytes);
  const whole = (await loadCodec2(wasm)).decodeFile(bytes);
  const d = (await loadCodec2(wasm)).decoder(f.codec);
  const parts = [];
  for (let i = 0; i < f.frames.length; i += 24 * 8) parts.push(d.decode(f.frames.subarray(i, i + 24 * 8)));
  const joined = new Int16Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0; for (const p of parts) { joined.set(p, at); at += p.length; }
  assert.deepEqual(joined, whole);
});

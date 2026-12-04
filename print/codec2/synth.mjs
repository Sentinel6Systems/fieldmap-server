// Made-up test sound for the decoder tests: a buzzy "voice" (harmonics with a gliding pitch and moving formants)
// over a seeded noise bed, 8 kHz, 16-bit mono, 1.6 s. node synth.mjs <out.raw>
import { writeFileSync } from "node:fs";
const rate = 8000, secs = 1.6, n = rate * secs;
let seed = 12345;
const rnd = () => ((seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff) - 0.5;
const out = new Int16Array(n);
let phase = 0;
for (let i = 0; i < n; i++) {
  const t = i / rate;
  const f0 = 110 + 40 * Math.sin(2 * Math.PI * 0.7 * t);
  phase += 2 * Math.PI * f0 / rate;
  const f1 = 500 + 300 * Math.sin(2 * Math.PI * 0.9 * t), f2 = 1500 + 500 * Math.sin(2 * Math.PI * 0.5 * t);
  let s = 0;
  for (let h = 1; h * f0 < 3600; h++) {
    const f = h * f0;
    const g = 1 / h * (Math.exp(-(((f - f1) / 250) ** 2)) * 3 + Math.exp(-(((f - f2) / 350) ** 2)) * 2 + 0.05);
    s += g * Math.sin(h * phase);
  }
  const gate = Math.min(1, Math.max(0, Math.sin(2 * Math.PI * 1.1 * t) * 4 + 1));
  out[i] = Math.max(-32000, Math.min(32000, Math.round((s * gate * 6000) + rnd() * 400)));
}
writeFileSync(process.argv[2], Buffer.from(out.buffer));

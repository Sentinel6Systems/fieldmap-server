// Unit tests for the sheet rules that follow the print scale and the selected style (src/layout.js):
// the scale list, the print scale band, the style a sheet is printed in, ground sizes, rounded scales
// and scale bars. Run: npm test.
import { test } from "node:test";
import assert from "node:assert/strict";
import { printGridStep } from "../src/grid.js";
import { SCALES, PAPERS, layout, footprintMeters, groundText, band, printStyleId, roundScale, scaleBars } from "../src/layout.js";

test("the scale list starts at 1:3,000 and 1:6,000", () => {
  assert.deepEqual(SCALES, [3000, 6000, 12000, 24000, 25000, 50000, 100000]);
});

test("1:3,000 and 1:6,000 use the 12k band", () => {
  assert.deepEqual(SCALES.map(band), ["12k", "12k", "12k", "24k", "24k", "50k", "100k"]);
});

test("a sheet is printed in the selected style, in its band when the server has one", () => {
  const server = new Set(["topo-print", "topo-usgs", "topo-usgs-12k", "topo-usgs-24k", "topo-usgs-dark", "aerial", "osm"]);
  for (const id of ["aerial", "topo-usgs-dark", "osm", "topo-print", "some-other-style"]) {
    for (const s of SCALES) assert.equal(printStyleId(id, s, server), id, `${id} at 1:${s}`);
  }
  assert.equal(printStyleId("topo-usgs", 3000, server), "topo-usgs-12k");
  assert.equal(printStyleId("topo-usgs", 6000, server), "topo-usgs-12k");
  assert.equal(printStyleId("topo-usgs", 24000, server), "topo-usgs-24k");
  assert.equal(printStyleId("topo-usgs", 50000, server), "topo-usgs", "no 50k band on this server");
  assert.equal(printStyleId("aerial", 6000, new Set([...server, "aerial-12k"])), "aerial-12k");
  assert.equal(printStyleId("aerial", 6000, new Set()), "aerial", "no style list: still the selected style");
});

test("a ground size under 1 km is in metres", () => {
  const fp = footprintMeters(layout("letter", "landscape", 3000), 3000);
  assert.equal(groundText(fp.w, fp.h), "762 × 501 m");
  const big = footprintMeters(layout("letter", "landscape", 24000), 24000);
  assert.equal(groundText(big.w, big.h), "6.1 × 4.0 km");
  assert.equal(groundText(1524, 1001), "1.5 × 1.0 km");
});

test("a rounded scale is never 0 and stays near the exact scale", () => {
  assert.equal(roundScale(6380), 6400);
  assert.equal(roundScale(12760), 13000);
  assert.equal(roundScale(25400), 25000);
  assert.equal(roundScale(448123), 448000);
  assert.equal(roundScale(30), 100);
  for (const x of [3100, 6466, 9999, 12930, 24999, 61234]) assert.ok(Math.abs(roundScale(x) - x) / x < 0.03, String(x));
});

test("scale bars: metres and feet below 1:12,000, whole numbers that fit", () => {
  const txt = (scale) => scaleBars(scale, 1.7).map((b) => `${b.len} ${b.name}`);
  assert.deepEqual(txt(3000), ["100 m", "200 ft"]);
  assert.deepEqual(txt(6000), ["200 m", "500 ft"]);
  assert.deepEqual(txt(12000), ["0.5 km", "0.2 mile"]);
  assert.deepEqual(txt(24000), ["1 km", "0.5 mile"]);
  for (const scale of [...SCALES, 6380, 448000]) {
    for (const b of scaleBars(scale, 1.7)) {
      const inches = (b.len * b.m) / scale / 0.0254;
      assert.ok(inches > 0.5 && inches <= 1.7, `1:${scale} ${b.name}: ${inches} in`);
    }
  }
});

test("every paper at 1:3,000 and 1:6,000 has a grid line in view with 100 m lines", () => {
  // The shortest side of any sheet on the ground is at least three grid steps, so lines cross it both ways.
  for (const scale of [3000, 6000]) {
    assert.equal(printGridStep(scale), 100);
    for (const paper of Object.keys(PAPERS)) {
      for (const o of ["portrait", "landscape"]) {
        const fp = footprintMeters(layout(paper, o, scale, { terrain: true }), scale);
        assert.ok(Math.min(fp.w, fp.h) / printGridStep(scale) >= 3, `1:${scale} ${paper} ${o}`);
      }
    }
  }
});

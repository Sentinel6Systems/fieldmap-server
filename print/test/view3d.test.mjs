// Unit tests for the 3D Terrain parts of the map style (src/view3d.js). Run: npm test.
import { test } from "node:test";
import assert from "node:assert/strict";
import { terrainStyle, DEM_SOURCE } from "../src/view3d.js";

const SRC = { tiles: ["/tiles/data/elevation/{z}/{x}/{y}.png"], encoding: "terrarium", minzoom: 0, maxzoom: 12, bounds: [-10, -10, 10, 10] };

test("3D uses the elevation tiles as a raster-dem source, with full URLs", () => {
  const p = terrainStyle(SRC, "http://192.0.2.10");
  assert.deepEqual(p.source.tiles, ["http://192.0.2.10/tiles/data/elevation/{z}/{x}/{y}.png"]);
  assert.equal(p.source.type, "raster-dem");
  assert.equal(p.source.encoding, "terrarium");
  assert.equal(p.source.maxzoom, 12);
  assert.deepEqual(p.source.bounds, SRC.bounds);
  assert.equal(p.terrain.source, DEM_SOURCE);
  assert.ok(p.terrain.exaggeration >= 1);
});

test("full tile URLs are kept as they are", () => {
  const p = terrainStyle({ ...SRC, tiles: ["http://198.51.100.1/e/{z}/{x}/{y}.webp"], encoding: "mapbox" });
  assert.deepEqual(p.source.tiles, ["http://198.51.100.1/e/{z}/{x}/{y}.webp"]);
  assert.equal(p.source.encoding, "mapbox");
});

import { clampExaggeration, EXAGGERATION } from "../src/view3d.js";

test("exaggeration: true height by default, kept within 1x to 3x", () => {
  assert.equal(EXAGGERATION.default, 1);
  assert.equal(terrainStyle(SRC).terrain.exaggeration, 1);
  assert.equal(terrainStyle(SRC, "", 2.2).terrain.exaggeration, 2.2);
  assert.equal(clampExaggeration("1.3"), 1.3);
  assert.equal(clampExaggeration(0.2), 1);
  assert.equal(clampExaggeration(9), 3);
  assert.equal(clampExaggeration("junk"), 1);
  assert.equal(clampExaggeration(null), 1);
});

import { lookAfterDrag, LOOK, EYE_HEIGHT } from "../src/view3d.js";

test("ground view: the eye is 6 ft up, and a drag turns and tilts the look within limits", () => {
  assert.ok(Math.abs(EYE_HEIGHT - 1.8288) < 1e-9);
  assert.deepEqual(lookAfterDrag(0, 88, 100, 0), { bearing: -20, pitch: 88 });      // drag right: look left
  assert.deepEqual(lookAfterDrag(170, 88, -100, 0), { bearing: -170, pitch: 88 });  // wraps past 180
  assert.equal(lookAfterDrag(0, 88, 0, 1000).pitch, LOOK.maxPitch);
  assert.equal(lookAfterDrag(0, 88, 0, -1000).pitch, LOOK.minPitch);
});

import { pointLayersToOpen } from "../src/view3d.js";

test("ground view opens the point labels a far zoom hides, and only those", () => {
  const layers = [
    { id: "poi-minor", type: "symbol", minzoom: 14.5 },
    { id: "peak", type: "symbol", minzoom: 10 },
    { id: "river-name", type: "symbol", minzoom: 13, layout: { "symbol-placement": "line" } },
    { id: "landmark", type: "symbol", minzoom: 13.5, maxzoom: 20, layout: { "symbol-placement": "point" } },
    { id: "contours", type: "line", minzoom: 14 },
  ];
  assert.deepEqual(pointLayersToOpen(layers, 12.3), { "poi-minor": [14.5, 24], landmark: [13.5, 20] });
  assert.deepEqual(pointLayersToOpen(undefined, 12), {});
});

import { MAX_TILT_3D } from "../src/view3d.js";

test("3D tilts to 5 degrees below the horizon; Ground View looks past it", () => {
  assert.equal(MAX_TILT_3D, 85);
  assert.ok(LOOK.maxPitch > 90 && LOOK.minPitch < 90);
});

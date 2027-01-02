// Unit tests for the layer switches (src/layers.js) on the Aerial style: the photo layer's own switch, Ink = B&W,
// and Show All Layers. Run: npm test.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { SECTIONS, DEFAULTS, applyLayers, groupsOf, allLayersOn, hasContours, hasHillshade, darkGround, printDetail } from "../src/layers.js";

const aerial = JSON.parse(readFileSync(new URL("../../styles/aerial.json", import.meta.url), "utf8"));
const read = (name) => JSON.parse(readFileSync(new URL(`../../styles/${name}.json`, import.meta.url), "utf8"));
const layer = (style, id) => style.layers.find((l) => l.id === id);

test("the photo layer has one switch, Orthophotos under Imagery", () => {
  assert.ok(groupsOf(aerial).has("imagery"));
  assert.deepEqual(SECTIONS[0], ["Imagery", [["imagery", "Orthophotos"]]]);
  // "Aerial Imagery" is the name of the section with the outlines: no switch of Map Features has it too.
  assert.ok(!SECTIONS.flatMap(([, groups]) => groups.map(([, label]) => label)).includes("Aerial Imagery"));
  assert.equal(layer(applyLayers(aerial, { ...DEFAULTS, off: ["imagery"] }), "imagery"), undefined);
  assert.ok(layer(applyLayers(aerial, DEFAULTS), "imagery"));
});

test("Ink = B&W greys the photo as it greys the hillshade", () => {
  const bw = applyLayers(aerial, { ...DEFAULTS, ink: "bw" });
  const rasters = bw.layers.filter((l) => l.type === "raster");
  assert.ok(rasters.some((l) => l.id === "imagery") && rasters.length > 1);
  for (const l of rasters) assert.equal(l.paint["raster-saturation"], -1, l.id);
  assert.equal(layer(applyLayers(aerial, DEFAULTS), "imagery").paint["raster-saturation"], undefined);
  assert.equal(layer(aerial, "imagery").paint["raster-saturation"], undefined, "the style itself is not changed");
});

test("Show All Layers leaves the Imagery Outlines switch as it is", () => {
  const hidden = { ...DEFAULTS, off: ["roads", "imagery"], grid: false, contours: "off", ink: "bw" };
  assert.deepEqual(allLayersOn({ ...hidden, imageryOutlines: true }), { ...DEFAULTS, imageryOutlines: true });
  assert.deepEqual(allLayersOn({ ...hidden, imageryOutlines: false }), DEFAULTS);
  assert.deepEqual(allLayersOn(hidden), DEFAULTS);
});

test("a style with no layer groups is drawn whole, and greyed in B&W", () => {
  const osm = read("osm");
  assert.equal(groupsOf(osm).size, 0);
  const off = applyLayers(osm, { ...DEFAULTS, off: ["roads", "imagery"], hillshade: "off", contours: "off" });
  assert.equal(off.layers.length, osm.layers.length);
  const bw = applyLayers(osm, { ...DEFAULTS, ink: "bw" });
  assert.equal(bw.layers.length, osm.layers.length);
  assert.notDeepEqual(bw.layers, osm.layers);
});

test("the dark style keeps its dark ground on paper", () => {
  const dark = read("topo-usgs-dark");
  const drawn = applyLayers(dark, DEFAULTS);
  assert.deepEqual(drawn.layers.find((l) => l.type === "background"), dark.layers.find((l) => l.type === "background"));
  assert.ok(darkGround(drawn));
});

test("the grid casing is for orthophotos and dark styles only", () => {
  assert.ok(darkGround(applyLayers(aerial, DEFAULTS)));
  assert.ok(!darkGround(applyLayers(aerial, { ...DEFAULTS, off: ["imagery"] })), "Orthophotos off: a light ground");
  for (const name of ["topo-print", "topo-usgs", "topo-usgs-12k", "osm", "overlay"]) assert.ok(!darkGround(read(name)), name);
});

test("the contour line of a sheet follows what the style draws", () => {
  assert.ok(hasContours(read("topo-print")) && hasContours(read("topo-usgs-12k")) && hasContours(read("topo-usgs-dark")));
  assert.ok(!hasContours(applyLayers(read("topo-usgs"), { ...DEFAULTS, contours: "off" })));
  assert.ok(hasContours(applyLayers(read("topo-usgs"), { ...DEFAULTS, contours: "index" })));
  assert.ok(!hasContours(aerial) && !hasContours(read("osm")));
});

test("paper gets the orthophotos one zoom level deeper, the hillshade as it is", () => {
  const p = printDetail(aerial, 3);
  assert.equal(p.sources.imagery.tileSize, 128);
  assert.equal(aerial.sources.imagery.tileSize, 256, "the style itself is not changed");
  for (const [id, src] of Object.entries(aerial.sources)) if (id !== "imagery") assert.deepEqual(p.sources[id], src, id);
  assert.equal(printDetail(aerial, 2).sources.imagery.tileSize, 128);
  assert.equal(printDetail(aerial, 1.5), aerial, "150 dpi: no change");
  assert.equal(printDetail(applyLayers(aerial, { ...DEFAULTS, off: ["imagery"] }), 3).sources.imagery.tileSize, 256);
  const usgs = read("topo-usgs");
  assert.equal(printDetail(usgs, 3), usgs);
});

test("the terrain data is named while hillshade is drawn, also with no contours", () => {
  assert.ok(hasHillshade(aerial) && !hasContours(aerial), "Aerial: hillshade, no contours");
  const noContours = applyLayers(read("topo-usgs"), { ...DEFAULTS, contours: "off" });
  assert.ok(hasHillshade(noContours) && !hasContours(noContours));
  assert.ok(!hasHillshade(applyLayers(read("topo-usgs"), { ...DEFAULTS, hillshade: "off" })));
  assert.ok(!hasHillshade({ layers: [{ id: "a", type: "fill" }] }), "a style with no layer groups");
});

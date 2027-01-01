// Unit tests for the layer switches (src/layers.js) on the Aerial style: the photo layer's own switch, Ink = B&W,
// and Show All Layers. Run: npm test.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { SECTIONS, DEFAULTS, applyLayers, groupsOf, allLayersOn } from "../src/layers.js";

const aerial = JSON.parse(readFileSync(new URL("../../styles/aerial.json", import.meta.url), "utf8"));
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

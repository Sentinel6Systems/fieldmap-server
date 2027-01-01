// Unit tests for the imported orthophotos on the map (src/imagery.js): the outlines and the area to go to.
// The places are made up. Run: npm test.
import { test } from "node:test";
import assert from "node:assert/strict";
import { outlinesFC, imageryBox, imageryList } from "../src/imagery.js";

const square = (w, s, e, n) => ({ type: "Polygon", coordinates: [[[w, s], [e, s], [e, n], [w, n], [w, s]]] });
const flight = (id, name, w, s, e, n, extra = {}) => ({ id, name, date: "2026-05-01", bounds: [w, s, e, n], outline: square(w, s, e, n), ...extra });

const NORTH = flight("0a1b2c3d4e5f", "North Field", -75.002, 40.001, -75.0, 40.003);
const SOUTH = flight("112233445566", "South Field", -75.01, 39.99, -75.006, 39.994);

test("no orthophotos: nothing to draw and nowhere to go", () => {
  for (const items of [[], null, undefined, "x", { items: [NORTH] }]) {
    assert.deepEqual(outlinesFC(items), { type: "FeatureCollection", features: [] });
    assert.equal(imageryBox(items), null);
  }
});

test("one orthophoto is one outline with its id, name and flight date", () => {
  const fc = outlinesFC([NORTH]);
  assert.equal(fc.features.length, 1);
  assert.deepEqual(fc.features[0], { type: "Feature", geometry: NORTH.outline, properties: { id: "0a1b2c3d4e5f", name: "North Field", date: "2026-05-01" } });
  assert.deepEqual(imageryBox([NORTH]), [-75.002, 40.001, -75.0, 40.003]);
});

test("two orthophotos: the box is around both, the outlines keep the order of the list", () => {
  assert.deepEqual(outlinesFC([NORTH, SOUTH]).features.map((f) => f.properties.name), ["North Field", "South Field"]);
  const box = imageryBox([NORTH, SOUTH]);
  assert.deepEqual([box[0], box[1], box[3]], [-75.01, 39.99, 40.003]);
  assert.ok(Math.abs(box[2] + 75.0) < 1e-9, String(box[2]));
});

test("an outline in several parts is kept as one feature", () => {
  const parts = { type: "MultiPolygon", coordinates: [square(-75.002, 40.001, -75.001, 40.002).coordinates, square(-75.0008, 40.001, -75.0, 40.003).coordinates] };
  const fc = outlinesFC([{ ...NORTH, outline: parts }]);
  assert.equal(fc.features.length, 1);
  assert.deepEqual(fc.features[0].geometry, parts);
});

test("only what the map needs goes into the feature", () => {
  const fc = outlinesFC([{ ...NORTH, file: "north.tif", bytes: 1234, outline: { ...NORTH.outline, extra: "x" } }]);
  assert.deepEqual(Object.keys(fc.features[0].properties), ["id", "name", "date"]);
  assert.deepEqual(Object.keys(fc.features[0].geometry), ["type", "coordinates"]);
});

test("an orthophoto with a broken outline or broken bounds is left out, the others stay", () => {
  const broken = [
    null, "x", 7, {},
    { ...SOUTH, outline: null },
    { ...SOUTH, outline: { type: "Point", coordinates: [-75, 40] } },
    { ...SOUTH, outline: { type: "Polygon", coordinates: [] } },
    { ...SOUTH, outline: { type: "Polygon", coordinates: [[[-75, 40], [-75, 41]]] } },
    { ...SOUTH, outline: { type: "Polygon", coordinates: [[[-75, 40], [-74, 40], [-74, "41"], [-75, 40]]] } },
    { ...SOUTH, outline: { type: "Polygon", coordinates: [[[-75, 40], [-74, 40], [-74, 95], [-75, 40]]] } },
    { ...SOUTH, outline: { type: "MultiPolygon", coordinates: [SOUTH.outline.coordinates, []] } },
    { ...SOUTH, bounds: null },
    { ...SOUTH, bounds: [-75.01, 39.99, -75.006] },
    { ...SOUTH, bounds: [-75.01, 39.994, -75.006, 39.99] },
    { ...SOUTH, bounds: [-75.01, NaN, -75.006, 39.994] },
  ];
  for (const item of broken) {
    assert.deepEqual(outlinesFC([item, NORTH]).features.map((f) => f.properties.id), ["0a1b2c3d4e5f"], JSON.stringify(item));
    assert.deepEqual(imageryBox([item, NORTH]), [-75.002, 40.001, -75.0, 40.003], JSON.stringify(item));
  }
});

test("a name with markup stays text, a missing name or date is empty", () => {
  const fc = outlinesFC([{ ...NORTH, name: '<img src=x onerror="alert(1)">' }, { ...SOUTH, name: null, date: undefined, id: 12 }]);
  assert.equal(fc.features[0].properties.name, '<img src=x onerror="alert(1)">');
  assert.deepEqual(fc.features[1].properties, { id: "12", name: "", date: "" });
});

test("orthophotos on both sides of the 180th meridian are one small box", () => {
  const west = flight("aaaaaaaaaaaa", "West", 179.99, -10.01, 179.995, -10.0);
  const east = flight("bbbbbbbbbbbb", "East", -179.995, -10.02, -179.99, -10.015);
  const box = imageryBox([west, east]);
  assert.equal(box[0], 179.99);
  assert.ok(Math.abs(box[2] - 180.01) < 1e-9, String(box[2]));
  assert.deepEqual([box[1], box[3]], [-10.02, -10.0]);
});

test("a request that got no answer keeps the list the page has", () => {
  const last = [NORTH];
  for (const none of [null, undefined, "x", {}, { imagery: null }, { layers: [] }]) assert.equal(imageryList(none, last), last);
  assert.deepEqual(imageryList({ imagery: [SOUTH] }, last), [SOUTH]);
  assert.deepEqual(imageryList({ imagery: [] }, last), [], "an answer with no orthophotos: they were removed");
});

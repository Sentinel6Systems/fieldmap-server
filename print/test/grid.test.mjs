// Unit tests for the MGRS grid on the screen map (src/grid.js). Run: npm test.
import { test } from "node:test";
import assert from "node:assert/strict";
import { gridFC, gridStep, lineLabel, edgeLabel, labelOnSide, sheetNorthing, printGridStep, indexGridStep, stepText, printGridText } from "../src/grid.js";
import { toUTM } from "../src/utm.js";

const lines = (fc) => fc.features.filter((f) => f.geometry.type === "LineString");
const names = (fc) => fc.features.filter((f) => f.properties.kind === "name").map((f) => f.properties.label);

test("the spacing follows the zoom", () => {
  assert.equal(gridStep(40, 4), 0);
  assert.equal(gridStep(40, 8), 100000);
  assert.equal(gridStep(40, 10), 10000);
  assert.equal(gridStep(40, 13), 1000);
  assert.equal(gridStep(40, 16), 100);
});

test("line labels are the digits within the 100 km square", () => {
  assert.equal(lineLabel(4543000, 1000), "43");
  assert.equal(lineLabel(4540000, 10000), "4", "10 km lines: one digit");
  assert.equal(lineLabel(4500000, 10000), "0");
  assert.equal(lineLabel(4543200, 100), "432");
  assert.equal(lineLabel(4500000, 100000), "");
});

test("1 km lines fall on whole kilometres of the view's zone", () => {
  const fc = gridFC([[-105.3, 39.9], [-105.2, 40.0]], 13);
  assert.ok(lines(fc).length > 10);
  for (const f of lines(fc)) {
    for (const [lon, lat] of f.geometry.coordinates) {
      const u = toUTM(lat, lon, 13);
      const onLine = [u.easting, u.northing].some((v) => Math.abs(v - Math.round(v / 1000) * 1000) < 1);
      assert.ok(onLine, `${lon},${lat} is on no 1 km line`);
    }
  }
});

test("a view across a zone edge has each zone's lines cut at the edge", () => {
  const fc = gridFC([[-106, 39.5], [-104, 40.5]], 10);    // zone 13 only
  const both = gridFC([[-103, 39.5], [-101, 40.5]], 10);  // -102 is the edge of zones 13 and 14
  for (const f of lines(both)) {
    const lons = f.geometry.coordinates.map((c) => c[0]);
    assert.ok(Math.max(...lons) <= -102 + 1e-9 || Math.min(...lons) >= -102 - 1e-9, "a line crosses the zone edge");
  }
  assert.ok(names(both).some((n) => n.startsWith("13")) || names(both).some((n) => n.startsWith("14")));
  assert.ok(lines(fc).length > 0);
});

test("100 km squares carry their letters", () => {
  const fc = gridFC([[-107, 38], [-103, 41]], 8);
  assert.ok(names(fc).some((n) => /^13[ST] [A-Z]{2}$/.test(n)), names(fc).join(", "));
});

test("zoomed out, the grid zone lines and names", () => {
  const fc = gridFC([[-120, 30], [-90, 50]], 3);
  assert.ok(names(fc).includes("13T"));
  assert.ok(lines(fc).every((f) => f.properties.kind === "zone"));
});

test("below the equator one zone runs on across it", () => {
  const fc = gridFC([[-105.2, -0.05], [-105.1, 0.05]], 13);
  assert.ok(lines(fc).some((f) => f.geometry.coordinates.some((c) => c[1] < 0) && f.geometry.coordinates.some((c) => c[1] > 0)));
});

test("zoomed in, the lines' digits sit on the view's top and left edges, and the square is named", () => {
  const view = [[-105.3, 39.9], [-105.2, 40.0]];
  const fc = gridFC(view, 13);
  const edges = fc.features.filter((f) => f.properties.kind === "edge");
  assert.ok(edges.some((f) => f.properties.anchor === "top" && Math.abs(f.geometry.coordinates[1] - 40.0) < 1e-6));
  assert.ok(edges.some((f) => f.properties.anchor === "left" && Math.abs(f.geometry.coordinates[0] + 105.3) < 1e-6));
  assert.ok(edges.every((f) => /^\d\d$/.test(f.properties.label)));
  assert.ok(names(fc).some((n) => /^13S [A-Z]{2}$/.test(n)), names(fc).join(", "));
  // At 100 m lines too: the square stays named.
  assert.ok(names(gridFC([[-105.252, 39.95], [-105.248, 39.953]], 17)).length > 0);
});

test("printed pages: 100 m lines at 1:3,000 and 1:6,000, 1 km from 1:12,000", () => {
  assert.equal(printGridStep(3000), 100);
  assert.equal(printGridStep(6000), 100);
  for (const s of [12000, 24000, 25000, 50000, 100000]) assert.equal(printGridStep(s), 1000, `1:${s}`);
  assert.equal(indexGridStep(6400), 100, "the index of a 2 x 2 atlas at 1:3,000");
  assert.equal(indexGridStep(12800), 1000, "the index of a 2 x 2 atlas at 1:6,000");
  assert.equal(indexGridStep(60000), 1000);
  assert.equal(indexGridStep(200000), 10000);
  assert.equal(indexGridStep(400000), 100000);
  assert.equal(stepText(100), "100 m");
  assert.equal(stepText(1000), "1 km");
  assert.equal(stepText(10000), "10 km");
});

test("printed 100 m lines have three digits each, none repeated", () => {
  const labels = [];
  for (let v = 4542800; v <= 4543900; v += 100) labels.push(lineLabel(v, printGridStep(3000)));
  assert.deepEqual(labels.slice(0, 4), ["428", "429", "430", "431"]);
  assert.equal(new Set(labels).size, labels.length);
  assert.equal(lineLabel(500000, 100), "000", "a 100 km line");
});

test("edge labels: principal digits and the hundreds-of-km prefix for each spacing", () => {
  assert.deepEqual(edgeLabel(4543200, 100), { principal: "432", prefix: "45" });
  assert.deepEqual(edgeLabel(4543000, 1000), { principal: "43", prefix: "45" });
  assert.deepEqual(edgeLabel(381200, 100), { principal: "812", prefix: "3" });
  assert.deepEqual(edgeLabel(4540000, 10000), { principal: "4540", prefix: "" }, "index page, 10 km lines");
});

test("edge labels of a sheet across the equator show the normal northing", () => {
  // North center: lines south of the equator are below 0. South center: lines north of it are above 10,000,000.
  assert.deepEqual(edgeLabel(-300, 100), { principal: "997", prefix: "99" });
  assert.deepEqual(edgeLabel(10000300, 100), { principal: "003", prefix: "0" });
  assert.deepEqual(edgeLabel(0, 100), { principal: "000", prefix: "0" });
  assert.deepEqual(edgeLabel(-1000, 1000), { principal: "99", prefix: "99" });
});

test("eastings are labelled on the top and bottom edges, northings on the left and right", () => {
  assert.deepEqual(["T", "B", "L", "R"].map((s) => labelOnSide(true, s)), [true, true, false, false]);
  assert.deepEqual(["T", "B", "L", "R"].map((s) => labelOnSide(false, s)), [false, false, true, true]);
});

test("a sheet across the equator has one unbroken range of northings", () => {
  const n = (lat) => toUTM(lat, -120.0, 11).northing;
  // Center north of the equator: the south corners go below 0.
  const north = [-0.006, 0.006].map((lat) => sheetNorthing(n(lat), lat, "N"));
  assert.ok(north[0] < 0 && north[0] > -1000 && north[1] > 0 && north[1] < 1000, String(north));
  // Center south of it: the north corners go above 10,000,000.
  const south = [-0.006, 0.006].map((lat) => sheetNorthing(n(lat), lat, "S"));
  assert.ok(south[0] > 9999000 && south[0] < 10000000 && south[1] > 10000000 && south[1] < 10001000, String(south));
  assert.ok((south[1] - south[0]) / printGridStep(3000) < 20, "a few lines, not 100,000");
  // A sheet in one hemisphere is not changed.
  assert.equal(sheetNorthing(n(55.0), 55.0, "N"), n(55.0));
  assert.equal(sheetNorthing(n(-55.0), -55.0, "S"), n(-55.0));
});

test("the Print tab's Grid line names the spacing of each scale", () => {
  assert.equal(printGridText(3000), "MGRS 100 m, 1 km Bold");
  assert.equal(printGridText(6000), "MGRS 100 m, 1 km Bold");
  assert.equal(printGridText(12000), "MGRS 1 km + 100 m Ticks");
  assert.equal(printGridText(24000), "MGRS 1 km");
  assert.equal(printGridText(100000), "MGRS 1 km, 10 km Bold");
});

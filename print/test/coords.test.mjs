// Unit tests for the Coordinate Format of the map on screen (src/coords.js). Run: npm test.
import { test } from "node:test";
import assert from "node:assert/strict";
import { coordText, FORMATS } from "../src/coords.js";
import { toMGRS } from "../src/utm.js";

const POINT = [45.009, 10.0805];

test("the four formats write the same place", () => {
  assert.deepEqual(FORMATS.map(([k]) => k), ["mgrs", "utm", "dd", "dms"]);
  assert.equal(coordText(...POINT, false, "mgrs"), toMGRS(...POINT, 5));
  assert.match(coordText(...POINT, false, "utm"), /^32T \d{6}E \d{7}N$/);
  assert.equal(coordText(...POINT, false, "dd"), "45.00900, 10.08050");
  assert.equal(coordText(...POINT, false, "dms"), `45°00'32.4"N 10°04'49.8"E`);
});

test("a list shows less: MGRS to 10 m, whole seconds", () => {
  assert.equal(coordText(...POINT, true, "mgrs"), toMGRS(...POINT, 4));
  assert.equal(coordText(...POINT, true, "dms"), `45°00'32"N 10°04'50"E`);
});

test("seconds are rounded once: 59.96 s is the next minute, not 60.0 s", () => {
  assert.equal(coordText(10 + 59.96 / 3600, 20, false, "dms"), `10°01'00.0"N 20°00'00.0"E`);
  assert.equal(coordText(-0.5, -0.25, false, "dms"), `0°30'00.0"S 0°15'00.0"W`);
});

test("no MGRS or UTM near the poles: decimal degrees", () => {
  assert.equal(coordText(-85, 10, false, "mgrs"), "-85.00000, 10.00000");
  assert.equal(coordText(86, 10, false, "utm"), "86.00000, 10.00000");
});

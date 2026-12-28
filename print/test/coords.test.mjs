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

import { parsePosition } from "../src/coords.js";

const near = (got, lat, lng, metres = 2) => {
  assert.ok(got, "no position");
  const dy = (got.lat - lat) * 111320, dx = (got.lng - lng) * 111320 * Math.cos(lat * Math.PI / 180);
  assert.ok(Math.hypot(dx, dy) < metres, `${got.lat}, ${got.lng} is ${Math.hypot(dx, dy).toFixed(1)} m from ${lat}, ${lng}`);
};

test("typed positions: every format the map writes reads back to the same place", () => {
  for (const [lat, lng] of [POINT, [61.32, -149.5], [-33.87, 151.2], [-54.8, -68.3], [78.2, 15.6], [0.5, 0.5], [-0.5, -179.5]]) {
    for (const [key] of FORMATS) near(parsePosition(coordText(lat, lng, false, key)), lat, lng);
    // MGRS reads back as the very same reference
    assert.equal(coordText(...Object.values(parsePosition(toMGRS(lat, lng, 5))), false, "mgrs"), toMGRS(lat, lng, 5));
  }
});

test("typed positions: the usual ways of writing them", () => {
  near(parsePosition("45.009, 10.0805"), ...POINT);
  near(parsePosition("45.009 10.0805"), ...POINT);
  near(parsePosition("10.0805E 45.009N"), ...POINT);
  near(parsePosition("N45 00.54 E10 04.83"), ...POINT);
  near(parsePosition(`45 0 32.4 N 10 4 49.8 E`), ...POINT);
  near(parsePosition(toMGRS(...POINT, 5).replace(/ /g, "").toLowerCase()), ...POINT);
  near(parsePosition("-33.87 151.2"), -33.87, 151.2);
  near(parsePosition(`33°52'12"S 151°12'E`), -33.87, 151.2, 3);
  near(parsePosition(toMGRS(...POINT, 3)), ...POINT, 120);      // 100 m reference: the middle of its square
});

test("typed positions: what is not a position is refused", () => {
  for (const bad of ["", "hello", "100 200", "45.5N 46.5N", "10E 20W", "45 61 0 N 10 0 0 E", "33Z AA 1 1", "61 UP 123 1234", "45.5 -10.2 3"]) {
    assert.equal(parsePosition(bad), null, bad);
  }
});

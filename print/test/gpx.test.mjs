// Unit tests for a route as a GPX track (src/gpx.js). Run: npm test.
import { test } from "node:test";
import assert from "node:assert/strict";
import { routeGpx, routeTrack, gpxFileName } from "../src/gpx.js";

const A = { lng: 10, lat: 45 }, B = { lng: 10.01, lat: 45.01 }, C = { lng: 10.02, lat: 45 };
// A router that knows one leg along a road (with a bend), and the next one off the road at its end.
const router = {
  askFor: () => ({ profile: "foot" }),
  leg: (ask, a, b) => (a === A ? { line: [[10, 45], [10.005, 45.002], [10.01, 45.01]], meters: 1500 }
    : { line: [[10.01, 45.01], [10.019, 45.001]], meters: 1200, tail: [[10.019, 45.001], [10.02, 45]] }),
};

test("the track follows the drawn line, legs joined without repeats, the off-road end included", () => {
  assert.deepEqual(routeTrack({ points: [A, B, C] }, router),
    [[10, 45], [10.005, 45.002], [10.01, 45.01], [10.019, 45.001], [10.02, 45]]);
});

test("without a router a leg is straight", () => {
  assert.deepEqual(routeTrack({ points: [A, B] }, null), [[10, 45], [10.01, 45.01]]);
});

test("GPX 1.1 with a named track and the planned points as waypoints", () => {
  const gpx = routeGpx({ label: "Ridge <A> & back", points: [A, B, C] }, router, new Date("2026-01-02T03:04:05Z"));
  assert.match(gpx, /^<\?xml version="1.0" encoding="UTF-8"\?>\n<gpx version="1.1" creator="Fieldmap" xmlns="http:\/\/www.topografix.com\/GPX\/1\/1">/);
  assert.match(gpx, /<trk><name>Ridge &lt;A&gt; &amp; back<\/name><trkseg>/);
  assert.equal((gpx.match(/<trkpt /g) || []).length, 5);
  assert.equal((gpx.match(/<wpt /g) || []).length, 3);
  assert.match(gpx, /<trkpt lat="45.002000" lon="10.005000"\/>/);
  assert.match(gpx, /<time>2026-01-02T03:04:05.000Z<\/time>/);
  assert.match(gpx, /<\/gpx>\n$/);
});

test("file names come from the label, made safe", () => {
  assert.equal(gpxFileName({ label: "Ridge / Loop 2" }), "Ridge-Loop-2.gpx");
  assert.equal(gpxFileName({ label: "" }), "route.gpx");
  assert.equal(gpxFileName({}), "route.gpx");
});

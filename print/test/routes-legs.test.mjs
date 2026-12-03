// Unit tests for what the route list and the map show of a route's legs (src/routing.js): the
// leg labels of Leg Distances on Map, and that a reversed route has the same legs the other way.
import { test } from "node:test";
import assert from "node:assert/strict";
import { routesFC, routeLegs, routeStats } from "../src/routing.js";

const route = { id: "r1", color: "#f00", label: "R1", routing: "straight", points: [{ lng: -105, lat: 39 }, { lng: -105, lat: 39.01 }, { lng: -104.98, lat: 39.01 }] };
const parts = (fc, part) => fc.features.filter((f) => f.properties.part === part);

test("Leg Distances on Map: one label per leg, along the leg, only when asked for", () => {
  assert.equal(parts(routesFC([route], null), "leg").length, 0);
  const fc = routesFC([route], null, (m) => `${Math.round(m)} m`);
  const labels = parts(fc, "leg");
  assert.equal(labels.length, 2);
  assert.deepEqual(labels.map((f) => f.properties.label), ["1110 m", "1732 m"]);
  assert.equal(labels[0].geometry.type, "LineString");
  assert.deepEqual(labels[0].geometry.coordinates, [[-105, 39], [-105, 39.01]]);
});

test("a reversed route has the same legs the other way and the same length", () => {
  const back = { ...route, points: route.points.slice().reverse() };
  const [a, b] = [routeLegs(route), routeLegs(back)];
  assert.equal(b.length, a.length);
  assert.deepEqual(b.map((l) => Math.round(l.meters)), a.map((l) => Math.round(l.meters)).reverse());
  assert.equal(Math.round(routeStats(back).meters), Math.round(routeStats(route).meters));
  assert.deepEqual(b[0].a, route.points[2]);
});

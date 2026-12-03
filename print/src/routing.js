// Routes on the map: their legs along roads and trails, from the server's router (BRouter at
// /routing/route), asked one leg at a time as the app does, so that the map shows the same lines
// as the devices. A leg the router finds no way for (no routing data there, no road, no router
// on this server) is drawn straight and dashed, as the app does; a Straight Line route needs no
// router at all.
//
// A point away from any road: the router itself starts or ends the line on the nearest road it can
// use (BRouter's dynamic range), so a line that ends away from its point gets the rest, from the
// road to the point, straight and dashed (the app moves a point within END_GAP onto the road; the
// map leaves it where it was put, so it dashes any gap past GAP); one that ends more than NEAR
// away counts as no way. When the router finds no way at all (a road it cannot reach), the
// map looks for the roads nearest that point (in its own tiles: nearRoads) and routes to the
// nearest one it can reach, dashed from there. The same for a start off the road.
import { inverse } from "./geo.js";
import { ROUTE_TYPES_LIST, ROUTE_OPTIONS, DIFFICULTY, cleanOptions } from "./shared.js";

export const ROUTER = "/routing/route";
const PROFILE = Object.fromEntries(ROUTE_TYPES_LIST.map(([key, , profile]) => [key, profile]));
const RETRY_MS = 60000;        // a leg with no answer is asked again after this
const AT_ONCE = 2;             // requests to the router at the same time
const r6 = (v) => Math.round(v * 1e6) / 1e6;

export const profileOf = (routing) => PROFILE[routing] || null;
/** The road classes (OpenMapTiles' transportation layer) each Route Type can use. */
export const ROAD_CLASSES = {
  driving: ["motorway", "trunk", "primary", "secondary", "tertiary", "minor", "service"],
  walking: ["trunk", "primary", "secondary", "tertiary", "minor", "service", "track", "path"],
  bicycle: ["primary", "secondary", "tertiary", "minor", "service", "track", "path"],
};
const MAX_AVOID = 400;         // points of the avoid areas sent with one leg (the address stays short)

/** What the router is asked for a route's legs, or null (Straight Line): its profile, and the rest
 *  of the request: the Route Options as BRouter's profile settings, the Way (alternativeidx) and
 *  the avoid areas (nogos: circles, polygons: areas, polylines: lines across roads). avoidAreas(group)
 *  gives a group's areas: { nogos: [[lon, lat, meters]], polygons: [[[lon, lat], ...]], polylines: [...] }.
 *  tooMuch: the group has more than MAX_AVOID points; the rest are left out. */
export function routeAsk(route, avoidAreas = () => null) {
  const profile = profileOf(route.routing);
  if (!profile) return null;
  const keys = cleanOptions(route.routing, route.options);
  const settings = {};
  for (const [key, , set] of [...(ROUTE_OPTIONS[route.routing] || []), ...DIFFICULTY]) if (key && keys.includes(key)) Object.assign(settings, set);
  let extra = Object.entries(settings).map(([k, v]) => `&profile:${k}=${v}`).join("");
  const alt = Number.isInteger(route.alternative) && route.alternative > 0 && route.alternative < 4 ? route.alternative : 0;
  if (alt) extra += `&alternativeidx=${alt}`;
  let tooMuch = false;
  const areas = route.avoid ? avoidAreas(route.avoid) : null;
  if (areas) {
    let room = MAX_AVOID;
    const r5 = (v) => Math.round(v * 1e5) / 1e5;
    const take = (list, size) => list.filter((it) => { const n = size(it); if (n > room) { tooMuch = true; return false; } room -= n; return true; });
    const nogos = take(areas.nogos || [], () => 1).map(([lon, lat, m]) => `${r5(lon)},${r5(lat)},${Math.max(1, Math.round(m))}`);
    const line = (pts) => pts.map(([lon, lat]) => `${r5(lon)},${r5(lat)}`).join(",");
    const polygons = take(areas.polygons || [], (p) => p.length).map(line);
    const polylines = take(areas.polylines || [], (p) => p.length).map(line);
    if (nogos.length) extra += `&nogos=${nogos.join("%7C")}`;
    if (polygons.length) extra += `&polygons=${polygons.join("%7C")}`;
    if (polylines.length) extra += `&polylines=${polylines.join("%7C")}`;
  }
  return { profile, extra, tooMuch };
}
const NEAR = 15000;            // roads farther than this from a point are not tried (m)
const SPREAD = 500;            // the roads tried for one point are at least this far apart (m)
const TRIES = 3;               // roads tried at each end of a leg
const END_GAP = 100;           // a line ending farther than this from its point "ends off road" (m), as in the app
const GAP = 3;                 // a line ending farther than this from its point gets a dashed piece to it (m)

/** The points on these lines ([[lon, lat], ...] each) nearest p, nearest first: at most `count`,
 *  each at least `spread` m from the others, none farther than `most` m. [{ lng, lat, meters }] */
export function nearestRoadPoints(p, lines, count = TRIES, spread = SPREAD, most = NEAR) {
  const kx = Math.cos((p.lat * Math.PI) / 180) * 111320, ky = 110540;
  const xy = (c) => [(c[0] - p.lng) * kx, (c[1] - p.lat) * ky];
  const found = [];
  for (const line of lines) {
    for (let i = 1; i < line.length; i++) {
      const [x1, y1] = xy(line[i - 1]), [x2, y2] = xy(line[i]);
      const dx = x2 - x1, dy = y2 - y1, len = dx * dx + dy * dy;
      const t = len ? Math.max(0, Math.min(1, -(x1 * dx + y1 * dy) / len)) : 0;
      const x = x1 + t * dx, y = y1 + t * dy, meters = Math.hypot(x, y);
      if (meters <= most) found.push({ lng: p.lng + x / kx, lat: p.lat + y / ky, meters, x, y });
    }
  }
  found.sort((a, b) => a.meters - b.meters);
  const out = [];
  for (const f of found) {
    if (out.length >= count) break;
    if (out.every((o) => Math.hypot(o.x - f.x, o.y - f.y) >= spread)) out.push(f);
  }
  return out.map(({ lng, lat, meters }) => ({ lng, lat, meters }));
}
export const legKey = (ask, a, b) => `${ask.profile}${ask.extra || ""}|${r6(a.lng)},${r6(a.lat)}|${r6(b.lng)},${r6(b.lat)}`;
const straight = (a, b) => inverse(a.lat, a.lng, b.lat, b.lng).distance;

/** The router's answer for one leg: { line: [[lon, lat], ...], meters }, or null. */
export function readLeg(geojson) {
  const f = geojson && Array.isArray(geojson.features) ? geojson.features[0] : null;
  const c = f && f.geometry && f.geometry.type === "LineString" ? f.geometry.coordinates : null;
  if (!Array.isArray(c) || c.length < 2 || !c.every((p) => Array.isArray(p) && Number.isFinite(p[0]) && Number.isFinite(p[1]))) return null;
  const meters = Number((f.properties || {})["track-length"]);
  return { line: c.map((p) => [p[0], p[1]]), meters: Number.isFinite(meters) ? meters : null };
}

/** The date of the server's routing data (its index.json "made", digits only), or "0": every leg
 *  request carries it (v), so that the server's route cache starts afresh with new routing data. */
export async function routingVersion(fetchFn = (u) => fetch(u, { cache: "no-store" })) {
  try {
    const r = await fetchFn("/routing/index.json");
    const made = r.ok ? String((await r.json()).made || "") : "";
    return made.replace(/\D/g, "").slice(0, 20) || "0";
  } catch { return "0"; }
}

/** Asks for the legs routes need and keeps the answers. onChange() after each one.
 *  nearRoads(point, routing): the lines of the roads near a point that a Route Type can use.
 *  avoidAreas(group): a group's avoid areas (routeAsk). */
export function createRouter(onChange, fetchFn = (u) => fetch(u), nearRoads = null, avoidAreas = () => null, version = routingVersion) {
  const legs = new Map();     // key -> { line, meters, head?, tail? } | { failed: time } | { pending: true }
  const queue = [];
  let running = 0;
  let data = null;             // the routing data's date (routingVersion), asked once
  async function fetchLeg(ask, a, b) {
    try {
      data = data || version();
      const v = await data;
      // Six decimals (about 10 cm): the server takes at most 12 characters a number.
      const at = (p) => `${r6(p.lng)},${r6(p.lat)}`;
      const r = await fetchFn(`${ROUTER}?lonlats=${at(a)}%7C${at(b)}&profile=${ask.profile}${ask.extra || ""}&v=${v}&format=geojson`);
      return r.ok ? readLeg(await r.json()) : null;
    } catch { return null; }   // no answer: straight for now
  }
  /** No way from a to b: along the roads to the nearest road the router reaches from the other
   *  end (b's first, then a's, then both), and straight from there. */
  async function viaRoads(ask, a, b, routing) {
    const near = (p) => { try { return nearestRoadPoints(p, nearRoads(p, routing) || []); } catch { return []; } };
    const nearB = near(b);
    for (const c of nearB) { const got = ends(await fetchLeg(ask, a, c), a, b); if (got) return got; }
    const nearA = near(a);
    for (const c of nearA) { const got = ends(await fetchLeg(ask, c, b), a, b); if (got) return got; }
    if (nearA.length && nearB.length) return ends(await fetchLeg(ask, nearA[0], nearB[0]), a, b);
    return null;
  }
  async function work(key, ask, routing, a, b) {
    running++;
    let got = ends(await fetchLeg(ask, a, b), a, b);
    if (!got && nearRoads) got = await viaRoads(ask, a, b, routing);
    legs.set(key, got || { failed: Date.now() });
    running--;
    pump();
    onChange();
  }
  function pump() {
    while (running < AT_ONCE && queue.length) work(...queue.shift());
  }
  return {
    /** What the router is asked for this route's legs (routeAsk), or null (Straight Line). */
    askFor(route) { return routeAsk(route, avoidAreas); },
    /** What the router gave for this leg: { line, meters }, or null (none yet, or none). */
    leg(ask, a, b) {
      const got = legs.get(legKey(ask, a, b));
      return got && got.line ? got : null;
    },
    /** True while this leg is still being asked for. */
    pending(ask, a, b) { const got = legs.get(legKey(ask, a, b)); return !!(got && got.pending); },
    /** How many legs are still being asked for (worked out now, or waiting their turn). */
    busy() { let n = 0; for (const got of legs.values()) if (got.pending) n++; return n; },
    /** Ask for the legs of these routes that are not known yet. */
    want(routes) {
      for (const route of routes) {
        const ask = routeAsk(route, avoidAreas);
        if (!ask) continue;
        for (let i = 1; i < route.points.length; i++) {
          const a = route.points[i - 1], b = route.points[i], key = legKey(ask, a, b);
          const got = legs.get(key);
          if (got && !(got.failed && Date.now() - got.failed > RETRY_MS)) continue;
          legs.set(key, { pending: true });
          queue.push([key, ask, route.routing, a, b]);
        }
      }
      pump();
    },
  };
}

/** A line from the router for a leg from a to b, with a dashed piece from a to its start and from
 *  its end to b where it starts or ends more than GAP away (offRoad: more than END_GAP); null (no
 *  way) when more than NEAR. */
export function ends(got, a, b) {
  if (!got) return null;
  const first = got.line[0], last = got.line[got.line.length - 1];
  const gapA = straight(a, { lng: first[0], lat: first[1] }), gapB = straight(b, { lng: last[0], lat: last[1] });
  if (gapA > NEAR || gapB > NEAR) return null;
  return { ...got, head: gapA > GAP ? [[a.lng, a.lat], first] : null, tail: gapB > GAP ? [last, [b.lng, b.lat]] : null,
    offRoad: gapA > END_GAP || gapB > END_GAP };
}

/** A route's legs: [{ a, b, line, meters, routed, head, tail }]; line is the router's when it has
 *  one; head and tail the straight parts off the road at its ends, when it ends off the road. */
export function routeLegs(route, router) {
  const ask = router && router.askFor ? router.askFor(route) : routeAsk(route);
  const profile = ask && ask.profile;
  const out = [];
  const ll = (c) => ({ lng: c[0], lat: c[1] });
  const length = (part) => (part ? straight(ll(part[0]), ll(part[1])) : 0);
  for (let i = 1; i < route.points.length; i++) {
    const a = route.points[i - 1], b = route.points[i];
    const got = ask && router ? router.leg(ask, a, b) : null;
    if (!got) { out.push({ a, b, line: [[a.lng, a.lat], [b.lng, b.lat]], meters: straight(a, b), routed: !profile, head: null, tail: null }); continue; }
    const head = got.head || null, tail = got.tail || null;
    let meters = got.meters;
    if (meters === null) meters = got.line.reduce((t, c, j) => (j ? t + straight(ll(got.line[j - 1]), ll(c)) : 0), 0);
    out.push({ a, b, line: got.line, meters: meters + length(head) + length(tail), routed: true, head, tail, offRoad: !!got.offRoad });
  }
  return out;
}

/** Length (meters) and time (seconds) of a route, how many of its legs are straight for want of a
 *  way along roads or trails, and how many end off the road. */
export function routeStats(route, router) {
  const legs = routeLegs(route, router);
  const meters = legs.reduce((t, l) => t + l.meters, 0);
  const mph = route.speedMph || 2;
  const ask = router && router.askFor ? router.askFor(route) : routeAsk(route);
  const profile = ask && ask.profile;
  // A leg still being worked out is straight for now, not a leg with no way.
  const pendingLegs = ask && router && router.pending ? legs.filter((l) => router.pending(ask, l.a, l.b)).length : 0;
  return { meters, seconds: meters / (mph * 1609.344 / 3600), pendingLegs, avoidTooMuch: !!(ask && ask.tooMuch),
    straightLegs: profile ? legs.filter((l) => !l.routed).length - pendingLegs : 0,
    offRoad: profile ? legs.filter((l) => l.offRoad).length : 0 };
}

/** "45 min", "2 h 05 min". */
export function durationText(seconds) {
  const min = Math.max(1, Math.round(seconds / 60));
  return min < 60 ? `${min} min` : `${Math.floor(min / 60)} h ${String(min % 60).padStart(2, "0")} min`;
}

/** Routes as features to draw. part: line (along roads, or a Straight Line route), dashed (a leg
 *  with no way found, or still being asked for, and the part of a leg off the road), way (the
 *  whole leg, for the direction chevrons), leg (the whole leg again, with its length as label, when
 *  legLabel is given), vertex (a point, draggable: index), label. */
export function routesFC(routes, router, legLabel = null) {
  const features = [];
  const add = (geometry, props) => features.push({ type: "Feature", geometry, properties: props });
  for (const route of routes) {
    const base = { id: route.id, color: route.color };
    for (const leg of routeLegs(route, router)) {
      if (leg.head) add({ type: "LineString", coordinates: leg.head }, { ...base, part: "dashed" });
      add({ type: "LineString", coordinates: leg.line }, { ...base, part: leg.routed ? "line" : "dashed" });
      if (leg.tail) add({ type: "LineString", coordinates: leg.tail }, { ...base, part: "dashed" });
      // The whole leg once more, for the chevrons that show the direction of travel (as in the app).
      const whole = [...(leg.head ? [leg.head[0]] : []), ...leg.line, ...(leg.tail ? [leg.tail[1]] : [])];
      add({ type: "LineString", coordinates: whole }, { ...base, part: "way" });
      // Leg Distances on Map: the leg's length, along the leg at its middle (legLabel: meters -> text).
      if (legLabel) add({ type: "LineString", coordinates: whole }, { ...base, part: "leg", label: legLabel(leg.meters) });
    }
    route.points.forEach((p, index) => add({ type: "Point", coordinates: [p.lng, p.lat] }, { ...base, part: "vertex", index }));
    if (route.points.length) add({ type: "Point", coordinates: [route.points[0].lng, route.points[0].lat] }, { ...base, part: "label", label: route.label || "" });
  }
  return { type: "FeatureCollection", features };
}

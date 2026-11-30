// The shared markers and the device locations (from live.js) as map features, and the words
// for them. A shared item is a GeoJSON Feature as the app and the server keep it
// (fieldmap-android data/Drawings.kt, tools/share-server.py):
//   Point                                     a marker
//   LineString of two points                  an arrow, from its start to its head
//   LineString with fieldmap.kind "route"     a route through fieldmap.waypoints (2-30 points)
//   Polygon                                   an area (a shape of the map; not shared yet)
//   Point with a "card" property              an item of a range card (see "range cards" below)
// Each device draws a route's legs along roads or trails with its own routing data; the map
// has none, so it draws them straight, dashed unless the route is a Straight Line one.
import { inverse, destination } from "./geo.js";
import { ageLook } from "./live.js";

const FALLBACK = "#d7263d";
const colour = (c) => (typeof c === "string" && /^#[0-9a-f]{6}$/i.test(c) ? c.toLowerCase() : null);
const ROUTE_TYPES = { driving: "Driving", walking: "Walking", straight: "Straight Line", bicycle: "Bicycle" };

/* ---------- range cards ---------- */
// The app shares a range card as Points with a "card" beside "fieldmap" (Drawings.kt CardLink):
// one for the card itself (number 0: its name, sector and wind, at its observation position when
// "located"), one for each of its targets (number 1 and up, with the measured range). The map
// shows them and can delete them, but does not change them: a range card is edited in the app.

/** A shared feature's range card values, or null when it is not an item of a range card. */
export function cardOf(f) {
  const p = (f && f.properties) || {};
  const c = p.card;
  if (!c || typeof c !== "object" || typeof c.card !== "string" || !/^[A-Za-z0-9-]{8,64}$/.test(c.card)) return null;
  const num = (v) => (typeof v === "number" && Number.isFinite(v) ? v : null);
  const bearing = (v) => (num(v) === null || v < -360 || v > 720 ? null : ((v % 360) + 360) % 360);
  const number = Number.isInteger(c.number) && c.number > 0 && c.number < 10000 ? c.number : 0;
  return { card: c.card, number, measured: num(c.measured) > 0 ? c.measured : null, located: c.located === true,
    left: bearing(c.left), right: bearing(c.right), facing: bearing(c.facing),
    windSpeed: num(c.windSpeed) !== null && c.windSpeed >= 0 ? c.windSpeed : null, windFrom: bearing(c.windFrom) };
}

/** The shared range cards: [{ id, name, located, lng, lat, left, right, facing, windSpeed, windFrom, by,
 *  updated, targets: [{ id, number, name, color, lng, lat, measured, by, updated }] }], by name; the
 *  targets by number. A card whose own item has not come yet is named after its id. */
export function rangeCards(features) {
  const cards = new Map();
  const cardFor = (id) => {
    if (!cards.has(id)) cards.set(id, { id, name: "", located: false, targets: [] });
    return cards.get(id);
  };
  for (const f of features) {
    const c = cardOf(f), d = c && describe(f);
    if (!d) continue;
    const [lng, lat] = d.points[0];
    const p = f.properties || {};
    const when = { by: typeof p.by === "string" ? p.by : "", updated: typeof p.updated === "string" ? p.updated : "" };
    if (c.number === 0) {
      Object.assign(cardFor(c.card), { name: d.label, located: c.located, left: c.left, right: c.right, facing: c.facing,
        windSpeed: c.windSpeed, windFrom: c.windFrom, item: String(f.id), ...when }, c.located ? { lng, lat } : {});
    } else {
      cardFor(c.card).targets.push({ id: String(f.id), number: c.number, name: d.label, color: d.color, lng, lat, measured: c.measured, ...when });
    }
  }
  const out = [...cards.values()];
  for (const c of out) {
    if (!c.name) c.name = "Range Card " + c.id.slice(-4);
    c.targets.sort((a, b) => a.number - b.number || a.id.localeCompare(b.id));
  }
  return out.sort((a, b) => a.name.localeCompare(b.name) || a.id.localeCompare(b.id));
}

/** A range: meters, or yards in Imperial. */
export function fmtRange(m, system) {
  return system === "metric" ? `${Math.round(m)} m` : `${Math.round(m / 0.9144)} yd`;
}

/** A range card on the map: its observation position and the edges of its sector (or, with no
 *  limits, the line it faces; out past its farthest target, 1 km without one), and its targets,
 *  numbered. part: card, dashed, point. */
export function cardFC(card, add) {
  for (const t of card.targets) add({ type: "Point", coordinates: [t.lng, t.lat] }, { id: t.id, color: t.color, part: "point", label: `${t.number} ${t.name}`.trim() });
  if (!card.located) return;
  const base = { id: card.item, color: CARD_COLOR };
  let far = 0;
  for (const t of card.targets) far = Math.max(far, inverse(card.lat, card.lng, t.lat, t.lng).distance);
  const reach = far > 0 ? far * 1.15 : 1000;
  const edges = card.left != null && card.right != null ? [card.left, card.right] : [card.facing];
  for (const b of edges) {
    if (b == null) continue;
    const e = destination(card.lat, card.lng, b, reach);
    add({ type: "LineString", coordinates: [[card.lng, card.lat], [e.lng, e.lat]] }, { ...base, part: "dashed" });
  }
  add({ type: "Point", coordinates: [card.lng, card.lat] }, { ...base, part: "card", label: card.name });
}
/** The color of a range card's observation position and sector. */
export const CARD_COLOR = "#111111";

/** What a shared feature is: { kind, label, color, points: [[lon, lat], ...], routing, speedMph }, or null. */
export function describe(f) {
  const g = f && f.geometry, p = (f && f.properties) || {};
  const fm = p.fieldmap && typeof p.fieldmap === "object" ? p.fieldmap : {};
  const color = colour(fm.color) || colour(p["marker-color"]) || colour(p.stroke) || colour(p.fill) || FALLBACK;
  const label = String((typeof fm.label === "string" ? fm.label : p.name) || "").slice(0, 30);
  const ok = (c) => Array.isArray(c) && Number.isFinite(c[0]) && Number.isFinite(c[1]);
  if (!g) return null;
  if (g.type === "Point" && ok(g.coordinates) && cardOf(f)) {
    return { kind: cardOf(f).number ? "target" : "card", label, color, points: [g.coordinates.slice(0, 2)] };
  }
  if (g.type === "Point" && ok(g.coordinates)) return { kind: "marker", label, color, points: [g.coordinates.slice(0, 2)] };
  if (g.type === "LineString" && Array.isArray(g.coordinates) && g.coordinates.every(ok) && g.coordinates.length >= 2) {
    if (fm.kind === "route") {
      const way = Array.isArray(fm.waypoints) && fm.waypoints.length >= 2 && fm.waypoints.every(ok) ? fm.waypoints : g.coordinates;
      return { kind: "route", label, color, points: way.map((c) => c.slice(0, 2)), routing: ROUTE_TYPES[fm.routing] ? fm.routing : "straight", speedMph: fm.speedMph };
    }
    if (g.coordinates.length === 2) return { kind: "arrow", label, color, points: g.coordinates.map((c) => c.slice(0, 2)) };
    return { kind: "route", label, color, points: g.coordinates.map((c) => c.slice(0, 2)), routing: "straight" };
  }
  if (g.type === "Polygon" && Array.isArray(g.coordinates) && Array.isArray(g.coordinates[0]) && g.coordinates[0].every(ok) && g.coordinates[0].length >= 4) {
    return { kind: "area", label, color, points: g.coordinates[0].map((c) => c.slice(0, 2)) };
  }
  return null;
}

/** "Marker", "Arrow", "Route · Driving", "Area". */
export function kindText(d) {
  return d.kind === "route" ? `Route · ${ROUTE_TYPES[d.routing]}` : { marker: "Marker", arrow: "Arrow", area: "Area", card: "Range Card", target: "Target" }[d.kind];
}

/** The shared items as features to draw. part: point, line, dashed, head, vertex, area, label. */
/** An arrow's head: the two lines back from its tip b, `length` metres long (the caller makes that
 *  a fixed size on screen for the zoom), at most 40% of the arrow. */
export function arrowHead(a, b, length) {
  const inv = inverse(a.lat, a.lng, b.lat, b.lng);
  const len = Math.min(length, inv.distance * 0.4);
  const back = inv.finalBearing + 180;
  const l1 = destination(b.lat, b.lng, back - 28, len), l2 = destination(b.lat, b.lng, back + 28, len);
  return { type: "LineString", coordinates: [[l1.lng, l1.lat], [b.lng, b.lat], [l2.lng, l2.lat]] };
}

/** headLength(lat): how long an arrow's head is in metres there, for the zoom it is drawn at. */
export function sharedFC(features, headLength = () => 400) {
  const out = [];
  const add = (geometry, props) => out.push({ type: "Feature", geometry, properties: props });
  const cards = [];
  for (const f of features) {
    if (cardOf(f)) { cards.push(f); continue; }
    const d = describe(f);
    if (!d) continue;
    const base = { id: String(f.id), color: d.color };
    const pts = d.points;
    if (d.kind === "marker") {
      add({ type: "Point", coordinates: pts[0] }, { ...base, part: "point", label: d.label });
    } else if (d.kind === "arrow") {
      const [[lon1, lat1], [lon2, lat2]] = pts;
      add({ type: "LineString", coordinates: pts }, { ...base, part: "line" });
      add(arrowHead({ lng: lon1, lat: lat1 }, { lng: lon2, lat: lat2 }, headLength(lat2)), { ...base, part: "head" });
      add({ type: "Point", coordinates: [(lon1 + lon2) / 2, (lat1 + lat2) / 2] }, { ...base, part: "label", label: d.label });
    } else if (d.kind === "route") {
      add({ type: "LineString", coordinates: pts }, { ...base, part: d.routing === "straight" ? "line" : "dashed" });
      for (const c of pts) add({ type: "Point", coordinates: c }, { ...base, part: "vertex" });
      add({ type: "Point", coordinates: pts[0] }, { ...base, part: "label", label: d.label });
    } else {
      add({ type: "Polygon", coordinates: [pts] }, { ...base, part: "area" });
      const c = pts.slice(0, -1).reduce((s, p) => [s[0] + p[0], s[1] + p[1]], [0, 0]).map((v) => v / (pts.length - 1));
      add({ type: "Point", coordinates: c }, { ...base, part: "label", label: d.label });
    }
  }
  for (const card of rangeCards(cards)) cardFC(card, add);
  return { type: "FeatureCollection", features: out };
}

/** The device locations as features: a diamond each, live or gray and fading as in the app.
 *  `later`: seconds since the server gave the ages. Gone ones are left out. */
export function peopleFC(positions, interval, stale, later = 0) {
  const features = [];
  for (const p of positions || []) {
    if (!Number.isFinite(p.lat) || !Number.isFinite(p.lon)) continue;
    const age = (+p.age || 0) + later;
    const look = ageLook(age, interval, stale);
    if (!look.opacity) continue;
    features.push({ type: "Feature", geometry: { type: "Point", coordinates: [p.lon, p.lat] },
      properties: { uid: p.uid, name: p.name, icon: look.fresh ? "live-person" : "live-person-old", opacity: Math.round(look.opacity * 100) / 100 } });
  }
  return { type: "FeatureCollection", features };
}

/** The symbol of a device: a diamond, white-edged, in the app's colors (live / old). */
export function personImage(fill, ratio = 1) {
  const size = Math.round(30 * ratio), c = size / 2;
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  const g = canvas.getContext("2d");
  const diamond = (r, colour) => {
    g.fillStyle = colour;
    g.beginPath(); g.moveTo(c, c - r); g.lineTo(c + r, c); g.lineTo(c, c + r); g.lineTo(c - r, c); g.closePath(); g.fill();
  };
  diamond(c, "rgba(17,17,17,.55)");
  diamond(c - 2 * ratio, "#ffffff");
  diamond(c - 6 * ratio, fill);
  return g.getImageData(0, 0, size, size);
}
/** The chevron along a route that shows its direction of travel, as in the app: drawn white, to be
 *  colored as a signed-distance image (icon-color, with a white halo). */
export function chevronImage(ratio = 1) {
  const size = Math.round(14 * ratio), m = 3 * ratio;
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  const g = canvas.getContext("2d");
  g.strokeStyle = "#fff"; g.lineWidth = 3 * ratio; g.lineCap = "round"; g.lineJoin = "round";
  g.beginPath(); g.moveTo(m, m); g.lineTo(size - m, size / 2); g.lineTo(m, size - m); g.stroke();
  return g.getImageData(0, 0, size, size);
}
export const CHEVRON = "route-chevron";
// Live, gone quiet, and this browser's own location (placed by hand).
export const PERSON_COLORS = { "live-person": "#00b4d8", "live-person-old": "#8a8f8a", "live-me": "#7a9a2e" };

/* ---------- this map's items <-> shared features ---------- */
// A shared marker, arrow, route or shape is kept in the map's own lists (main.js) with
// shared: true, so that it is drawn, moved, renamed, colored and printed like any other; these
// turn one into the other. The form is the app's (Drawings.feature with sharing): the server
// keeps "by" (the id of whoever changed it last) and "updated". A shape is its outline (a
// Polygon, for software that knows nothing else) with what makes it again exactly in
// "fieldmap": a circle's center and radius, a rectangle's two corners.

/** Route Types as the app has them: its key, the router's profile, and the speed a new route of
 *  that type is timed at (Drawings.kt RouteType). */
export const ROUTE_TYPES_LIST = [["driving", "Driving", "car-vario", 25], ["walking", "Walking", "hiking-mountain", 2], ["straight", "Straight Line", null, 2],
  ["bicycle", "Bicycle", "trekking", 10]];
/** Route Options, by Route Type: [key, name, BRouter's profile settings]. The app has the same
 *  (Routes.kt), so that a shared route takes the same roads on every device. */
export const ROUTE_OPTIONS = {
  driving: [["avoid-highways", "Avoid Highways", { avoid_motorways: "1" }], ["dirt-tracks", "Allow Dirt Tracks", { use_offroad: "1" }],
    ["avoid-towns", "Avoid Big Towns", { consider_town: "1" }], ["fuel-saver", "Fuel Saver", { vmax: "70" }]],
  walking: [["avoid-steps", "Avoid Steps", { allow_steps: "0" }], ["avoid-wet", "Avoid Wet Ground", { iswet: "1" }],
    // The shortest way on any road, track or trail open on foot (BRouter's shortest_way): busy roads
    // too. It leaves out the profile's preferences, so Trail Difficulty, Avoid Steps and Avoid Wet
    // Ground do not apply with it.
    ["any-road", "Use Any Road or Trail", { shortest_way: "1" }]],
};
/** Trail Difficulty of a Walking route (the hardest trails it may use): Moderate is the profile's own. */
export const DIFFICULTY = [["easy", "Easy", { SAC_scale_limit: "1" }], ["", "Moderate", {}], ["hard", "Hard", { SAC_scale_limit: "5" }]];
/** Way: the router's best way for each leg, or its second, third or fourth. */
export const ALTERNATIVES = ["Best Way", "Second Way", "Third Way", "Fourth Way"];
/** A route's options as kept: only the known keys of its Route Type, in a fixed order. */
export function cleanOptions(routing, options) {
  const known = [...(ROUTE_OPTIONS[routing] || []).map(([k]) => k), ...(routing === "walking" ? ["easy", "hard"] : [])];
  const set = new Set(Array.isArray(options) ? options : typeof options === "string" ? options.split(/\s+/) : []);
  const out = known.filter((k) => set.has(k));
  return out.includes("easy") && out.includes("hard") ? out.filter((k) => k !== "hard") : out;
}
/** The speeds a route can be timed at, mph (the app's Routes.SPEEDS). */
export const SPEEDS = [2, 4, 10, 15, 25, 45, 60];
export const MAX_ROUTE_POINTS = 30;
export const MAX_AREA_POINTS = 200;
const ll = (c) => ({ lng: c[0], lat: c[1] });
const pos = (p) => [p.lng, p.lat];
const r6 = (v) => Math.round(v * 1e6) / 1e6;

/** A shared feature as an item of the map's lists, or null:
 *  { kind: "marker", item: { id, lng, lat } }, { kind: "arrow", item: { id, a, b } },
 *  { kind: "route", item: { id, points, routing, speedMph } },
 *  { kind: "shape", item: { id, type, center, radius } | { id, type, points } }; with group when it has one. */
export function itemFromFeature(f) {
  // A range card's items stay out of the lists: what the map saves of an item would leave out its "card".
  if (cardOf(f)) return null;
  const d = describe(f);
  if (!d) return null;
  const p = f.properties || {};
  const fm = p.fieldmap && typeof p.fieldmap === "object" ? p.fieldmap : {};
  const common = { id: String(f.id), label: d.label, color: d.color, shared: true, by: typeof p.by === "string" ? p.by : "", updated: typeof p.updated === "string" ? p.updated : "" };
  // The group it is kept in (the web map's groups; the app keeps none yet).
  const group = typeof fm.group === "string" ? fm.group.replace(/\s+/g, " ").trim().slice(0, 30) : "";
  if (group) common.group = group;
  const [first, second] = d.points;
  if (d.kind === "marker") return { kind: "marker", item: { ...common, lng: first[0], lat: first[1] } };
  if (d.kind === "arrow") return { kind: "arrow", item: { ...common, a: ll(first), b: ll(second) } };
  if (d.kind === "route") {
    const mph = SPEEDS.includes(fm.speedMph) ? fm.speedMph : 2;
    return { kind: "route", item: { ...common, points: d.points.slice(0, MAX_ROUTE_POINTS).map(ll), routing: d.routing, speedMph: mph, ...routeExtras(d.routing, fm) } };
  }
  const ok = (c) => Array.isArray(c) && Number.isFinite(c[0]) && Number.isFinite(c[1]);
  if (fm.kind === "circle" && ok(fm.center) && Number.isFinite(fm.radius) && fm.radius > 0) {
    return { kind: "shape", item: { ...common, type: "circle", center: ll(fm.center), radius: fm.radius } };
  }
  if (fm.kind === "rect" && Array.isArray(fm.points) && fm.points.length === 2 && fm.points.every(ok)) {
    return { kind: "shape", item: { ...common, type: "rect", points: fm.points.map(ll) } };
  }
  return { kind: "shape", item: { ...common, type: "polygon", points: d.points.slice(0, -1).map(ll) } };
}

/** A route's Route Options, Avoid Areas group and Way as kept in "fieldmap" (options: their keys,
 *  one space between; avoid: a group's name; alternative: 1 to 3), as an item's properties. */
export function routeExtras(routing, fm) {
  const out = {};
  const options = cleanOptions(routing, fm.options);
  if (options.length) out.options = options;
  const avoid = typeof fm.avoid === "string" ? fm.avoid.replace(/\s+/g, " ").trim().slice(0, 30) : "";
  if (avoid) out.avoid = avoid;
  if (Number.isInteger(fm.alternative) && fm.alternative > 0 && fm.alternative < 4) out.alternative = fm.alternative;
  return out;
}
/** The other way: what of them a route has, for "fieldmap". */
export function routeExtrasOut(it) {
  const out = {};
  const options = cleanOptions(it.routing, it.options);
  if (options.length) out.options = options.join(" ");
  if (it.avoid) out.avoid = it.avoid;
  if (it.alternative) out.alternative = it.alternative;
  return out;
}

/** An item of the map's lists as the feature PUT to /mapshare/markers/<id>.
 *  kind: marker | arrow | route | shape; ring: the shape's outline (shapes.js shapeRing). */
export function featureFromItem(it, kind, by, now = new Date(), ring = null) {
  const label = String(it.label || "").slice(0, 30);
  const fieldmap = { kind: kind === "shape" ? it.type : kind, label, color: it.color, id: it.id, shared: true };
  if (it.group) fieldmap.group = it.group;
  let geometry;
  if (kind === "marker") geometry = { type: "Point", coordinates: [it.lng, it.lat] };
  else if (kind === "arrow") geometry = { type: "LineString", coordinates: [pos(it.a), pos(it.b)] };
  else if (kind === "route") {
    geometry = { type: "LineString", coordinates: it.points.map(pos) };
    Object.assign(fieldmap, { waypoints: it.points.map(pos), routing: it.routing, speedMph: it.speedMph, ...routeExtrasOut(it) });
  } else {
    geometry = { type: "Polygon", coordinates: [ring.map(([x, y]) => [r6(x), r6(y)])] };
    if (it.type === "circle") Object.assign(fieldmap, { center: pos(it.center), radius: it.radius });
    if (it.type === "rect") fieldmap.points = it.points.map(pos);
  }
  const properties = { name: label, stroke: it.color, "marker-color": it.color };
  if (kind === "shape") properties.fill = it.color;
  return { type: "Feature", id: it.id, geometry, properties: {
    ...properties, fieldmap, by, updated: now.toISOString().replace(/\.\d+Z$/, "Z"),
  } };
}

/** What of an item the server holds: a change to any of it is sent. */
export const itemKey = (it) => JSON.stringify([it.lng, it.lat, it.a, it.b, it.label, it.color, it.type, it.center, it.radius, it.points, it.routing, it.speedMph, it.group, it.options, it.avoid, it.alternative]);

/** Whether the server can keep a shape: its outline has at most MAX_AREA_POINTS points. */
export const shareableShape = (ring) => ring.length <= MAX_AREA_POINTS;

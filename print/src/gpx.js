// A planned route as a GPX 1.1 track: the line that is drawn (along roads and trails where the router found a
// way, straight where it did not, plus the straight parts off the road at the ends), one track segment.
import { routeLegs } from "./routing.js";

const esc = (s) => String(s).replace(/[<>&'"]/g, (c) => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;", "'": "&apos;", '"': "&quot;" })[c]);
const fix = (v) => (+v).toFixed(6);

/** The route's track points, [lng, lat], in order, without repeats where legs meet. */
export function routeTrack(route, router) {
  const out = [];
  const push = (c) => { const last = out[out.length - 1]; if (!last || last[0] !== c[0] || last[1] !== c[1]) out.push([c[0], c[1]]); };
  for (const leg of routeLegs(route, router)) {
    for (const c of [...(leg.head || []), ...leg.line, ...(leg.tail || [])]) push(c);
  }
  return out;
}

/** GPX 1.1 text: one track named after the route, its planned points as waypoints. */
export function routeGpx(route, router, when = new Date()) {
  const name = route.label || "Route";
  const pts = routeTrack(route, router);
  const wpts = route.points.map((p, i) => `  <wpt lat="${fix(p.lat)}" lon="${fix(p.lng)}"><name>${esc(`${name} ${i + 1}`)}</name></wpt>`);
  return [
    '<?xml version="1.0" encoding="UTF-8"?>',
    '<gpx version="1.1" creator="Fieldmap" xmlns="http://www.topografix.com/GPX/1/1">',
    `  <metadata><name>${esc(name)}</name><time>${when.toISOString()}</time></metadata>`,
    ...wpts,
    `  <trk><name>${esc(name)}</name><trkseg>`,
    ...pts.map(([lng, lat]) => `    <trkpt lat="${fix(lat)}" lon="${fix(lng)}"/>`),
    "  </trkseg></trk>",
    "</gpx>",
    "",
  ].join("\n");
}

/** A file name for the route: its label, made safe. */
export function gpxFileName(route) {
  const base = (route.label || "route").trim().replace(/[^\w.-]+/g, "-").replace(/^-+|-+$/g, "") || "route";
  return `${base}.gpx`;
}

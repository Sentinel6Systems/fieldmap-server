// Where the map at /map/ opens. No DOM and no network here, so that the choice can be tested.
//
// In this order:
//   1. a place in the address (#zoom/lat/lon): bookmarks and shared links keep working;
//   2. the last view of this browser (center and zoom, kept in localStorage; nothing goes to the server),
//      even when it is far outside every installed region: that was the person's own choice;
//   3. the First Visit View the owner set (Map Builder > First Visit View: a center and a zoom);
//   4. the regions the Map Builder built (their bounding boxes), when there are any;
//   5. the area the regional layers' files cover (contours, hillshade, ...), when the Map Builder has no record
//      of regions (a build from the command line, or files copied in);
//   6. the area the base map covers, when it is narrower than WORLD_SPAN (a server with the World Overview
//      only has the whole world here);
//   7. the world, which is where the map starts when nothing else is known.

export const VIEW_KEY = "fieldmap.print.view";
export const WORLD_SPAN = 300;      // degrees of longitude: wider than this is "the world", not a place

const finite = (v) => typeof v === "number" && Number.isFinite(v);
const wrap = (lng) => (lng >= -180 && lng <= 180 ? lng : ((((lng + 180) % 360) + 360) % 360) - 180);

/** {lng, lat, zoom} from the address "#zoom/lat/lon", or null when it holds no usable place. */
export function parseAddress(hash) {
  const m = String(hash || "").match(/^#(\d+(?:\.\d+)?)\/(-?\d+(?:\.\d+)?)\/(-?\d+(?:\.\d+)?)/);
  if (!m) return null;
  const zoom = +m[1], lat = +m[2], lng = +m[3];
  return zoom <= 24 && Math.abs(lat) <= 90 && Math.abs(lng) <= 540 ? { lng: wrap(lng), lat, zoom } : null;
}

/** {lng, lat, zoom} from the text kept by saveView(), or null for anything else (garbled, missing, out of range). */
export function parseSavedView(text) {
  let v;
  try { v = JSON.parse(text); } catch { return null; }
  if (!v || typeof v !== "object" || !finite(v.lng) || !finite(v.lat) || !finite(v.zoom)) return null;
  if (Math.abs(v.lat) > 90 || Math.abs(v.lng) > 540 || v.zoom < 0 || v.zoom > 24) return null;
  return { lng: wrap(v.lng), lat: v.lat, zoom: v.zoom };
}

/** The saved view of this browser, or null. Never throws: a browser may refuse storage. */
export function loadView(storage) {
  try { return parseSavedView(storage.getItem(VIEW_KEY)); } catch { return null; }
}

/** Keeps the view ({lng, lat, zoom}); false when the browser refused or the view is not one. */
export function saveView(storage, view) {
  try {
    if (!view || !finite(view.lng) || !finite(view.lat) || !finite(view.zoom)) return false;
    storage.setItem(VIEW_KEY, JSON.stringify({ lng: +wrap(view.lng).toFixed(5), lat: +view.lat.toFixed(5), zoom: +view.zoom.toFixed(2) }));
    return true;
  } catch { return false; }
}

/**
 * The smallest box [west, south, east, north] around boxes of the same kind. A box may cross the antimeridian
 * (its east is then smaller than its west); the result may have an east beyond 180 for the same reason. Null when
 * there is no usable box, or when the boxes together span WORLD_SPAN degrees of longitude or more.
 */
export function regionBox(boxes) {
  const arcs = [];
  let south = 90, north = -90;
  for (const b of Array.isArray(boxes) ? boxes : []) {
    if (!Array.isArray(b) || b.length !== 4 || !b.every(finite)) continue;
    const [w, s, e, n] = b;
    if (s >= n || s < -90 || n > 90 || Math.abs(w) > 180 || Math.abs(e) > 180) continue;
    arcs.push([w, w <= e ? e - w : e - w + 360]);                // [west, length]
    south = Math.min(south, s);
    north = Math.max(north, n);
  }
  if (!arcs.length) return null;
  let best = null;
  for (const [w] of arcs) {                                      // the box starts at the west edge of one of them
    const span = Math.max(...arcs.map(([w2, len]) => ((w2 - w + 360) % 360) + len));
    if (!best || span < best.span) best = { w, span };
  }
  if (best.span >= WORLD_SPAN) return null;
  return [best.w, south, best.w + best.span, north];
}

/**
 * Where the map opens. Inputs: hash (location.hash), saved (a view from loadView, or null), regions (bounding
 * boxes of the regions built, or null when not known), areas (boxes of the regional layers' files), base (the base map's
 * bounds, or null).
 * Returns {from: "address" | "saved" | "first-visit" | "regions" | "areas" | "basemap" | "world", ...}: with a center and a
 * zoom for the first three, with bounds [[west, south], [east, north]] to fit for the next three, nothing more for "world".
 */
export function chooseStart({ hash, saved, first, regions, areas, base } = {}) {
  const place = parseAddress(hash);
  if (place) return { from: "address", center: [place.lng, place.lat], zoom: place.zoom };
  if (saved && finite(saved.lng) && finite(saved.lat) && finite(saved.zoom)) return { from: "saved", center: [saved.lng, saved.lat], zoom: saved.zoom };
  const set = first && finite(first.lng) && finite(first.lat) && finite(first.zoom) && Math.abs(first.lat) <= 90 && Math.abs(first.lng) <= 180 && first.zoom >= 0 && first.zoom <= 24;
  if (set) return { from: "first-visit", center: [first.lng, first.lat], zoom: first.zoom };
  const box = regionBox(regions);
  if (box) return { from: "regions", bounds: [[box[0], box[1]], [box[2], box[3]]] };
  const area = regionBox(areas);
  if (area) return { from: "areas", bounds: [[area[0], area[1]], [area[2], area[3]]] };
  if (Array.isArray(base) && base.length === 4 && base.every(finite) && base[2] - base[0] < WORLD_SPAN && base[3] > base[1] && base[2] > base[0]) {
    return { from: "basemap", bounds: [[base[0], base[1]], [base[2], base[3]]] };
  }
  return { from: "world" };
}

/**
 * The first visit: with nothing to start from (start.from is "world"), asks for what is known about the maps and
 * moves the map to the choice. loadBase() gives the base map's TileJSON, loadBuilt() the answer of /mapadmin/api/mapdata
 * (either may fail: the map then stays as it is); place(choice) moves the map (choice.center and zoom, or choice.bounds). Returns the base map's TileJSON.
 *
 * The address is deliberately not read again here: the map has written its own place into it by now (#2/0/0), which
 * would look like a place somebody asked for.
 */
export async function fitFirstVisit({ start, loadBase, loadBuilt, place }) {
  const first = start.from === "world";
  const [base, built] = await Promise.all([
    Promise.resolve().then(loadBase).catch(() => null),
    first ? Promise.resolve().then(loadBuilt).catch(() => null) : null,
  ]);
  if (first) {
    const choice = chooseStart({ hash: "", saved: null, first: built && built.first, regions: built && built.regions, areas: built && built.areas, base: base && base.bounds });
    if (choice.bounds || choice.center) place(choice);
  }
  return base;
}

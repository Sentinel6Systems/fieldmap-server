// The imported orthophotos on the map at /map/: their outlines, and the area they cover together.
// No DOM and no network here, so that it can be tested. The list is the "imagery" part of the Map Builder's open
// answer (GET /mapadmin/api/mapdata): for each orthophoto its id, name, flight date, bounds [west, south, east, north]
// and outline (a GeoJSON Polygon or MultiPolygon). The names are a person's own text: data, never markup.
import { regionBox } from "./startview.js";

/** The list of orthophotos after a request for the Map Builder's answer: the answer's list, or `last` (the list
 *  the page has) when there was no answer or it has no list. A request that failed does not mean "no imagery". */
export function imageryList(data, last) {
  return data && typeof data === "object" && Array.isArray(data.imagery) ? data.imagery : last;
}

const finite = (v) => typeof v === "number" && Number.isFinite(v);
const position = (p) => Array.isArray(p) && p.length >= 2 && finite(p[0]) && finite(p[1]) && Math.abs(p[0]) <= 180 && Math.abs(p[1]) <= 90;
const ring = (r) => Array.isArray(r) && r.length >= 4 && r.every(position);
const polygon = (c) => Array.isArray(c) && c.length > 0 && c.every(ring);

/** True for a GeoJSON Polygon or MultiPolygon that can be drawn. */
function drawable(g) {
  if (!g || typeof g !== "object") return false;
  if (g.type === "Polygon") return polygon(g.coordinates);
  return g.type === "MultiPolygon" && Array.isArray(g.coordinates) && g.coordinates.length > 0 && g.coordinates.every(polygon);
}

/** The orthophotos of the list that can be shown: each with usable bounds and an outline that can be drawn. */
function usable(items) {
  return (Array.isArray(items) ? items : []).filter((i) => i && typeof i === "object" && regionBox([i.bounds]) && drawable(i.outline));
}

/** The outlines as GeoJSON: one feature for each orthophoto, with its id, name and flight date. */
export function outlinesFC(items) {
  return {
    type: "FeatureCollection",
    features: usable(items).map((i) => ({
      type: "Feature",
      geometry: { type: i.outline.type, coordinates: i.outline.coordinates },
      properties: { id: String(i.id ?? ""), name: String(i.name ?? ""), date: String(i.date ?? "") },
    })),
  };
}

/** The smallest box [west, south, east, north] around all the orthophotos, or null when there is none. */
export function imageryBox(items) {
  return regionBox(usable(items).map((i) => i.bounds));
}

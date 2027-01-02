// Layer switches for the map styles. Every layer of topo-print, topo-usgs, topo-usgs-dark and aerial
// carries metadata["fieldmap:group"] (a style without it is drawn whole); the panel switches whole groups on and off, and three
// controls change how the map is drawn: ink, hillshade and contours. applyLayers() turns
// a style JSON plus these settings into the style that is drawn on screen and on paper.

const GROUP = "fieldmap:group";

// Panel sections, in order. Groups a style does not have are hidden.
// hillshade and contours have their own three-way controls, base is never switched off.
export const SECTIONS = [
  ["Imagery", [["imagery", "Orthophotos"]]],
  ["Terrain", [["peaks", "Peaks & Spot Heights"], ["terrain-names", "Terrain Names"]]],
  ["Cover", [["woodland", "Woodland"], ["ground", "Wetland, Sand, Rock, Ice"], ["landuse", "Built-up & Land Use"], ["parks", "Parks & Protected Land"], ["public-land", "Public Land Access (PAD-US)"]]],
  ["Water", [["water", "Water"], ["seasonal-water", "Seasonal Water"], ["flow-arrows", "Flow Arrows"], ["springs", "Springs & Waterfalls"], ["water-names", "Water Names"], ["flood", "Flood Zones (FEMA)"]]],
  ["Transport", [["roads", "Roads"], ["trails", "Trails & Tracks"], ["railways", "Railways"], ["airfields", "Airfields"], ["road-names", "Road Names & Shields"], ["trail-names", "Trail Names"]]],
  ["Structures", [["buildings", "Buildings"], ["power", "Power Lines & Plants"], ["pipelines", "Pipelines"], ["towers", "Towers & Masts"], ["barriers", "Fences, Walls & Gates"], ["obstacles", "Obstacles (FAA)"], ["pois", "Points of Interest"]]],
  ["Places", [["place-names", "Place Names"], ["landmarks", "Landmarks"], ["survey-marks", "Survey Marks (NGS)"], ["boundaries", "Admin Boundaries"]]],
];
export const OWN_CONTROLS = new Set(["base", "hillshade", "contours"]);

export const DEFAULTS = { ink: "colour", hillshade: "sharp", contours: "all", grid: true, terrain: true, legLabels: true, imageryOutlines: false, off: [] };

/** The settings after "Show All Layers": every map feature on again. The Imagery Outlines switch is not a map
 *  feature and has its own section: it stays as the person set it. */
export function allLayersOn(now) {
  return { ...DEFAULTS, imageryOutlines: now.imageryOutlines === true };
}

/** The set of groups present in a style. */
export function groupsOf(style) {
  return new Set((style.layers || []).map((l) => l.metadata && l.metadata[GROUP]).filter(Boolean));
}

/** A copy of `style` with the layer settings applied. */
export function applyLayers(style, s) {
  const off = new Set(s.off || []);
  if (s.hillshade === "off") off.add("hillshade");
  if (s.contours === "off") off.add("contours");
  const layers = [];
  for (const l0 of style.layers || []) {
    const group = l0.metadata && l0.metadata[GROUP];
    if (group && off.has(group)) continue;
    // Index contours only: drop the minor lines, keep index lines and their labels.
    if (group === "contours" && s.contours === "index" && l0["source-layer"] === "contours_minor") continue;
    let l = l0;
    if (group === "hillshade" && s.hillshade === "soft") l = softHillshade(l);
    if (s.ink === "bw") l = greyLayer(l);
    layers.push(l);
  }
  return { ...style, layers };
}

/** True when the style still draws contour lines (the sheet then prints the contour interval). */
export function hasContours(style) {
  return (style.layers || []).some((l) => (l.metadata && l.metadata[GROUP] === "contours") || /^contours?(_|$)/.test(l["source-layer"] || ""));
}

/** True when the style still draws hillshade (the sheet then names the terrain data). */
export function hasHillshade(style) {
  return (style.layers || []).some((l) => l.metadata && l.metadata[GROUP] === "hillshade");
}

/** True when a sheet in this style has a dark or photo ground: orthophotos, or a dark background
 *  color. The printed grid then gets a light casing so that it can be read. */
export function darkGround(style) {
  return (style.layers || []).some((l) => {
    if (l.type === "raster" && l.metadata && l.metadata[GROUP] === "imagery") return true;
    const bg = l.type === "background" && l.paint && l.paint["background-color"];
    const c = typeof bg === "string" && parseColour(bg);
    return !!c && c.a > 0 && 0.2126 * lin(c.r) + 0.7152 * lin(c.g) + 0.0722 * lin(c.b) < 0.18;
  });
}

/** A copy of `style` for paper at a device pixel ratio (dpi / 100). MapLibre chooses raster tiles
 *  by the CSS pixel, so a 300 dpi sheet would get its orthophotos at about 100 pixels per inch.
 *  The tile size of the orthophoto sources is halved (one zoom level deeper, 4 times the tiles)
 *  when the ratio is 2 or more. Hillshade sources stay as they are. */
export function printDetail(style, pixelRatio) {
  if (pixelRatio < 2) return style;
  const ids = new Set((style.layers || []).filter((l) => l.type === "raster" && l.metadata && l.metadata[GROUP] === "imagery").map((l) => l.source));
  if (!ids.size) return style;
  const sources = { ...style.sources };
  for (const id of ids) if (sources[id]) sources[id] = { ...sources[id], tileSize: (sources[id].tileSize || 512) / 2 };
  return { ...style, sources };
}

function softHillshade(l) {
  const p = { ...l.paint };
  p["raster-opacity"] = scale(p["raster-opacity"] ?? 1, 0.5);
  p["raster-contrast"] = scale(p["raster-contrast"] ?? 0, 0.4);
  return { ...l, paint: p };
}
function scale(v, k) { return typeof v === "number" ? Math.round(v * k * 1000) / 1000 : v; }

/* ---------- black and white ink ---------- */
// Every colour becomes a grey of the same lightness. Lines and text are darkened a
// little so red roads and blue water lines stay distinct from paper-coloured fills.
// Raster sprites (patterns, icons) keep their colours; hillshade loses its tint.
function greyLayer(l) {
  if (!l.paint) return l;
  const p = {};
  const darken = l.type === "line" || l.type === "symbol";
  for (const [k, v] of Object.entries(l.paint)) p[k] = k.endsWith("-color") ? greyValue(v, darken && !k.includes("halo")) : v;
  if (l.type === "raster") p["raster-saturation"] = -1;
  return { ...l, paint: p };
}
function greyValue(v, darken) {
  if (typeof v === "string") { const g = toGrey(v, darken); return g ?? v; }
  if (Array.isArray(v)) return v.map((x) => greyValue(x, darken));
  if (v && typeof v === "object" && Array.isArray(v.stops)) return { ...v, stops: v.stops.map(([z, c]) => [z, greyValue(c, darken)]) };
  return v;
}
function toGrey(str, darken) {
  const c = parseColour(str);
  if (!c) return null;
  let y = 0.2126 * lin(c.r) + 0.7152 * lin(c.g) + 0.0722 * lin(c.b);
  y = Math.pow(y, 1 / 2.2);                       // back to sRGB lightness
  if (darken) y *= 0.75;
  const g = Math.round(Math.min(1, y) * 255);
  return c.a < 1 ? `rgba(${g},${g},${g},${c.a})` : `rgb(${g},${g},${g})`;
}
function lin(u) { u /= 255; return u <= 0.04045 ? u / 12.92 : Math.pow((u + 0.055) / 1.055, 2.4); }

const NAMED = { black: "#000", white: "#fff", red: "#f00", blue: "#00f", green: "#008000", gray: "#808080", grey: "#808080", transparent: "rgba(0,0,0,0)" };
function parseColour(s) {
  s = s.trim().toLowerCase();
  if (NAMED[s]) s = NAMED[s];
  let m = s.match(/^#([0-9a-f]{3,8})$/);
  if (m) {
    let h = m[1];
    if (h.length === 3 || h.length === 4) h = [...h].map((x) => x + x).join("");
    if (h.length !== 6 && h.length !== 8) return null;
    return { r: parseInt(h.slice(0, 2), 16), g: parseInt(h.slice(2, 4), 16), b: parseInt(h.slice(4, 6), 16), a: h.length === 8 ? parseInt(h.slice(6, 8), 16) / 255 : 1 };
  }
  m = s.match(/^rgba?\(([^)]+)\)$/);
  if (m) {
    const [r, g, b, a = 1] = m[1].split(/[ ,\/]+/).filter(Boolean).map(parseFloat);
    return { r, g, b, a };
  }
  m = s.match(/^hsla?\(([^)]+)\)$/);
  if (m) {
    const [h, sat, l, a = 1] = m[1].split(/[ ,\/]+/).filter(Boolean).map(parseFloat);
    return { ...hslToRgb(h, sat / 100, l / 100), a };
  }
  return null;
}
function hslToRgb(h, s, l) {
  const k = (n) => (n + h / 30) % 12, a = s * Math.min(l, 1 - l);
  const f = (n) => l - a * Math.max(-1, Math.min(k(n) - 3, 9 - k(n), 1));
  return { r: Math.round(f(0) * 255), g: Math.round(f(8) * 255), b: Math.round(f(4) * 255) };
}

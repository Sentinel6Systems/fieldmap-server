// Sheet layout in inches. Everything else derives from this.

export const PAPERS = {
  letter: { w: 8.5, h: 11, label: "Letter 8.5 × 11" },
  legal: { w: 8.5, h: 14, label: "Legal 8.5 × 14" },
  tabloid: { w: 11, h: 17, label: "Tabloid 11 × 17" },
  superb: { w: 13, h: 19, label: "Super B 13 × 19" },
  archc: { w: 18, h: 24, label: "Arch C 18 × 24" },
};

/** Atlas grid choices (rows × columns). */
export const ATLAS_GRIDS = [1, 2, 3, 4, 6, 8];
export const ATLAS_OVERLAP_IN = 1 / 2.54;   // 1 cm of paper overlap between neighbouring pages
export const BINDER_MARGIN_IN = 0.7;        // page edge to neatline on the punched side (holes sit at ~0.5 in)

export const SCALES = [3000, 6000, 12000, 24000, 25000, 50000, 100000];

const OUTER = 0.25;      // page edge to grid-label gutter
const GUTTER = 0.25;    // grid labels live here, outside the neatline
const GAP = 0.08;       // neatline to bottom block
const INFO_H = 0.85;    // title, scale, grid, credits, scale bars and declination
const TERRAIN_H = 0.45; // terrain analysis strip under them, when one is printed

/**
 * Compute the sheet geometry. options: binder (wider left margin), terrain (room in the
 * bottom block for the terrain analysis strip).
 * Returns inches: page {w,h}, map {x,y,w,h}, block {x,y,w,h}, infoH (the block's usual part).
 */
export function layout(paper, orientation, scale, options = {}) {
  const p = PAPERS[paper];
  const page = orientation === "landscape" ? { w: p.h, h: p.w } : { w: p.w, h: p.h };

  const blockH = INFO_H + (options.terrain ? TERRAIN_H : 0);

  const left = options.binder ? BINDER_MARGIN_IN : OUTER + GUTTER;
  const top = OUTER + GUTTER;
  const right = OUTER + GUTTER;
  const bottom = OUTER + blockH + GAP + GUTTER;

  const map = { x: left, y: top, w: page.w - left - right, h: page.h - top - bottom };
  const block = { x: options.binder ? BINDER_MARGIN_IN - GUTTER : OUTER, y: page.h - OUTER - blockH, w: page.w - OUTER - (options.binder ? BINDER_MARGIN_IN - GUTTER : OUTER), h: blockH };
  return { page, map, block, gutter: GUTTER, blockH, infoH: INFO_H };
}

/** Ground footprint in metres for a layout at a scale. */
export function footprintMeters(lay, scale) {
  return { w: lay.map.w * 0.0254 * scale, h: lay.map.h * 0.0254 * scale };
}

/** Ground size as text: metres when a side is under 1 km ("762 × 501 m"), else km. */
export function groundText(wM, hM) {
  return Math.min(wM, hM) < 1000 ? `${Math.round(wM)} × ${Math.round(hM)} m` : `${(wM / 1000).toFixed(1)} × ${(hM / 1000).toFixed(1)} km`;
}

/** The print scale band of a scale: the tile server can have a style <style>-<band> with line
 *  weights fixed for that scale. 1:3,000 and 1:6,000 use the 12k band. */
export const BANDS = ["12k", "24k", "50k", "100k"];
export function band(scale) {
  return scale <= 16000 ? "12k" : scale <= 36000 ? "24k" : scale <= 75000 ? "50k" : "100k";
}

/** The style id a sheet is printed in: always the style selected under Map Style, in its band for
 *  the scale when the tile server (a Set of style ids) has one. */
export function printStyleId(style, scale, serverStyles) {
  const id = `${style}-${band(scale)}`;
  return serverStyles.has(id) ? id : style;
}

/** The scale number printed for a page that is fitted to an area (atlas index, cover locator):
 *  rounded, finer for larger scales, never 0. The page itself is drawn at the exact scale. */
export function roundScale(exact) {
  const to = exact < 10000 ? 100 : exact < 25000 ? 500 : 1000;
  return Math.max(to, Math.round(exact / to) * to);
}

/** The two scale bars of a sheet: metres and feet at scales larger than 1:12,000, else km and miles.
 *  Each is { name, m (metres per unit), len (units: 1, 2 or 5 times a power of ten that fits maxInches) }. */
export function scaleBars(scale, maxInches) {
  const units = scale < 12000 ? [{ name: "m", m: 1 }, { name: "ft", m: 0.3048 }] : [{ name: "km", m: 1000 }, { name: "mile", m: 1609.344 }];
  return units.map((u) => {
    const max = (maxInches * 0.0254 * scale) / u.m;
    const pow = Math.pow(10, Math.floor(Math.log10(max)));
    return { ...u, len: ([5, 2, 1].find((k) => k * pow <= max) || 1) * pow };
  });
}

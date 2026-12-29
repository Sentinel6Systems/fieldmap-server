// 3D Terrain: a map button under the zoom buttons that raises the ground from the elevation tiles (the same tiles the
// Terrain tab uses) and tilts the map. It works under every tab. The choice is kept in this browser. Off, the map is
// flat and straight down, as before. The printed sheets are always flat (they have their own map).

import { decodeTile, tileSampler, TILE } from "./terrain/core.js";

export const DEM_SOURCE = "fm-dem3d";
/** Ground View: the eye stands this high above the ground (6 ft). */
export const EYE_HEIGHT = 6 * 0.3048;
/** Ground View: how far the view tilts, from looking down (0) past the horizon (90) to looking up. */
export const LOOK = { minPitch: 20, maxPitch: 115, start: 88 };
/** MapLibre's tile detail for a tilted map (its defaults), and Ground View's: no cut for the low angle, so the
 *  detailed tiles with small points (camps, trailheads) load near the eye. */
const LOD_DEFAULT = [9.314, 3];
const LOD_GROUND = [4, 8];

/** Point label layers that a zoom limit hides: { id: [minzoom, maxzoom] } to give back later. In Ground View the map's
 *  one zoom comes from the far center, so close camps would be hidden; their minzoom is lifted while standing. */
export function pointLayersToOpen(layers, zoom) {
  const out = {};
  for (const l of layers || []) {
    if (l.type !== "symbol" || (l.layout?.["symbol-placement"] ?? "point") !== "point") continue;
    if ((l.minzoom ?? 0) > zoom) out[l.id] = [l.minzoom ?? 0, l.maxzoom ?? 24];
  }
  return out;
}
const KEY = "fieldmap.print.view3d";
const EX_KEY = "fieldmap.print.view3dExaggeration";
/** Exaggeration: how many times as high as they are the heights are drawn (Layers > 3D Terrain). 1 = true heights. */
export const EXAGGERATION = { min: 1, max: 3, step: 0.1, default: 1 };

/** A saved exaggeration, kept within the slider's range. */
export function clampExaggeration(v) {
  const n = Number(v);
  if (!Number.isFinite(n)) return EXAGGERATION.default;
  return Math.round(Math.min(EXAGGERATION.max, Math.max(EXAGGERATION.min, n)) * 10) / 10;
}
const TILT = 60;
/** 3D on: the map tilts to 85 degrees, 5 degrees below the horizon (flat maps stop at MapLibre's 60). */
export const MAX_TILT_3D = 85;

/** The parts of a map style that 3D adds: the DEM source, the terrain and the sky. */
export function terrainStyle(src, origin = "", exaggeration = EXAGGERATION.default) {
  const abs = (u) => (u.startsWith("/") ? origin + u : u);
  return {
    source: { type: "raster-dem", tiles: src.tiles.map(abs), encoding: src.encoding, tileSize: 256,
      minzoom: src.minzoom, maxzoom: src.maxzoom, ...(src.bounds ? { bounds: src.bounds } : {}) },
    terrain: { source: DEM_SOURCE, exaggeration: clampExaggeration(exaggeration) },
    sky: { "sky-color": "#9cc3e6", "horizon-color": "#dfe9f1", "fog-color": "#dfe9f1", "sky-horizon-blend": 0.6,
      "horizon-fog-blend": 0.6, "fog-ground-blend": 0.85, "atmosphere-blend": 0 },
  };
}

/** The ground height (meters) at a point from the finest elevation tiles, or NaN. */
export async function groundHeight(src, lng, lat, fetcher = fetch) {
  const z = src.maxzoom, probe = tileSampler(z, () => null);
  const fx = probe.fx(lng), fy = probe.fy(lat), want = new Map();
  for (const x of [Math.floor(fx), Math.floor(fx) + 1]) for (const y of [Math.floor(fy), Math.floor(fy) + 1]) {
    const tx = x >> 8, ty = y >> 8; want.set(`${tx}/${ty}`, [tx, ty]);
  }
  const tiles = new Map();
  await Promise.all([...want].map(async ([key, [tx, ty]]) => {
    try {
      const r = await fetcher(src.tiles[0].replace("{z}", z).replace("{x}", tx).replace("{y}", ty));
      if (r.ok) tiles.set(key, await decodeBlob(await r.blob(), src.encoding));
    } catch { /* no tile: NaN */ }
  }));
  return tileSampler(z, (tx, ty) => tiles.get(`${tx}/${ty}`) || null).at(fx, fy);
}

async function decodeBlob(blob, encoding) {
  const bmp = await createImageBitmap(blob, { premultiplyAlpha: "none", colorSpaceConversion: "none" });
  const c = new OffscreenCanvas(TILE, TILE), ctx = c.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(bmp, 0, 0); bmp.close();
  return decodeTile(ctx.getImageData(0, 0, TILE, TILE).data, encoding);
}

/** Ground View: the new look direction after a drag of dx, dy pixels (drag the scene as if holding it). */
export function lookAfterDrag(bearing, pitch, dx, dy, degPerPixel = 0.2) {
  const b = (((bearing - dx * degPerPixel) % 360) + 540) % 360 - 180;
  return { bearing: b, pitch: Math.min(LOOK.maxPitch, Math.max(LOOK.minPitch, pitch + dy * degPerPixel)) };
}

/** The map buttons: 3D, and Ground View under it while 3D is on. `src` is the elevation source (terrain/client.js findElevation). */
export class View3dControl {
  constructor(src) { this.src = src; }

  onAdd(map) {
    this.map = map;
    let ex = EXAGGERATION.default;
    try { ex = clampExaggeration(localStorage.getItem(EX_KEY) ?? ex); } catch { /* no storage: the default */ }
    this.parts = terrainStyle(this.src, location.origin, ex);
    this.flatMaxPitch = map.getMaxPitch();
    this.el = this.group = document.createElement("div");
    this.el.className = "maplibregl-ctrl maplibregl-ctrl-group";
    this.btn = document.createElement("button");
    this.btn.type = "button";
    this.btn.className = "fm-3d-button";
    this.btn.textContent = "3D";
    this.btn.onclick = () => this.set(!this.on, true);
    this.eye = document.createElement("button");
    this.eye.type = "button";
    this.eye.className = "fm-eye-button";
    this.eye.innerHTML = '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><circle cx="12" cy="5" r="2.2" fill="currentColor"/><path d="M12 8v7M12 15l-3 6M12 15l3 6M8 11h8" stroke="currentColor" stroke-width="2" fill="none" stroke-linecap="round"/></svg>';
    this.eye.onclick = () => (this.ground || this.picking ? this.leaveGround() : this.startPick());
    this.group.append(this.btn, this.eye);
    // View Angle: a vertical slider beside the buttons while 3D is on. Bottom = straight down, top = toward the horizon
    // (in Ground View past it, to look up). It follows the map when the tilt is changed another way.
    this.tilt = document.createElement("input");
    Object.assign(this.tilt, { type: "range", className: "fm-tilt", step: "1" });
    this.tilt.setAttribute("aria-label", "View Angle");
    this.tilt.oninput = () => this.setTilt(+this.tilt.value);
    // It stands beside the whole button column, from the top of the zoom buttons to the bottom of Ground View.
    map.getContainer().append(this.tilt);
    this.onPitch = () => this.renderTilt();
    map.on("pitch", this.onPitch);
    map.on("resize", this.onPitch);
    this.hint = document.createElement("div");
    this.hint.className = "fm-ground-hint";
    this.hint.hidden = true;
    map.getContainer().append(this.hint);
    this.onKey = (e) => this.key(e);
    window.addEventListener("keydown", this.onKey);
    let saved = false;
    try { saved = localStorage.getItem(KEY) === "on"; } catch { /* no storage: flat */ }
    // A style change (another base map) drops the terrain: put it back.
    this.onStyle = () => { if (this.on) this.apply(); if (this.ground) { this.opened = null; this.openPoints(); } };
    map.on("style.load", this.onStyle);
    if (map.isStyleLoaded()) this.set(saved, false); else map.once("load", () => this.set(saved, false));
    return this.el;
  }

  onRemove() { this.leaveGround(); window.removeEventListener("keydown", this.onKey); this.map.off("style.load", this.onStyle); this.map.off("pitch", this.onPitch); this.map.off("resize", this.onPitch); this.el.remove(); this.tilt.remove(); this.hint.remove(); }

  /** The View Angle slider: tilt the map, or in Ground View tilt the look. */
  setTilt(v) {
    if (this.ground) { this.ground.pitch = Math.min(LOOK.maxPitch, Math.max(LOOK.minPitch, v)); this.look(); }
    else this.map.jumpTo({ pitch: v });
    this.renderTilt();
  }

  renderTilt() {
    const t = this.tilt;
    t.hidden = !this.on;
    if (!this.on) return;
    this.placeTilt();
    const [min, max] = this.ground ? [LOOK.minPitch, LOOK.maxPitch] : [0, MAX_TILT_3D];
    t.min = String(min); t.max = String(max);
    const v = Math.round(this.ground ? this.ground.pitch : this.map.getPitch());
    if (document.activeElement !== t || +t.value !== v) t.value = String(v);
    const below = 90 - v;
    t.title = `View Angle: ${below > 0 ? `${below}° below the horizon` : below < 0 ? `${-below}° above the horizon` : "level with the horizon"}`;
  }

  /** Line the slider up with the button column: top of the first button group (zoom) to the bottom of this one. */
  placeTilt() {
    const box = this.map.getContainer().getBoundingClientRect();
    const first = this.group.parentElement?.querySelector(".maplibregl-ctrl-group") || this.group;
    const top = first.getBoundingClientRect(), mine = this.group.getBoundingClientRect();
    if (!mine.height) return;     // not laid out yet
    Object.assign(this.tilt.style, { left: `${mine.right - box.left + 6}px`, top: `${top.top - box.top}px`, height: `${mine.bottom - top.top}px` });
  }

  /* ---------- Ground View: stand 6 ft above the ground at a tapped point and look around ---------- */

  get busy() { return !!(this.picking || this.ground); }

  startPick() {
    this.picking = true;
    this.map.getCanvas().style.cursor = "crosshair";
    this.showHint("Ground View: tap the map where you want to stand. Esc cancels.");
    this.renderEye();
  }

  /** A map tap: used (true) while choosing where to stand, and swallowed while standing. */
  onClick(e) {
    if (this.ground) return true;
    if (!this.picking) return false;
    this.picking = false;
    this.map.getCanvas().style.cursor = "";
    this.stand(e.lngLat);
    return true;
  }

  async stand(lngLat) {
    const m = this.map;
    this.showHint("Ground View: reading the ground height…");
    const h = await groundHeight(this.src, lngLat.lng, lngLat.lat);
    if (!Number.isFinite(h)) { this.showHint("No elevation data there. Press Ground View and tap another place."); this.renderEye(); return; }
    this.before = { center: m.getCenter(), zoom: m.getZoom(), bearing: m.getBearing(), pitch: m.getPitch(), maxPitch: m.getMaxPitch(), clamped: m.getCenterClampedToGround() };
    this.ground = { at: { lng: lngLat.lng, lat: lngLat.lat }, h, bearing: m.getBearing(), pitch: LOOK.start };
    for (const k of ["dragPan", "dragRotate", "scrollZoom", "boxZoom", "doubleClickZoom", "touchZoomRotate", "touchPitch", "keyboard"]) m[k]?.disable();
    m.setMaxPitch(LOOK.maxPitch);
    m.setCenterClampedToGround(false);
    m.setSourceTileLodParams?.(...LOD_GROUND);
    this.drag = (e) => this.onPointer(e);
    for (const t of ["pointerdown", "pointermove", "pointerup", "pointercancel"]) m.getCanvas().addEventListener(t, this.drag);
    this.look();
    this.openPoints();
    this.showHint("Ground View, 6 ft above the ground. Drag or use the arrow keys to look around. Esc or the button leaves.");
    this.renderEye();
  }

  /** Put the camera at the eye and point it along the current bearing and pitch. */
  look() {
    const g = this.ground, alt = g.h * this.exaggeration + EYE_HEIGHT;
    this.map.jumpTo(this.map.calculateCameraOptionsFromCameraLngLatAltRotation([g.at.lng, g.at.lat], alt, g.bearing, g.pitch));
  }

  /** Show the point labels the far zoom would hide; closePoints() gives the limits back. */
  openPoints() {
    const m = this.map;
    this.closePoints();
    // Every limited point layer, not just those above the zoom now: looking up lowers the zoom further.
    this.opened = pointLayersToOpen(m.getStyle()?.layers, 0);
    for (const [id, [, max]] of Object.entries(this.opened)) m.setLayerZoomRange(id, 0, max);
  }

  closePoints() {
    const m = this.map;
    for (const [id, [min, max]] of Object.entries(this.opened || {})) if (m.getLayer(id)) m.setLayerZoomRange(id, min, max);
    this.opened = null;
  }

  onPointer(e) {
    if (e.type === "pointerdown") { this.dragFrom = { x: e.clientX, y: e.clientY }; e.target.setPointerCapture?.(e.pointerId); return; }
    if (!this.dragFrom) return;
    if (e.type !== "pointermove") { this.dragFrom = null; return; }
    Object.assign(this.ground, lookAfterDrag(this.ground.bearing, this.ground.pitch, e.clientX - this.dragFrom.x, e.clientY - this.dragFrom.y));
    this.dragFrom = { x: e.clientX, y: e.clientY };
    this.look();
  }

  key(e) {
    if (!this.busy || e.target.closest?.("input, textarea, select")) return;
    if (e.key === "Escape") { this.leaveGround(); e.preventDefault(); return; }
    if (!this.ground) return;
    const step = { ArrowLeft: [-30, 0], ArrowRight: [30, 0], ArrowUp: [0, -15], ArrowDown: [0, 15] }[e.key];
    if (!step) return;
    Object.assign(this.ground, lookAfterDrag(this.ground.bearing, this.ground.pitch, step[0], step[1]));
    this.look();
    e.preventDefault();
  }

  leaveGround() {
    const m = this.map;
    if (this.picking) { this.picking = false; m.getCanvas().style.cursor = ""; }
    if (this.ground) {
      for (const t of ["pointerdown", "pointermove", "pointerup", "pointercancel"]) m.getCanvas().removeEventListener(t, this.drag);
      for (const k of ["dragPan", "dragRotate", "scrollZoom", "boxZoom", "doubleClickZoom", "touchZoomRotate", "touchPitch", "keyboard"]) m[k]?.enable();
      const b = this.before;
      this.closePoints();
      m.setSourceTileLodParams?.(...LOD_DEFAULT);
      m.setCenterClampedToGround(b.clamped);
      m.jumpTo({ center: b.center, zoom: b.zoom, bearing: b.bearing, pitch: Math.min(b.pitch, b.maxPitch) });
      m.setMaxPitch(b.maxPitch);
      this.ground = null;
    }
    this.showHint("");
    this.renderEye();
  }

  showHint(text) { this.hint.textContent = text; this.hint.hidden = !text; }

  renderEye() {
    this.eye.hidden = !this.on;
    const active = this.busy;
    this.eye.classList.toggle("active", active);
    this.eye.title = this.ground ? "Ground View: on. Press to go back to the map" : this.picking ? "Ground View: tap the map where you want to stand" : "Ground View: stand 6 ft above the ground and look around";
    this.eye.setAttribute("aria-label", this.eye.title);
    this.eye.setAttribute("aria-pressed", String(active));
    this.renderTilt();
  }

  get exaggeration() { return this.parts.terrain.exaggeration; }

  /** Layers > 3D Terrain > Exaggeration: applied at once while 3D is on, and kept in this browser. */
  setExaggeration(v, keep = true) {
    this.parts.terrain = { ...this.parts.terrain, exaggeration: clampExaggeration(v) };
    if (keep) try { localStorage.setItem(EX_KEY, String(this.parts.terrain.exaggeration)); } catch { /* until the page is closed */ }
    if (this.on) this.map.setTerrain(this.parts.terrain);
    if (this.ground) this.look();     // the eye stays 6 ft above the drawn ground
  }

  apply() {
    const m = this.map;
    if (!m.getSource(DEM_SOURCE)) m.addSource(DEM_SOURCE, this.parts.source);
    m.setTerrain(this.parts.terrain);
    m.setSky(this.parts.sky);
  }

  set(on, move) {
    this.on = on;
    try { localStorage.setItem(KEY, on ? "on" : "off"); } catch { /* lasts until the page is closed */ }
    const m = this.map;
    if (on) {
      this.map.setMaxPitch(MAX_TILT_3D);
      this.apply();
      if (move && m.getPitch() < 10) m.easeTo({ pitch: TILT, duration: 600 });
    } else {
      this.leaveGround();
      m.setTerrain(null);
      m.setMaxPitch(this.flatMaxPitch);
      if (move) m.easeTo({ pitch: 0, bearing: 0, duration: 600 });
    }
    this.btn.classList.toggle("active", on);
    this.btn.title = on ? "3D Terrain: on. Press for a flat map" : "3D Terrain: press to raise the ground";
    this.btn.setAttribute("aria-label", this.btn.title);
    this.btn.setAttribute("aria-pressed", String(on));
    this.renderEye();
    this.renderTilt();
  }
}

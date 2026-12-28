// 3D Terrain: a map button under the zoom buttons that raises the ground from the elevation tiles (the same tiles the
// Terrain tab uses) and tilts the map. It works under every tab. The choice is kept in this browser. Off, the map is
// flat and straight down, as before. The printed sheets are always flat (they have their own map).

export const DEM_SOURCE = "fm-dem3d";
const KEY = "fieldmap.print.view3d";
const EXAGGERATION = 1.5;     // gentle country looks flat at 1x
const TILT = 60;

/** The parts of a map style that 3D adds: the DEM source, the terrain and the sky. */
export function terrainStyle(src, origin = "") {
  const abs = (u) => (u.startsWith("/") ? origin + u : u);
  return {
    source: { type: "raster-dem", tiles: src.tiles.map(abs), encoding: src.encoding, tileSize: 256,
      minzoom: src.minzoom, maxzoom: src.maxzoom, ...(src.bounds ? { bounds: src.bounds } : {}) },
    terrain: { source: DEM_SOURCE, exaggeration: EXAGGERATION },
    sky: { "sky-color": "#9cc3e6", "horizon-color": "#dfe9f1", "fog-color": "#dfe9f1", "sky-horizon-blend": 0.6,
      "horizon-fog-blend": 0.6, "fog-ground-blend": 0.85, "atmosphere-blend": 0 },
  };
}

/** The map button. `src` is the elevation source (terrain/client.js findElevation). */
export class View3dControl {
  constructor(src) { this.src = src; }

  onAdd(map) {
    this.map = map;
    this.parts = terrainStyle(this.src, location.origin);
    this.el = document.createElement("div");
    this.el.className = "maplibregl-ctrl maplibregl-ctrl-group";
    this.btn = document.createElement("button");
    this.btn.type = "button";
    this.btn.className = "fm-3d-button";
    this.btn.textContent = "3D";
    this.btn.onclick = () => this.set(!this.on, true);
    this.el.append(this.btn);
    let saved = false;
    try { saved = localStorage.getItem(KEY) === "on"; } catch { /* no storage: flat */ }
    // A style change (another base map) drops the terrain: put it back.
    this.onStyle = () => { if (this.on) this.apply(); };
    map.on("style.load", this.onStyle);
    if (map.isStyleLoaded()) this.set(saved, false); else map.once("load", () => this.set(saved, false));
    return this.el;
  }

  onRemove() { this.map.off("style.load", this.onStyle); this.el.remove(); }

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
      this.apply();
      if (move && m.getPitch() < 10) m.easeTo({ pitch: TILT, duration: 600 });
    } else {
      m.setTerrain(null);
      if (move) m.easeTo({ pitch: 0, bearing: 0, duration: 600 });
    }
    this.btn.classList.toggle("active", on);
    this.btn.title = on ? "3D Terrain: on. Press for a flat map" : "3D Terrain: press to raise the ground";
    this.btn.setAttribute("aria-label", this.btn.title);
    this.btn.setAttribute("aria-pressed", String(on));
  }
}

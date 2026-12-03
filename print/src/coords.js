import { toUTM, bandFor, toMGRS } from "./utm.js";

// Coordinate Format: how the map on screen writes a position, as in the app (Menu > Settings >
// Coordinate Format). The choice is kept in this browser. The printed sheets always use MGRS.

export const FORMATS = [["mgrs", "MGRS"], ["utm", "UTM"], ["dd", "Decimal Degrees (DD)"], ["dms", "Degrees Minutes Seconds (DMS)"]];
const KEY = "fieldmap.print.coordFormat";

let format = "mgrs";
try { const saved = localStorage.getItem(KEY); if (FORMATS.some(([k]) => k === saved)) format = saved; } catch { /* no storage: MGRS */ }

export const coordFormat = () => format;
export function setCoordFormat(key) {
  if (!FORMATS.some(([k]) => k === key)) return;
  format = key;
  try { localStorage.setItem(KEY, key); } catch { /* the choice lasts until the page is closed */ }
}

/** 39°14'14.1"N: rounded once, so that 59.95" becomes the next minute and not 60.0". */
function dms(value, plus, minus, brief) {
  const steps = brief ? 3600 : 36000;
  const total = Math.round(Math.abs(value) * steps);
  const degrees = Math.floor(total / steps), minutes = Math.floor((total % steps) / (steps / 60)), rest = total % (steps / 60);
  const seconds = brief ? String(rest).padStart(2, "0") : (rest / 10).toFixed(1).padStart(4, "0");
  return `${degrees}°${String(minutes).padStart(2, "0")}'${seconds}"${value < 0 ? minus : plus}`;
}

const decimal = (lat, lng) => `${lat.toFixed(5)}, ${lng.toFixed(5)}`;
/** MGRS and UTM have no grid near the poles, and nothing past ±180° of longitude. */
const hasGrid = (lat, lng) => lat >= -80 && lat < 84 && Math.abs(lng) <= 180;

/** A position in the chosen format (or `key`). `brief` is for lists: MGRS to 10 m and whole seconds. */
export function coordText(lat, lng, brief = false, key = format) {
  if (key === "mgrs") return hasGrid(lat, lng) ? toMGRS(lat, lng, brief ? 4 : 5) : decimal(lat, lng);
  if (key === "utm") {
    if (!hasGrid(lat, lng)) return decimal(lat, lng);
    const u = toUTM(lat, lng);
    return `${u.zone}${bandFor(lat)} ${Math.floor(u.easting)}E ${Math.floor(u.northing)}N`;
  }
  if (key === "dms") return `${dms(lat, "N", "S", brief)} ${dms(lng, "E", "W", brief)}`;
  return decimal(lat, lng);
}

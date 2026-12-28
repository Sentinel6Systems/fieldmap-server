import { toUTM, bandFor, toMGRS, fromUTM } from "./utm.js";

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

/* ---------- typed positions ---------- */

const BANDS = "CDEFGHJKLMNPQRSTUVWX";
const inRange = (lat, lng) => Number.isFinite(lat) && Number.isFinite(lng) && Math.abs(lat) <= 90 && Math.abs(lng) <= 180;

/** MGRS ("6V UP 66069 01089", "6VUP6606901089", 1 to 5 digits each) to {lat, lng}, or null. The position is the
 *  middle of the square the digits name, so it reads back as the same reference. */
function parseMGRS(text) {
  const m = text.replace(/\s+/g, "").toUpperCase().match(/^(\d{1,2})([C-HJ-NP-X])([A-HJ-NP-Z])([A-HJ-NP-V])(\d*)$/);
  if (!m || m[5].length % 2 || m[5].length > 10) return null;
  const zone = +m[1], band = m[2], digits = m[5].length / 2;
  if (zone < 1 || zone > 60) return null;
  const col = ["ABCDEFGH", "JKLMNPQR", "STUVWXYZ"][(zone - 1) % 3].indexOf(m[3]);
  const row = (zone % 2 === 1 ? "ABCDEFGHJKLMNPQRSTUV" : "FGHJKLMNPQRSTUVABCDE").indexOf(m[4]);
  if (col < 0 || row < 0) return null;
  const scale = 10 ** (5 - digits);
  const easting = (col + 1) * 100000 + (digits ? +m[5].slice(0, digits) * scale : 0) + scale / 2;
  const north100 = row * 100000 + (digits ? +m[5].slice(digits) * scale : 0) + scale / 2;
  const hemisphere = band >= "N" ? "N" : "S";
  const south = -80 + BANDS.indexOf(band) * 8, north = band === "X" ? 84 : south + 8;
  // The letters repeat every 2000 km of northing: take the cycle that lands in the latitude band.
  for (let k = 0; k < 5; k++) {
    const p = fromUTM(zone, hemisphere, easting, north100 + k * 2000000);
    if (p.lat >= south - 0.5 && p.lat < north + 0.5) return inRange(p.lat, p.lon) ? { lat: p.lat, lng: p.lon } : null;
  }
  return null;
}

/** UTM ("6V 366069E 6801089N", "6V 366069 6801089", "6N 366069 6801089") to {lat, lng}, or null. */
function parseUTM(text) {
  const m = text.toUpperCase().match(/^(\d{1,2})\s*([C-HJ-NP-X])\s+(\d{5,6}(?:\.\d+)?)\s*M?\s*E?[\s,]+(\d{1,7}(?:\.\d+)?)\s*M?\s*N?$/);
  if (!m || +m[1] < 1 || +m[1] > 60) return null;
  const p = fromUTM(+m[1], m[2] >= "N" ? "N" : "S", +m[3], +m[4]);
  return inRange(p.lat, p.lon) ? { lat: p.lat, lng: p.lon } : null;
}

/** One angle: degrees, or degrees and minutes, or degrees, minutes and seconds, with a sign or a letter. */
const ANGLE = /([NSEW])?\s*(-?\d+(?:\.\d+)?)\s*(?:°|º|d|deg|\s)?\s*(?:(\d+(?:\.\d+)?)\s*(?:'|′|’|m|min|\s)?\s*(?:(\d+(?:\.\d+)?)\s*(?:"|″|”|''|s|sec)?)?)?\s*([NSEW])?/y;

/** Latitude and longitude, in decimal degrees or degrees, minutes and seconds, to {lat, lng}, or null. */
function parseLatLng(text) {
  const t = text.toUpperCase().replace(/,/g, " ").replace(/\s+/g, " ").trim();
  // Two plain numbers: latitude, then longitude.
  const plain = t.match(/^(-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)$/);
  if (plain) return inRange(+plain[1], +plain[2]) ? { lat: +plain[1], lng: +plain[2] } : null;
  const parts = [];
  ANGLE.lastIndex = 0;
  while (ANGLE.lastIndex < t.length && parts.length < 3) {
    const at = ANGLE.lastIndex, m = ANGLE.exec(t);
    if (!m || ANGLE.lastIndex === at) return null;
    // "N45 00.54 E10 04.83": a letter after an angle that already has one belongs to the next angle.
    if (m[1] && m[5]) ANGLE.lastIndex = m.index + m[0].length - 1;
    const [deg, min, sec] = [m[2], m[3], m[4]];
    if (min !== undefined && deg.includes(".")) return null;     // minutes only after whole degrees
    if (sec !== undefined && min.includes(".")) return null;     // seconds only after whole minutes
    if ((min !== undefined && +min >= 60) || (sec !== undefined && +sec >= 60)) return null;
    const value = Math.abs(+deg) + (min ? +min / 60 : 0) + (sec ? +sec / 3600 : 0);
    const letter = m[1] || (m[1] ? "" : m[5]) || "";
    if (letter && deg.startsWith("-")) return null;
    parts.push({ value: deg.startsWith("-") || letter === "S" || letter === "W" ? -value : value, letter });
    while (t[ANGLE.lastIndex] === " ") ANGLE.lastIndex++;
  }
  if (parts.length !== 2 || ANGLE.lastIndex < t.length) return null;
  let [a, b] = parts;
  const isLng = (p) => p.letter === "E" || p.letter === "W", isLat = (p) => p.letter === "N" || p.letter === "S";
  if ((isLat(a) && isLat(b)) || (isLng(a) && isLng(b))) return null;
  if (isLng(a) || isLat(b)) [a, b] = [b, a];             // "149°W 61°N": longitude written first
  return inRange(a.value, b.value) ? { lat: a.value, lng: b.value } : null;
}

/**
 * A position typed by hand, in any of the formats the map writes: MGRS, UTM, decimal degrees or degrees, minutes and
 * seconds (with signs or N/S/E/W). Returns {lat, lng}, or null when the text is not a position.
 */
export function parsePosition(text) {
  const t = String(text || "").trim();
  if (!t) return null;
  return parseMGRS(t) || parseUTM(t) || parseLatLng(t);
}

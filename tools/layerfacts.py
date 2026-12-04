#!/usr/bin/env python3
"""What level of detail an installed layer holds: read from the layer's own file, written when it is built.

The Map Builder (tools/admin-server.py) shows these facts under the "Installed:" line of each layer in
step 2, so that nobody has to ask "were these contour lines made from the 30 m or the 10 m data?". They
are read from the installed file itself, never from the current selection or from .env, so they stay true
after the options change, and for a file that was built on another machine and copied in.

    python3 tools/layerfacts.py stamp <file.mbtiles> <name>=<value> ...    (the build scripts)
    python3 tools/layerfacts.py show <layer> <file.mbtiles>                the sentences, one a line

New builds write `fieldmap:*` rows into the file's metadata (stamp): dem (copernicus | usgs | usgs1m),
units (m | ft), osm_date, language, world (yes | no). Files from before that are read for what they
already say: the attribution (USGS or Copernicus), the name ("Contours (ft)") and the tile fields
(elev_ft, elev_m) of the contour lines, the highest zoom, the bounds and centre, and (the base map) a
bounds that span the world, which only a merged World Overview has. What cannot be known from an old
file is left out: nothing is guessed. Anything wrong with a file (missing, no metadata, not a database)
gives no facts and never an error: the page must not break on a file copied in.
"""
import json
import math
import os
import re
import sqlite3
import sys
import urllib.parse

PREFIX = "fieldmap:"
LANGUAGES = {"en": "English", "zh": "Chinese", "hi": "Hindi", "es": "Spanish", "ar": "Arabic", "fr": "French",
             "bn": "Bengali", "pt": "Portuguese", "ru": "Russian", "id": "Indonesian"}
# Every fact a build may write (the names after "fieldmap:"), and what each may be.
ALLOWED = {"dem": ("copernicus", "usgs", "usgs1m"), "units": ("m", "ft"), "world": ("yes", "no")}
DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})")
DEM_WORDS = {
    "usgs": "Elevation data: 10 m USGS, with 30 m satellite data where USGS has none",
    "copernicus": "Elevation data: 30 m satellite",
    "usgs1m": "1 m USGS lidar",
}
INTERVALS = {"ft": "Interval 40 ft, index lines every 200 ft", "m": "Interval 20 m, index lines every 100 m"}


def read_metadata(path):
    """The metadata table of an MBTiles file as a dict, or None for a file that is not there, empty, not
    a database or has no such table. Opened read-only: nothing is created or changed."""
    try:
        if os.path.getsize(path) == 0:
            return None
        db = sqlite3.connect("file:" + urllib.parse.quote(os.path.abspath(path)) + "?mode=ro", uri=True, timeout=5)
        try:
            return {str(k): str(v) for k, v in db.execute("SELECT name, value FROM metadata") if k is not None}
        finally:
            db.close()
    except (OSError, sqlite3.Error, ValueError):
        return None


def number(value):
    try:
        n = int(float(value))
        return n if 0 <= n <= 30 else None
    except (TypeError, ValueError):
        return None


def dem_of(key, meta):
    """copernicus, usgs or usgs1m, from the file's own row, else from what its attribution or source names."""
    if key == "detail":
        return "usgs1m"           # the layer is defined by the 1 m USGS data
    value = meta.get(PREFIX + "dem")
    if value in ("copernicus", "usgs"):
        return value
    text = f"{meta.get(PREFIX + 'source', '')} {meta.get('attribution', '')}".lower()
    if "usgs" in text:
        return "usgs"
    if "copernicus" in text:
        return "copernicus"
    return None


def units_of(meta):
    """ft or m: from the file's own row, else the name ("Contours (ft)") or the tile fields (elev_ft, elev_m)."""
    value = meta.get(PREFIX + "units")
    if value in ALLOWED["units"]:
        return value
    m = re.search(r"\((ft|m)\)", meta.get("name", ""))
    if m:
        return m.group(1)
    try:
        fields = {f for layer in json.loads(meta.get("json", "{}")).get("vector_layers", []) for f in layer.get("fields", {})}
    except (ValueError, AttributeError, TypeError):
        fields = set()
    if "elev_ft" in fields and "elev_m" not in fields:
        return "ft"
    if "elev_m" in fields and "elev_ft" not in fields:
        return "m"
    return None


def bounds_of(meta):
    try:
        w, s, e, n = (float(v) for v in meta["bounds"].split(","))
        return w, s, e, n
    except (KeyError, ValueError):
        return None


def where_detail(meta):
    """About how large the 1 m area is and where its centre is, from the file's bounds."""
    b = bounds_of(meta)
    if not b:
        return None
    w, s, e, n = b
    lat = (s + n) / 2
    height = (n - s) * 111.32
    width = (e - w) * 111.32 * math.cos(math.radians(lat))
    if not (0 < width < 2000 and 0 < height < 2000):
        return None
    return f"About {round(width)} × {round(height)} km, centered at {abs(lat):.3f}° {'N' if lat >= 0 else 'S'}, " \
           f"{abs((w + e) / 2):.3f}° {'E' if (w + e) / 2 >= 0 else 'W'}"


def facts(key, meta):
    """The sentences for one layer ("basemap", "contours", "hillshade", "detail", "elevation"), from its
    metadata dict; [] for the others and for a file with nothing to say."""
    if not meta:
        return []
    out = []
    zoom = number(meta.get("maxzoom"))
    dem = dem_of(key, meta)
    if key == "contours":
        out += [DEM_WORDS[dem]] if dem in ("usgs", "copernicus") else []
        units = units_of(meta)
        out += [INTERVALS[units]] if units else []
    elif key == "hillshade":
        out += [DEM_WORDS[dem]] if dem in ("usgs", "copernicus") else []
    elif key == "detail":
        out.append(DEM_WORDS["usgs1m"])
        place = where_detail(meta)
        out += [place] if place else []
    elif key == "elevation":
        source = (meta.get(PREFIX + "source") or "").strip()
        out += [DEM_WORDS[dem]] if dem in ("usgs", "copernicus") else ([f"Source: {source}"] if source else [])
    elif key == "basemap":
        date = DATE.match(meta.get(PREFIX + "osm_date") or meta.get("planetiler:osm:osmosisreplicationtime") or "")
        out += [f"OpenStreetMap data from {date.group(1)}"] if date else []
        world = meta.get(PREFIX + "world")
        if world not in ALLOWED["world"]:
            b = bounds_of(meta)
            world = ("yes" if b[2] - b[0] >= 359 else "no") if b else None
        out += {"yes": ["World Overview included"], "no": ["No World Overview"]}.get(world, [])
        language = meta.get(PREFIX + "language")
        if language == "all" or language in LANGUAGES:
            out.append("Place names in " + ("all languages" if language == "all" else LANGUAGES[language]))
    else:
        return []
    if key in ("contours", "hillshade", "detail", "elevation") and zoom is not None:
        out.append(f"Highest zoom: {zoom}")
    return out


# Where each kind of data comes from, in words for the map's user (the map's Layers tab, "Map Data").
DEM_SOURCES = {
    "usgs": "USGS 3D Elevation Program (10 m), with Copernicus DEM (30 m satellite) where USGS has none",
    "copernicus": "Copernicus DEM, a 30 m satellite elevation model",
    "usgs1m": "USGS 3D Elevation Program, 1 m lidar (bare ground)",
}
WHAT = {
    "basemap": ("Base Map", "Roads, towns, rivers, borders and place names."),
    "contours": ("Contour Lines", "Elevation lines, as on a topographic map."),
    "hillshade": ("Hillshade", "Shading that makes hills and valleys easy to see."),
    "detail": ("Very High Resolution Area", "Very sharp hillshade for one small area."),
    "elevation": ("Elevation Data", "Elevation values for the terrain tools: viewshed and radio coverage."),
    "extras": ("Printed Map Details", "Power lines, fences, towers, springs and other landmarks."),
    "usdata": ("US Government Data", "Aircraft obstacles, official place names, survey marks and public land."),
    "routing": ("Routing Data", "Offline route planning on roads and trails in the Fieldmap app."),
}
ORDER = tuple(WHAT)
TAGS = re.compile(r"<[^>]*>")


def source_of(key, meta):
    """Where the layer's data comes from, as its file says (or the layer is defined by); None when unknown."""
    dem = dem_of(key, meta or {})
    if key in ("contours", "hillshade", "elevation"):
        if dem in ("usgs", "copernicus"):
            return ("Calculated from " if key != "elevation" else "") + DEM_SOURCES[dem]
        return ((meta or {}).get(PREFIX + "source") or "").strip() or None
    if key == "detail":
        return DEM_SOURCES["usgs1m"]
    if key in ("basemap", "extras"):
        return "OpenStreetMap contributors"
    if key == "usdata":
        text = TAGS.sub("", (meta or {}).get("attribution", "")).strip()
        return text or "US government data"
    if key == "routing":
        return "BRouter routing data (brouter.de), made from OpenStreetMap"
    return None


def built_of(meta):
    """The date a file says it was built, "2026-11-20", or None."""
    m = DATE.match((meta or {}).get(PREFIX + "built") or "")
    return m.group(1) if m else None


def box_of(key, meta):
    """[west, south, east, north] of the very high resolution area, to show it on the map; None otherwise."""
    b = bounds_of(meta or {}) if key == "detail" else None
    return [round(v, 5) for v in b] if b and b[0] < b[2] and b[1] < b[3] else None


_seen = {}


def describe(key, path):
    """facts() for the file at `path`, remembered while the file stays the same (the page asks often)."""
    try:
        st = os.stat(path)
        stamp = (st.st_mtime_ns, st.st_size)
    except OSError:
        return []
    cached = _seen.get((key, path))
    if cached and cached[0] == stamp:
        return cached[1]
    result = facts(key, read_metadata(path) or {})
    _seen[(key, path)] = (stamp, result)
    return result


def stamp(path, items):
    """Writes `fieldmap:<name>` rows into the file's metadata (a build calls this once its file is done).
    Only the names and values allowed above, osm_date (a date) and language (a code or "all")."""
    rows = {}
    for name, value in items.items():
        if name in ALLOWED:
            ok = value in ALLOWED[name]
        elif name == "osm_date":
            ok = bool(DATE.match(value))
        elif name == "language":
            ok = value == "all" or value in LANGUAGES
        else:
            ok = False
        if not ok:
            raise ValueError(f"not a fact a layer file can carry: {name}={value}")
        rows[PREFIX + name] = value
    # mode=rw: a file that is not there is not made (a plain connect would make an empty one).
    db = sqlite3.connect("file:" + urllib.parse.quote(os.path.abspath(path)) + "?mode=rw", uri=True, timeout=60)
    try:
        db.executemany("DELETE FROM metadata WHERE name = ?", [(k,) for k in rows])
        db.executemany("INSERT INTO metadata (name, value) VALUES (?, ?)", rows.items())
        db.commit()
    finally:
        db.close()


def main(argv):
    if len(argv) >= 4 and argv[1] == "stamp":
        try:
            stamp(argv[2], dict(item.split("=", 1) for item in argv[3:]))
        except (ValueError, sqlite3.Error, OSError) as e:
            # A build is not worth failing for a note about it.
            print(f"Note: the layer's details were not written into {os.path.basename(argv[2])}: {e}", file=sys.stderr)
        return 0
    if len(argv) == 4 and argv[1] == "show":
        print("\n".join(describe(argv[2], argv[3])))
        return 0
    sys.exit(__doc__)


if __name__ == "__main__":
    sys.exit(main(sys.argv))

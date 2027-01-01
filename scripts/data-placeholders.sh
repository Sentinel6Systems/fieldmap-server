#!/usr/bin/env bash
# Make sure every data file the tile server reads exists: the base map, contours and
# hillshade (so that a new install starts before the first build; the map is then blank),
# and the optional data/extras.mbtiles (build-extras.sh), data/usdata.mbtiles
# (build-usdata.sh), data/elevation.mbtiles (build-elevation.sh),
# data/hillshade-detail.mbtiles (build-detail.sh) and the aerial imagery,
# data/imagery.mbtiles (imagery.sh import).
# config.json lists them and the print styles read them, and TileServer GL stops at
# start-up when a listed file is missing. A missing one is written empty: its layers are
# then simply not drawn, and the print tool hides its Terrain section.
# Existing files are never touched.
#
# Usage: ./scripts/data-placeholders.sh
# The files are in data/, or in FIELDMAP_DATA (in .env, see scripts/install-nginx.sh).
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DATA="$(grep -E '^FIELDMAP_DATA=' "$REPO_DIR/.env" 2>/dev/null | tail -1 | cut -d= -f2- || true)"
DATA="${DATA%\"}"; DATA="${DATA#\"}"; DATA="${DATA%\'}"; DATA="${DATA#\'}"
DATA="${FIELDMAP_DATA:-${DATA:-$REPO_DIR/data}}"
# data/wmm: the magnetic model from tools/wmm-update.py. data/admin: the map builder's files.
# data/routing: the app's routing data (build-routing.sh; empty until then, and /routing/
# answers 404). All are mounted into the web container, which would otherwise make them as root.
# data/imagery/incoming: where a person copies an orthophoto for its import (imagery.sh).
mkdir -p "$DATA/wmm" "$DATA/admin" "$DATA/routing" "$DATA/imagery/incoming"

# Arguments: NAME BUILDER (pbf LAYER ... | raster FORMAT ENCODING [MINZOOM MAXZOOM])
placeholder() {
    local name="$1" builder="$2"
    local out="$DATA/$name.mbtiles"
    shift 2
    [ -s "$out" ] && return 0
    python3 - "$out" "$@" <<'PY'
import json, sqlite3, sys
out, kind, args = sys.argv[1], sys.argv[2], sys.argv[3:]
db = sqlite3.connect(out)
db.executescript("""
CREATE TABLE metadata (name TEXT, value TEXT);
CREATE TABLE tiles (zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB);
CREATE UNIQUE INDEX tile_index ON tiles (zoom_level, tile_column, tile_row);
""")
if kind == "pbf":
    vl = [{"id": i, "fields": {}, "minzoom": 9, "maxzoom": 14} for i in args]
    db.executemany("INSERT INTO metadata VALUES (?, ?)", [
        ("name", "empty placeholder"), ("format", "pbf"), ("minzoom", "9"), ("maxzoom", "14"),
        ("bounds", "-180,-85.05113,180,85.05113"), ("json", json.dumps({"vector_layers": vl}))])
else:
    db.executemany("INSERT INTO metadata VALUES (?, ?)", [
        ("name", "empty placeholder"), ("format", args[0]), ("encoding", args[1]), ("minzoom", (args[2:] or ["8"])[0]),
        ("maxzoom", (args[3:] or ["12"])[0]), ("bounds", "-180,-85.05113,180,85.05113")])
db.commit()
PY
    echo "Wrote an empty $out (run $builder for the real layers)."
}

placeholder basemap "build-region.sh, or the Map Builder page," pbf
placeholder contours build-contours.sh pbf contours_major contours_minor
placeholder hillshade build-hillshade.sh raster webp ""
placeholder extras build-extras.sh pbf power pipeline barrier tower landmark building_large exit runway
placeholder usdata build-usdata.sh pbf obstacle gnis survey_mark protected flood
placeholder elevation build-elevation.sh raster webp mapbox
placeholder hillshade-detail build-detail.sh raster webp ""
# The zooms of an imagery layer with no orthophotos (tools/imagery.py): the tile server reads them at its start.
placeholder imagery "imagery.sh import, or the Map Builder page," raster webp "" 10 21

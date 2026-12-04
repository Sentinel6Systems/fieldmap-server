#!/usr/bin/env bash
# Download several Geofabrik extracts and merge them into one OSM file.
# Each extract comes from the fastest of several mirrors (see OSM_MIRRORS in
# lib.sh) whose copy is at most OSM_MAX_AGE_DAYS (default 30) days old.
# Planetiler accepts only one OSM input file. Use this script when a region
# covers more than one Geofabrik area (for example, several US states).
#
# Usage:
#   ./scripts/merge-osm.sh <output-name> <geofabrik-path> [<geofabrik-path> ...]
#
# <geofabrik-path> is the path of the extract on download.geofabrik.de,
# without "-latest.osm.pbf". Examples:
#   north-america/us/new-jersey
#   europe/switzerland
#
# Output: data/sources/<output-name>.osm.pbf
# Downloads are kept in data/sources/extracts and used again for OSM_REFRESH_DAYS
# (default 30) days; after that they are downloaded anew. OSM_REFRESH=yes downloads
# them again now, however recent. When a new download fails, the copy on hand is used.

set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib.sh
source "$REPO_DIR/scripts/lib.sh"

if [ $# -lt 2 ]; then
    echo "Usage: $0 <output-name> <geofabrik-path> [<geofabrik-path> ...]" >&2
    exit 1
fi

reexec_in_tools "$@"

OUT_NAME="$1"
shift

EXTRACT_DIR="$DATA_DIR/sources/extracts"
OUT_FILE="$DATA_DIR/sources/$OUT_NAME.osm.pbf"
mkdir -p "$EXTRACT_DIR"

INPUTS=()
RANKED=""
for path in "$@"; do
    name="$(basename "$path")"
    dest="$EXTRACT_DIR/$name.osm.pbf"
    INPUTS+=("$dest")
    age=""
    if [ -f "$dest" ]; then
        age=$(( ( $(date +%s) - $(stat -c %Y "$dest") ) / 86400 ))
        days="$age day$([ "$age" -eq 1 ] || echo s)"
        if [ "${OSM_REFRESH:-no}" != yes ] && [ "$age" -lt "$OSM_REFRESH_DAYS" ]; then
            echo "cached: $name (downloaded $days ago)"
            continue
        fi
        if [ "${OSM_REFRESH:-no}" = yes ]; then
            echo "newer data asked for: $name (the copy on hand was downloaded $days ago)"
        else
            echo "out of date: $name (downloaded $days ago; limit $OSM_REFRESH_DAYS days)"
        fi
    fi
    # Test the mirrors once, on the first extract that needs downloading.
    if [ -z "$RANKED" ]; then
        rank_osm_mirrors "$path"
        RANKED=1
    fi
    if ! download_osm_extract "$path" "$dest"; then
        [ -n "$age" ] || exit 1
        echo "Warning: no newer copy of $name could be downloaded; using the one from $days ago."
    fi
done

# Disk estimate: the merged copy plus Planetiler's work files and output
# come to roughly ten times the size of the extracts.
EXTRACT_GB="$(du -cBG "${INPUTS[@]}" | tail -1 | tr -dc '0-9')"
NEED_GB="$(python3 -c "print(max(6, int($EXTRACT_GB * 10 + 4)))")"
require_free_space "$DATA_DIR" "$NEED_GB" "merging and processing $EXTRACT_GB GB of map extracts"

if [ ${#INPUTS[@]} -eq 1 ]; then
    echo "One extract only: copy it to the output file."
    cp "${INPUTS[0]}" "$OUT_FILE"
else
    echo "merge: ${#INPUTS[@]} extracts"
    osmium merge --overwrite -o "$OUT_FILE" "${INPUTS[@]}"
fi

# The date of the oldest extract (when it was downloaded), for the base map's "Installed:" line.
date -u -d "@$(stat -c %Y "${INPUTS[@]}" | sort -n | head -1)" +%F > "${OUT_FILE%.osm.pbf}.osm.date" 2>/dev/null || true

echo "Data bounding box (this reads the whole file, allow a minute):"
osmium fileinfo -e -g data.bbox "$OUT_FILE" || true
echo "Done. Output: $OUT_FILE"

#!/usr/bin/env bash
# Aerial imagery: orthophotos (GeoTIFF, as WebODM makes them from a drone flight) imported one by
# one into a single imagery layer, data/imagery.mbtiles, that grows with each import.
#
# Usage:
#   ./scripts/imagery.sh import <orthophoto.tif> [--name "NAME"] [--date YYYY-MM-DD] [--keep]
#   ./scripts/imagery.sh list
#   ./scripts/imagery.sh remove <id>
#   ./scripts/imagery.sh rename <id> "NAME"
#   ./scripts/imagery.sh date <id> <YYYY-MM-DD>
#   ./scripts/imagery.sh rebuild
#
# import: the file's area is added to the layer. Where two orthophotos overlap, the one with the
#   newer flight date shows (the file's own date, or --date). The file is copied to
#   data/imagery/incoming/ first, when it is not there already; that copy is deleted after the
#   import (with --keep it stays). Your own file is never changed. A name without a folder is the
#   file of that name in data/imagery/incoming/ when there is one (write ./NAME for a file here).
#   A file is not copied over one of the same name that waits there.
# list: the orthophotos in the layer with their ids, and the files that wait in incoming/.
# remove: takes one orthophoto out of the layer; an older one under it shows again.
# date: changes the flight date, and so which orthophoto shows where two overlap.
# rebuild: makes the layer again from the orthophotos' own tiles (a repair; not needed normally).
#
# IMAGERY_MAX_ZOOM (21) is the deepest zoom kept: at 21 a pixel is about 6 cm at 40° latitude, and
# each zoom less makes the files about 4 times smaller. IMAGERY_QUALITY (80) is the WebP quality.
# IMAGERY_BLEND_M (10) is the width in meters of the blend where two orthophotos overlap; 0 gives
# a hard edge. All in .env or the environment. See tools/imagery.py for how the layer is kept.
#
# Storage, as the Map Builder counts it: an import needs 3 times the file's size and 200 MB (the
# copy to incoming/: the file's size more), besides BUILD_RESERVE_GB, which stays free.
#
# The tile server reads the layer's area and zooms at its start only: after import, remove, date
# and rebuild it must be restarted, and this script says so. The Map Builder restarts it itself
# and sets IMAGERY_NO_HINT=1.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib.sh
source "$REPO_DIR/scripts/lib.sh"

usage() { sed -n '5,11p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 1; }
[ $# -ge 1 ] || usage
case "$1" in
    import) [ $# -ge 2 ] || usage ;;
    list|rebuild) [ $# -eq 1 ] || usage ;;
    remove) [ $# -eq 2 ] || usage ;;
    rename|date) [ $# -eq 3 ] || usage ;;
    *) usage ;;
esac

if [ -z "${IN_TOOLS:-}" ]; then
    ARGS=("$@")
    if [ "$1" = import ]; then
        INCOMING="$DATA_DIR/imagery/incoming"
        mkdir -p "$INCOMING"
        FILE="$2"
        # A bare name is a file in incoming/ when one is there; anything else is copied there under its own name.
        if [ "$FILE" = "$(basename "$FILE")" ] && [ -f "$INCOMING/$FILE" ]; then
            FILE="$INCOMING/$FILE"
        fi
        [ -f "$FILE" ] || { echo "Error: there is no file $2." >&2; exit 1; }
        NAME="$(basename "$FILE")"
        if [ "$(cd "$(dirname "$FILE")" && pwd -P)" != "$(cd "$INCOMING" && pwd -P)" ]; then
            # Never over a file that waits there, or an upload in progress (<name>.part). Also a name
            # that differs in its capitals only: on some drives that is the same file.
            for other in "$INCOMING"/* "$INCOMING"/.[!.]*; do
                [ -e "$other" ] || continue
                other="$(basename "$other")"
                if [ "${other,,}" = "${NAME,,}" ] || [ "${other,,}" = "${NAME,,}.part" ]; then
                    echo "Error: the import folder already has a file with this name ($other)." >&2
                    echo "It waits for its import, or its upload is in progress. Import it by its name" >&2
                    echo "(./scripts/imagery.sh import ${other%.part}), or delete it: $INCOMING/$other" >&2
                    exit 1
                fi
            done
            # The copy, then the import as tools/imagery.py counts it: 3 times the file and 200 MB, besides the reserve.
            SIZE="$(stat -c %s "$FILE")"
            FREE="$(df -B1 --output=avail "$DATA_DIR" | tail -1 | tr -dc '0-9')"
            if [ "$(( FREE - ${BUILD_RESERVE_GB:-0} * 1024 * 1024 * 1024 ))" -lt "$(( SIZE * 4 + 200 * 1024 * 1024 ))" ]; then
                KEPT=""
                [ "${BUILD_RESERVE_GB:-0}" -gt 0 ] && KEPT=", and $BUILD_RESERVE_GB GB must stay free for the system"
                awk -v need="$(( SIZE * 4 + 200 * 1024 * 1024 ))" -v free="$FREE" -v kept="$KEPT" -v name="$NAME" 'BEGIN {
                    printf "Error: Not enough free storage. The copy of %s and its import need about %.1f GB%s, but only %.1f GB is free.\n",
                        name, need / 1073741824, kept, free / 1073741824 }' >&2
                exit 1
            fi
            echo "Copying $NAME to the server's import folder..."
            # Under a name that is neither an orthophoto's nor an upload's, until it is complete.
            COPY="$INCOMING/.$NAME.copy"
            trap 'rm -f -- "$COPY"' EXIT
            cp -f -- "$FILE" "$COPY"
            mv -n -- "$COPY" "$INCOMING/$NAME"
            if [ -e "$COPY" ]; then
                echo "Error: a file with this name ($NAME) came into the import folder during the copy. Nothing was imported." >&2
                exit 1
            fi
            trap - EXIT
        fi
        # With its folder, as the container sees it (the data folder is /work/data inside): a bare name
        # could be a file of that name in another folder.
        ARGS[1]="/work/data/imagery/incoming/$NAME"
    fi
    # The orthophoto is a file from outside: the container that reads it has no network.
    DOCKER_ARGS=()
    skip=""
    for a in "${BUILD_DOCKER_ARGS[@]}"; do
        if [ -n "$skip" ]; then skip=""; continue; fi
        if [ "$a" = --network ]; then skip=1; continue; fi
        DOCKER_ARGS+=("$a")
    done
    BUILD_DOCKER_ARGS=("${DOCKER_ARGS[@]}" --network none
        -e "IMAGERY_MAX_ZOOM=$(build_setting IMAGERY_MAX_ZOOM 21)" -e "IMAGERY_QUALITY=$(build_setting IMAGERY_QUALITY 80)"
        -e "IMAGERY_BLEND_M=$(build_setting IMAGERY_BLEND_M 10)" -e "BUILD_RESERVE_GB=$BUILD_RESERVE_GB")
    # In a subshell: reexec_in_tools ends the shell it runs in, and a line comes after it here.
    ( reexec_in_tools "${ARGS[@]}" )
    case "$1" in
        import|remove|date|rebuild)
            [ -n "${IMAGERY_NO_HINT:-}" ] || echo "Restart the tile server to show the change: docker restart tileserver" ;;
    esac
    exit 0
fi

exec python3 "$REPO_DIR/tools/imagery.py" "$@"

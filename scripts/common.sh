# fieldmap-server: the small helpers the installers and the service scripts share. Sourced (not
# run) by install.sh, install-nginx.sh, remote.sh, app.sh, firewall.sh and pause-setup.sh:
#   . "$REPO_DIR/scripts/common.sh"
# Only functions, one folder name and one setting: sourcing it does nothing else (no lock, no cd; lib.sh,
# which the map builds source, takes the build lock).
#
# The setting is LC_ALL=C. What an installer compares between runs (the sums of what goes into each
# part, below) must come out the same however it was started: by hand in a shell with a locale such as
# en_US.UTF-8, or by Software Update (fieldmap-update.service, which has a fixed environment). The order
# of file names (sort, ls, a glob such as styles/*.json) depends on the locale: in en_US.UTF-8
# package.json comes before package-lock.json, in C after it. Without this, a run started the other way
# saw "changed" in every sum with such names, and rebuilt the map and restarted the tile server.
# shellcheck shell=bash

# This clone, wherever the script that sources this file was started from.
FIELDMAP_REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export LC_ALL=C
# The last run's sums of what goes into each part, to tell whether it changed since.
STATE=/var/lib/fieldmap-server

die() { echo "Error: $*" >&2; exit 1; }

# From .env, as Docker Compose and admin.sh read it: the default when it is not there, or empty.
# Arguments: NAME DEFAULT
setting() {
    local value=""
    if [ -f "$FIELDMAP_REPO/.env" ]; then
        value="$(grep -E "^$1=" "$FIELDMAP_REPO/.env" | tail -1 | cut -d= -f2- || true)"
        value="${value%\"}"; value="${value#\"}"; value="${value%\'}"; value="${value#\'}"
    fi
    echo "${value:-$2}"
}

# What this run changed, for the installers' summary at the end (FIELDMAP_CHANGES: a file they read).
changed() {
    echo "Changed: $1"
    if [ -n "${FIELDMAP_CHANGES:-}" ]; then echo "$1" >> "$FIELDMAP_CHANGES"; fi
}

# A sum of what is in these files and folders (missing ones count as empty).
sum_of() { { { find "$@" -type f -print0 2>/dev/null || true; } | LC_ALL=C sort -z | xargs -0r sha256sum; } | sha256sum | cut -c1-64; }
# What TileServer GL reads only when it starts: its config, the Maps page, the styles, the sprites and the
# list of data files (with their sizes and dates). Argument: the folder with the .mbtiles files, as the
# installer names it (data, or the data folder's full path). Run from this clone, in the C locale (above).
tileserver_sum() {
    ( cd "$FIELDMAP_REPO" && { cat config.json ui/maps.tmpl styles/*.json sprites/*.json; ls -l --time-style=+%s "$1"/*.mbtiles; } | sha256sum | cut -c1-64 )
}
# The last run's sum of a part, and keeping this run's (as root: with sudo when SUDO says so).
stamp() { ${SUDO:-} cat "$STATE/$1" 2>/dev/null || true; }
stamp_save() { ${SUDO:-} mkdir -p "$STATE" && echo "$2" | ${SUDO:-} tee "$STATE/$1" >/dev/null; }

# A command as this user (with sudo unless it is the one running), or as OWNER.
as_user() { local user="$1"; shift; if [ "$(id -un)" = "$user" ]; then "$@"; else sudo -u "$user" "$@"; fi; }
as_owner() { as_user "$OWNER" "$@"; }

# The installers' last check. Arguments: address, the answers that are right, what it is. The
# script defines code() (the HTTP status of an address) and FAILED=().
check() {
    local got; got="$(code "$1")"
    if [[ " $2 " == *" $got "* ]]; then echo "  ok    $got  $1  ($3)"
    else echo "  FAIL  $got  $1  ($3; expected $2)" >&2; FAILED+=("$1"); fi
}

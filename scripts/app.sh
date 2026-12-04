#!/usr/bin/env bash
# The Fieldmap Android app, kept on the box: devices on its network download it from the Devices
# page and install it from there, without an app store. install.sh and install-nginx.sh run "fetch", and
# "schedule", which has the server look for a newer release once a day (fieldmap-app-check.timer, "check").
#
# Usage:
#   ./scripts/app.sh fetch                     the newest published release, from GitHub, when it is newer
#   ./scripts/app.sh check                     the same as the daily timer runs it: offline is no error
#   ./scripts/app.sh schedule [remove]         install (or remove) the daily timer; with APP_FETCH=off, remove it
#   ./scripts/app.sh add <file.apk> [version]  a file of your own instead (fetch then leaves it alone)
#   ./scripts/app.sh status                    which app the box offers
#   ./scripts/app.sh remove                    offer none
#
# Settings, in .env, both optional:
#   APP_FETCH=off      never download the app, also not once a day (add one by hand, or offer none)
#   APP_REPO           <owner>/<repo> on GitHub whose latest release carries the app
set -euo pipefail
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
. "$REPO_DIR/scripts/common.sh"   # die, setting, changed, sum_of, stamp, stamp_save, as_user, as_owner, check

# The files belong to the user the services run as (FIELDMAP_USER, which install-nginx.sh may set),
# or to the owner of this folder, whoever runs the script. They are in data/app, or in app/ of
# FIELDMAP_DATA.
OWNER="$(setting FIELDMAP_USER "$(stat -c %U "$REPO_DIR")")"
APP_DIR="$(setting FIELDMAP_DATA "$REPO_DIR/data")/app"
tool() { as_owner env APP_DIR="$APP_DIR" APP_REPO="$(setting APP_REPO "")" APP_FETCH="$(setting APP_FETCH on)" python3 "$REPO_DIR/tools/app-file.py" "$@"; }
SUDO=""; [ "$(id -u)" -eq 0 ] || SUDO=sudo
UNITS=(fieldmap-app-check.service fieldmap-app-check.timer)
UNIT_DIR="${FIELDMAP_UNIT_DIR:-/etc/systemd/system}"      # the tests put another here

case "${1:-}" in
fetch)
    if [ "$(setting APP_FETCH on)" = off ]; then tool auto; echo "The app is not downloaded (APP_FETCH=off)."; exit 0; fi
    tool fetch
    ;;
check)
    # What the daily timer runs: always ends well, says in a line what happened (the journal keeps it).
    tool check
    ;;
schedule)
    # The daily check, as a systemd timer (a unit file in /etc/systemd/system: run as root, or with sudo).
    want=install
    [ "${2:-}" = remove ] && want=remove
    [ "$(setting APP_FETCH on)" = off ] && want=remove
    if ! command -v systemctl >/dev/null || [ ! -d /run/systemd/system ]; then
        echo "The daily check for a newer app is left out: this machine has no systemd (run ./scripts/app.sh fetch to look now)."
        tool auto
        exit 0
    fi
    if [ "$want" = remove ]; then
        had=no
        for u in "${UNITS[@]}"; do [ -e "$UNIT_DIR/$u" ] && had=yes; done
        if [ "$had" = yes ]; then
            $SUDO systemctl disable -q --now fieldmap-app-check.timer 2>/dev/null || true
            for u in "${UNITS[@]}"; do $SUDO rm -f "$UNIT_DIR/$u"; done
            $SUDO systemctl daemon-reload
            changed "the daily check for a newer app removed"
        fi
        tool auto
        exit 0
    fi
    # The folder the check writes in must be there (the unit may write nowhere else).
    as_owner mkdir -p "$APP_DIR"
    reload=no
    for u in "${UNITS[@]}"; do
        new="$(sed -e "s|/opt/fieldmap-server/data|$(setting FIELDMAP_DATA "$REPO_DIR/data")|g" -e "s|/opt/fieldmap-server|$REPO_DIR|g" -e "s|^User=fieldmap$|User=$OWNER|" "$REPO_DIR/systemd/$u")"
        [ "$new" = "$(cat "$UNIT_DIR/$u" 2>/dev/null)" ] && continue
        printf '%s\n' "$new" | $SUDO tee "$UNIT_DIR/$u" >/dev/null
        reload=yes
        changed "$UNIT_DIR/$u"
    done
    [ "$reload" = no ] || $SUDO systemctl daemon-reload
    # The timer only: the service is started by it. (Enabling a timer that runs already changes nothing.)
    $SUDO systemctl enable -q --now fieldmap-app-check.timer
    tool auto
    ;;
add)
    [ -n "${2:-}" ] || { echo "Usage: $0 add <file.apk> [version]" >&2; exit 1; }
    tool add "$(realpath "$2")" "${@:3}"
    ;;
status|remove) tool "$1" ;;
*)
    sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'
    exit 1
    ;;
esac

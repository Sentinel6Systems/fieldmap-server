#!/usr/bin/env bash
# Sets up Software Update (Admin > Software Update). The installers run this, as root:
#   sudo scripts/update-setup.sh [install]     (the default)
#   sudo scripts/update-setup.sh remove
# It installs:
#   /usr/local/lib/fieldmap-server/update-run   a copy of tools/updater.py, owned by root, with this
#                                               clone, its owner and the data folder written into it
#   fieldmap-update.path                        watches <data>/admin/update-request
#   fieldmap-update.service                     runs the copy (a oneshot, as root), only when the path fires
# No sudoers rule and no listening port: the page, which does not run as root, can only touch the
# request file. The copy is not in the clone, so nobody who can write the clone can change it until
# the installer runs again (which every update ends in). See docs/how-it-works.md, "Software Update".
# Prints "Changed: ..." for what it wrote (and adds it to $FIELDMAP_CHANGES, a file). A second run
# with nothing new changes nothing.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
. "$REPO/scripts/common.sh"   # die, setting, changed, sum_of, stamp, stamp_save, as_user, as_owner, check
[ "$(id -u)" -eq 0 ] || die "run this as root."
HELPER=/usr/local/lib/fieldmap-server/update-run
UNITS=(fieldmap-update.path fieldmap-update.service)
HAS_SYSTEMD=yes
if ! command -v systemctl >/dev/null || [ ! -d /run/systemd/system ]; then HAS_SYSTEMD=no; fi

case "${1:-install}" in
remove)
    if [ "$HAS_SYSTEMD" = yes ]; then
        systemctl disable -q --now fieldmap-update.path 2>/dev/null || true
    fi
    removed=no
    for f in "$HELPER" "/etc/systemd/system/${UNITS[0]}" "/etc/systemd/system/${UNITS[1]}"; do
        if [ -e "$f" ]; then rm -f "$f"; removed=yes; fi
    done
    if [ "$removed" = yes ]; then
        [ "$HAS_SYSTEMD" = no ] || systemctl daemon-reload
        changed "Software Update removed"
    fi
    exit 0
    ;;
install) ;;
*) sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac

if [ ! -d "$REPO/.git" ]; then
    echo "Software Update is left out: this folder is not a git clone (update it by hand)."
    exit 0
fi
if [ "$HAS_SYSTEMD" = no ]; then
    echo "Software Update is left out: this machine has no systemd (update it by hand: git pull, then the installer)."
    exit 0
fi

OWNER="$(stat -c %U "$REPO")"
[ "$OWNER" != UNKNOWN ] && id "$OWNER" >/dev/null 2>&1 || die "the owner of $REPO is not a user of this machine."
DATA="$(setting FIELDMAP_DATA "$REPO/data")"
case "$DATA" in /*) ;; *) die "FIELDMAP_DATA must be a full path (it is: $DATA)." ;; esac
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# The copy. A new file moved over the old one, so that a run that is going on keeps the old one.
python3 "$REPO/tools/updater.py" bake "$REPO" "$OWNER" "$DATA" > "$TMP/update-run"
if ! cmp -s "$TMP/update-run" "$HELPER"; then
    install -d -m 755 -o root -g root "$(dirname "$HELPER")"
    install -m 755 -o root -g root "$TMP/update-run" "$HELPER.new"
    mv -f "$HELPER.new" "$HELPER"
    changed "$HELPER"
fi
# Where the run's status and log go: a folder only root can write in, which the page reads.
install -d -m 755 -o root -g root /var/lib/fieldmap-server /var/lib/fieldmap-server/update

reload=no
for unit in "${UNITS[@]}"; do
    new="$(sed -e "s|/opt/fieldmap-server/data|$DATA|g" -e "s|/opt/fieldmap-server|$REPO|g" "$REPO/systemd/$unit")"
    [ "$new" = "$(cat "/etc/systemd/system/$unit" 2>/dev/null)" ] && continue
    printf '%s\n' "$new" > "/etc/systemd/system/$unit"
    reload=yes
    changed "/etc/systemd/system/$unit"
done
[ "$reload" = no ] || systemctl daemon-reload
# The path unit only; the service is started by it. (Enabling does not restart a run that is going on.)
systemctl enable -q --now fieldmap-update.path
echo "Software Update is set up: Admin > Software Update."

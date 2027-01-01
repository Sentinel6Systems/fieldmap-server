#!/usr/bin/env python3
"""The map builder: a small web page to choose regions and layers and start a build.

    python3 tools/admin-server.py serve       (scripts/admin.sh does this)

Runs on the machine itself, not in a container, because it starts the build scripts, which
start containers. Python's standard library only. It listens on a Unix socket,
data/admin/admin.sock, which the web front serves as /mapadmin/ (and on a port as well when
ADMIN_PORT is set). It serves admin/ (the page), ui/ (the look every page shares) and:

  GET  /api/status     free disk space, what is on the device, the running or last build
  GET/POST /api/first-visit   where a first-time visitor of the map is dropped    {address} | {clear: true}
  GET  /api/mapdata    what each installed layer holds, the boxes of the built regions ("regions") and of the regional
                       layers' files ("areas") (open to all, like the map; the map's Map Data section, and where
                       the map opens the first time)
  POST /api/estimate   space and time a selection needs      {regions, layers, options}
  POST /api/build      start a build                          {regions, layers, options, pause_ok}
  POST /api/cancel     stop the running build
  GET  /api/update     Software Update: the installed version, whether origin has more, the update's state
  POST /api/update     press Update Now: touch the request file (the body is not read)
  GET  /api/log?from=N the build's output from byte N
  POST /api/login      {pin} -> a session cookie (only when ADMIN_PIN is set)
  GET  /api/imagery    Aerial Imagery: the orthophotos in the imagery layer, the files that wait for their import,
                       the unfinished uploads, the running or last imagery job
  GET  /api/imagery/log?from=N      the imagery job's output from byte N
  GET  /api/imagery/upload/<name>   how much of an upload the server has      -> {offset, done, other}
  PUT  /api/imagery/upload/<name>?offset=N&total=BYTES   one part of an orthophoto (the body is its bytes)
  POST /api/imagery/discard   delete an upload, finished or not    {file, token}
  POST /api/imagery/import    start the import of a file           {file, name, date}
  POST /api/imagery/remove    take one orthophoto out of the layer {id}
  POST /api/imagery/date      change a flight date                 {id, date}
  POST /api/imagery/rebuild   make the imagery layer again         {}
  POST /api/imagery/rename    change a name (at once, not a job)   {id, name}
  POST /api/imagery/cancel    stop the running imagery job

A build writes a region file (data/admin/region.env) and runs
scripts/build-region.sh --staged with it: the new files replace the old ones together, when
every step has finished, and the tile server is then restarted. The build runs as its own
process (this file's "run-job"), so it carries on if the page or this server is closed.

Aerial Imagery (scripts/imagery.sh, tools/imagery.py): an orthophoto comes in as an upload in parts of
8 MB, or a person copies it to data/imagery/incoming/. An upload is one sender's: the first part gets a
random token (and the file's size is kept with it, beside the part), and only requests that carry the
token add to the part, learn how far it is, or delete it while it is arriving. Import, remove, a new flight date and rebuild
each run scripts/imagery.sh as a job of their own (this file's "run-imagery-job"), with the build
lock, so a map build and an imagery job never run together; the tile server is restarted after each.
The imagery job has its own record and log (data/admin/imagery-job.json, imagery.log): the record of
the last map build stays as it is. A new name is written at once, with the build lock held.

Pi mode (a machine with less than 8 GB of RAM, or PI_MODE=yes in .env; see scripts/lib.sh):
the build stays within BUILD_MEMORY (3072m), uses the 30 m elevation data only and leaves
BUILD_RESERVE_GB (5) of the drive free; the estimate refuses a selection that cannot be built
within that RAM and counts with a slower pace. On any machine, FIELDMAP_PAUSE_UNITS in .env
names services the build stops to free RAM and starts again when it ends (tools/pause-services.py);
the page warns about it, and /api/build then needs pause_ok.

The page is open to whoever can reach it, as the tile server and the print tool are: it is
meant for a network you trust. Whoever can open it can start a build that takes days and
replaces the maps; ADMIN_PIN=<code> makes it ask for that code first, and ADMIN_HOST=127.0.0.1
keeps it to the device itself. A build request only chooses from the bundled region list and fixed
options: nothing of it reaches a command line as text. Aerial Imagery gives scripts/imagery.sh four
things a browser sent, each as one argument of its own, never through a shell, and none of them can
be read as an option: the name of a file that is in data/imagery/incoming (letters, digits, "-", "_"
and "." only, not "-" or "." first, ending in .tif or .tiff; given with its folder), the id of an
orthophoto (12 hex digits, and in the list), a flight date (checked as YEAR-MONTH-DAY) and, for an
import, the orthophoto's name (at most 80 characters, no control characters), only as --name=<text>.

Software Update (update.html, tools/updater.py) is the one thing here that ends in root running a
program, so it is built to take nothing from a request: the POST only touches data/admin/update-request.
systemd (fieldmap-update.path) then starts fieldmap-update.service, which runs a root-owned copy of
updater.py (scripts/update-setup.sh) with the clone, its owner and the data folder fixed in it.
docs/how-it-works.md has the whole path.
"""
import contextlib
import datetime
import fcntl
import glob
import hashlib
import importlib.util
import json
import math
import os
import pwd
import re
import secrets
import shutil
import signal
import socket
import socketserver
import sqlite3
import subprocess
import sys
import threading
import time
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def setting(name, default=""):
    """A setting from the environment, else from .env (as scripts/lib.sh reads it), else default."""
    value = os.environ.get(name, "")
    if not value:
        try:
            with open(os.path.join(ROOT, ".env")) as f:
                lines = [l.rstrip("\n").split("=", 1)[1] for l in f if l.startswith(name + "=")]
            value = lines[-1].strip() if lines else ""
        except OSError:
            value = ""
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
    return value or default


# The data folder: data/ here, or FIELDMAP_DATA (scripts/install-nginx.sh keeps it in .env).
DATA = setting("FIELDMAP_DATA", os.path.join(ROOT, "data"))
ADMIN = os.path.join(DATA, "admin")
STATIC = os.path.join(ROOT, "admin")
SHARED = os.path.join(ROOT, "ui")
JOB, STATE, LOG = (os.path.join(ADMIN, n) for n in ("job.json", "state.json", "build.log"))
REGION_FILE = os.path.join(ADMIN, "region.env")
# Written by Stop. The build looks for it as soon as it can be stopped, so that a Stop pressed
# while the build is still starting is not lost.
CANCEL = os.path.join(ADMIN, "cancel")
# Held by every build script (scripts/lib.sh), by a build from this page and by Free Up Storage.
BUILD_LOCK = os.path.join(ADMIN, "build.lock")
SOCKET = os.path.join(ADMIN, "admin.sock")
# build-region.sh's "=== step ===" and "=== step finished in N min ===", after any colour codes
# the step before left on the line.
STEP_LINE = re.compile(r"(?:\x1b\[[0-9;]*m)*=== (\w+)( finished)?")
LABEL = "fieldmap-build"            # on every container a build starts (scripts/lib.sh)

# layer on the page -> step of build-region.sh, file in data/
# "detail": the small area of 1 m hillshade, chosen with the terrain option, not ticked.
# "routing": the Fieldmap app's routing data, a folder of files (scripts/build-routing.sh).
LAYERS = {"basemap": ("vector", "basemap.mbtiles"), "contours": ("contours", "contours.mbtiles"),
          "hillshade": ("hillshade", "hillshade.mbtiles"), "detail": ("detail", "hillshade-detail.mbtiles"),
          "elevation": ("elevation", "elevation.mbtiles"),
          "extras": ("extras", "extras.mbtiles"), "usdata": ("usdata", "usdata.mbtiles"), "routing": ("routing", "routing")}
ORDER = ["basemap", "contours", "hillshade", "detail", "elevation", "extras", "usdata", "routing"]
DETAIL_KM = (10, 20, 30, 50, 100)   # sides of the 1 m area the page offers
DETAIL_MAX_KM2 = int(os.environ.get("DETAIL_MAX_KM2") or 10000)    # as build-detail.sh
LANGUAGES = ["en", "zh", "hi", "es", "ar", "fr", "bn", "pt", "ru", "id"]
US_STATES = ("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY "
             "NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY")

with open(os.path.join(STATIC, "regions.json")) as _f:
    REGIONS = {r["id"]: r for r in json.load(_f)["regions"]}

# The services a build stops (FIELDMAP_PAUSE_UNITS): the list is read with the same code as the
# root helper's, which the installers put at PAUSE_HELPER; PAUSE_STATE is its list of what it stopped.
_spec = importlib.util.spec_from_file_location("pause_services", os.path.join(ROOT, "tools", "pause-services.py"))
pause_services = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pause_services)
_spec = importlib.util.spec_from_file_location("updater", os.path.join(ROOT, "tools", "updater.py"))
updater = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(updater)
# What each installed layer holds (30 m or 10 m elevation data, the contour interval...), read from its file.
_spec = importlib.util.spec_from_file_location("layerfacts", os.path.join(ROOT, "tools", "layerfacts.py"))
layerfacts = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(layerfacts)
PAUSE_HELPER = os.environ.get("FIELDMAP_PAUSE_HELPER", "/usr/local/lib/fieldmap-server/pause-services")
PAUSE_STATE = os.environ.get("FIELDMAP_PAUSE_STATE", pause_services.STATE)


# ---------- this machine: Pi mode, RAM, the drive ----------

def ram_gb():
    """The machine's RAM in GB (GiB, as /proc/meminfo counts it)."""
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) / 1024 ** 2
    except (OSError, ValueError, IndexError):
        pass
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024 ** 3
    except (ValueError, OSError):
        return 8.0


def pi_mode():
    """True on a machine with less than 8 GB of RAM (8 GB machines report a little under 8 GiB,
    so the line is at 7), or with PI_MODE=yes in .env; PI_MODE=no turns it off (scripts/lib.sh)."""
    value = setting("PI_MODE", "auto")
    if value in ("yes", "no"):
        return value == "yes"
    return ram_gb() < 7


def size_gb(text):
    """3g, 3072m -> GB; None for "" or a size that is not one."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([gGmM])\s*", text or "")
    if not m:
        return None
    return float(m[1]) / (1024 if m[2] in "mM" else 1)


def build_memory_gb():
    """The RAM a build may use (BUILD_MEMORY; 3.0 GB in Pi mode, which leaves a 4 GB Pi room for the rest), or None for no cap."""
    return size_gb(setting("BUILD_MEMORY", "3072m" if pi_mode() else ""))


def reserve_gb():
    """The free space a build leaves on the drive (BUILD_RESERVE_GB; 5 in Pi mode)."""
    try:
        return max(0.0, float(setting("BUILD_RESERVE_GB", "5" if pi_mode() else "0")))
    except ValueError:
        return 5.0


def planetiler_heap_gb(cap):
    """The Java heap Planetiler gets under a memory cap: two thirds of it (scripts/lib.sh)."""
    return cap * 2 / 3


def planetiler_max_osm_gb(cap):
    """The largest OpenStreetMap data (GB of .osm.pbf) Planetiler builds within a memory cap.
    With its node locations and work files on disk (memory-mapped), its heap still holds the
    relations and the outlines of areas: about half the size of the input, as its own
    documentation says, plus half a GB."""
    return max(0.0, (planetiler_heap_gb(cap) - 0.5) / 0.5)


def on_sd_card(path):
    """True when path is on an SD card (or eMMC: the kernel's mmcblk devices, major number 179)."""
    try:
        if os.major(os.stat(path).st_dev) == 179:
            return True
        # A file system whose own device number is not the card's (btrfs, a bind mount): the
        # source of the mount that holds the path.
        real, best, source = os.path.realpath(path), "", ""
        with open("/proc/self/mountinfo") as f:
            for line in f:
                left, _, right = line.partition(" - ")
                mount = left.split()[4].replace("\\040", " ")
                if (real == mount or real.startswith(mount.rstrip("/") + "/")) and len(mount) >= len(best):
                    best, source = mount, (right.split() + ["", ""])[1]
        return os.path.basename(source).startswith("mmcblk")
    except (OSError, IndexError):
        return False


def pause_list():
    """What FIELDMAP_PAUSE_UNITS names, what of it is refused, and what a build stopped and has
    not started again yet (the root helper's state file)."""
    services, refused = pause_services.configured(os.path.join(ROOT, ".env"))
    stopped = pause_services.read_state(PAUSE_STATE)["stopped"]
    return {"services": [s["label"] for s in services], "refused": refused,
            "stopped": [s.get("label") or s["name"] for s in stopped], "ready": os.path.isfile(PAUSE_HELPER)}


_restoring = threading.Lock()


def restore_services(say=print):
    """Starts again what a build stopped, when it stopped anything. True when nothing is left
    stopped."""
    if not os.path.exists(PAUSE_STATE):
        return True
    with _restoring:
        r = subprocess.run(["sudo", "-n", PAUSE_HELPER, "restore"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           text=True)
    for line in r.stdout.splitlines():
        say(line)
    return r.returncode == 0 and not os.path.exists(PAUSE_STATE)


def read_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w") as f:
        json.dump(value, f, indent=1)
    os.replace(path + ".tmp", path)


def is_us(region):
    return region["path"] == "north-america/us" or region["path"].startswith("north-america/us/")


def ancestors(rid):
    while REGIONS[rid].get("parent") in REGIONS:
        rid = REGIONS[rid]["parent"]
        yield rid


# ---------- what a selection needs ----------

class BadRequest(Exception):
    pass


def check_selection(body):
    """Validated (regions, layers, options) of a request; raises BadRequest in plain words."""
    ids = body.get("regions")
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i in REGIONS for i in ids):
        raise BadRequest("Select at least one region on the map.")
    ids = sorted(set(ids))
    for i in ids:
        inside = [a for a in ancestors(i) if a in ids]
        if inside:
            raise BadRequest(f"{REGIONS[i]['name']} is part of {REGIONS[inside[0]]['name']}, and both are selected. "
                             "Remove one of them.")
    layers = [k for k in ORDER if k in (body.get("layers") or []) and k != "detail"]
    if not layers:
        raise BadRequest("Select at least one layer.")
    o = body.get("options") or {}
    if pi_mode() and o.get("terrain") in ("10m", "1m"):
        raise BadRequest("This server builds the standard terrain (30 m) only: it runs in Pi mode, with less than 8 GB "
                         "of RAM. Set Terrain Resolution to Standard.")
    options = {"world": bool(o.get("world")), "fresh": bool(o.get("fresh")), "units": "m" if o.get("units") == "m" else "ft",
               "terrain": o.get("terrain") if o.get("terrain") in ("10m", "1m") else "30m",
               "language": o.get("language") if o.get("language") in LANGUAGES else "", "detail": None}
    regions = [REGIONS[i] for i in ids]
    if pi_mode() and options["world"] and "basemap" in layers and not os.path.exists(world_file(options)):
        raise BadRequest("The World Overview cannot be built on this server: it is made from the map data of the whole "
                         "world, which needs a large machine. Clear Include World Overview, or build the overview on "
                         "another machine and copy it into the data folder.")
    usa = [r for r in regions if is_us(r)]
    if "usdata" in layers and not usa:
        raise BadRequest("US Government Data is available only for regions in the United States.")
    if options["terrain"] == "1m":
        d = o.get("detail") or {}
        try:
            lon, lat, km = float(d["lon"]), float(d["lat"]), int(d["km"])
        except (KeyError, TypeError, ValueError):
            raise BadRequest("Select the very high resolution area on the map first (under Advanced Options).")
        if km not in DETAIL_KM or not -180 < lon < 180 or not -80 < lat < 80:
            raise BadRequest("The very high resolution area is not valid. Select it on the map again.")
        if not usa:
            raise BadRequest("Very high resolution terrain is available only in the United States. Select a US region, "
                             "or change the Terrain Resolution.")
        if not any(r["bbox"][1] <= lat <= r["bbox"][3] and
                   (r["bbox"][0] <= lon <= r["bbox"][2] if r["bbox"][0] <= r["bbox"][2]
                    else lon >= r["bbox"][0] or lon <= r["bbox"][2]) for r in usa):
            raise BadRequest("The very high resolution area is outside the selected regions. Select it on the map again.")
        if "hillshade" not in layers and not layers_status()["hillshade"]["present"]:
            raise BadRequest("The very high resolution area requires the Hillshade layer. Select Hillshade as well.")
        options["detail"] = {"lon": round(lon, 5), "lat": round(lat, 5), "km": km}
        w, s, e, n = detail_bbox(options["detail"])
        area = (e - w) * (n - s) * 111.32 ** 2 * math.cos(math.radians((s + n) / 2))
        if area > DETAIL_MAX_KM2 * 1.01:
            raise BadRequest(f"The very high resolution area is {area:,.0f} km². The maximum is {DETAIL_MAX_KM2:,} km².")
        layers = [k for k in ORDER if k in layers or k == "detail"]
    return regions, layers, options


OSM_REFRESH_DAYS = int(os.environ.get("OSM_REFRESH_DAYS") or 30)     # as scripts/lib.sh


def osm_ages():
    """Days since each OpenStreetMap extract on this device was downloaded: {"new-jersey": 3}."""
    folder, now, ages = os.path.join(DATA, "sources", "extracts"), time.time(), {}
    try:
        for name in os.listdir(folder):
            if name.endswith(".osm.pbf"):
                ages[name[:-len(".osm.pbf")]] = int((now - os.path.getmtime(os.path.join(folder, name))) // 86400)
    except OSError:
        pass
    return ages


def detail_bbox(detail):
    """min-lon, min-lat, max-lon, max-lat of the square 1 m area round its centre."""
    half_lat = detail["km"] / 2 / 111.32
    half_lon = half_lat / math.cos(math.radians(detail["lat"]))
    return (detail["lon"] - half_lon, detail["lat"] - half_lat, detail["lon"] + half_lon, detail["lat"] + half_lat)


def world_file(options):
    return os.path.join(DATA, f"world-z0-8{'-' + options['language'] if options['language'] else ''}.mbtiles")


def dem_cell(name):
    """South-west corner (lat, lon) of the 1 degree cell of a downloaded elevation file, or None."""
    m = re.fullmatch(r"Copernicus_DSM_COG_10_([NS])(\d\d)_00_([EW])(\d\d\d)_00_DEM\.tif", name)
    if m:
        return int(m[2]) * (1 if m[1] == "N" else -1), int(m[4]) * (1 if m[3] == "E" else -1)
    m = re.fullmatch(r"USGS_13_([ns])(\d\d)([ew])(\d\d\d)\.tif", name)     # named by its north-west corner
    if m:
        return int(m[2]) * (1 if m[1] == "n" else -1) - 1, int(m[4]) * (1 if m[3] == "e" else -1)
    return None


def touches(region, lat, lon):
    """True when the 1 degree cell with its south-west corner at (lat, lon) overlaps the region's
    outline (the simplified one of admin/regions.json)."""
    w, s, e, n = lon, lat, lon + 1, lat + 1
    for poly in region["geom"]:
        inside = False
        for ring in poly:
            pts = list(zip(ring[0::2], ring[1::2]))
            for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
                # An edge that enters the cell (Liang-Barsky clipping)...
                t0, t1 = 0.0, 1.0
                for p, q in ((x1 - x2, x1 - w), (x2 - x1, e - x1), (y1 - y2, y1 - s), (y2 - y1, n - y1)):
                    if p == 0:
                        if q < 0:
                            t0 = 2
                    elif p < 0:
                        t0 = max(t0, q / p)
                    else:
                        t1 = min(t1, q / p)
                if t0 <= t1:
                    return True
                # ...or the cell's middle inside the outline (even-odd rule over its rings).
                if (y1 > lat + 0.5) != (y2 > lat + 0.5) and lon + 0.5 < x1 + (lat + 0.5 - y1) * (x2 - x1) / (y2 - y1):
                    inside = not inside
        if inside:
            return True
    return False


def folder_gb(path):
    total = 0
    for folder, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(folder, f))
            except OSError:
                pass
    return total / 1024 ** 3


# What builds keep in data/ besides the maps: the downloads (OpenStreetMap extracts and shared
# sources, elevation cells, outlines), the working files of the terrain steps, Planetiler's
# temporary files and the finished steps of a build that did not finish. Free Up Storage on the
# page deletes them; the maps do not change, and the next build downloads its data again.
# Nothing of data/imagery is in it: the orthophotos' own files cannot be downloaded again, and an
# upload (finished or not) is deleted only by its own Discard (POST /api/imagery/discard).
CLEANUP = ("sources", "cache", "tmp", "incoming")
# The planet filtered for the world layer (build-world.sh): deleted too, but making it again
# means downloading the whole planet. The page says so.
PLANET = os.path.join("sources", "planet-z0-8.osm.pbf")
# Free Up Storage runs on its own thread (it can take minutes on an SD card): its state.
CLEANING = {"running": False, "failed": []}


def build_lock():
    """The build lock, taken: an open file to close when done. None while a build (from this page
    or the command line) or Free Up Storage holds it."""
    os.makedirs(ADMIN, exist_ok=True)
    try:
        f = os.fdopen(os.open(BUILD_LOCK, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o666), "a")
    except PermissionError:
        f = open(BUILD_LOCK)                 # made by another user (sudo): reading is enough to lock
    try:
        os.fchmod(f.fileno(), 0o666)         # the scripts may run as another user than this server
    except OSError:
        pass
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        return None
    return f


def build_locked():
    f = build_lock()
    if f is None:
        return True
    f.close()
    return False


def staged():
    """True when data/incoming holds finished steps of a build that did not finish."""
    try:
        with os.scandir(os.path.join(DATA, "incoming")) as entries:
            return any(True for _ in entries)
    except OSError:
        return False


def cleanup_status():
    if CLEANING["running"]:
        return {"running": True}
    parts = {k: folder_gb(os.path.join(DATA, k)) for k in CLEANUP}
    planet = os.path.join(DATA, PLANET)
    return {"running": False, "gb": round(sum(parts.values()), 3), "parts": {k: round(v, 3) for k, v in parts.items()},
            "planet_gb": round(os.path.getsize(planet) / 1024 ** 3, 3) if os.path.isfile(planet) else 0,
            "failed": CLEANING["failed"]}


def clean_up():
    """Deletes what is in the CLEANUP folders (the folders stay: a folder can be a link to another
    drive). Returns the names it could not delete."""
    failed = []
    for k in CLEANUP:
        folder = os.path.join(DATA, k)
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in names:
            path = os.path.join(folder, name)
            try:
                if os.path.isdir(path) and not os.path.islink(path):
                    shutil.rmtree(path)
                else:
                    os.remove(path)
            except OSError:
                failed.append(f"{k}/{name}")
    return failed


def start_cleanup():
    """Free Up Storage, on its own thread with the build lock held. Call with LOCK held."""
    refuse_if_busy("Delete the downloaded data when it has finished.")
    lock = build_lock()
    if lock is None:
        raise BadRequest(COMMAND_LINE + " Delete the downloaded data when it has finished.")
    CLEANING.update(running=True, failed=[])

    def run():
        failed = []
        try:
            failed = clean_up()
        finally:
            lock.close()
            CLEANING.update(running=False, failed=failed)

    threading.Thread(target=run, daemon=True).start()


def on_hand(regions, layers, options):
    """Space (GB) already taken on this device that a build gets back or uses again, by the part
    of the build from which on it counts ("" from the start):
    - the finished steps of a staged build that did not finish (data/incoming): the same build
      carries on with them, any other deletes them first (build-region.sh);
    - the merged map data of a selection (run_job deletes those of other selections);
    - the elevation files of the chosen regions downloaded by earlier builds (download_dem in
      scripts/lib.sh keeps them and does not fetch them again);
    - the working files a terrain step left when it stopped: the step deletes them, or carries
      on with them, before it needs room of its own."""
    out = {"": folder_gb(os.path.join(DATA, "incoming")) +
           sum(os.path.getsize(p) for p in glob.glob(os.path.join(DATA, "sources", "admin-*.osm.pbf"))) / 1024 ** 3}
    if any(k in layers for k in ("contours", "hillshade", "elevation")):
        dem = 0
        for sub in ("dem", "dem-usgs") if options["terrain"] != "30m" else ("dem",):
            folder = os.path.join(DATA, "cache", sub)
            try:
                names = os.listdir(folder)
            except OSError:
                continue
            for name in names:
                cell = dem_cell(name)
                if cell and any(touches(r, *cell) for r in regions):
                    dem += os.path.getsize(os.path.join(folder, name))
        out["dem"] = dem / 1024 ** 3
    for k in ("contours", "hillshade", "elevation"):
        if k in layers:
            out[k] = folder_gb(os.path.join(DATA, "cache", k))
    if "contours" in layers:
        out["contours"] += folder_gb(os.path.join(DATA, "cache", "contour-cells"))
    return out


def estimate(regions, layers, options):
    """Rough space (GB) and time (hours) of a build, from the sizes in admin/regions.json and
    the rates the build scripts' own disk checks and estimates use (scripts/, tools/region-outline.py).
    kept: on the drive when the build is over (downloads and the new files); temp: needed only
    while that part runs. The parts run one after another, in the order of the list: the most
    a build needs is the largest of (all kept so far + the temp of the part running), less what
    on_hand() says it gets back by then."""
    cpus = os.cpu_count() or 2
    pi = pi_mode()
    # A Pi's cores take about three times as long as a PC's for the same work, and its build
    # keeps its working data on disk (Pi mode). The rates below are an 8-CPU PC's with an NVMe
    # drive, measured on a 2.8 GB, 900,000 km² build (the terrain ones as tools/region-outline.py).
    slow = 8 / cpus * (3 if pi else 1)
    osm = sum(r["osm_mb"] for r in regions) / 1024
    # Extracts on hand that the build uses again (merge-osm.sh): recent enough, and not asked anew.
    ages = osm_ages()
    cached = 0 if options["fresh"] else sum(
        r["osm_mb"] for r in regions if ages.get(os.path.basename(r["path"]), OSM_REFRESH_DAYS) < OSM_REFRESH_DAYS) / 1024
    cells, land = sum(r["cells"] for r in regions), sum(r["land_km2"] for r in regions)
    fine = options["terrain"] in ("10m", "1m")
    us_cells = sum(r["cells"] for r in regions if is_us(r)) if fine else 0
    us_land = sum(r["land_km2"] for r in regions if is_us(r)) if fine else 0
    kb = lambda rate, factor: (land - us_land + us_land * factor) * rate / 1048576     # kB per km2 -> GB
    items = []

    def add(key, label, kept, temp, hours):
        items.append({"key": key, "label": label, "kept_gb": round(kept, 2), "temp_gb": round(max(temp, 0), 2),
                      "hours": round(hours, 2)})

    if "basemap" in layers or "extras" in layers:
        shared = 0 if os.path.exists(os.path.join(DATA, "sources", "water-polygons-split-3857.zip")) else 1.5
        add("osm", "OpenStreetMap Download", (osm - cached) + osm + shared, 0, (osm - cached) * 1024 / 10 / 3600)
    if "basemap" in layers:
        if options["world"] and not os.path.exists(world_file(options)):
            add("world", "World Overview (First Build Only)", 3, 160, 10 * slow)
        add("basemap", "Base Map", osm * 1.1 + 0.1, osm * 8 + 3, 0.1 + osm * 0.06 * slow)
    terrain = [k for k in ("contours", "hillshade", "elevation") if k in layers]
    if terrain:
        gb = cells * 0.025 + us_cells * 0.35
        add("dem", "Elevation Download", gb, 0, gb * 1024 / 10 / 3600)
    if "contours" in layers:
        final = kb(5.5, 1.85)
        add("contours", "Contour Lines", final, (cells - us_cells) * 0.2 + us_cells * 0.5 - final,
            (land - us_land + us_land * 2.5) / 1000 * 1.5 * slow / 3600)
    if "hillshade" in layers:
        add("hillshade", "Hillshade", kb(0.25, 16), (cells - us_cells) * 0.03 + us_cells * 0.2,
            (land - us_land + us_land * 16) / 1000 * 0.2 * slow / 3600)
    if "detail" in layers:
        # 10 km tiles of up to 500 MB (they are kept), often from two or three overlapping
        # surveys; the hillshade raster and the finished tiles as measured on two test areas
        # (100 km2: 1 and 4 GB of downloads, under 2 minutes).
        km = options["detail"]["km"]
        add("detail", "Very High Resolution Area", (km // 10 + 1) ** 2 * 1.0 + km * km * 0.0002,
            km * km * 0.0015, 0.05 + km * km / 2500 * slow)
    if "elevation" in layers:
        add("elevation", "Elevation Data", kb(1.4, 4), 0,
            (land - us_land + us_land * 7.2) / 1000 * 0.55 * slow / 3600)
    if "extras" in layers:
        add("extras", "Printed Map Details", osm * 0.15 + 0.05, osm * 3 + 2, 0.05 + osm * 0.01 * slow)
    if "usdata" in layers:
        states = sum(1 for r in regions if is_us(r)) if not any(r["id"] == "us" for r in regions) else 51
        add("usdata", "US Government Data", 0.05 + states * 0.08, 1 + states * 0.1, 0.1 + states * 0.01)
    if "routing" in layers:
        # A rough estimate: BRouter's files come to about a quarter to a half of the OpenStreetMap
        # extract (the half here), more for a small region, as its 5 degree squares come whole.
        gb = osm * 0.5 + 0.05
        add("routing", "Routing Data", gb, 0, gb * 1024 / 10 / 3600)
    have = on_hand(regions, layers, options)
    have["dem"] = min(have.get("dem", 0), next((i["kept_gb"] for i in items if i["key"] == "dem"), 0))
    need, kept, back = 0, 0, have[""]
    for i in items:
        kept += i["kept_gb"]
        back += have.get(i["key"], 0)
        need = max(need, kept + i["temp_gb"] - back)
    # Afterwards: the new files, less what is already here and the files of the layers they replace.
    replaced = sum(s["size_gb"] for k, s in layers_status().items() if k in layers and s["present"])
    free = shutil.disk_usage(DATA if os.path.isdir(DATA) else ROOT).free / 1024 ** 3
    reserve = reserve_gb()
    memory = memory_problem(regions, layers)
    out = {"items": items, "need_gb": round(max(need, 0.1), 1), "kept_gb": round(kept, 1),
           "more_after_gb": round(kept - back - replaced, 1), "on_hand_gb": round(back, 1),
           "free_gb": round(free, 1), "reserve_gb": round(reserve, 1), "space_ok": need + reserve <= free,
           "memory_gb": build_memory_gb(), "memory_problem": memory, "pi": pi,
           "hours": round(sum(i["hours"] for i in items), 1), "cpus": cpus}
    out["ok"] = out["space_ok"] and not memory
    # The sharper terrain takes roughly ten times the space of the standard one: what that would need.
    if us_cells and any(k in layers for k in ("contours", "hillshade", "elevation")):
        out["standard_need_gb"] = estimate(regions, [k for k in layers if k != "detail"],
                                           {**options, "terrain": "30m", "detail": None})["need_gb"]
    return out


def memory_problem(regions, layers):
    """Why a selection cannot be built within the build's memory cap, in plain words; "" when it can
    (or when there is no cap). Only the steps that run Planetiler (the base map and the printed map
    details) need more RAM for a larger region: the terrain steps work one elevation cell at a
    time, and the routing data is downloaded."""
    cap = build_memory_gb()
    if not cap:
        return ""
    ram = ram_gb()
    if ram < cap + 0.5:
        return (f"This server has {ram:.1f} GB of RAM. A build may use up to {cap:g} GB (BUILD_MEMORY in .env), "
                f"and the server needs about 0.5 GB for itself. Set BUILD_MEMORY lower in .env.")
    planetiler = [k for k in ("basemap", "extras") if k in layers]
    osm = sum(r["osm_mb"] for r in regions) / 1024
    most = planetiler_max_osm_gb(cap)
    if planetiler and osm > most:
        what = "base map" if "basemap" in planetiler else "printed map details"
        return (f"The selected regions are too large for this server to build the {what}: their map data is about "
                f"{osm:.1f} GB, and within {cap:g} GB of RAM it can build up to about {most:.1f} GB. Select fewer or "
                f"smaller regions, or build the {what} on a larger machine.")
    return ""


def lon_span(spans):
    """The narrowest stretch of longitude that holds every (west, east) span (west > east: the
    span crosses the 180 degree line); the result has west > east when it crosses too."""
    parts = []
    for w, e in spans:
        parts += [(w, e)] if w <= e else [(w, 180.0), (-180.0, e)]
    parts.sort()
    merged = [list(parts[0])]
    for w, e in parts[1:]:
        if w <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([w, e])
    # The widest gap between two stretches, the one round the back of the globe included.
    gaps = [(merged[i + 1][0] - merged[i][1], merged[i + 1][0], merged[i][1]) for i in range(len(merged) - 1)]
    gaps.append((merged[0][0] + 360 - merged[-1][1], merged[0][0], merged[-1][1]))
    _, west, east = max(gaps)
    if (west, east) == (-180.0, 180.0):
        return -180.0, 180.0
    return west, east


def region_file(regions, options):
    """The text of a region file (see regions/ and the README) for a selection."""
    ids = sorted(r["id"] for r in regions)
    west, east = lon_span([(r["bbox"][0], r["bbox"][2]) for r in regions])
    south, north = min(r["bbox"][1] for r in regions), max(r["bbox"][3] for r in regions)
    ram, cap = ram_gb(), build_memory_gb()
    lines = [
        "# Written by the map builder page (tools/admin-server.py) for: " + ", ".join(r["name"] for r in regions),
        f'REGION_NAME="admin-{hashlib.sha1(" ".join(ids).encode()).hexdigest()[:10]}"',
        'GEOFABRIK_AREAS="' + " ".join(r["path"] for r in regions) + '"',
        f'BBOX="{west:g} {south:g} {east:g} {north:g}"',
        f'CONTOUR_UNITS="{options["units"]}"',
        f'WORLD="{"yes" if options["world"] else "no"}"',
        f'LANGUAGE="{options["language"]}"',
        f'DEM_SOURCE="{"copernicus" if options["terrain"] == "30m" else "usgs"}"',
        # Under a memory cap (Pi mode), Planetiler's heap is two thirds of it (scripts/lib.sh).
        (f'PLANETILER_MEMORY="{int(planetiler_heap_gb(cap) * 1024)}m"' if cap else
         f'PLANETILER_MEMORY="{int(min(24, max(2, ram * 0.5)))}g"'),
    ]
    if options["detail"]:
        lines.append('DETAIL_BBOX="' + " ".join(f"{v:.5f}" for v in detail_bbox(options["detail"])) + '"')
    if any(r["id"] == "us" for r in regions):
        lines.append(f'US_STATES="{US_STATES}"')
    return "\n".join(lines) + "\n"


# ---------- the build ----------

def is_build_process(pid, what="run-job"):
    """True when pid is this file's "run-job" process (or, with what, its "run-imagery-job"). A pid
    alone is not enough: after a reboot the number may belong to any other program."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            args = f.read().split(b"\0")
        return any(a.endswith(b"admin-server.py") for a in args) and what.encode() in args
    except OSError:
        return False


def job_status():
    job = read_json(JOB, None)
    if not job:
        return None
    starting = job.get("pid") is None and time.time() - job.get("started", 0) < 30
    if job["state"] == "running" and not starting and not is_build_process(job.get("pid")):
        job.update(state="failed", message="The build stopped unexpectedly. Was the server shut down? "
                                           "The current maps did not change.")
        write_json(JOB, job)
        # It did not start again what it stopped: do that now.
        threading.Thread(target=restore_services, kwargs={"say": lambda _line: None}, daemon=True).start()
    done, current = log_steps(job["started"])
    step_of = {v[0]: k for k, v in LAYERS.items()}
    job["log_size"] = _steps["offset"]
    job["done"] = [step_of[s] for s in done if s in step_of]
    job["current"] = step_of.get(current) if job["state"] == "running" else None
    return job


_steps = {"job": None, "offset": 0, "rest": b"", "done": [], "current": None}
# The two readers of a job's log (log_steps, imagery_progress) keep how far they have read. Requests
# come on threads of their own: one at a time reads on, or two would count the same bytes twice.
LOG_READ = threading.Lock()


def log_steps(job_started):
    """The steps the log has finished and the one it is in: build-region.sh prints
    "=== step ===" and "=== step finished". Only what was added since the last call is read."""
    with LOG_READ:
        return _log_steps(job_started)


def _log_steps(job_started):
    s = _steps
    if s["job"] != job_started:
        s.update(job=job_started, offset=0, rest=b"", done=[], current=None)
    try:
        with open(LOG, "rb") as f:
            f.seek(s["offset"])
            data = f.read()
    except OSError:
        return s["done"], s["current"]
    s["offset"] += len(data)
    lines = (s["rest"] + data).split(b"\n")
    s["rest"] = lines.pop()[-4096:]            # an unfinished line; long progress lines are cut
    for line in lines:
        m = STEP_LINE.match(line.decode("utf-8", "replace"))
        if m and m.group(2):
            s["done"].append(m.group(1))
            s["current"] = None
        elif m:
            s["current"] = m.group(1)
    return list(s["done"]), s["current"]


def docker(*args, **kw):
    return subprocess.run(["docker", *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **kw)


def check_build(est, body):
    """Raises BadRequest, in plain words, when a build of this estimate must not start."""
    if est["memory_problem"]:
        raise BadRequest(est["memory_problem"])
    if not est["space_ok"]:
        keep = f", and {est['reserve_gb']:g} GB must stay free for the system" if est["reserve_gb"] else ""
        raise BadRequest(f"Not enough free space. The build needs about {est['need_gb']:.0f} GB{keep}, but "
                         f"only {est['free_gb']:.0f} GB is free. Select fewer regions or layers.")
    pause = pause_list()
    if pause["services"] and not pause["ready"]:
        raise BadRequest("The other services (FIELDMAP_PAUSE_UNITS) cannot be stopped: this server is not "
                         "set up for it. On the server, run the installer again.")
    # The page asks first, and says which: starting the build is the answer.
    if pause["services"] and body.get("pause_ok") is not True:
        raise BadRequest("Confirm that these services are stopped during the build: " + ", ".join(pause["services"]) + ".")


def start_build(regions, layers, options):
    os.makedirs(ADMIN, exist_ok=True)
    with open(REGION_FILE, "w") as f:
        f.write(region_file(regions, options))
    request = {"regions": [r["id"] for r in regions], "names": [r["name"] for r in regions],
               "layers": layers, "options": options}
    # The job file first (the build reads it), then the build's own process number.
    if os.path.exists(CANCEL):
        os.remove(CANCEL)
    job = {"state": "running", "pid": None, "started": int(time.time()), "request": request}
    write_json(JOB, job)
    with open(LOG, "w") as log:
        # Its own session: the build carries on when this server stops.
        proc = subprocess.Popen([sys.executable, os.path.abspath(__file__), "run-job"], cwd=ROOT, stdout=log,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    job["pid"] = proc.pid
    write_json(JOB, job)


def run_job():
    """The build itself (the "run-job" process): build-region.sh, then the tile server."""
    job = read_json(JOB, {})
    request = job["request"]
    steps = [LAYERS[k][0] for k in request["layers"]]
    child = None
    swapped = []                       # set once build-region.sh has put the new files in place

    def stop(*_):
        # Once the new files are in place there is nothing left to stop: let it finish.
        if swapped:
            return
        # Cancelled: the scripts first (their EXIT trap removes the staged files), then
        # the containers they started, which do not stop by themselves.
        if child and child.poll() is None:
            os.killpg(child.pid, signal.SIGTERM)
        stop_containers()
        finish("cancelled", "Build canceled. The current maps did not change. "
                            "The server keeps the completed parts; start the same build again to resume.")

    def finish(state, message):
        # The services the build stopped, again, however it ended.
        if os.path.exists(PAUSE_STATE):
            print("\nStarting the stopped services again.", flush=True)
            if not restore_services():
                left = ", ".join(pause_list()["stopped"])
                message += (f" Some services did not start again: {left}. Start them on the server, or restart it.")
        job.update(state=state, message=message, finished=int(time.time()))
        write_json(JOB, job)
        sys.exit(0)

    print(f"Map Builder: {', '.join(request['names'])}; steps: {' '.join(steps)}", flush=True)
    # The build lock first, before anything in data/ changes: build-region.sh shares it (the
    # environment and the open file below), and a build from the command line cannot start meanwhile.
    lock = build_lock()
    if lock is None:
        finish("failed", "The build did not start: another build, started on the server's command line, "
                         "is in progress. The current maps did not change. Start this build when it is complete.")
    if pi_mode():
        print(f"Pi mode: at most {build_memory_gb():g} GB of RAM for the build, 30 m elevation data.", flush=True)
    pause = pause_list()
    if pause["services"]:
        print(f"Stopping other services to free RAM for the build: {', '.join(pause['services'])}. "
              "They start again when the build ends.", flush=True)
        # Before this process listens for Cancel Build: a cancel now waits until they are stopped,
        # and then starts them again (finish), so the two never run at once.
        r = subprocess.run(["sudo", "-n", PAUSE_HELPER, "stop"])
        if r.returncode != 0:
            finish("failed", "The build did not start: the other services could not be stopped (FIELDMAP_PAUSE_UNITS). "
                             "The Build Log below shows why. The current maps did not change.")
    signal.signal(signal.SIGTERM, stop)
    job["pid"] = os.getpid()
    job["ready"] = True
    write_json(JOB, job)
    if os.path.exists(CANCEL):             # Stop was pressed before this process could hear it
        stop()
    # A build from this page merges the chosen OSM extracts into data/sources/<REGION_NAME>.osm.pbf
    # (merge-osm.sh); the merged files of earlier selections are several GB each and not used again.
    name = re.search(r'^REGION_NAME="([^"]+)"', open(REGION_FILE).read(), re.M).group(1)
    for old in glob.glob(os.path.join(DATA, "sources", "admin-*.osm.pbf")):
        if os.path.basename(old) != name + ".osm.pbf":
            os.remove(old)
            print(f"Removed {os.path.basename(old)}, the merged map data of an earlier selection.", flush=True)
    env = dict(os.environ, FIELDMAP_BUILD_LOCKED="1")
    env.pop("LANGUAGE", None)          # a locale setting, not the label language of a build
    if request["options"].get("fresh"):
        env["OSM_REFRESH"] = "yes"     # download the OpenStreetMap extracts again (merge-osm.sh)
    # The scripts on the machine itself at low priority too (the containers they start get a
    # low CPU weight, scripts/lib.sh): the page, the tile server and the rest come first.
    os.nice(10)
    with cancel_waits():
        child = start_script([os.path.join(ROOT, "scripts", "build-region.sh"), "--staged",
                              os.path.relpath(REGION_FILE, ROOT), *steps], env, lock)
    code = child.wait()
    if code == 0:
        swapped.append(True)
    else:
        finish("failed", "The build failed. The current maps did not change. "
                         "The Build Log below shows the error. The server keeps the completed parts. "
                         "Fix the problem, then start the same build again to resume from where it stopped.")
    state = read_json(STATE, {})
    for k in request["layers"]:
        state[k] = {"regions": request["regions"], "names": request["names"], "built": int(time.time()),
                    "options": request["options"], "mtime": layer_mtime(k)}
    write_json(STATE, state)
    if not restart_tileserver():
        finish("done", "The new maps are installed, but the map server did not restart. "
                       "On the server, run: docker compose up -d")
    finish("done", "The new maps are installed and available now.")


@contextlib.contextmanager
def cancel_waits():
    """While a job starts its script: a Cancel (SIGTERM) that arrives now is held back until the job
    knows the script's process. Its stop() would else find no script to stop, and say "canceled"
    while the script runs on."""
    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM})


def start_script(argv, env, lock):
    """Starts a job's script in a session of its own, with the build lock's open file. Call inside
    cancel_waits(); the script itself hears SIGTERM from its first moment."""
    return subprocess.Popen(argv, cwd=ROOT, env=env, start_new_session=True, pass_fds=(lock.fileno(),),
                            preexec_fn=lambda: signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM}))


def stop_containers(looks=20, quiet=6):
    """Kills the containers a job started (LABEL) until none is left: one that is only starting when
    the job is stopped shows a moment later, so this looks every half second, up to `looks` times,
    and ends when `quiet` looks in a row found none. True when none is left."""
    none = 0
    for _ in range(looks):
        ids = docker("ps", "-q", "--filter", f"label={LABEL}").stdout.split()
        if ids:
            docker("kill", *ids)
            none = 0
        else:
            none += 1
            if none >= quiet:
                return True
        time.sleep(0.5)
    return False


def restart_tileserver():
    """Restarts the tile server, which reads its files (and their areas and zooms) at its start only.
    For a job's own process: it writes to the job's log. True when the tile server restarted."""
    print("\nRestarting the map server so that it reads the new files.", flush=True)
    if docker("ps", "-aq", "--filter", "name=^tileserver$").stdout.strip():
        r = docker("restart", "tileserver")
    else:
        pi = os.path.join(ROOT, "docker-compose.pi.yml")
        r = docker("compose", *(["-f", pi] if os.path.exists(pi) else []), "up", "-d", cwd=ROOT)
    print(r.stdout, flush=True)
    return r.returncode == 0


def cancel_build():
    cancel_job(job_status())


def cancel_job(job, what="run-job"):
    """Stops the running job of this record (a build's, or with what the imagery job's)."""
    if not job or job["state"] != "running":
        return
    open(CANCEL, "w").close()
    # Only a job that is listening for it: a signal sent earlier would end it without
    # tidying up, and an unknown process is never signalled.
    if job.get("ready") and is_build_process(job.get("pid"), what):
        os.kill(job["pid"], signal.SIGTERM)


def placeholder(path):
    """True for the empty files data-placeholders.sh writes so that the tile server starts."""
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        row = db.execute("SELECT value FROM metadata WHERE name = 'name'").fetchone()
        db.close()
        return bool(row) and row[0] == "empty placeholder"
    except sqlite3.Error:
        return False


def layer_mtime(key):
    """When the layer's file was last written (for the routing data, its index); None without one."""
    path = os.path.join(DATA, LAYERS[key][1])
    try:
        return int(os.path.getmtime(os.path.join(path, "index.json") if os.path.isdir(path) else path))
    except OSError:
        return None


def still_built(record, mtime):
    """True when the installed file is still the one the Map Builder's record is about. A file copied
    over it, or built from the command line, is not: the page then says it was built outside it."""
    if mtime is None:
        return False
    if "mtime" in record:
        return abs(record["mtime"] - mtime) <= 2
    return mtime <= record.get("built", 0) + 60      # a record from before "mtime" was kept


def layers_status():
    state = read_json(STATE, {})
    out = {}
    for key, (_step, name) in LAYERS.items():
        path = os.path.join(DATA, name)
        if os.path.isdir(path):     # the routing data: there once a build has written its index
            size = folder_gb(path) * 1024 ** 3
            present = os.path.isfile(os.path.join(path, "index.json"))
        else:
            size = os.path.getsize(path) if os.path.exists(path) else 0
            present = size > 0 and not placeholder(path)
        record = state.get(key, {})
        if not still_built(record, layer_mtime(key)):
            record = {}
        # Read from the file itself, not from the record or the options: true for a file copied in too.
        about = layerfacts.describe(key, path) if present and not os.path.isdir(path) else []
        out[key] = {"present": present, "size_gb": round(size / 1024 ** 3, 2), "facts": about, **record}
    return out


MAP_DATA = {"at": 0, "value": []}


def map_data():
    """What the map's Layers tab shows under "Map Data": one entry for each installed layer, from the same
    reading of the installed files as the Map Builder's lines (tools/layerfacts.py). Read-only and open to
    whoever can open the map (GET /api/mapdata needs no sign-in), so it holds these facts and nothing about
    the machine: no path, size, setting or option. Facts a file does not hold are left out."""
    if time.time() - MAP_DATA["at"] < 20:
        return MAP_DATA["value"]
    layers, state, out = layers_status(), read_json(STATE, {}), []
    for key in layerfacts.ORDER:
        have = layers.get(key)
        if not have or not have["present"]:
            continue
        path = os.path.join(DATA, LAYERS[key][1])
        meta = {} if os.path.isdir(path) else (layerfacts.read_metadata(path) or {})
        name, what = layerfacts.WHAT[key]
        built = have.get("built")
        # The record is trusted only while it is about this file; else the date the file itself carries.
        built = time.strftime("%Y-%m-%d", time.gmtime(built)) if built else layerfacts.built_of(meta)
        entry = {"key": key, "name": name, "what": what, "source": layerfacts.source_of(key, meta),
                 "area": have.get("names") or None, "facts": have["facts"], "built": built}
        box = layerfacts.box_of(key, meta)
        if box:
            entry["box"] = box
        out.append(entry)
    MAP_DATA.update(at=time.time(), value=out)
    return out


def built_regions():
    """[west, south, east, north] of each region the installed base map was built from, for the map to open on (a box
    with its east smaller than its west crosses the 180th meridian). Only while the Map Builder's record is still about
    the installed file: a base map copied in, or built from the command line, has no known regions, and the map then
    opens on the base map's own bounds."""
    ids = layers_status().get("basemap", {}).get("regions")
    boxes = []
    for i in ids if isinstance(ids, list) else []:
        box = REGIONS.get(i, {}).get("bbox")
        if isinstance(box, list) and len(box) == 4 and all(isinstance(v, (int, float)) for v in box):
            boxes.append([round(v, 3) for v in box])
    return boxes


FIRST_VISIT = os.path.join(ADMIN, "first-visit.json")     # in the data folder: updates and reinstalls keep it
VIEW_ADDRESS = re.compile(r"(?:^|#)\s*(\d{1,2}(?:\.\d+)?)/(-?\d{1,3}(?:\.\d+)?)/(-?\d{1,3}(?:\.\d+)?)(?:/[-\d.]+){0,2}\s*$")


def parse_view(text):
    """{"zoom", "lat", "lng"} from what the owner pasted: the map's address (.../map/#zoom/lat/lon, which may go on
    with the rotation and tilt) or only its "zoom/lat/lon" part. BadRequest, in plain words, for anything else."""
    text = str(text or "").strip()
    found = VIEW_ADDRESS.search(text)
    if not found:
        raise BadRequest("That is not an address of the map. Move the map to the area, copy the address from the browser's "
                         "address bar (it ends with #zoom/latitude/longitude) and paste it here.")
    zoom, lat, lng = (float(v) for v in found.groups())
    if not 0 <= zoom <= 19:
        raise BadRequest("The zoom must be between 0 and 19.")
    if not -85.06 <= lat <= 85.06:
        raise BadRequest("The latitude must be between -85 and 85.")
    if not -180 <= lng <= 180:
        raise BadRequest("The longitude must be between -180 and 180.")
    return {"zoom": round(zoom, 2), "lat": round(lat, 5), "lng": round(lng, 5)}


def first_visit():
    """Where a first-time visitor of the map is dropped, as the owner set it (Map Builder > First Visit View); None for
    the automatic choice. A file that is not one is no setting."""
    v = read_json(FIRST_VISIT, None)
    try:
        return parse_view("%s/%s/%s" % (v["zoom"], v["lat"], v["lng"]))
    except (BadRequest, KeyError, TypeError):
        return None


def set_first_visit(body):
    """Saves the pasted address, or with {"clear": true} goes back to the automatic choice. Returns what is set now."""
    if body.get("clear"):
        try:
            os.remove(FIRST_VISIT)
        except FileNotFoundError:
            pass
        except OSError:
            raise BadRequest("The server could not clear the setting. Check the owner of the data folder.")
        return None
    view = parse_view(body.get("address"))
    try:
        write_json(FIRST_VISIT, view)
    except OSError:
        raise BadRequest("The server could not save the setting. Check the owner of the data folder.")
    return view


REGIONAL_LAYERS = ("contours", "hillshade", "elevation", "extras", "usdata")   # never built for the world


def layer_areas():
    """[west, south, east, north] of each installed regional layer (the terrain and the extra layers), from the bounds in
    its own file. For the map to open on when the Map Builder's record names no regions (a file built from the command line
    or copied in), or when the base map is the world (the World Overview is merged into it). A layer whose file says it
    covers the world is left out: it says nothing about where this server's maps are."""
    boxes = []
    for key in REGIONAL_LAYERS:
        path = os.path.join(DATA, LAYERS[key][1])
        if os.path.isdir(path) or not os.path.isfile(path) or placeholder(path):
            continue
        b = layerfacts.bounds_of(layerfacts.read_metadata(path) or {})
        if b and b[0] < b[2] and b[1] < b[3] and b[2] - b[0] < 300 and -90 <= b[1] and b[3] <= 90 and -180 <= b[0] and b[2] <= 180:
            boxes.append([round(v, 3) for v in b])
    return boxes


def status():
    base = DATA if os.path.isdir(DATA) else ROOT
    usage = shutil.disk_usage(base)
    return {"free_gb": round(usage.free / 1024 ** 3, 1), "total_gb": round(usage.total / 1024 ** 3, 1),
            "layers": layers_status(), "job": job_status(), "imagery_job": imagery_job_status(),
            "docker": shutil.which("docker") is not None,
            "languages": LANGUAGES, "web_port": web_port(), "detail_km": DETAIL_KM,
            "osm_ages": osm_ages(), "osm_refresh_days": OSM_REFRESH_DAYS,
            "pi": pi_mode(), "ram_gb": round(ram_gb(), 1), "memory_gb": build_memory_gb(), "reserve_gb": reserve_gb(),
            "sd_card": on_sd_card(base), "pause": pause_list(), "staged": staged(),
            "world_files": sorted(os.path.basename(p) for p in glob.glob(os.path.join(DATA, "world-z0-8*.mbtiles")))}


def web_port():
    """Host port of the map viewer and print tool (.env, see .env.example)."""
    try:
        return int(setting("WEB_PORT", "80"))
    except ValueError:
        return 80


# ---------- one thing at a time ----------

COMMAND_LINE = "A build or an imagery change started on the server's command line is in progress."


def busy(update=True, lock=True):
    """What runs now, as one plain sentence; None when nothing does. A map build, an imagery job, Free Up
    Storage, a software update and a script on the command line (the build lock) never run together:
    each start asks this first, with LOCK held. update=False leaves the software update out (for
    the update's own question). lock=False leaves the build lock out, for a page that asks every few
    seconds: to look at the lock is to take it for a moment, and a job that starts just then does not get it."""
    job = job_status()
    if job and job["state"] == "running":
        return "A map build is in progress."
    job = imagery_job_status()
    if job and job["state"] == "running":
        return "The aerial imagery is being updated."
    if CLEANING["running"]:
        return "Free Up Storage is deleting files."
    if update and update_busy():
        return "A software update is running."
    if lock and build_locked():
        return COMMAND_LINE
    return None


def refuse_if_busy(then):
    """Raises BadRequest with what runs now, and `then`: what the person can do when it has finished."""
    why = busy()
    if why:
        raise BadRequest(f"{why} {then}")


# ---------- Aerial Imagery ----------

# tools/imagery.py keeps these (see its first lines): the list of the orthophotos, the folder where
# a file waits for its import, and the layer the tile server reads.
IMAGERY = os.path.join(DATA, "imagery")
IMAGERY_INCOMING = os.path.join(IMAGERY, "incoming")
IMAGERY_INDEX = os.path.join(IMAGERY, "index.json")
IMAGERY_LAYER = os.path.join(DATA, "imagery.mbtiles")
# The imagery job's own record and log: the last map build's record (JOB, LOG) stays as it is.
IMAGERY_JOB, IMAGERY_LOG = (os.path.join(ADMIN, n) for n in ("imagery-job.json", "imagery.log"))
IMAGERY_RUN = "run-imagery-job"      # this file's argument for the job's process
# A file name the page may send: it goes into an address and, for an import, to scripts/imagery.sh.
ORTHOPHOTO = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}\.tiff?", re.I)
FILE_NAME_RULE = ("The file name can have letters, digits, \"-\", \"_\" and \".\" only, and must end in .tif or .tiff. "
                  "Rename the file, then try again.")
FILE_GONE = "This file is not in the server's import folder anymore. Reload the page."
UPLOAD_PATH = "/api/imagery/upload/"
PART_MB = 8                          # the size of the parts the page sends
PART_MAX = 16 << 20                  # the largest part taken (the web front's limit too)
# A file someone copies into the folder by hand shows there from its first byte. It counts as
# complete when nothing was written to it for this many seconds.
COPY_QUIET_S = 5
UPLOADS = threading.Lock()           # one part at a time: two senders must not write one file
UPLOADING = {"file": None}           # the file whose part is being written now
UPLOADED = {}                        # files this server finished itself, each with its upload's token: complete at once, with no wait
UPLOAD_TOKEN = "X-Upload-Token"      # the header that carries an upload's token
# A whole part must arrive at this many bytes a second at least (and has a minute in any case): a
# sender that stalls, or sends a byte now and then, does not hold the upload for ever.
PART_MIN_RATE = 16 << 10
# An unfinished upload that got a part within this many seconds is arriving: only its own page deletes it.
UPLOAD_QUIET_S = 60
NOT_THIS_UPLOAD = ("This upload cannot continue: the server does not have it anymore, or has another upload of a file "
                   "with this name. Delete the unfinished upload under Ready to Import when it has stopped, "
                   "or rename your file, then start again.")
GB = 1024 ** 3
SPARE = 200 << 20                    # room an import has besides what it is counted to need (tools/imagery.py)
IMAGERY_DONE = {"import": "The orthophoto is in the imagery layer.",
                "remove": "The orthophoto is removed from the imagery layer.",
                "date": "The flight date is changed.", "rebuild": "The imagery layer is made again."}


def max_upload_gb():
    """The largest orthophoto taken as an upload (IMAGERY_MAX_UPLOAD_GB, 20)."""
    try:
        return max(0.0, float(setting("IMAGERY_MAX_UPLOAD_GB", "20")))
    except ValueError:
        return 20.0


def free_space(need, what):
    """Raises BadRequest, in plain words, when the drive does not have `need` bytes besides the reserve.
    One rule with scripts/imagery.sh and tools/imagery.py (need_room): an import needs 3 times the
    file's size and SPARE, an upload the bytes that are still to come as well."""
    free, keep = shutil.disk_usage(DATA if os.path.isdir(DATA) else ROOT).free, reserve_gb()
    if free - keep * GB < need:
        kept = f", and {keep:g} GB must stay free for the system" if keep else ""
        raise BadRequest(f"Not enough free storage. {what} about {need / GB:.1f} GB{kept}, but only {free / GB:.1f} GB is free.")


def imagery_items():
    """The orthophotos in the imagery layer, as tools/imagery.py lists them (data/imagery/index.json), from
    bottom to top: the oldest flight first; on one date, the earlier import first. Read from the file
    itself: tools/imagery.py needs GDAL and runs in the tools container only."""
    index = read_json(IMAGERY_INDEX, {})
    items = index.get("items") if isinstance(index, dict) else None
    items = [i for i in items if isinstance(i, dict) and isinstance(i.get("id"), str)] if isinstance(items, list) else []
    return sorted(items, key=lambda i: (str(i.get("date")), i.get("imported") or 0, i["id"]))


def imagery_in_step(items):
    """True when imagery.mbtiles was made from these orthophotos: it keeps their list in its metadata
    (in_step in tools/imagery.py). False after a run that was killed between the layer and the list;
    the next run of scripts/imagery.sh then makes the layer again."""
    if not os.path.exists(IMAGERY_LAYER):
        return not items
    try:
        db = sqlite3.connect(f"file:{IMAGERY_LAYER}?mode=ro", uri=True)
        row = db.execute("SELECT value FROM metadata WHERE name = 'fieldmap_items'").fetchone()
        db.close()
    except sqlite3.Error:
        return False
    return (row[0] if row else "[]") == json.dumps([[i["id"], i.get("date"), i.get("imported")] for i in items])


def imagery_incoming():
    """What is in data/imagery/incoming: the files ready for their import, and the unfinished uploads
    (<name>.part). A file that is still being copied in by hand is in neither (COPY_QUIET_S)."""
    ready, uploads, now = [], [], time.time()
    try:
        names = sorted(os.listdir(IMAGERY_INCOMING))
    except OSError:
        names = []
    for name in names:
        path = os.path.join(IMAGERY_INCOMING, name)
        try:
            st = os.stat(path)
        except OSError:
            continue
        if not os.path.isfile(path) or os.path.islink(path):
            continue
        if name.endswith(".part") and ORTHOPHOTO.fullmatch(name[:-5]):
            uploads.append({"file": name[:-5], "bytes": st.st_size})
        elif name.lower().endswith((".tif", ".tiff")) and (name in UPLOADED or now - st.st_mtime >= COPY_QUIET_S):
            # name_ok false: copied in by hand under a name the page cannot use; the page says to rename it.
            ready.append({"file": name, "bytes": st.st_size, "name_ok": bool(ORTHOPHOTO.fullmatch(name))})
    return ready, uploads


def imagery_status():
    """GET /api/imagery: all the Aerial Imagery section of the page shows. "busy": what runs now (busy), so
    that the page can say why its buttons wait; a script on the command line is told at the press only.
    Nothing here looks at the build lock (see busy): the page asks every few seconds."""
    items, job = imagery_items(), imagery_job_status()
    ready, uploads = imagery_incoming()
    in_step = imagery_in_step(items)
    # No alarm while a job is at work on the layer: the layer is written first and the list a moment later.
    if not in_step and job and job["state"] == "running":
        in_step = True
    try:
        size = os.path.getsize(IMAGERY_LAYER) if items else 0      # with no orthophotos: an empty file
    except OSError:
        size = 0
    free = shutil.disk_usage(DATA if os.path.isdir(DATA) else ROOT).free
    return {"items": list(reversed(items)), "incoming": ready, "uploads": uploads, "uploading": UPLOADING["file"],
            "bytes": size, "in_step": in_step, "busy": busy(lock=False), "free_gb": round(free / GB, 2),
            "max_upload_gb": max_upload_gb(), "part_mb": PART_MB, "job": job}


def map_imagery():
    """The orthophotos for the map (GET /api/mapdata, open to all), the newest on top first: the id, the name,
    the flight date, the bounds and the outline of each, and nothing else of the list (the name of the
    uploaded file and the sizes stay here). Read at each call: an import shows at once."""
    return [{k: i.get(k) for k in ("id", "name", "date", "bounds", "outline")} for i in reversed(imagery_items())]


# ---- the upload

def upload_mark(name):
    """What the server keeps of an unfinished upload: {"token", "total"}, in <name>.part.json beside the
    part, so that a restart of this service does not lose it. None when there is none."""
    mark = read_json(os.path.join(IMAGERY_INCOMING, name + ".part.json"), None)
    if isinstance(mark, dict) and isinstance(mark.get("token"), str) and mark["token"] and isinstance(mark.get("total"), int):
        return mark
    return None


def own_upload(name, token, total=None):
    """True when `token` is the one of the unfinished upload of this name (and `total` its size)."""
    mark = upload_mark(name)
    return bool(mark and isinstance(token, str) and secrets.compare_digest(mark["token"].encode(), token.encode())
                and (total is None or mark["total"] == total))


def forget_upload(name):
    try:
        os.remove(os.path.join(IMAGERY_INCOMING, name + ".part.json"))
    except OSError:
        pass


def upload_state(name, token=""):
    """GET /api/imagery/upload/<name>, with the upload's token in the header X-Upload-Token: the bytes
    the server has of this upload, and whether it is complete. "other": what the server has under
    this name is not the upload of this token (no token: every unfinished or finished file is another's)."""
    if not ORTHOPHOTO.fullmatch(name):
        raise BadRequest(FILE_NAME_RULE)
    try:
        have = os.path.getsize(os.path.join(IMAGERY_INCOMING, name + ".part"))
    except OSError:
        have = 0
    done = os.path.isfile(os.path.join(IMAGERY_INCOMING, name))
    other = (not token or UPLOADED.get(name) != token) if done else have > 0 and not own_upload(name, token)
    return {"offset": have, "done": done, "other": other}


def put_part(name, query, n, rfile, token=""):
    """One part of an upload: n bytes from rfile, added to data/imagery/incoming/<name>.part at `offset`;
    the part that reaches `total` makes it <name>. Gives (status code, answer, bytes of the part not
    read). Everything is checked before the first byte is read.

    One upload is one sender's. The part at offset 0, when the server has nothing of this name, starts
    it: the server makes a random token, keeps it with `total` (upload_mark) and gives it in the answer.
    Every later part carries it (X-Upload-Token). A part with the token at the wrong place gets 409
    with the offset the server has, so a broken upload carries on from there. A part with another
    token, none, or another total gets 409 with "error" and "other": it is not to be carried on."""
    if not ORTHOPHOTO.fullmatch(name):
        raise BadRequest(FILE_NAME_RULE)
    if n < 0:
        return 411, {"error": "The upload did not give its length."}, n
    if not 1 <= n <= PART_MAX:
        return 413, {"error": f"One part of an upload can have {PART_MAX >> 20} MB at most."}, n
    offset, total = (int(query.get(k, [""])[0]) for k in ("offset", "total"))
    if offset < 0 or total < 1 or offset + n > total:
        raise BadRequest("The parts of this upload do not fit its size. Start the upload again.")
    limit = max_upload_gb()
    if total > limit * GB:
        return 413, {"error": f"This file is larger than {limit:g} GB, the largest upload (IMAGERY_MAX_UPLOAD_GB). "
                              "Copy it to the server's import folder, data/imagery/incoming."}, n
    if not UPLOADS.acquire(blocking=False):
        raise BadRequest("Another upload is in progress. Start this one when it is complete.")
    try:
        part = os.path.join(IMAGERY_INCOMING, name + ".part")
        try:
            os.makedirs(IMAGERY_INCOMING, exist_ok=True)
            others = os.listdir(IMAGERY_INCOMING)
        except OSError:
            raise BadRequest("The server could not save the upload. Check the owner of the data folder.")
        # Also a name that differs in its capitals only: on some drives that is the same file.
        for other in others:
            if other != name + ".part" and other.lower() in (name.lower(), name.lower() + ".part"):
                raise BadRequest(f"The server already has a file with this name ({other}). "
                                 "Import it or delete it under Ready to Import, or rename your file.")
        have = os.path.getsize(part) if os.path.isfile(part) else 0
        first = offset == 0 and have == 0        # an empty part is nobody's: whoever sends its first bytes starts the upload
        if not first and not own_upload(name, token, total):
            return 409, {"error": NOT_THIS_UPLOAD, "other": True}, n
        if offset != have:
            return 409, {"offset": have}, n
        # At every part, for the bytes that are still to come: the drive fills from other work too.
        # At the first also the import: the tiles two times (tools/imagery.py checks that part again).
        if first:
            free_space(4 * total + SPARE, "The upload and its import need")
        else:
            free_space(total - offset, "The rest of the upload needs")
        UPLOADING["file"] = name
        try:
            if first:
                token = secrets.token_urlsafe(16)
                write_json(part + ".json", {"token": token, "total": total})
            fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o644)
        except OSError:
            raise BadRequest("The server could not save the upload. Check the owner of the data folder.")
        left, full, slow = n, False, False
        # The whole part has a time limit, and each read gives what has arrived (read1): a read that
        # waits for all its bytes would start the connection's own limit again with every byte.
        limit = time.monotonic() + max(60, n / PART_MIN_RATE)
        try:
            while left:
                if time.monotonic() > limit:
                    slow = True
                    break
                try:
                    data = rfile.read1(min(65536, left))
                except OSError:
                    data = b""                   # the sender has gone, or sent nothing for a minute
                if not data:
                    break
                try:
                    view = memoryview(data)
                    while view:
                        view = view[os.write(fd, view):]
                except OSError:
                    full = True
                    left -= len(data)
                    break
                left -= len(data)
            if left or full:
                os.ftruncate(fd, offset)         # half a part never counts: the next try starts at its first byte
                if full:
                    return 400, {"error": "The server could not save the upload. Is its drive full?"}, left
                if slow:
                    # Nothing more is read: the connection is closed with the answer (do_PUT).
                    return 400, {"error": "A part of the upload did not arrive in time: the connection is too slow, or it stopped. "
                                          "Select the same file again. The upload continues from where it stopped."}, -1
                return 400, {"error": "The upload stopped before the end of a part."}, 0
            os.fsync(fd)
        finally:
            os.close(fd)
        answer = {"ok": True, "offset": offset + n, **({"token": token} if first else {})}
        if offset + n < total:
            return 200, answer, 0
        os.replace(part, os.path.join(IMAGERY_INCOMING, name))
        forget_upload(name)
        UPLOADED[name] = token
        return 200, {**answer, "done": True}, 0
    finally:
        UPLOADING["file"] = None
        UPLOADS.release()


# ---- what the page asks for

def imagery_item(ident):
    """The orthophoto with this id; BadRequest when it is not an id, or not in the list."""
    ident = str(ident or "")
    if re.fullmatch(r"[0-9a-f]{12}", ident):
        for item in imagery_items():
            if item["id"] == ident:
                return item
    raise BadRequest("This orthophoto is not in the imagery layer anymore. Reload the page.")


def imagery_name(text):
    """A name as tools/imagery.py keeps it: one line, 80 characters at most. Not "-" first, so that it
    is never read as an option, and no control characters."""
    name = " ".join(str(text or "").split())[:80].strip()
    if not name:
        raise BadRequest("The name is empty.")
    if name.startswith("-") or any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise BadRequest("The name cannot start with \"-\" or have control characters.")
    return name


def imagery_date(text):
    text = str(text or "").strip()
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            raise ValueError
        return datetime.date.fromisoformat(text).isoformat()
    except ValueError:
        raise BadRequest("The flight date must be written as YEAR-MONTH-DAY, for example 2026-05-01.")


def imagery_file(name):
    """The path of a file in data/imagery/incoming that the page named; BadRequest when it is not there."""
    name = str(name or "")
    base = name[:-5] if name.endswith(".part") else name
    path = os.path.join(IMAGERY_INCOMING, name)
    if not ORTHOPHOTO.fullmatch(base) or os.path.islink(path) or not os.path.isfile(path):
        raise BadRequest(FILE_GONE)
    return path


def write_imagery_index(index):
    """As write_index in tools/imagery.py: the whole file, on the drive, then in place at once."""
    with open(IMAGERY_INDEX + ".tmp", "w") as f:
        json.dump(index, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(IMAGERY_INDEX + ".tmp", IMAGERY_INDEX)


def rename_imagery(ident, name):
    """A new name, written at once: the name is in the list and in the orthophoto's own entry, not in the tiles, so no job and no
    restart of the tile server. With the build lock, which scripts/imagery.sh holds when it writes the list."""
    refuse_if_busy("Change the name when it has finished.")
    lock = build_lock()
    if lock is None:
        raise BadRequest(COMMAND_LINE + " Change the name when it has finished.")
    try:
        index = read_json(IMAGERY_INDEX, {})
        for item in index.get("items", []):
            if item.get("id") == ident:
                item["name"] = name
                break
        else:
            raise BadRequest("This orthophoto is not in the imagery layer anymore. Reload the page.")
        try:
            write_imagery_index(index)
        except OSError:
            raise BadRequest("The server could not save the name. Check the owner of the data folder.")
        # Also in the orthophoto's own file, from which "imagery.sh rebuild" makes a lost list again
        # (tools/imagery.py, keep_entry).
        try:
            db = sqlite3.connect(f"file:{os.path.join(IMAGERY, 'items', ident + '.mbtiles')}?mode=rw", uri=True, timeout=10)
            db.execute("DELETE FROM metadata WHERE name = 'fieldmap_item'")
            db.execute("INSERT INTO metadata VALUES ('fieldmap_item', ?)", (json.dumps(item),))
            db.commit()
            db.close()
        except sqlite3.Error:
            pass
    finally:
        lock.close()


def imagery_post(what, body):
    """POST /api/imagery/<what>: the answer, or None for an address that is not one. Everything a job
    gets is checked here, before anything starts. Call with LOCK held."""
    job = imagery_job_status()
    if what == "cancel":
        cancel_job(job, IMAGERY_RUN)
        return {"ok": True}
    if what == "discard":
        path = imagery_file(body.get("file"))
        name = os.path.basename(path)
        if name.endswith(".part"):
            if UPLOADING["file"] == name[:-5]:
                raise BadRequest("This file is being uploaded. Press Cancel Upload first.")
            # An upload that is arriving is deleted by its own page only ("token"); one that has stopped,
            # or has no bytes yet (its first part broke, and no page has its token), by anyone.
            if (os.path.getsize(path) and not own_upload(name[:-5], body.get("token"))
                    and time.time() - os.path.getmtime(path) < UPLOAD_QUIET_S):
                raise BadRequest("This upload is in progress from another page. You can delete it when it has stopped for one minute.")
        else:
            if job and job["state"] == "running" and job["request"].get("file") == name:
                raise BadRequest("This file is being imported. Cancel the import first.")
            # Nothing of this page runs, but the build lock is held: scripts/imagery.sh on the command
            # line may be importing this very file. A press, not a poll: it may look at the lock.
            if not busy(lock=False) and build_locked():
                raise BadRequest(COMMAND_LINE + " Delete the file when it has finished.")
        try:
            os.remove(path)
        except OSError:
            raise BadRequest("The server could not delete the file. Check the owner of the data folder.")
        if name.endswith(".part"):
            forget_upload(name[:-5])
        UPLOADED.pop(name, None)
        return {"ok": True}
    if what == "rename":
        item, name = imagery_item(body.get("id")), imagery_name(body.get("name"))
        rename_imagery(item["id"], name)
        return {"ok": True, "name": name}
    if what == "import":
        path = imagery_file(body.get("file"))
        file = os.path.basename(path)
        if file.endswith(".part"):
            raise BadRequest(FILE_GONE)
        if file not in UPLOADED and time.time() - os.path.getmtime(path) < COPY_QUIET_S:
            raise BadRequest("This file is still being copied to the server. Import it when the copy is complete.")
        # Both may be empty: the importer then takes the file's name, and the date the file itself carries.
        name = imagery_name(body["name"]) if str(body.get("name") or "").strip() else ""
        date = imagery_date(body["date"]) if str(body.get("date") or "").strip() else ""
        request, label = {"file": file, "name": name, "date": date}, name or file
    elif what == "remove":
        item = imagery_item(body.get("id"))
        request, label = {"id": item["id"]}, item.get("name") or ""
    elif what == "date":
        item = imagery_item(body.get("id"))
        request, label = {"id": item["id"], "date": imagery_date(body.get("date"))}, item.get("name") or ""
    elif what == "rebuild":
        request, label = {}, ""
    else:
        return None
    refuse_if_busy("Try again when it has finished.")
    if not shutil.which("docker"):
        raise BadRequest("Docker is not installed on the server. Aerial Imagery requires Docker.")
    if what == "import":
        # As tools/imagery.py counts (the tiles two times, with room): refused here at once, not by a job.
        free_space(3 * os.path.getsize(path) + SPARE, "The import needs")
    start_imagery(what, label, request)
    return {"ok": True}


# ---- the imagery job

def imagery_command(action, request):
    """The arguments of scripts/imagery.sh for a job. Each value was checked by imagery_post and is one
    argument: the file with its folder (never a bare name, which could be a file elsewhere), the
    name only behind --name=."""
    if action == "import":
        args = ["import", os.path.join(IMAGERY_INCOMING, request["file"])]
        if request.get("name"):
            args.append("--name=" + request["name"])
        if request.get("date"):
            args.append("--date=" + request["date"])
        return args
    if action == "remove":
        return ["remove", request["id"]]
    if action == "date":
        return ["date", request["id"], request["date"]]
    return ["rebuild"]


def start_imagery(action, label, request):
    """Starts an imagery job as its own process, as start_build does. label: the orthophoto's name, for the page."""
    os.makedirs(ADMIN, exist_ok=True)
    if os.path.exists(CANCEL):
        os.remove(CANCEL)
    # "started" with its thousandths: two short jobs within one second are still two logs (imagery_progress).
    job = {"state": "running", "pid": None, "started": round(time.time(), 3), "action": action, "label": label,
           "request": request}
    write_json(IMAGERY_JOB, job)
    with open(IMAGERY_LOG, "w") as log:
        proc = subprocess.Popen([sys.executable, os.path.abspath(__file__), IMAGERY_RUN], cwd=ROOT, stdout=log,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    job["pid"] = proc.pid
    write_json(IMAGERY_JOB, job)


def imagery_job_status():
    """The running or last imagery job (None before the first): its record, with how far its log says it is."""
    job = read_json(IMAGERY_JOB, None)
    if not job:
        return None
    # Not yet "ready": its process may still be starting, and has no command line of its own to show for a moment.
    starting = not job.get("ready") and time.time() - job.get("started", 0) < 30
    if job["state"] == "running" and not starting and not is_build_process(job.get("pid"), IMAGERY_RUN):
        job.update(state="failed", message="The work on the aerial imagery stopped unexpectedly. Was the server shut down? "
                                           "The next change of the aerial imagery checks the imagery layer first, and repairs it.")
        write_json(IMAGERY_JOB, job)
        # It may have been killed while it wrote the layer: take that back now, not at the next change only.
        threading.Thread(target=settle_idle, daemon=True).start()
    job["progress"] = imagery_progress(job["started"])
    job["log_size"] = _imagery_log["offset"]
    return job


_imagery_log = {"job": None, "offset": 0, "rest": b"", "step": None, "done": None, "total": None}
IMAGERY_STEP = re.compile(r"Step (\d+)/(\d+)")
IMAGERY_BLOCKS = re.compile(r"\s*(\d+)/(\d+) blocks")


def imagery_progress(job_started):
    """How far the log says an import is: tools/imagery.py prints "Step 1/2", then "N/M blocks" as the
    tiles are written (tools/tilewriter.py), then "Step 2/2". Only what was added since the last call
    is read. None for what the log has not said (the other jobs print no steps)."""
    with LOG_READ:
        return _imagery_progress(job_started)


def _imagery_progress(job_started):
    s = _imagery_log
    if s["job"] != job_started:
        s.update(job=job_started, offset=0, rest=b"", step=None, done=None, total=None)
    try:
        with open(IMAGERY_LOG, "rb") as f:
            f.seek(s["offset"])
            data = f.read()
    except OSError:
        data = b""
    s["offset"] += len(data)
    lines = (s["rest"] + data).split(b"\n")
    s["rest"] = lines.pop()[-4096:]
    for line in lines:
        text = line.decode("utf-8", "replace")
        m = IMAGERY_STEP.match(text)
        if m:
            s.update(step=int(m.group(1)), done=None, total=None)
            continue
        m = IMAGERY_BLOCKS.match(text)
        if m:
            s.update(done=int(m.group(1)), total=int(m.group(2)))
    return {"step": s["step"], "steps": 2, "done": s["done"], "total": s["total"]}


def settle_layer():
    """When the importer was killed while it wrote imagery.mbtiles, SQLite's journal stays beside the
    file, and SQLite takes the half-written change back the next time the file is opened for writing.
    The tile server only reads the file (a read-only folder) and cannot do that itself: until then it
    cannot read the layer at all. So it is done here: after a job that was stopped or failed (once
    its containers have gone), before a job starts, and when nobody is at work on the layer
    (settle_idle). tools/imagery.py does the same at the start of each run (settle). Call with the
    build lock held. True when there was a journal."""
    hot = os.path.exists(IMAGERY_LAYER + "-journal")
    try:
        db = sqlite3.connect(f"file:{IMAGERY_LAYER}?mode=rw", uri=True, timeout=10)
        db.execute("SELECT count(*) FROM metadata").fetchone()
        db.close()
        # A journal that is still there held nothing to take back, and SQLite leaves it (tools/imagery.py, settle).
        if os.path.exists(IMAGERY_LAYER + "-journal"):
            os.remove(IMAGERY_LAYER + "-journal")
    except (sqlite3.Error, OSError):
        pass
    return hot


def settle_idle():
    """settle_layer for a layer nobody is at work on: at the start of this service (the server was
    shut down in the middle of a change) and for a job whose process is gone. With the build lock; when
    another holds it, that one is at work on the layer and settles it itself. The tile server, which
    could not read the layer until now, is restarted."""
    lock = build_lock()
    if lock is None:
        return
    try:
        hot = settle_layer()
    finally:
        lock.close()
    if hot and shutil.which("docker"):
        restart_tileserver()


def run_imagery_job():
    """The imagery job itself (the "run-imagery-job" process): scripts/imagery.sh, then the tile server.
    The services of FIELDMAP_PAUSE_UNITS are not stopped for it."""
    job = read_json(IMAGERY_JOB, {})
    action, request = job["action"], job["request"]
    child = None
    ending = []                        # set once imagery.sh has finished, or a Cancel is being handled: nothing is left to stop

    def layer_file():
        try:
            st = os.stat(IMAGERY_LAYER)
            return st.st_ino, st.st_mtime_ns, st.st_size
        except OSError:
            return None

    def shown(message):
        """After a job that did not finish: the script may have changed the layer all the same, or put
        a new file in its place (it repairs the layer before it looks at the request). The tile
        server then still has the old one: restart it. Gives the message, with what did not work."""
        if layer_file() == before or restart_tileserver():
            return message
        return message + " But the map server did not restart. On the server, run: docker compose up -d"

    def stop(*_):
        if ending:
            return
        ending.append(True)            # a second Cancel does not interrupt this
        # Canceled: the script first, then the container it started, which does not stop by itself.
        if child and child.poll() is None:
            os.killpg(child.pid, signal.SIGTERM)
        if not stop_containers():
            finish("failed", "Cancel did not stop the work: its container is still running on the server. "
                             "Restart the server, then check the list of the orthophotos.")
        settle_layer()
        finish("cancelled", shown("Canceled. The list shows what the imagery layer holds now."))

    def finish(state, message):
        job.update(state=state, message=message, finished=int(time.time()))
        write_json(IMAGERY_JOB, job)
        sys.exit(0)

    print(f"Map Builder: aerial imagery, {action}{' of ' + job['label'] if job.get('label') else ''}", flush=True)
    # The build lock first, as a map build: imagery.sh shares it (the environment and the open file below).
    lock = build_lock()
    if lock is None:
        finish("failed", "It did not start: a build or an imagery change, started on the server's command line, "
                         "is in progress. The imagery layer did not change. Try again when it has finished.")
    if pi_mode() and build_memory_gb():
        print(f"Pi mode: at most {build_memory_gb():g} GB of RAM for this.", flush=True)
    # The layer's file as the tile server has it now; then what an earlier run that was killed left half-written.
    before = layer_file()
    settle_layer()
    signal.signal(signal.SIGTERM, stop)
    job["pid"] = os.getpid()
    job["ready"] = True
    write_json(IMAGERY_JOB, job)
    if os.path.exists(CANCEL):             # Cancel was pressed before this process could hear it
        stop()
    # IMAGERY_NO_HINT: imagery.sh then does not say "restart the tile server"; that is done below.
    env = dict(os.environ, FIELDMAP_BUILD_LOCKED="1", IMAGERY_NO_HINT="1")
    os.nice(10)
    with cancel_waits():
        child = start_script([os.path.join(ROOT, "scripts", "imagery.sh"), *imagery_command(action, request)], env, lock)
    code = child.wait()
    ending.append(True)
    if code != 0:
        stop_containers(quiet=1)           # none is left after the script, as a rule
        settle_layer()
        # Exit code 2: the importer refused (not an orthophoto, no such id...) and said why in one line.
        said = []
        if code == 2:
            with open(IMAGERY_LOG, errors="replace") as f:
                said = re.findall(r"^Error: (.+)$", f.read(), re.M)
        finish("failed", shown(said[-1] if said else "It failed. The log shows the error. The list shows what the imagery layer holds now."))
    if not restart_tileserver():
        finish("done", IMAGERY_DONE[action] + " But the map server did not restart. On the server, run: docker compose up -d")
    finish("done", IMAGERY_DONE[action])


# ---------- Software Update ----------

# When this page last touched the request file (a run that has not started yet shows as "requested").
UPDATE_REQUESTED = {"at": None}


def update_config():
    return updater.Config(ROOT, pwd.getpwuid(os.stat(ROOT).st_uid).pw_name, DATA, drop=[])


def update_building(lock=True):
    """Why an update cannot start now (a build, an imagery job or Free Up Storage holds the build lock), or None.
    lock=False: without a look at the build lock itself, for the page's poll (see busy)."""
    why = busy(update=False, lock=lock)
    return why and why + " Update when it has finished."


def update_busy():
    """True while an update has been asked for or is running (a build then does not start)."""
    return updater.busy(updater.state_of(update_config(), UPDATE_REQUESTED["at"])[0])


def update_status(lock=True):
    """lock=False for GET /api/update, which the page asks every few seconds: a script on the command
    line is then told at the press only (start_update asks with the lock)."""
    cfg = update_config()
    git = updater.Git(ROOT)
    state, run = updater.state_of(cfg, UPDATE_REQUESTED["at"])
    out = {"installed": updater.installed(), "version": updater.version(git), "state": state, "busy": updater.busy(state),
           "step": run.get("step", ""), "message": run.get("message", ""), "started": run.get("started"), "finished": run.get("finished"),
           "from": run.get("from"), "to": run.get("to"), "now": time.time(),
           "log": updater.log_tail(cfg) if state != "idle" else [],
           "by_hand": ("git pull --ff-only && sudo ./scripts/install-nginx.sh" if setting("FIELDMAP_NGINX_DIR")
                       else "git pull --ff-only && ./scripts/install.sh")}
    out.update(branch="", upstream="", ahead=0, behind=0, changed=[], problem=None, checked=None)
    if out["version"]:
        found = updater.assess(git)
        out.update({k: found[k] for k in ("branch", "upstream", "ahead", "behind", "changed", "problem")})
        out["checked"] = updater.checked_at(git)
    blocked = None
    if not out["installed"]:
        blocked = "Software Update is not set up on this server yet."
    elif not out["version"]:
        blocked = "This server's software is not a git clone, so it cannot update itself."
    elif out["busy"]:
        blocked = None
    else:
        blocked = out["problem"] or update_building(lock)
    out["blocked"] = blocked
    out["can_start"] = out["installed"] and bool(out["version"]) and not out["busy"] and blocked is None
    # The one result area of the page: its icon's kind, heading, sentence, and whether the log is open.
    out["result"] = updater.describe(state, run, out["version"], blocked, out["installed"])
    return out


def start_update():
    """Update Now: touch the request file. Call with LOCK held. Nothing of the request is read."""
    if update_busy():
        raise BadRequest("An update is already running.")
    status = update_status()
    if not status["can_start"]:
        raise BadRequest(status["blocked"] or "The update cannot start now.")
    os.makedirs(ADMIN, exist_ok=True)
    UPDATE_REQUESTED["at"] = time.time()           # before the file: the helper's start is then after it
    with open(update_config().request_file, "w") as f:
        f.write(f"{UPDATE_REQUESTED['at']}\n")


# ---------- the web server ----------

SESSIONS, TRIES = set(), []
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".json": "application/json", ".svg": "image/svg+xml"}


def pin():
    """The code the page asks for, when ADMIN_PIN sets one; None (the default) for an open page."""
    return os.environ.get("ADMIN_PIN") or None


class Handler(BaseHTTPRequestHandler):
    server_version = "fieldmap-admin"

    def log_message(self, *_):
        pass

    def send(self, code, body, ctype="application/json", headers=()):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def signed_in(self):
        if pin() is None:
            return True
        jar = cookies.SimpleCookie(self.headers.get("Cookie", ""))
        return "fm_admin" in jar and jar["fm_admin"].value in SESSIONS

    def same_origin(self, strict=False):
        # Only this page's own requests: no other site as the sender. strict (an upload): the sender
        # must say where the request came from, as a browser always does for a PUT.
        origin = self.headers.get("Origin")
        if (origin or strict) and urlparse(origin or "").netloc != self.headers.get("Host"):
            raise BadRequest("This request did not come from the Map Builder page.")

    def body(self):
        # Only this page's own requests: a JSON body, and no other site as the sender.
        self.same_origin()
        if "application/json" not in self.headers.get("Content-Type", ""):
            raise BadRequest("Expected JSON.")
        n = int(self.headers.get("Content-Length", 0))
        if n > 100_000:
            raise BadRequest("The request is too large.")
        value = json.loads(self.rfile.read(n) or b"{}")
        if not isinstance(value, dict):
            raise BadRequest("Expected a JSON object.")
        return value

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/api/mapdata":
            return self.send(200, {"layers": map_data(), "regions": built_regions(), "areas": layer_areas(),
                                  "first": first_visit(), "imagery": map_imagery()})     # open, like the map: only what the layers hold
        if url.path == "/api/status":
            if not self.signed_in():
                return self.send(401, {"error": "pin"})
            return self.send(200, status())
        if url.path == "/api/first-visit":
            if not self.signed_in():
                return self.send(401, {"error": "pin"})
            return self.send(200, {"view": first_visit()})
        if url.path == "/api/cleanup":
            if not self.signed_in():
                return self.send(401, {"error": "pin"})
            return self.send(200, cleanup_status())
        if url.path == "/api/update":
            if not self.signed_in():
                return self.send(401, {"error": "pin"})
            return self.send(200, update_status(lock=False))
        if url.path == "/api/imagery":
            if not self.signed_in():
                return self.send(401, {"error": "pin"})
            return self.send(200, imagery_status())
        if url.path.startswith(UPLOAD_PATH):
            if not self.signed_in():
                return self.send(401, {"error": "pin"})
            try:
                return self.send(200, upload_state(unquote(url.path[len(UPLOAD_PATH):]), self.headers.get(UPLOAD_TOKEN) or ""))
            except BadRequest as e:
                return self.send(400, {"error": str(e)})
        if url.path in ("/api/log", "/api/imagery/log"):
            if not self.signed_in():
                return self.send(401, {"error": "pin"})
            try:
                start = max(0, int(parse_qs(url.query).get("from", ["0"])[0] or 0))
            except ValueError:
                start = 0
            try:
                with open(LOG if url.path == "/api/log" else IMAGERY_LOG, "rb") as f:
                    f.seek(start)
                    text = f.read(200_000)
            except OSError:
                text = b""
            return self.send(200, {"from": start, "next": start + len(text), "text": text.decode(errors="replace")})
        name = "index.html" if url.path in ("/", "") else url.path.lstrip("/")
        path = os.path.join(STATIC, name)
        if not os.path.isfile(path):
            path = os.path.join(SHARED, name)       # the look and the header every page shares
        ext = os.path.splitext(name)[1]
        if "/" in name or ".." in name or ext not in TYPES or not os.path.isfile(path):
            return self.send(404, {"error": "not found"})
        with open(path, "rb") as f:
            self.send(200, f.read(), TYPES[ext])

    def do_POST(self):
        url = urlparse(self.path)
        try:
            body = self.body()
            if url.path == "/api/login":
                now = time.time()
                TRIES[:] = [t for t in TRIES if now - t < 60]
                if len(TRIES) >= 8:
                    return self.send(429, {"error": "Too many attempts. Wait one minute, then try again."})
                TRIES.append(now)
                if not secrets.compare_digest(str(body.get("pin", "")).strip().encode(), (pin() or "").encode()):
                    return self.send(403, {"error": "Incorrect Access Code."})
                token = secrets.token_urlsafe(24)
                SESSIONS.add(token)
                return self.send(200, {"ok": True}, headers=[("Set-Cookie", f"fm_admin={token}; Path=/; HttpOnly; SameSite=Strict")])
            if not self.signed_in():
                return self.send(401, {"error": "pin"})
            if url.path == "/api/cancel":
                cancel_build()
                return self.send(200, {"ok": True})
            if url.path == "/api/first-visit":
                return self.send(200, {"view": set_first_visit(body)})
            if url.path == "/api/cleanup":
                with LOCK:
                    start_cleanup()
                return self.send(200, {"ok": True})
            if url.path == "/api/update":
                with LOCK:
                    start_update()
                return self.send(200, {"ok": True})
            if url.path.startswith("/api/imagery/"):
                with LOCK:
                    answer = imagery_post(url.path[len("/api/imagery/"):], body)
                if answer is not None:
                    return self.send(200, answer)
            if url.path in ("/api/estimate", "/api/build"):
                regions, layers, options = check_selection(body)
                est = estimate(regions, layers, options)
                if url.path == "/api/estimate":
                    return self.send(200, est)
                with LOCK:
                    refuse_if_busy("Start the build when it has finished.")
                    if not shutil.which("docker"):
                        raise BadRequest("Docker is not installed on the server. The build requires Docker.")
                    check_build(est, body)
                    start_build(regions, layers, options)
                return self.send(200, {"ok": True})
            self.send(404, {"error": "not found"})
        except BadRequest as e:
            self.send(400, {"error": str(e)})
        except ValueError:
            self.send(400, {"error": "The server could not read the request."})

    def do_PUT(self):
        """One part of an orthophoto: PUT /api/imagery/upload/<name>?offset=N&total=BYTES, after the first
        part with the upload's token in X-Upload-Token (put_part)."""
        url = urlparse(self.path)
        conn = getattr(self, "connection", None)        # the tests' handler has none
        if conn is not None:
            conn.settimeout(60)                         # a sender that stalls does not hold the upload for ever
        try:
            left = int(self.headers.get("Content-Length", ""))
        except ValueError:
            left = -1
        try:
            if not url.path.startswith(UPLOAD_PATH):
                code, answer = 404, {"error": "not found"}
            else:
                self.same_origin(strict=True)
                if not self.signed_in():
                    code, answer = 401, {"error": "pin"}
                else:
                    code, answer, left = put_part(unquote(url.path[len(UPLOAD_PATH):]), parse_qs(url.query), left, self.rfile,
                                                  self.headers.get(UPLOAD_TOKEN) or "")
        except BadRequest as e:
            code, answer = 400, {"error": str(e)}
        except ValueError:
            code, answer = 400, {"error": "The server could not read the request."}
        # What is left of a refused part is read first, and dropped: the web front passes a part on
        # as it arrives, and gives an error of its own when the answer comes before the part's end.
        # For a minute at most; a part that was too slow is not read on at all.
        limit = time.monotonic() + 60
        try:
            while 0 < left <= PART_MAX and time.monotonic() < limit:
                data = self.rfile.read1(min(65536, left))
                if not data:
                    break
                left -= len(data)
            if left:
                self.close_connection = True            # the rest of the part is not a next request
            self.send(code, answer)
        except OSError:
            pass                                        # the sender has gone


LOCK = threading.Lock()


class SocketServer(ThreadingHTTPServer):
    """The same server on a Unix socket (a file) instead of a network port."""
    address_family = socket.AF_UNIX

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "fieldmap-admin", 0


def serve():
    # The web front (the nginx container, web/nginx.conf) passes /mapadmin/ on to this socket,
    # which it sees through a mounted folder: the page then needs no port of its own, and no
    # firewall rule. ADMIN_PORT adds a port, for a machine that runs no web front.
    try:
        os.makedirs(ADMIN, exist_ok=True)
        if os.path.exists(SOCKET):
            os.remove(SOCKET)
        servers = [SocketServer(SOCKET, Handler)]
    except PermissionError:
        # Docker makes a missing folder it mounts, owned by root (docker-compose.yml mounts this
        # one into the web container).
        sys.exit(f"Error: {ADMIN} belongs to another user (often root, when Docker made it).\n"
                 f"Fix it with:  sudo chown -R $(id -un) {ADMIN}   (scripts/install.sh does this too)")
    os.chmod(SOCKET, 0o666)             # nginx runs as another user
    # Services a build stopped and did not start again (it was killed): start them now.
    job = job_status()
    if not job or job["state"] != "running":
        restore_services()
    # An imagery change that the last shutdown cut off: see settle_idle.
    threading.Thread(target=settle_idle, daemon=True).start()
    print("Map Builder: http://<server address>/mapadmin/", flush=True)
    port = os.environ.get("ADMIN_PORT") or os.environ.get("PORT")
    if port:
        servers.append(ThreadingHTTPServer((os.environ.get("ADMIN_HOST", "0.0.0.0"), int(port)), Handler))
        print(f"        and: http://<this device's address>:{port}/", flush=True)
    print("It asks for the PIN in ADMIN_PIN." if pin() else
          "Open to everyone who can reach this device (ADMIN_PIN=<code> makes it ask for a code).", flush=True)
    for server in servers[1:]:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        servers[0].serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if os.path.exists(SOCKET):
            os.remove(SOCKET)


if __name__ == "__main__":
    if sys.argv[1:] == ["serve"]:
        serve()
    elif sys.argv[1:] == ["run-job"]:
        run_job()
    elif sys.argv[1:] == [IMAGERY_RUN]:
        run_imagery_job()
    else:
        sys.exit(__doc__)

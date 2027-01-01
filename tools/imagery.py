#!/usr/bin/env python3
"""Aerial imagery: orthophotos (GeoTIFF, as WebODM makes them from a drone flight) imported one
by one into a single imagery layer that grows with each import.

    python3 tools/imagery.py import <file.tif> [--name NAME] [--date YYYY-MM-DD] [--keep]
    python3 tools/imagery.py remove <id>
    python3 tools/imagery.py rename <id> <name>
    python3 tools/imagery.py date <id> <YYYY-MM-DD>
    python3 tools/imagery.py rebuild
    python3 tools/imagery.py list

scripts/imagery.sh runs this in the tools container (GDAL). The files, under the data folder:

    imagery/items/<id>.mbtiles   the tiles of one flight, every zoom, see-through outside the photo
    imagery/index.json           the flights: id, name, flight date, outline, zooms, sizes
    imagery/incoming/            orthophotos that wait for their import
    imagery/tmp/                 a flight's tiles while they are written
    imagery.mbtiles              the layer the tile server reads: all the flights merged

The flights' own files are the source; imagery.mbtiles is made from them and can always be made
again (rebuild). The merge works tile by tile, with one rule at every zoom: of the flights that
have the tile, the one with the newest flight date is on top (the later import, on the same date),
and the older ones show where it is see-through. So an import touches only the tiles of the new
flight, whatever the size of the layer; removing a flight, or changing its date, works the same
tiles out again without it, or in the new order. A tile that only one flight has is copied as it
is; only tiles where flights meet are put together and encoded again, always from the flights'
own tiles, never from the merged ones, so nothing degrades with time.

Where flights overlap, the upper one does not end in a hard line: it fades into the one under it
over the last IMAGERY_BLEND_M meters (10) before its own edge. Each flight has a weight for that:
0 at the edge of its picture, 1 from that distance inside (at most an eighth of the photo's
shorter side). It is worked out once, from the photo's outline at a small size, and kept with the
flight's tiles (the table "weights": only for tiles where it is not 1 all over; one value for
each 4 x 4 pixels). Over a flight
with weight u, the upper one with weight w counts max(w, 1 - u): so it also takes over fully
where the lower one ends, and nothing jumps at either edge. 0 meters gives hard edges.

A change is written to imagery.mbtiles in one transaction, then to the index. The merged file
keeps, in its metadata, the flights it was made from: when that is not what the index says (a
run that was killed between the two), the next run makes the merged file again from the index.
A run that was killed in the transaction leaves SQLite's journal beside the file: every run opens
the file for writing first, which takes the half-written change back (settle).

Each flight's file also keeps the flight's own entry of the index in its metadata (the row
"fieldmap_item": name, flight date, import time, bounds, outline, zooms, sizes), written at the
import and at each change of the name or the date. So the index can be made again from the
flights' files when it is lost: a missing or unreadable index.json beside flights' files is
refused (it does not mean "no flights", and nothing is deleted), and "rebuild" then writes the
index again from those rows before it makes the layer. A flight whose own file is lost is named in
a refusal; "remove <id>" takes it out of the index, and the layer is made again from the others.

The orthophoto is a file from outside. Only GDAL's GeoTIFF driver may open it (a VRT could name
any file on the machine), it must be georeferenced, and 8-bit color with or without transparency.
A name with no folder is a file in imagery/incoming/, never one in the working folder, and only a
file in imagery/incoming/ is deleted after its import: a file given with another folder stays.

Storage: one rule, the same in scripts/imagery.sh and the Map Builder (free_space in
tools/admin-server.py). An import needs 3 times the file's size and 200 MB, besides
BUILD_RESERVE_GB, which stays free for the system. The tiles follow the pixels, not the file's
size (a file of repeating content is small), so the importer also counts the tiles the photo can
give at its zooms, each at its worst size, and refuses a photo that cannot fit or has more than
MAX_PIXELS pixels. While the tiles are written it looks at the free storage between blocks and
stops before the drive is full.
"""
import argparse
import datetime
import json
import math
import os
import re
import shutil
import sqlite3
import sys
import time
import uuid
import zlib

import numpy as np
from osgeo import gdal, ogr, osr

import tilewriter

gdal.UseExceptions()
ogr.UseExceptions()

MIN_ZOOM = 10                        # every flight goes down to here: a layer of many small flights shows from far
MAX_ZOOM = 21                        # IMAGERY_MAX_ZOOM: the deepest zoom kept, whatever the photo has
QUALITY = 80                         # IMAGERY_QUALITY: WebP quality
WEIGHT_CELL = 4                      # pixels a side that share one weight value in a flight's tiles
BLEND_M = 10                         # IMAGERY_BLEND_M: meters over which a flight fades into the one under it
Z0_PIXEL = 2 * tilewriter.ORIGIN / tilewriter.TILE       # meters a pixel at zoom 0, at the equator
SCHEMA = """
CREATE TABLE metadata (name TEXT, value TEXT);
CREATE TABLE tiles (zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB);
CREATE UNIQUE INDEX tile_index ON tiles (zoom_level, tile_column, tile_row);
"""
WEIGHTS = """
CREATE TABLE weights (zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, weight BLOB);
CREATE UNIQUE INDEX weight_index ON weights (zoom_level, tile_column, tile_row);
"""
STAMP = "fieldmap_items"             # in the merged file's metadata: the flights it was made from
ITEM = "fieldmap_item"               # in a flight's own metadata: its entry of the index (repair_index)
GB = 1024 ** 3
MAX_PIXELS = 10_000_000_000          # the largest orthophoto taken: 100,000 x 100,000 pixels, 5 km a side at 5 cm
TILE_BYTES = 60_000                  # a tile at its worst, up to quality 80: a picture of noise (tile_bytes)
SPARE = 200 << 20                    # room an import has besides what it is counted to need
LOW = 50 << 20                       # the free storage, besides the reserve, under which a long write stops
MERGE_CACHE_MB = 256                 # SQLite's page cache for a change of the merged file (change)

_native = {}                         # for the worker processes: the photo's pixel in Web Mercator meters, its weight file


class Refused(Exception):
    """The file, or the request, is not one this tool takes: the text says why, for the user."""


class IndexLost(Refused):
    """index.json is missing or cannot be read, and flights' files are there (read_index)."""


def setting(name, default):
    try:
        value = int(os.environ.get(name, "") or default)
    except ValueError:
        value = -1
    if value < 0:
        raise Refused(f"{name} must be a whole number.")
    return value


# ---------------------------------------------------------------- the storage

def reserve():
    """The bytes of the drive that stay free for the system: BUILD_RESERVE_GB, as for a map build
    (5 in Pi mode; scripts/lib.sh sets it and scripts/imagery.sh passes it on)."""
    try:
        return max(0.0, float(os.environ.get("BUILD_RESERVE_GB") or 0)) * GB
    except ValueError:
        return 0.0


def free(data):
    """The bytes imagery may still use on the data drive: what is free, less the reserve."""
    return shutil.disk_usage(data).free - reserve()


def need_room(data, need, what):
    """Refused, in the Map Builder's words, when the drive does not have `need` bytes besides the reserve."""
    have, keep = free(data), reserve()
    if have < need:
        kept = f", and {keep / GB:g} GB must stay free for the system" if keep else ""
        raise Refused(f"Not enough free storage. {what} about {need / GB:.1f} GB{kept}, "
                      f"but only {(have + keep) / GB:.1f} GB is free.")


def room_left(data):
    """Between the blocks of a long write: Refused before the drive is full."""
    if free(data) < LOW:
        raise Refused("The server's storage is nearly full, so the work on the aerial imagery stopped. "
                      "The imagery layer did not change. Free up storage, then try again.")


def tile_bytes():
    """A tile at its worst, in bytes: a picture of noise fills about 45 kB at quality 80, and more and
    more above that, up to the size of its pixels at 100."""
    quality = min(100, setting("IMAGERY_QUALITY", QUALITY))
    return TILE_BYTES + max(0, quality - 80) * 7000


def tile_estimate(info, lo, hi):
    """The most tiles a photo gives at the zooms lo to hi: at each zoom, the tiles that its box of
    pixels touches, and a tenth more for a photo whose grid is turned against the map's."""
    total = 0
    for z in range(lo, hi + 1):
        scale = info["pixel"] / (Z0_PIXEL * math.cos(math.radians(info["lat"])) / 2 ** z)
        total += (math.ceil(info["width"] * scale / tilewriter.TILE) + 1) * (math.ceil(info["height"] * scale / tilewriter.TILE) + 1)
    return math.ceil(total * 1.1)


# ---------------------------------------------------------------- the files

def data_dir():
    return os.environ.get("FIELDMAP_DATA") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")


def folder(data, *parts):
    return os.path.join(data, "imagery", *parts)


def merged_path(data):
    return os.path.join(data, "imagery.mbtiles")


def item_path(data, item):
    return folder(data, "items", item["id"] + ".mbtiles")


def item_files(data):
    """The names of the flights' own files in items/."""
    try:
        return sorted(n for n in os.listdir(folder(data, "items")) if n.endswith(".mbtiles"))
    except FileNotFoundError:
        return []


def read_index(data):
    """The flights of index.json. No file and no flights' files: none yet. IndexLost when the file is
    missing or cannot be read while items/ holds flights' files: that is not "no flights"."""
    try:
        with open(folder(data, "index.json")) as f:
            items = json.load(f)["items"]
        if not isinstance(items, list):
            raise ValueError
        return items
    except FileNotFoundError:
        why = "is missing"
    except (OSError, ValueError, KeyError, TypeError):
        why = "cannot be read"
    n = len(item_files(data))
    if not n:
        return []
    raise IndexLost(f"The list of the orthophotos, data/imagery/index.json, {why}. The tiles of {n} "
                    f"orthophoto{'s' if n != 1 else ''} are still there (data/imagery/items), and nothing was changed. "
                    "Put the file back from a copy, or make the list again from the tiles: imagery.sh rebuild")


def write_index(data, items):
    path = folder(data, "index.json")
    with open(path + ".tmp", "w") as f:
        json.dump({"version": 1, "items": items}, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".tmp", path)


def order(items):
    """Bottom to top: the oldest flight first; on one date, the earlier import first."""
    return sorted(items, key=lambda i: (i["date"], i["imported"], i["id"]))


def stamp(items):
    return json.dumps([[i["id"], i["date"], i["imported"]] for i in order(items)])


def keep_entry(data, item):
    """The flight's entry of the index, also in the flight's own file (repair_index reads it)."""
    write_entry(item_path(data, item), item)


def write_entry(path, item):
    if not os.path.isfile(path):
        return                                               # its tiles are lost: "remove" is what is left for it
    try:
        db = connect(path)
        db.execute("DELETE FROM metadata WHERE name = ?", (ITEM,))
        db.execute("INSERT INTO metadata VALUES (?, ?)", (ITEM, json.dumps(item)))
        db.commit()
        db.close()
    except sqlite3.Error:
        pass


def repair_index(data):
    """index.json made again from the flights' own files, each of which keeps its entry (write_entry).
    Refused when a file does not have it: the list would lose that flight, and prepare() its tiles."""
    items = []
    for name in item_files(data):
        path = folder(data, "items", name)
        try:
            db = read_only(path)
            row = db.execute("SELECT value FROM metadata WHERE name = ?", (ITEM,)).fetchone()
            db.close()
            item = json.loads(row[0])
            known = item["id"] + ".mbtiles" == name and all(
                k in item for k in ("name", "date", "imported", "bounds", "minzoom", "maxzoom"))
        except (sqlite3.Error, TypeError, ValueError, KeyError):
            known = False
        if not known:
            raise Refused(f"The file data/imagery/items/{name} does not say which orthophoto it is, so the list "
                          "cannot be made again from the tiles. Nothing was changed. Put data/imagery/index.json back "
                          "from a copy, or move this file away and run this again.")
        item["bytes"] = os.path.getsize(path)
        items.append(item)
    items = order(items)
    write_index(data, items)
    return items


def settle(data):
    """A run that was killed while it wrote the merged file leaves SQLite's journal beside it. The
    next open for writing takes the half-written change back; an open for reading cannot, and fails.
    So this comes before anything reads the file, and before rebuild() puts another file in its
    place: the journal must only ever meet the file it belongs to."""
    path = merged_path(data)
    if not os.path.exists(path):
        return
    try:
        db = sqlite3.connect(f"file:{path}?mode=rw", uri=True, timeout=120)
        db.execute("SELECT count(*) FROM metadata").fetchone()
        db.close()
    except sqlite3.Error:
        return                                               # not a file SQLite can read: in_step() says so, rebuild() replaces it
    # A journal that is still there now held nothing to take back (the run was killed before SQLite
    # wrote to the file), and SQLite leaves it: without this it would look like a killed run for ever.
    if os.path.exists(path + "-journal"):
        os.remove(path + "-journal")


def prepare(data, mend=True):
    """The folders, and nothing left of a run that was killed: half-written tiles, a half-written
    change of the merged file, and a flight's file that the index does not have (its import did
    not reach the index). Gives the flights of the index; IndexLost (nothing deleted) when the index
    is lost. mend=False leaves a merged file that does not match the index as it is."""
    for part in ("items", "incoming", "tmp"):
        os.makedirs(folder(data, part), exist_ok=True)
    for name in os.listdir(folder(data, "tmp")):
        os.remove(folder(data, "tmp", name))
    settle(data)
    # No list and no flights yet: an empty list now, so that a first import that is killed before it
    # reaches the list leaves a file the list does not have (deleted below), not a lost list.
    if not os.path.exists(folder(data, "index.json")) and not item_files(data):
        write_index(data, [])
    items = read_index(data)
    known = {i["id"] + ".mbtiles" for i in items}
    for name in item_files(data):
        if name not in known:
            os.remove(folder(data, "items", name))
    if mend:
        in_step_again(data, items)
    return items


def in_step_again(data, items):
    if not in_step(data, items):
        print("The imagery layer does not match the list of orthophotos (a run was interrupted): making it again.", flush=True)
        rebuild(data, items)


# ---------------------------------------------------------------- one orthophoto

def open_photo(path):
    try:
        return gdal.OpenEx(path, gdal.OF_RASTER, allowed_drivers=["GTiff"])
    except RuntimeError:
        raise Refused("This file is not a GeoTIFF. In WebODM, download the orthophoto as GeoTIFF.")


def check(path):
    """What the importer needs to know of an orthophoto; Refused when it is not one it can take."""
    if not os.path.isfile(path):
        raise Refused(f"There is no file {os.path.basename(path)}.")
    ds = open_photo(path)
    srs, gt = ds.GetSpatialRef(), ds.GetGeoTransform(can_return_null=True)
    if srs is None or gt is None or gt == (0, 1, 0, 0, 0, 1):
        raise Refused("This file has no position data (no coordinate system). "
                      "In WebODM, download the orthophoto as GeoTIFF, not as a picture.")
    n = ds.RasterCount
    alpha = n == 4 and ds.GetRasterBand(4).GetColorInterpretation() == gdal.GCI_AlphaBand
    if not (n == 3 or alpha):
        raise Refused(f"This file has {n} band{'s' if n != 1 else ''}. An orthophoto needs 3 color bands "
                      "(red, green, blue), or 4 with transparency.")
    if any(ds.GetRasterBand(b + 1).DataType != gdal.GDT_Byte for b in range(n)):
        raise Refused("This file is not 8-bit color. In WebODM, download the orthophoto as 8-bit GeoTIFF.")
    if ds.RasterXSize * ds.RasterYSize > MAX_PIXELS:
        raise Refused(f"This file has {ds.RasterXSize:,} x {ds.RasterYSize:,} pixels. The largest orthophoto the server "
                      f"takes has {MAX_PIXELS:,} pixels (100,000 x 100,000). Make the orthophoto of a smaller area, "
                      "or with larger pixels.")
    w, s, e, n_ = tilewriter.source_bbox(path)
    if not (-85 < s < n_ < 85) or e - w > 5 or e <= w:
        raise Refused("The position data of this file is not that of an orthophoto of one flight.")
    lat = (s + n_) / 2
    # A pixel on the ground, in meters.
    if srs.IsProjected():
        unit = srs.GetLinearUnits()
        pixel = math.sqrt(abs(gt[1] * gt[5] - gt[2] * gt[4])) * unit
    else:
        pixel = math.sqrt(abs(gt[1] * gt[5] - gt[2] * gt[4]) * math.cos(math.radians(lat))) * 111320
    shape, share = outline(ds)
    box_m2 = ds.RasterXSize * ds.RasterYSize * pixel * pixel
    return {"bounds": [round(v, 6) for v in (w, s, e, n_)], "lat": lat, "pixel": pixel, "outline": shape,
            "area_m2": round(box_m2 * share), "date": photo_date(ds, path), "width": ds.RasterXSize, "height": ds.RasterYSize}


def weight_file(path, out, info):
    """The photo's weight as a small raster `out` on the photo's own grid: 0 where it has no
    picture and at the edge of its picture, 255 from the blend distance inside. False (and no
    file) with a blend distance of 0."""
    ds = open_photo(path)
    side = min(ds.RasterXSize, ds.RasterYSize) * info["pixel"]
    reach = min(setting("IMAGERY_BLEND_M", BLEND_M), side / 8)
    if reach <= 0:
        return False
    # Small, but with at least 6 pixels across the blend (4096 at most on the long side).
    step = max(1, min(reach / 6 / info["pixel"], max(ds.RasterXSize, ds.RasterYSize) / 256))
    step = max(step, max(ds.RasterXSize, ds.RasterYSize) / 4096)
    w, h = max(1, round(ds.RasterXSize / step)), max(1, round(ds.RasterYSize / step))
    small = gdal.Translate("", ds, format="MEM", width=w, height=h, resampleAlg="nearest")
    valid = small.GetRasterBand(1).GetMaskBand().ReadAsArray() > 0
    # One pixel of "no picture" all round: the file's own edge is an edge of the picture too.
    mem = gdal.GetDriverByName("MEM")
    mask = mem.Create("", w + 2, h + 2, 1, gdal.GDT_Byte)
    padded = np.zeros((h + 2, w + 2), np.uint8)
    padded[1:-1, 1:-1] = valid
    mask.GetRasterBand(1).WriteArray(padded)
    far = mem.Create("", w + 2, h + 2, 1, gdal.GDT_Float32)
    pixels = reach / (info["pixel"] * ds.RasterXSize / w)
    limit = int(pixels) + 2
    gdal.ComputeProximity(mask.GetRasterBand(1), far.GetRasterBand(1),
                          ["VALUES=0", "DISTUNITS=PIXEL", f"MAXDIST={limit}", f"NODATA={limit}"])
    d = far.GetRasterBand(1).ReadAsArray()
    weight = np.clip((d - 0.5) / pixels, 0, 1) * padded
    gt = ds.GetGeoTransform()
    sx, sy = ds.RasterXSize / w, ds.RasterYSize / h
    res = gdal.GetDriverByName("GTiff").Create(out, w + 2, h + 2, 1, gdal.GDT_Byte, options=["COMPRESS=DEFLATE"])
    res.SetGeoTransform((gt[0] - gt[1] * sx - gt[2] * sy, gt[1] * sx, gt[2] * sy,
                         gt[3] - gt[4] * sx - gt[5] * sy, gt[4] * sx, gt[5] * sy))
    res.SetSpatialRef(ds.GetSpatialRef())
    res.GetRasterBand(1).WriteArray(np.round(weight * 255).astype(np.uint8))
    res = None
    return True


def photo_date(ds, path):
    """The day the file says it was made (ODM writes it), else the file's own date."""
    m = re.match(r"(\d{4}):(\d\d):(\d\d)", ds.GetMetadataItem("TIFFTAG_DATETIME") or "")
    if m:
        try:
            return datetime.date(*map(int, m.groups())).isoformat()
        except ValueError:
            pass
    return datetime.datetime.fromtimestamp(os.path.getmtime(path), datetime.timezone.utc).date().isoformat()


def outline(ds):
    """(GeoJSON geometry in lon/lat of where the photo has picture, the share of the file that is
    picture), from the file's mask at a small size. The file's box when the mask is too ragged."""
    w = min(ds.RasterXSize, 512)
    h = max(1, round(ds.RasterYSize * w / ds.RasterXSize))
    small = gdal.Translate("", ds, format="MEM", width=w, height=h, resampleAlg="nearest")
    mask = small.GetRasterBand(1).GetMaskBand()
    valid = mask.ReadAsArray() > 0
    share = float(valid.mean())
    srs = small.GetSpatialRef().Clone()
    dst = osr.SpatialReference()
    dst.ImportFromEPSG(4326)
    for r in (srs, dst):
        r.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    gt = small.GetGeoTransform()
    px = math.sqrt(abs(gt[1] * gt[5] - gt[2] * gt[4]))
    mem = ogr.GetDriverByName("Memory").CreateDataSource("")
    layer = mem.CreateLayer("mask", srs, ogr.wkbPolygon)
    layer.CreateField(ogr.FieldDefn("v", ogr.OFTInteger))
    gdal.Polygonize(mask, mask, layer, 0)
    shape = None
    for f in layer:
        g = f.GetGeometryRef()
        if g.GetArea() >= 16 * px * px:                      # not the specks
            shape = g.Clone() if shape is None else shape.Union(g)
    if shape is not None:
        shape = shape.Simplify(1.5 * px)
    if shape is None or shape.IsEmpty() or len(shape.ExportToJson()) > 20000:
        x0, y0, x1, y1 = gt[0], gt[3] + h * gt[5], gt[0] + w * gt[1], gt[3]
        shape = tilewriter.box(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        shape.Segmentize(max(abs(x1 - x0), abs(y1 - y0)) / 8)
    shape.AssignSpatialReference(srs)
    shape.TransformTo(dst)
    return json.loads(shape.ExportToJson(options=["COORDINATE_PRECISION=6"])), share


def zooms(info):
    """The zooms a photo's tiles are written at. The deepest is the first at which a tile pixel is
    no coarser than a photo pixel (a fifth of a zoom coarser still counts), up to MAX_ZOOM."""
    at_lat = Z0_PIXEL * math.cos(math.radians(info["lat"]))
    deepest = math.ceil(math.log2(at_lat / info["pixel"]) - 0.2)
    top = max(MIN_ZOOM, setting("IMAGERY_MAX_ZOOM", MAX_ZOOM))
    return MIN_ZOOM, max(MIN_ZOOM, min(top, deepest))


def _warp(src, z, bounds, w, h):
    """A block of tiles of the photo: (height x width x 5: color, transparency and weight;
    where it has picture)."""
    ds = tilewriter.source(src)
    pixel = (bounds[2] - bounds[0]) / w
    # Smaller than the photo: the mean of its pixels (from its overviews). Larger: between them.
    how = "average" if pixel > 1.5 * _native["pixel"] else "bilinear"
    out = gdal.Warp("", ds, format="MEM", dstSRS="EPSG:3857", outputBounds=bounds, width=w, height=h,
                    resampleAlg=how, dstAlpha=True)
    a = out.ReadAsArray()
    valid = a[3] >= 128
    rgba = np.empty((h, w, 5), np.uint8)
    for b in range(3):
        rgba[..., b] = np.where(valid, a[b], 0)
    rgba[..., 3] = np.where(valid, 255, 0)
    rgba[..., 4] = rgba[..., 3]
    if _native.get("weight"):
        if "open" not in _native or _native["open"][0] != os.getpid():
            _native["open"] = (os.getpid(), gdal.Open(_native["weight"]))
        wt = gdal.Warp("", _native["open"][1], format="MEM", dstSRS="EPSG:3857", outputBounds=bounds, width=w, height=h,
                       resampleAlg="bilinear").ReadAsArray()
        rgba[..., 4] = np.where(valid, wt, 0)
    return rgba, valid


def _encode_photo(tile, valid):
    """A tile of one flight, as tilewriter writes it: the WebP, and after it the packed weight
    when it is not 1 wherever the tile has picture (split() takes the two apart)."""
    data = encode(tile[..., :4], valid)
    weight = tile[..., 4]
    if (weight[valid] < 255).any():
        # The weight changes slowly: a value for each 4 x 4 pixels is enough (a sixteenth of the size).
        n = tilewriter.TILE // WEIGHT_CELL
        small = weight.reshape(n, WEIGHT_CELL, n, WEIGHT_CELL).mean(axis=(1, 3))
        data += zlib.compress(np.round(small).astype(np.uint8).tobytes(), 6)
    return data


def split(db):
    """The weights that _encode_photo put after the tiles, into their own table."""
    db.executescript(WEIGHTS)
    for z, x, y, data in db.execute("SELECT * FROM tiles").fetchall():
        n = 8 + int.from_bytes(data[4:8], "little")          # the length the WebP gives for itself
        n += n % 2
        if len(data) > n:
            db.execute("INSERT INTO weights VALUES (?, ?, ?, ?)", (z, x, y, data[n:]))
            db.execute("UPDATE tiles SET tile_data = ? WHERE zoom_level = ? AND tile_column = ? AND tile_row = ?",
                       (data[:n], z, x, y))
    db.commit()


def encode(rgba, valid=None):
    """A tile as WebP: without transparency when every pixel has picture (and so marked as
    covering the whole tile, see has_alpha)."""
    if valid is None:
        valid = rgba[..., 3] > 0
    n = 3 if valid.all() else 4
    return tilewriter.image_bytes([np.ascontiguousarray(rgba[..., b]) for b in range(n)], "WEBP",
                                  [f"QUALITY={setting('IMAGERY_QUALITY', QUALITY)}"])


def decode(data):
    path = f"/vsimem/{uuid.uuid4().hex}.webp"
    gdal.FileFromMemBuffer(path, bytes(data))
    try:
        a = gdal.Open(path).ReadAsArray()
    finally:
        gdal.Unlink(path)
    rgba = np.full((a.shape[1], a.shape[2], 4), 255, np.uint8)
    for b in range(a.shape[0]):
        rgba[..., b] = a[b]
    return rgba


def has_alpha(data):
    """Whether a WebP tile has transparency, from its header (no decoding): the extended format
    with the alpha flag. encode() writes the plain format for a tile that is picture all over."""
    return bytes(data[12:16]) == b"VP8X" and bool(data[20] & 0x10)


# ---------------------------------------------------------------- the merged layer

def connect(path, new=False, cache_mb=0):
    db = sqlite3.connect(path, timeout=120)
    if cache_mb:
        db.execute(f"PRAGMA cache_size = {-cache_mb * 1024}")
    if new:
        db.executescript(SCHEMA)
    return db


def read_only(path):
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def in_step(data, items):
    if not os.path.exists(merged_path(data)):
        return not items
    try:
        db = read_only(merged_path(data))
        row = db.execute("SELECT value FROM metadata WHERE name = ?", (STAMP,)).fetchone()
        db.close()
    except sqlite3.Error:
        return False
    return (row[0] if row else stamp([])) == stamp(items)


def metadata(items):
    rows = {"name": "Aerial Imagery", "format": "webp", "type": "baselayer", STAMP: stamp(items),
            "description": f"{len(items)} orthophoto{'s' if len(items) != 1 else ''}, merged"}
    if items:
        w, s = min(i["bounds"][0] for i in items), min(i["bounds"][1] for i in items)
        e, n = max(i["bounds"][2] for i in items), max(i["bounds"][3] for i in items)
        lo, hi = min(i["minzoom"] for i in items), max(i["maxzoom"] for i in items)
        rows.update(bounds=f"{w:.6f},{s:.6f},{e:.6f},{n:.6f}", center=f"{(w + e) / 2:.6f},{(s + n) / 2:.6f},{min(hi, 15)}")
    else:
        lo, hi = MIN_ZOOM, MAX_ZOOM
        rows.update(bounds="-180,-85.05113,180,85.05113")
    rows.update(minzoom=str(lo), maxzoom=str(hi))
    return rows


def addresses(path):
    db = read_only(path)
    rows = db.execute("SELECT zoom_level, tile_column, tile_row FROM tiles").fetchall()
    db.close()
    return rows


def open_item(item, path):
    """A flight's own tiles, open for reading. Refused, with the flight's name, when the file is
    missing or is not one SQLite can read."""
    try:
        if not os.path.isfile(path):
            raise sqlite3.OperationalError
        db = read_only(path)
        db.execute("SELECT 1 FROM tiles LIMIT 1").fetchone()
        return db
    except sqlite3.Error:
        raise Refused(f"The tiles of the orthophoto \"{item['name']}\" are missing or cannot be read "
                      f"(data/imagery/items/{item['id']}.mbtiles). Remove this orthophoto (imagery.sh remove {item['id']}), "
                      "then import its file again.")


def item_addresses(item, path):
    db = open_item(item, path)
    rows = db.execute("SELECT zoom_level, tile_column, tile_row FROM tiles").fetchall()
    db.close()
    return rows


def merge(db, items, paths, which, room=None):
    """Work out the tiles `which` (zoom, column, row) of the merged file `db` from the flights
    `items` (their files: paths[id]), and its metadata. The caller commits. Gives (tiles copied,
    tiles put together from several flights, tiles removed). room: called now and then, to stop
    (Refused) before the drive is full."""
    stack = []
    try:
        for i in reversed(order(items)):                     # the top one first
            stack.append((i, open_item(i, paths[i["id"]])))
    except Refused:
        for _, src in stack:
            src.close()
        raise
    ranges = {}

    def may_have(item, z, x, row):
        key = (item["id"], z)
        if key not in ranges:
            ranges[key] = tilewriter.tile_range(z, *item["bounds"]) if item["minzoom"] <= z <= item["maxzoom"] else None
        r = ranges[key]
        y = 2 ** z - 1 - row
        return r is not None and r[0] <= x <= r[1] and r[2] <= y <= r[3]

    where = " WHERE zoom_level = ? AND tile_column = ? AND tile_row = ?"
    copied = joined = removed = 0
    try:
        for n, (z, x, row) in enumerate(which):
            if room and n % 256 == 255:
                room()
            found = []                                       # (tile, packed weight or None), the top one first
            for item, src in stack:
                if not may_have(item, z, x, row):
                    continue
                got = src.execute("SELECT tile_data FROM tiles" + where, (z, x, row)).fetchone()
                if got is None:
                    continue
                weight = src.execute("SELECT weight FROM weights" + where, (z, x, row)).fetchone()
                found.append((got[0], weight[0] if weight else None))
                if weight is None and not has_alpha(got[0]):
                    break                                    # picture all over, at full weight: nothing under it shows
            if not found:
                db.execute("DELETE FROM tiles WHERE zoom_level = ? AND tile_column = ? AND tile_row = ?", (z, x, row))
                removed += 1
                continue
            if len(found) == 1:
                tile = found[0][0]
                copied += 1
            else:
                tile = encode(blend(found))
                joined += 1
            db.execute("INSERT OR REPLACE INTO tiles VALUES (?, ?, ?, ?)", (z, x, row, tile))
    finally:
        for _, src in stack:
            src.close()
    db.execute("DELETE FROM metadata")
    db.executemany("INSERT INTO metadata VALUES (?, ?)", metadata(items).items())
    return copied, joined, removed


def blend(found):
    """One tile from the same tile of several flights: (tile, packed weight or None), the top one
    first. Over what is under it with weight u, a flight with weight w counts max(w, 1 - u)."""
    def layer(data, packed):
        rgba = decode(data)
        on = rgba[..., 3] > 0
        w = on.astype(np.float32)
        if packed is not None:
            n = on.shape[0] // WEIGHT_CELL
            small = np.frombuffer(zlib.decompress(packed), np.uint8).reshape(n, n)
            w *= np.repeat(np.repeat(small, WEIGHT_CELL, 0), WEIGHT_CELL, 1) / np.float32(255)
        return rgba[..., :3].astype(np.float32), on, w

    rgb, on, u = layer(*found[-1])
    for data, packed in reversed(found[:-1]):
        top, top_on, w = layer(data, packed)
        a = np.where(top_on, np.maximum(w, 1 - u), 0)
        a = np.where(on, a, top_on)                          # nothing under it: the upper one alone
        rgb = top * a[..., None] + rgb * (1 - a[..., None])
        u = np.maximum(u, w)
        on = on | top_on
    out = np.zeros(on.shape + (4,), np.uint8)
    out[..., :3] = np.clip(np.round(rgb), 0, 255) * on[..., None]
    out[..., 3] = on * 255
    return out


def change(data, items, which, extra=None):
    """Bring the merged file to the flights `items` by working out the tiles `which` again, in one
    transaction. extra: the file of a flight that is not in items/ yet ({id: path}).

    The file is changed in place, while the tile server reads it. SQLite lets others read as long as
    the changed pages stay in its page cache, and locks them out from the moment it must write
    some to the file before the end (its cache of 2 MB is full after a few hundred tiles). So the
    cache is MERGE_CACHE_MB here: a change up to that size locks the file for its commit only, and
    a larger one uses no more memory than that and locks the file from there to its end."""
    paths = {i["id"]: item_path(data, i) for i in items}
    paths.update(extra or {})
    path = merged_path(data)
    db = connect(path, new=not os.path.exists(path), cache_mb=MERGE_CACHE_MB)
    try:
        counts = merge(db, items, paths, which, lambda: room_left(data))
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()
    return counts


def rebuild(data, items=None):
    """The merged file made again from the flights' own files, as a new file that takes its place."""
    items = read_index(data) if items is None else items
    paths = {i["id"]: item_path(data, i) for i in items}
    which = sorted({a for i in items for a in item_addresses(i, paths[i["id"]])})
    need_room(data, sum(os.path.getsize(p) for p in paths.values()) + LOW, "Making the imagery layer again needs")
    merged = merged_path(data)
    tmp = merged + ".tmp"
    left = (tmp, tmp + "-journal")
    for old in left:
        if os.path.exists(old):
            os.remove(old)
    db = connect(tmp, new=True)
    try:
        counts = merge(db, items, paths, which, lambda: room_left(data))
        db.commit()
    except BaseException:
        db.close()
        for old in left:
            if os.path.exists(old):
                os.remove(old)
        raise
    db.close()
    # A journal that is still beside the old file is the old file's (settle() took back what SQLite
    # could): it goes with it. Left there, the next open for writing would put its pages into the new file.
    if os.path.exists(merged + "-journal"):
        os.remove(merged + "-journal")
    os.replace(tmp, merged)
    return counts


def said(counts):
    copied, joined, removed = counts
    parts = [f"{copied:,} tiles copied", f"{joined:,} put together where flights meet"]
    if removed:
        parts.append(f"{removed:,} removed")
    return ", ".join(parts)


# ---------------------------------------------------------------- what a user does

def find(items, ident):
    for i in items:
        if i["id"] == ident:
            return i
    raise Refused(f"There is no orthophoto with the id {ident}. See: imagery.sh list")


def a_date(text):
    try:
        return datetime.date.fromisoformat(text).isoformat()
    except (TypeError, ValueError):
        raise Refused("The flight date must be written as YEAR-MONTH-DAY, for example 2026-05-01.")


def a_name(text):
    name = " ".join(str(text).split())[:80]
    if not name:
        raise Refused("The name is empty.")
    return name


def import_photo(data, path, name=None, date=None, keep=False, jobs=None):
    """Import one orthophoto: its tiles, then the merged layer, then the index. Gives its entry."""
    items = prepare(data)
    incoming = folder(data, "incoming")
    if os.sep not in path:
        path = os.path.join(incoming, path)                  # a name alone is a file that waits there, never one in the working folder
    gdal.SetConfigOption("GDAL_PAM_ENABLED", "NO")           # no .aux.xml beside the file, read or written
    gdal.SetConfigOption("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")      # no other file beside it either
    tilewriter.DRIVERS = ["GTiff"]
    try:
        info = check(path)
    finally:
        tilewriter.DRIVERS = None
    date = a_date(date) if date else info["date"]
    base = os.path.splitext(os.path.basename(path))[0]
    name = a_name(name if name else base.replace("_", " "))
    lo, hi = zooms(info)
    size = os.path.getsize(path)
    need_room(data, 3 * size + SPARE, "The import needs")     # the tiles two times (flight + merged layer), with room
    # The same from the pixels: the tiles this photo can give, each at its worst, two times.
    most = tile_estimate(info, lo, hi)
    worst, held = 2 * most * tile_bytes() + SPARE, reserve()
    if free(data) < worst:
        kept = f", and {held / GB:g} GB must stay free for the system" if held else ""
        raise Refused(f"Not enough free storage. This orthophoto has {info['width']:,} x {info['height']:,} pixels: up to "
                      f"{most:,} tiles at zoom {lo}-{hi}, which can need about {worst / GB:.1f} GB{kept}, but only "
                      f"{(free(data) + held) / GB:.1f} GB is free. Free up storage, or set IMAGERY_MAX_ZOOM lower.")
    ident = uuid.uuid4().hex[:12]
    print(f"Orthophoto: {os.path.basename(path)}, {info['width']} x {info['height']} pixels of "
          f"{info['pixel'] * 100:.1f} cm, {info['area_m2'] / 1e6:.3f} km², flight date {date}", flush=True)
    print(f"Step 1/2: write the tiles (zoom {lo}-{hi})", flush=True)
    staged = folder(data, "tmp", ident + ".mbtiles")
    weights = folder(data, "tmp", ident + "-weight.tif")
    _native.clear()
    _native.update(pixel=info["pixel"] / math.cos(math.radians(info["lat"])),
                   weight=weights if weight_file(path, weights, info) else None)
    tilewriter.DRIVERS = ["GTiff"]
    try:
        tilewriter.write(staged, [path], None, lo, hi, _warp, _encode_photo,
                         {"name": name, "format": "webp", "type": "baselayer"}, jobs or tilewriter.default_jobs(),
                         between=lambda: room_left(data))
    finally:
        tilewriter.DRIVERS = None
        tilewriter._open.pop(path, None)
    if os.path.exists(weights):
        os.remove(weights)
    db = connect(staged)
    split(db)
    db.close()
    which = addresses(staged)
    if not which:
        os.remove(staged)
        raise Refused("This file has no picture data: every pixel is empty.")
    # Later than every import before it, also within one second (the order on one flight date).
    now = max([round(time.time(), 3)] + [i["imported"] + 0.001 for i in items])
    item = {"id": ident, "name": name, "date": date, "imported": round(now, 3), "bounds": info["bounds"],
            "outline": info["outline"], "minzoom": lo, "maxzoom": hi, "pixel_cm": round(info["pixel"] * 100, 2),
            "area_m2": info["area_m2"], "tiles": len(which), "bytes": os.path.getsize(staged),
            "file": os.path.basename(path), "file_bytes": size}
    write_entry(staged, item)
    print("Step 2/2: add the tiles to the imagery layer", flush=True)
    counts = change(data, items + [item], which, extra={ident: staged})
    os.replace(staged, item_path(data, item))
    write_index(data, items + [item])
    print(f"  {said(counts)}", flush=True)
    # Only a file that waits in incoming/ is deleted: one that was given with another folder is the user's own.
    if not keep and os.path.realpath(os.path.dirname(os.path.abspath(path))) == os.path.realpath(incoming):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
    total = os.path.getsize(merged_path(data))
    print(f"Done. \"{name}\" is in the imagery layer ({len(items) + 1} orthophoto{'s' if items else ''}, "
          f"{total / 1e6:.1f} MB). Its id: {ident}", flush=True)
    return item


def remove(data, ident):
    items = prepare(data, mend=False)
    item = find(items, ident)
    rest = [i for i in items if i["id"] != ident]
    path = item_path(data, item)
    try:
        which = item_addresses(item, path)
    except Refused:
        # Its own tiles are lost, so nothing says which tiles of the layer were its: the list first
        # (a next run then has no lost flight in it), then the layer again from the others.
        write_index(data, rest)
        if os.path.exists(path):
            os.remove(path)
        print(f"Removed \"{item['name']}\" from the list: its tiles were missing.", flush=True)
        print(f"The imagery layer is made again from the other orthophotos: {said(rebuild(data, rest))}.", flush=True)
        return item
    in_step_again(data, items)
    counts = change(data, rest, which)
    write_index(data, rest)
    os.remove(path)
    # Give the removed tiles' space back to the drive. SQLite writes the file a second time for
    # that (and locks it meanwhile), so only with that much free.
    merged = merged_path(data)
    try:
        if free(data) < os.path.getsize(merged) + LOW:
            raise sqlite3.OperationalError
        db = connect(merged)
        db.execute("VACUUM")
        db.close()
    except sqlite3.OperationalError:
        print("The storage of the removed tiles is not given back to the drive now (too little is free): "
              "the next import uses it.", flush=True)
    print(f"Removed \"{item['name']}\" from the imagery layer: {said(counts)}.", flush=True)
    return item


def set_date(data, ident, date):
    items = prepare(data)
    item = find(items, ident)
    date = a_date(date)
    if date != item["date"]:
        changed = [dict(i, date=date) if i["id"] == ident else i for i in items]
        counts = change(data, changed, item_addresses(item, item_path(data, item)))
        write_index(data, changed)
        keep_entry(data, dict(item, date=date))
        print(f"\"{item['name']}\" has the flight date {date}: {said(counts)}.", flush=True)
    return date


def rename(data, ident, name):
    items = prepare(data)
    item = find(items, ident)
    item["name"] = a_name(name)
    write_index(data, items)                                 # the name is not in the merged file
    keep_entry(data, item)
    print(f"The orthophoto {ident} is named \"{item['name']}\".", flush=True)
    return item["name"]


def listing(data):
    """The flights, the newest on top first, and the files that wait in incoming/."""
    items = list(reversed(order(read_index(data))))
    waiting = []
    if os.path.isdir(folder(data, "incoming")):
        for name in sorted(os.listdir(folder(data, "incoming"))):
            if name.lower().endswith((".tif", ".tiff")):
                waiting.append({"file": name, "bytes": os.path.getsize(folder(data, "incoming", name))})
    merged = merged_path(data)
    return {"items": items, "incoming": waiting, "in_step": in_step(data, read_index(data)),
            "bytes": os.path.getsize(merged) if os.path.exists(merged) else 0}


def main():
    ap = argparse.ArgumentParser(description="Aerial imagery: orthophotos merged into one layer.")
    sub = ap.add_subparsers(dest="what", required=True)
    p = sub.add_parser("import")
    p.add_argument("file")
    p.add_argument("--name")
    p.add_argument("--date")
    p.add_argument("--keep", action="store_true", help="do not delete the file after the import")
    p.add_argument("--jobs", type=int)
    for what, args in (("remove", ["id"]), ("rename", ["id", "name"]), ("date", ["id", "date"])):
        p = sub.add_parser(what)
        for a in args:
            p.add_argument(a)
    sub.add_parser("rebuild")
    sub.add_parser("list")
    a = ap.parse_args()
    data = data_dir()
    try:
        if a.what == "import":
            import_photo(data, a.file, a.name, a.date, a.keep, a.jobs)
        elif a.what == "remove":
            remove(data, a.id)
        elif a.what == "rename":
            rename(data, a.id, a.name)
        elif a.what == "date":
            set_date(data, a.id, a.date)
        elif a.what == "rebuild":
            try:
                read_index(data)
            except IndexLost:
                found = repair_index(data)
                print(f"The list of the orthophotos was lost: made again from the tiles of {len(found)} "
                      f"orthophoto{'s' if len(found) != 1 else ''}.", flush=True)
            items = prepare(data, mend=False)
            print(f"Imagery layer made again from {len(items)} orthophoto{'s' if len(items) != 1 else ''}: "
                  f"{said(rebuild(data, items))}.", flush=True)
        else:
            out = listing(data)
            if not out["items"]:
                print("No orthophotos in the imagery layer.")
            for i in out["items"]:
                print(f"{i['id']}  {i['date']}  {i['area_m2'] / 1e6:7.3f} km²  {i['pixel_cm']:5.1f} cm  "
                      f"zoom {i['minzoom']}-{i['maxzoom']}  {i['bytes'] / 1e6:7.1f} MB  {i['name']}")
            for w in out["incoming"]:
                print(f"Ready to import: {w['file']} ({w['bytes'] / 1e6:.0f} MB)")
            if out["items"]:
                print(f"Imagery layer: {out['bytes'] / 1e6:.1f} MB"
                      + ("" if out["in_step"] else "; it does not match this list (run: imagery.sh rebuild)"))
    except Refused as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()

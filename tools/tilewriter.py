"""Shared raster tile writing for elevation-tiles.py and hillshade-tiles.py.

Each source (one per part of a region outline; two when the outline crosses the 180° line)
is warped block by block (BLOCK x BLOCK tiles of 256 px, Web Mercator) for each zoom, in
parallel, and the tiles are written into one MBTiles file. Blocks that miss the outline are
not warped; with mask=True the outline is also rasterised into each block (pixel centres
inside it are valid), so the sources need not be masked and can keep their overviews.
Tiles with no valid pixel are not written.

The processes, and the memory they may use together, are tools/buildmem.py's: workers() and run()
here add GDAL's part (each process's read cache).
"""
import json
import math
import os
import re
import sqlite3
import time
import uuid

import numpy as np
from osgeo import gdal, ogr, osr

import buildmem

gdal.UseExceptions()
ogr.UseExceptions()

ORIGIN = 20037508.342789244          # half the Web Mercator world width, metres
TILE = 256
BLOCK = 8                            # tiles per side warped in one go
MAX_LAT = 85.0511
# MB a process needs for its work besides GDAL's read cache (buildmem.plan), with room to spare.
# Measured on a made-up mosaic of two resolutions: a process stays under 300 for a block of 8 x 8 tiles.
BLOCK_MB = 400

_cfg = {}
_mask = {}
_open = {}


def workers(wanted, need_mb):
    """(processes, MB of read cache each) for a tool that would like `wanted` processes, each
    needing `need_mb` besides the cache (buildmem.plan). This process gets the same cache."""
    jobs, cache = buildmem.plan(wanted, need_mb)
    _set_cache(cache)
    return jobs, cache


def _set_cache(mb):
    gdal.SetCacheMax(mb << 20)       # GDAL's default is 5 % of the machine's RAM, in every process


def run(fn, job_list, jobs, cache):
    """fn(job) for every job in `jobs` processes, results as they come (buildmem.run)."""
    return buildmem.run(fn, job_list, jobs, init=_set_cache, initargs=(cache,))


# The GDAL drivers that may open a source; None for all of them. A tool that reads a file from
# outside (imagery.py: an orthophoto somebody uploaded) names the one it expects, so that a file
# of another kind (a VRT, which can name any other file on the machine) is never opened.
DRIVERS = None


def open_raster(path):
    if DRIVERS:
        return gdal.OpenEx(path, gdal.OF_RASTER, allowed_drivers=DRIVERS)
    return gdal.Open(path)


def source(path):
    """A raster, opened once in each process."""
    if path not in _open:
        _open[path] = open_raster(path)
    return _open[path]


def has_overviews(path):
    return source(path).GetRasterBand(1).GetOverviewCount() > 0


def reduced(path, bounds, w, h):
    """The part of a lon/lat raster under a Web Mercator block of w x h pixels, as a raster in
    memory at twice the block's resolution (the average of the raster's pixels), or None when
    the raster is less than twice as fine as that (nothing to gain), is not in lon/lat, or
    misses the block.

    For a mosaic that shows no overviews of its own (a VRT of files of two resolutions: the
    USGS tiles over the Copernicus cells): the warper would read every pixel under the block
    at full resolution, at a low zoom the whole mosaic. A reduced read goes to each file of the
    mosaic, which answers it from its own overviews."""
    ds = source(path)
    gt, srs = ds.GetGeoTransform(), ds.GetSpatialRef()
    if gt[2] or gt[4] or (srs is not None and srs.IsProjected()):
        return None
    lon = lambda x: x / ORIGIN * 180
    lat = lambda y: math.degrees(math.atan(math.sinh(y / ORIGIN * math.pi)))
    west, south, east, north = lon(bounds[0]), lat(bounds[1]), lon(bounds[2]), lat(bounds[3])
    # A block pixel in degrees: as wide as high in Web Mercator, so the less high in latitude
    # the further from the equator; the finest in the block counts.
    step_x = (east - west) / w / 2
    step_y = step_x * min(math.cos(math.radians(south)), math.cos(math.radians(north)))
    if step_x < 2 * gt[1] or step_y < 2 * -gt[5]:
        return None
    # Two pixels more on each side for the warper's edge, inside what the raster has.
    west, east = max(gt[0], west - 2 * step_x), min(gt[0] + ds.RasterXSize * gt[1], east + 2 * step_x)
    south, north = max(gt[3] + ds.RasterYSize * gt[5], south - 2 * step_y), min(gt[3], north + 2 * step_y)
    if east - west < step_x or north - south < step_y:
        return None
    return gdal.Translate("", ds, format="MEM", projWin=[west, north, east, south], xRes=step_x, yRes=step_y,
                          resampleAlg="average")


def _web_mercator():
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(3857)
    return srs


def source_bbox(path):
    """Lon/lat bounds of a raster. In EPSG:4326 or EPSG:3857: from its geotransform (gdalinfo's
    WGS 84 extent turns a Web Mercator edge at -180° into +180°). In another projection (UTM: an
    orthophoto): the box around its four edges, each followed in steps."""
    ds = open_raster(path)
    gt, w, h = ds.GetGeoTransform(), ds.RasterXSize, ds.RasterYSize
    x0, x1 = gt[0], gt[0] + w * gt[1]
    y1, y0 = gt[3], gt[3] + h * gt[5]
    srs = ds.GetSpatialRef()
    if srs is not None and srs.IsProjected() and not srs.IsSame(_web_mercator()):
        dst = osr.SpatialReference()
        dst.ImportFromEPSG(4326)
        src = srs.Clone()
        for r in (src, dst):
            r.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        to = osr.CoordinateTransformation(src, dst)
        n = 20
        edge = [(px, py) for i in range(n + 1) for px, py in ((i * w / n, 0), (i * w / n, h), (0, i * h / n), (w, i * h / n))]
        pts = [to.TransformPoint(gt[0] + px * gt[1] + py * gt[2], gt[3] + px * gt[4] + py * gt[5])[:2] for px, py in edge]
        lons, lats = [p[0] for p in pts], [p[1] for p in pts]
        return max(-180.0, min(lons)), max(-90.0, min(lats)), min(180.0, max(lons)), min(90.0, max(lats))
    if srs is not None and srs.IsProjected():
        lon = lambda x: x / ORIGIN * 180
        lat = lambda y: math.degrees(math.atan(math.sinh(y / ORIGIN * math.pi)))
        x0, x1, y0, y1 = lon(x0), lon(x1), lat(y0), lat(y1)
    return max(-180.0, x0), max(-90.0, y0), min(180.0, x1), min(90.0, y1)


def tile_range(z, w, s, e, n):
    """Tile columns and rows (XYZ, row 0 at the north) that touch the box at zoom z."""
    k = 2 ** z
    lat = lambda v: max(-MAX_LAT, min(MAX_LAT, v))
    x = lambda lon: min(k - 1, max(0, int(math.floor((lon + 180) / 360 * k))))
    y = lambda la: min(k - 1, max(0, int(math.floor((1 - math.asinh(math.tan(math.radians(lat(la)))) / math.pi) / 2 * k))))
    return x(w), x(e - 1e-9), y(n), y(s + 1e-9)


def _tile_lonlat(z, x, y):
    k = 2 ** z
    return x / k * 360 - 180, math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / k))))


def cell_name(lat, lon):
    """File name (without .tif) of the Copernicus GLO-30 cell whose south-west corner is lat, lon."""
    return (f"Copernicus_DSM_COG_10_{'N' if lat >= 0 else 'S'}{abs(lat):02d}_00_"
            f"{'E' if lon >= 0 else 'W'}{abs(lon):03d}_00_DEM")


def cell_origin(name):
    """Latitude and longitude of the south-west corner of a Copernicus cell, from its name."""
    m = re.fullmatch(r"Copernicus_DSM_COG_10_([NS])(\d\d)_00_([EW])(\d\d\d)_00_DEM", name)
    lat, lon = int(m.group(2)), int(m.group(4))
    return (lat if m.group(1) == "N" else -lat), (lon if m.group(3) == "E" else -lon)


def usgs_name(lat, lon):
    """File name (without .tif) of the USGS 3DEP 1/3 arc-second tile of the cell whose south-west
    corner is lat, lon. USGS names a tile by its north-west corner."""
    return f"USGS_13_{'n' if lat + 1 >= 0 else 's'}{abs(lat + 1):02d}{'w' if lon < 0 else 'e'}{abs(lon):03d}"


def read_list(path):
    """The lines of a list file such as ocean-cells.txt, without comments; empty if it is missing."""
    if not os.path.exists(path):
        return set()
    with open(path) as f:
        return {ln.strip() for ln in f if ln.strip() and not ln.startswith("#")}


def box(w, s, e, n):
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for px, py in ((w, s), (e, s), (e, n), (w, n), (w, s)):
        ring.AddPoint_2D(px, py)
    g = ogr.Geometry(ogr.wkbPolygon)
    g.AddGeometry(ring)
    return g


def read_outline(path):
    with open(path) as f:
        return ogr.CreateGeometryFromJson(json.dumps(json.load(f)["features"][0]["geometry"]))


def image_bytes(bands, driver, options):
    """Encode a list of 2D uint8 arrays with a GDAL driver (PNG or WEBP) and return the bytes."""
    mem = gdal.GetDriverByName("MEM").Create("", bands[0].shape[1], bands[0].shape[0], len(bands), gdal.GDT_Byte)
    for i, b in enumerate(bands):
        mem.GetRasterBand(i + 1).WriteArray(b)
    path = f"/vsimem/{uuid.uuid4().hex}.{driver.lower()}"
    gdal.GetDriverByName(driver).CreateCopy(path, mem, options=options)
    f = gdal.VSIFOpenL(path, "rb")
    gdal.VSIFSeekL(f, 0, 2)
    size = gdal.VSIFTellL(f)
    gdal.VSIFSeekL(f, 0, 0)
    data = gdal.VSIFReadL(1, size, f)
    gdal.VSIFCloseL(f)
    gdal.Unlink(path)
    return data


def _outline_mask(bounds, w, h):
    """The outline rasterised onto a block: True where the pixel centre is inside."""
    if "layer" not in _mask:                 # once per worker process
        g = read_outline(_cfg["outline"]).Intersection(box(-180, -MAX_LAT, 180, MAX_LAT))
        src, dst = osr.SpatialReference(), osr.SpatialReference()
        src.ImportFromEPSG(4326)
        dst.ImportFromEPSG(3857)
        for r in (src, dst):
            r.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        g.Transform(osr.CoordinateTransformation(src, dst))
        ds = ogr.GetDriverByName("Memory").CreateDataSource("")
        layer = ds.CreateLayer("outline", dst, ogr.wkbMultiPolygon)
        f = ogr.Feature(layer.GetLayerDefn())
        f.SetGeometry(g)
        layer.CreateFeature(f)
        _mask.update(ds=ds, layer=layer, srs=dst.ExportToWkt())
    gt = (bounds[0], (bounds[2] - bounds[0]) / w, 0, bounds[3], 0, -(bounds[3] - bounds[1]) / h)
    return layer_mask(_mask["layer"], _mask["srs"], gt, w, h)


def layer_mask(layer, srs_wkt, gt, w, h):
    """A polygon layer rasterised onto a grid: True where the pixel centre is inside."""
    r = gdal.GetDriverByName("MEM").Create("", w, h, 1, gdal.GDT_Byte)
    r.SetGeoTransform(gt)
    r.SetProjection(srs_wkt)
    gdal.RasterizeLayer(r, [1], layer, burn_values=[1])
    return r.GetRasterBand(1).ReadAsArray() > 0


def _block(job):
    src, z, x0, y0, x1, y1 = job
    size = 2 * ORIGIN / 2 ** z
    bounds = (-ORIGIN + x0 * size, ORIGIN - (y1 + 1) * size, -ORIGIN + (x1 + 1) * size, ORIGIN - y0 * size)
    w, h = (x1 - x0 + 1) * TILE, (y1 - y0 + 1) * TILE
    arr, valid = _cfg["warp"](src, z, bounds, w, h)
    if _cfg["mask"]:
        valid = valid & _outline_mask(bounds, w, h)
    out = []
    for ty in range(y0, y1 + 1):
        for tx in range(x0, x1 + 1):
            sl = (slice((ty - y0) * TILE, (ty - y0 + 1) * TILE), slice((tx - x0) * TILE, (tx - x0 + 1) * TILE))
            v = valid[sl]
            if not v.any():
                continue
            out.append((z, tx, 2 ** z - 1 - ty, _cfg["encode"](arr[sl], v)))   # MBTiles rows count from the south
    return out


def write(out, sources, outline_path, minzoom, maxzoom, warp, encode, meta, jobs, mask=False, between=None):
    """sources: raster paths, one per part. warp(src, z, bounds_3857, width, height) -> (array, valid
    mask); encode(tile_array, tile_valid) -> bytes. meta: metadata rows besides format/zoom/bounds.
    mask: rasterise the outline into each block (needs outline_path). between: called after each
    block; when it raises (imagery.py: the drive is nearly full), the writing stops with that error
    and the half-written file is removed."""
    _cfg.update(warp=warp, encode=encode, outline=outline_path, mask=bool(mask and outline_path))
    outline = read_outline(outline_path) if outline_path else None
    job_list, boxes = [], []
    for src in sources:
        w, s, e, n = source_bbox(src)
        boxes.append((w, s, e, n))
        for z in range(minzoom, maxzoom + 1):
            xa, xb, ya, yb = tile_range(z, w, s, e, n)
            for by in range(ya, yb + 1, BLOCK):
                for bx in range(xa, xb + 1, BLOCK):
                    bx1, by1 = min(bx + BLOCK - 1, xb), min(by + BLOCK - 1, yb)
                    if outline is not None:
                        lw, ln = _tile_lonlat(z, bx, by)
                        le, ls = _tile_lonlat(z, bx1 + 1, by1 + 1)
                        if not outline.Intersects(box(lw, ls, le, ln)):
                            continue
                    job_list.append((src, z, bx, by, bx1, by1))
    tmp = out + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)
    db = sqlite3.connect(tmp)
    db.executescript("""
    CREATE TABLE metadata (name TEXT, value TEXT);
    CREATE TABLE tiles (zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB);
    CREATE UNIQUE INDEX tile_index ON tiles (zoom_level, tile_column, tile_row);
    """)
    wanted = jobs
    jobs, cache = workers(wanted, BLOCK_MB)
    print(f"  {len(job_list)} blocks of up to {BLOCK} x {BLOCK} tiles, zoom {minzoom}-{maxzoom}, "
          f"{buildmem.said(wanted, jobs, cache)}", flush=True)
    t0, done, tiles = time.time(), 0, 0
    blocks = run(_block, job_list, jobs, cache)
    try:
        for rows in blocks:
            db.executemany("INSERT INTO tiles VALUES (?, ?, ?, ?)", rows)
            done += 1
            tiles += len(rows)
            if done % 50 == 0 or done == len(job_list):
                db.commit()
                print(f"  {done}/{len(job_list)} blocks, {tiles:,} tiles, {time.time() - t0:.0f} s", flush=True)
            if between:
                between()
    except BaseException:
        blocks.close()                       # the worker processes end with the blocks they are in
        db.close()
        for left in (tmp, tmp + "-journal"):
            if os.path.exists(left):
                os.remove(left)
        raise
    if outline is not None:
        w, e, s, n = outline.GetEnvelope()
    else:
        w, s, e, n = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
    w, e = max(-180.0, w), min(180.0, e)
    s, n = max(-MAX_LAT, s), min(MAX_LAT, n)
    rows = dict(meta)
    rows.update({"minzoom": str(minzoom), "maxzoom": str(maxzoom),
                 "bounds": f"{w:.5f},{s:.5f},{e:.5f},{n:.5f}",
                 "center": f"{(w + e) / 2:.5f},{(s + n) / 2:.5f},{minzoom}"})
    db.executemany("INSERT INTO metadata VALUES (?, ?)", rows.items())
    db.commit()
    db.close()
    os.replace(tmp, out)
    print(f"  wrote {tiles:,} tiles, {os.path.getsize(out) / 1048576:.1f} MB", flush=True)


def default_jobs():
    return max(1, (os.cpu_count() or 2) - 1)


def as_float(ds):
    return ds.GetRasterBand(1).ReadAsArray().astype(np.float64)

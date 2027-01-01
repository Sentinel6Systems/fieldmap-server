"""Tests for tools/imagery.py: orthophotos imported one by one into one imagery layer that grows.
The orthophotos are made up: small GeoTIFFs of one colour each, in UTM, as WebODM writes them.
Needs GDAL's Python bindings (the tool container has them): skipped without.
Run: python3 -m unittest tools/test_imagery.py"""
import json
import math
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    import numpy as np
    from osgeo import gdal, osr
    import imagery
    import tilewriter
except ImportError:
    gdal = None

RED, GREEN, BLUE = (200, 40, 40), (40, 180, 60), (40, 60, 200)
X0, Y0 = 500000, 4430000             # UTM zone 18N: about 75° W, 40° N
RES = 0.5                            # metres a pixel: the tiles go to zoom 18


def photo(path, x0, y0, color, w=240, h=240, epsg=32618, res=RES, bands=4, dtype=None, edge=0, nodata=None,
          date="2026:05:01 12:00:00", srs=True):
    """A GeoTIFF of one colour with its south-west corner at x0, y0 (metres). edge: pixels at each
    side that are see-through (alpha), or have the no-data value."""
    ds = gdal.GetDriverByName("GTiff").Create(path, w, h, bands, dtype or gdal.GDT_Byte, options=["TILED=YES", "COMPRESS=DEFLATE"])
    if srs:
        ds.SetGeoTransform((x0, res, 0, y0 + h * res, 0, -res))
        r = osr.SpatialReference()
        r.ImportFromEPSG(epsg)
        ds.SetSpatialRef(r)
    inner = np.zeros((h, w), bool)
    inner[edge:h - edge, edge:w - edge] = True
    for b in range(min(bands, 3)):
        band = ds.GetRasterBand(b + 1)
        band.WriteArray(np.where(inner, color[b % 3], 0 if nodata is None else nodata).astype(np.uint8))
        if nodata is not None:
            band.SetNoDataValue(nodata)
    if bands == 4:
        ds.GetRasterBand(4).SetColorInterpretation(gdal.GCI_AlphaBand)
        ds.GetRasterBand(4).WriteArray(np.where(inner, 255, 0).astype(np.uint8))
    if date:
        ds.SetMetadataItem("TIFFTAG_DATETIME", date)
    ds.BuildOverviews("AVERAGE", [2, 4])
    ds = None
    return path


def lonlat(x, y, epsg=32618):
    src, dst = osr.SpatialReference(), osr.SpatialReference()
    src.ImportFromEPSG(epsg)
    dst.ImportFromEPSG(4326)
    for r in (src, dst):
        r.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return osr.CoordinateTransformation(src, dst).TransformPoint(x, y)[:2]


def pixel(db_path, z, lon, lat):
    """The colour (r, g, b) of the merged layer at a place, or None where it has nothing."""
    k = 2 ** z
    fx = (lon + 180) / 360 * k
    fy = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * k
    x, y = int(fx), int(fy)
    db = sqlite3.connect(db_path)
    row = db.execute("SELECT tile_data FROM tiles WHERE zoom_level = ? AND tile_column = ? AND tile_row = ?",
                     (z, x, k - 1 - y)).fetchone()
    db.close()
    if row is None:
        return None
    rgba = imagery.decode(row[0])
    p = rgba[int((fy - y) * 256), int((fx - x) * 256)]
    return None if p[3] == 0 else tuple(int(v) for v in p[:3])


def near(a, b):
    return a is not None and all(abs(x - y) <= 14 for x, y in zip(a, b))


def tiles(db_path):
    db = sqlite3.connect(db_path)
    rows = {(z, x, y): bytes(d) for z, x, y, d in db.execute("SELECT * FROM tiles")}
    db.close()
    return rows


def meta(db_path):
    db = sqlite3.connect(db_path)
    rows = dict(db.execute("SELECT name, value FROM metadata"))
    db.close()
    return rows


class ImageryScriptTest(unittest.TestCase):
    """scripts/imagery.sh up to the tools container: what it copies, what it refuses, and what it
    gives the container. "docker" is a stand-in here that writes down its arguments."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = os.path.join(self.tmp.name, "data")
        self.incoming = os.path.join(self.data, "imagery", "incoming")
        self.own = os.path.join(self.tmp.name, "own")
        self.said = os.path.join(self.tmp.name, "docker-said")
        bin_ = os.path.join(self.tmp.name, "bin")
        for path in (self.incoming, self.own, bin_):
            os.makedirs(path)
        with open(os.path.join(bin_, "docker"), "w") as f:
            f.write("#!/bin/sh\nif [ \"$1\" = run ]; then printf '%s\\n' \"$@\" > \"$DOCKER_SAID\"; fi\n")
        os.chmod(os.path.join(bin_, "docker"), 0o755)
        self.env = dict(os.environ, PATH=bin_ + os.pathsep + os.environ["PATH"], FIELDMAP_DATA=self.data,
                        DOCKER_SAID=self.said, BUILD_RESERVE_GB="0", PI_MODE="no", IMAGERY_NO_HINT="1")
        for name in ("IN_TOOLS", "FIELDMAP_BUILD_LOCKED"):
            self.env.pop(name, None)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, folder, name, text):
        with open(os.path.join(folder, name), "w") as f:
            f.write(text)
        return os.path.join(folder, name)

    def read(self, path):
        with open(path) as f:
            return f.read()

    def run_script(self, *args, cwd=None, **env):
        if os.path.exists(self.said):
            os.remove(self.said)
        done = subprocess.run(["bash", os.path.join(os.path.dirname(HERE), "scripts", "imagery.sh"), *args], cwd=cwd or self.own,
                              env=dict(self.env, **env), capture_output=True, text=True)
        said = self.read(self.said).split("\n")[:-1] if os.path.exists(self.said) else None
        return done, said

    def test_the_container_gets_the_file_with_its_folder_in_incoming(self):
        own = self.write(self.own, "flight.tif", "mine")
        done, said = self.run_script("import", own, "--name=North field")
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertEqual(["import", "/work/data/imagery/incoming/flight.tif", "--name=North field"], said[-3:])
        self.assertEqual("mine", self.read(os.path.join(self.incoming, "flight.tif")))
        self.assertEqual("mine", self.read(own))                               # the user's own file is not touched
        self.assertEqual(["flight.tif"], os.listdir(self.incoming))
        # No network for the container that reads a file from outside, and the reserve goes along.
        self.assertEqual("none", said[said.index("--network") + 1])
        self.assertEqual(1, said.count("--network"))
        self.assertIn("BUILD_RESERVE_GB=0", said)

    def test_a_name_alone_is_the_file_that_waits_not_one_in_the_working_folder(self):
        self.write(self.incoming, "flight.tif", "waits")
        self.write(self.own, "flight.tif", "mine")
        done, said = self.run_script("import", "flight.tif")
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertEqual(["import", "/work/data/imagery/incoming/flight.tif"], said[-2:])
        self.assertEqual("waits", self.read(os.path.join(self.incoming, "flight.tif")))
        self.assertNotIn("Copying", done.stdout)

    def test_a_file_is_not_copied_over_one_of_the_same_name(self):
        own = self.write(self.own, "flight.tif", "mine")
        for there in ("flight.tif", "Flight.TIF", "flight.tif.part"):
            with self.subTest(there=there):
                waits = self.write(self.incoming, there, "waits")
                done, said = self.run_script("import", own)
                self.assertEqual(1, done.returncode)
                self.assertIsNone(said)
                self.assertIn(f"Error: the import folder already has a file with this name ({there}).", done.stderr)
                self.assertIn("or its upload is in progress", done.stderr)
                self.assertEqual("waits", self.read(waits))
                self.assertEqual([there], os.listdir(self.incoming))
                os.remove(waits)

    def test_the_copy_needs_its_room_besides_the_reserve(self):
        own = self.write(self.own, "flight.tif", "mine")
        done, said = self.run_script("import", own, BUILD_RESERVE_GB="100000000")
        self.assertEqual(1, done.returncode)
        self.assertIsNone(said)
        self.assertRegex(done.stderr, r"Error: Not enough free storage\. The copy of flight\.tif and its import need about 0\.2 GB, "
                                      r"and 100000000 GB must stay free for the system, but only [\d.]+ GB is free\.")
        self.assertEqual([], os.listdir(self.incoming))

    def test_list_takes_no_other_word(self):
        done, said = self.run_script("list", "--json")
        self.assertEqual((1, None), (done.returncode, said))
        self.assertIn("./scripts/imagery.sh list", done.stderr)


@unittest.skipIf(gdal is None, "needs GDAL (python3-gdal)")
class ImageryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = os.path.join(self.tmp.name, "data")
        self.src = os.path.join(self.tmp.name, "src")
        os.makedirs(self.data)
        os.makedirs(self.src)
        self.merged = imagery.merged_path(self.data)
        self._out = sys.stdout
        sys.stdout = open(os.devnull, "w")

    def tearDown(self):
        sys.stdout.close()
        sys.stdout = self._out
        self.tmp.cleanup()

    def add(self, name, x0, y0, color, date, **kw):
        # As scripts/imagery.sh and the Map Builder give it: a file that waits in incoming/.
        os.makedirs(imagery.folder(self.data, "incoming"), exist_ok=True)
        photo(imagery.folder(self.data, "incoming", name + ".tif"), x0, y0, color, **kw)
        return imagery.import_photo(self.data, name + ".tif", date=date, jobs=2)

    def at(self, x, y, z=18, **kw):
        return pixel(self.merged, z, *lonlat(x, y, **kw))

    # East on day 1, west on day 2: one layer that covers the two.
    def test_two_flights_side_by_side_make_one_layer(self):
        east = self.add("east", X0, Y0, RED, "2026-05-01")
        self.assertTrue(near(self.at(X0 + 60, Y0 + 60), RED))
        self.assertIsNone(self.at(X0 - 60, Y0 + 60))
        west = self.add("west", X0 - 120, Y0, BLUE, "2026-05-02")
        self.assertTrue(near(self.at(X0 + 60, Y0 + 60), RED))
        self.assertTrue(near(self.at(X0 - 60, Y0 + 60), BLUE))
        m = meta(self.merged)
        w, s, e, n = map(float, m["bounds"].split(","))
        self.assertAlmostEqual(w, min(east["bounds"][0], west["bounds"][0]), 5)
        self.assertAlmostEqual(e, max(east["bounds"][2], west["bounds"][2]), 5)
        self.assertEqual((m["minzoom"], m["maxzoom"], m["format"]), ("10", "18", "webp"))
        # Far out, one tile shows the two flights: each has its own small tiles down to zoom 10.
        self.assertTrue(near(self.at(X0 + 60, Y0 + 60, z=14), RED))
        self.assertTrue(near(self.at(X0 - 60, Y0 + 60, z=14), BLUE))
        self.assertEqual(len(imagery.read_index(self.data)), 2)
        # The files that waited are gone (they are not kept), the flights' own tiles stay.
        self.assertEqual(os.listdir(imagery.folder(self.data, "incoming")), [])
        self.assertEqual(len(os.listdir(imagery.folder(self.data, "items"))), 2)

    def test_newer_flight_is_on_top_whatever_the_import_order(self):
        for first in ("old", "new"):
            with self.subTest(first=first):
                self.tearDown()
                self.setUp()
                flights = {"old": (X0, RED, "2026-05-01"), "new": (X0 + 60, GREEN, "2026-06-01")}
                for name in (first, "new" if first == "old" else "old"):
                    x, color, date = flights[name]
                    self.add(name, x, Y0, color, date)
                self.assertTrue(near(self.at(X0 + 20, Y0 + 60), RED))          # only the old one
                self.assertTrue(near(self.at(X0 + 90, Y0 + 60), GREEN))        # the two: the new one shows
                self.assertTrue(near(self.at(X0 + 150, Y0 + 60), GREEN))       # only the new one

    def test_same_date_the_later_import_is_on_top(self):
        self.add("a", X0, Y0, RED, "2026-05-01")
        self.add("b", X0, Y0, GREEN, "2026-05-01")
        self.assertTrue(near(self.at(X0 + 60, Y0 + 60), GREEN))

    def test_remove_shows_the_older_flight_again(self):
        old = self.add("old", X0, Y0, RED, "2026-05-01")
        before = tiles(self.merged)
        new = self.add("new", X0 + 60, Y0, GREEN, "2026-06-01")
        imagery.remove(self.data, new["id"])
        self.assertTrue(near(self.at(X0 + 90, Y0 + 60), RED))
        self.assertIsNone(self.at(X0 + 150, Y0 + 60))
        self.assertEqual(tiles(self.merged), before)                            # exactly as before the import
        self.assertEqual([i["id"] for i in imagery.read_index(self.data)], [old["id"]])
        self.assertEqual(os.listdir(imagery.folder(self.data, "items")), [old["id"] + ".mbtiles"])

    def test_remove_the_only_flight_leaves_an_empty_layer(self):
        only = self.add("only", X0, Y0, RED, "2026-05-01")
        imagery.remove(self.data, only["id"])
        self.assertEqual(tiles(self.merged), {})
        m = meta(self.merged)
        self.assertEqual((m["format"], m["bounds"]), ("webp", "-180,-85.05113,180,85.05113"))
        self.assertTrue(imagery.in_step(self.data, []))
        self.assertLess(os.path.getsize(self.merged), 20000)                    # the space is given back

    # A new server has the empty file of scripts/data-placeholders.sh, so that the tile server starts.
    def test_the_first_import_goes_into_the_placeholder(self):
        repo = os.path.dirname(HERE)
        subprocess.run(["bash", os.path.join(repo, "scripts", "data-placeholders.sh")], check=True,
                       env=dict(os.environ, FIELDMAP_DATA=self.data), stdout=subprocess.DEVNULL)
        self.assertTrue(os.path.isdir(imagery.folder(self.data, "incoming")))
        m, empty = meta(self.merged), imagery.metadata([])
        self.assertEqual("empty placeholder", m["name"])                         # the Map Builder knows it by this
        for key in ("format", "minzoom", "maxzoom", "bounds"):                   # what the tile server reads at its start
            self.assertEqual(m[key], empty[key], key)
        self.assertTrue(imagery.in_step(self.data, []))
        first = self.add("first", X0, Y0, RED, "2026-05-01")
        self.assertTrue(near(self.at(X0 + 60, Y0 + 60), RED))
        m = meta(self.merged)
        self.assertEqual((m["name"], m["minzoom"], m["maxzoom"]), ("Aerial Imagery", "10", "18"))
        self.assertTrue(imagery.in_step(self.data, [first]))
        imagery.remove(self.data, first["id"])
        self.assertEqual(tiles(self.merged), {})

    def test_flight_date_changes_the_order(self):
        old = self.add("old", X0, Y0, RED, "2026-05-01")
        self.add("new", X0 + 60, Y0, GREEN, "2026-06-01")
        imagery.set_date(self.data, old["id"], "2026-07-01")
        self.assertTrue(near(self.at(X0 + 90, Y0 + 60), RED))
        self.assertTrue(near(self.at(X0 + 150, Y0 + 60), GREEN))
        self.assertEqual(imagery.find(imagery.read_index(self.data), old["id"])["date"], "2026-07-01")
        with self.assertRaises(imagery.Refused):
            imagery.set_date(self.data, old["id"], "July 1")

    def test_rebuild_gives_the_same_tiles_as_the_imports(self):
        self.add("a", X0, Y0, RED, "2026-05-01", edge=10)
        self.add("b", X0 + 60, Y0, GREEN, "2026-06-01", edge=10)
        self.add("c", X0 + 30, Y0 + 60, BLUE, "2026-05-15", edge=10)
        grown = tiles(self.merged)
        imagery.rebuild(self.data)
        self.assertEqual(tiles(self.merged), grown)
        self.assertTrue(imagery.in_step(self.data, imagery.read_index(self.data)))

    def test_flights_in_two_utm_zones(self):
        # The same place, written in zone 18N and (a little east of it) in zone 17N.
        lon, lat = lonlat(X0 + 60, Y0 + 60)
        self.add("z18", X0, Y0, RED, "2026-05-01")
        dst = osr.SpatialReference()
        dst.ImportFromEPSG(32617)
        src = osr.SpatialReference()
        src.ImportFromEPSG(4326)
        for r in (src, dst):
            r.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        x17, y17 = osr.CoordinateTransformation(src, dst).TransformPoint(lon + 0.004, lat)[:2]
        self.add("z17", x17 - 60, y17 - 60, BLUE, "2026-05-02", epsg=32617)
        self.assertTrue(near(pixel(self.merged, 18, lon, lat), RED))
        self.assertTrue(near(pixel(self.merged, 18, lon + 0.004, lat), BLUE))

    def test_see_through_edge_alpha_and_no_data(self):
        for kind, kw in (("alpha", {"edge": 40}), ("nodata", {"edge": 40, "bands": 3, "nodata": 0})):
            with self.subTest(kind=kind):
                self.tearDown()
                self.setUp()
                self.add("under", X0, Y0, RED, "2026-05-01")
                self.add("over", X0, Y0, GREEN, "2026-06-01", **kw)
                self.assertTrue(near(self.at(X0 + 60, Y0 + 60), GREEN))         # the picture of the newer one
                self.assertTrue(near(self.at(X0 + 8, Y0 + 60), RED))            # its empty edge: the older one shows
                item = imagery.read_index(self.data)[-1]
                self.assertAlmostEqual(item["area_m2"], 80 * 80, delta=0.1 * 80 * 80)
                self.assertEqual(item["outline"]["type"], "Polygon")

    def test_files_that_are_refused(self):
        cases = {
            "no position": dict(srs=False),
            "16-bit": dict(dtype=gdal.GDT_UInt16),
            "one band": dict(bands=1),
        }
        for what, kw in cases.items():
            with self.subTest(what=what):
                path = photo(os.path.join(self.src, "bad.tif"), X0, Y0, RED, **kw)
                with self.assertRaises(imagery.Refused):
                    imagery.import_photo(self.data, path)
        # A fourth band that is not transparency.
        path = photo(os.path.join(self.src, "nir.tif"), X0, Y0, RED)
        ds = gdal.Open(path, gdal.GA_Update)
        ds.GetRasterBand(4).SetColorInterpretation(gdal.GCI_Undefined)
        ds = None
        with self.assertRaises(imagery.Refused):
            imagery.import_photo(self.data, path)
        # Not a GeoTIFF: a picture, and a VRT that names a good GeoTIFF (and could name any file).
        good = photo(os.path.join(self.src, "good.tif"), X0, Y0, RED)
        png = os.path.join(self.src, "picture.tif")
        gdal.Translate(png, good, format="PNG")
        vrt = os.path.join(self.src, "pointer.tif")
        gdal.Translate(vrt, good, format="VRT")
        for path in (png, vrt, os.path.join(self.src, "missing.tif")):
            with self.assertRaises(imagery.Refused):
                imagery.import_photo(self.data, path)
        # Nothing of these reached the layer, and the refused files are still there.
        self.assertEqual(imagery.read_index(self.data), [])
        self.assertFalse(os.path.exists(self.merged))
        self.assertTrue(os.path.exists(good))

    def test_empty_photo_is_refused(self):
        path = photo(os.path.join(self.src, "empty.tif"), X0, Y0, RED, edge=120)
        with self.assertRaises(imagery.Refused):
            imagery.import_photo(self.data, path, jobs=2)
        self.assertEqual(imagery.read_index(self.data), [])
        self.assertEqual(os.listdir(imagery.folder(self.data, "items")), [])

    def test_interrupted_merge_changes_nothing(self):
        self.add("a", X0, Y0, RED, "2026-05-01")
        before, index = tiles(self.merged), imagery.read_index(self.data)
        real = imagery.merge

        def broken(*a):
            real(*a)
            raise KeyboardInterrupt
        imagery.merge = broken
        try:
            with self.assertRaises(KeyboardInterrupt):
                self.add("b", X0 + 60, Y0, GREEN, "2026-06-01")
        finally:
            imagery.merge = real
        self.assertEqual(tiles(self.merged), before)
        self.assertEqual(imagery.read_index(self.data), index)
        # The next import works, and leaves nothing of the interrupted one.
        self.add("c", X0 + 60, Y0, BLUE, "2026-06-01")
        self.assertTrue(near(self.at(X0 + 150, Y0 + 60), BLUE))
        self.assertEqual(len(os.listdir(imagery.folder(self.data, "items"))), 2)
        self.assertEqual(os.listdir(imagery.folder(self.data, "tmp")), [])

    def test_killed_between_the_layer_and_the_index(self):
        # The merged file has a flight the index does not: the next run makes it again from the index.
        self.add("a", X0, Y0, RED, "2026-05-01")
        real = imagery.write_index
        imagery.write_index = lambda *a: (_ for _ in ()).throw(KeyboardInterrupt)
        try:
            with self.assertRaises(KeyboardInterrupt):
                self.add("b", X0 + 60, Y0, GREEN, "2026-06-01")
        finally:
            imagery.write_index = real
        self.assertFalse(imagery.in_step(self.data, imagery.read_index(self.data)))
        imagery.prepare(self.data)
        self.assertTrue(imagery.in_step(self.data, imagery.read_index(self.data)))
        self.assertIsNone(self.at(X0 + 150, Y0 + 60))
        self.assertTrue(near(self.at(X0 + 90, Y0 + 60), RED))
        self.assertEqual(len(os.listdir(imagery.folder(self.data, "items"))), 1)

    def test_deepest_zoom(self):
        info = {"lat": 40.0, "pixel": 0.05}
        self.assertEqual(imagery.zooms(info), (10, 21))
        self.assertEqual(imagery.zooms({"lat": 55.0, "pixel": 0.05}), (10, 21))       # zoom 20 would lose detail
        self.assertEqual(imagery.zooms({"lat": 40.0, "pixel": 0.01}), (10, 21))       # finer than the limit
        self.assertEqual(imagery.zooms({"lat": 40.0, "pixel": 0.12}), (10, 20))
        os.environ["IMAGERY_MAX_ZOOM"] = "19"
        try:
            self.assertEqual(imagery.zooms(info), (10, 19))
        finally:
            del os.environ["IMAGERY_MAX_ZOOM"]

    def test_date_name_and_listing(self):
        path = photo(os.path.join(self.src, "north_field.tif"), X0, Y0, RED)
        item = imagery.import_photo(self.data, path, jobs=2, keep=True)
        self.assertEqual((item["date"], item["name"]), ("2026-05-01", "north field"))      # from the file
        self.assertTrue(os.path.exists(path))                                             # a file with a folder of its own stays
        self.assertAlmostEqual(item["pixel_cm"], 50, delta=0.5)
        self.assertAlmostEqual(item["area_m2"], 120 * 120, delta=0.05 * 120 * 120)
        imagery.rename(self.data, item["id"], "  North   Field ")
        with open(os.path.join(imagery.folder(self.data, "incoming"), "next.tif"), "w") as f:
            f.write("x")
        out = imagery.listing(self.data)
        self.assertEqual(out["items"][0]["name"], "North Field")
        self.assertEqual(out["incoming"], [{"file": "next.tif", "bytes": 1}])
        self.assertTrue(out["in_step"])
        json.dumps(out)
        with self.assertRaises(imagery.Refused):
            imagery.remove(self.data, "nope")

    # ---- a file from outside: where it is read from, and what is deleted

    def test_a_name_alone_is_the_file_in_incoming_never_one_in_the_working_folder(self):
        incoming = imagery.folder(self.data, "incoming")
        os.makedirs(incoming)
        photo(os.path.join(incoming, "flight.tif"), X0, Y0, RED)
        own = photo(os.path.join(self.src, "flight.tif"), X0 + 1000, Y0, BLUE)      # the same name, another place
        here = os.getcwd()
        os.chdir(self.src)
        try:
            item = imagery.import_photo(self.data, "flight.tif", jobs=2)
        finally:
            os.chdir(here)
        self.assertTrue(os.path.exists(own))                                    # not read, not deleted
        self.assertFalse(os.path.exists(os.path.join(incoming, "flight.tif")))
        self.assertTrue(near(self.at(X0 + 60, Y0 + 60), RED))
        self.assertIsNone(self.at(X0 + 1060, Y0 + 60))
        self.assertEqual(item["file"], "flight.tif")
        # A name alone that is not in incoming/ is refused, also when the working folder has it.
        os.chdir(self.src)
        try:
            with self.assertRaises(imagery.Refused):
                imagery.import_photo(self.data, "flight.tif", jobs=2)
        finally:
            os.chdir(here)
        self.assertTrue(os.path.exists(own))

    def test_a_file_outside_incoming_is_imported_and_left_alone(self):
        own = photo(os.path.join(self.src, "mine.tif"), X0, Y0, RED)
        imagery.import_photo(self.data, own, jobs=2)
        self.assertTrue(near(self.at(X0 + 60, Y0 + 60), RED))
        self.assertTrue(os.path.exists(own))
        # With its folder, a file in incoming/ is deleted as one named alone; with keep it stays.
        for keep in (True, False):
            waiting = photo(imagery.folder(self.data, "incoming", "next.tif"), X0 + 200, Y0, BLUE)
            imagery.import_photo(self.data, waiting, jobs=2, keep=keep)
            self.assertEqual(os.path.exists(waiting), keep)

    # ---- storage

    def test_the_tiles_are_counted_from_the_pixels_before_the_import(self):
        a = self.add("a", X0, Y0, RED, "2026-05-01", w=1200, h=1200)
        info = {"pixel": RES, "lat": 40.0, "width": 1200, "height": 1200}
        self.assertGreaterEqual(imagery.tile_estimate(info, 10, 18), a["tiles"])
        self.assertLess(imagery.tile_estimate(info, 10, 18), 4 * a["tiles"])
        # One zoom deeper: about four times the tiles of the deepest zoom.
        self.assertGreater(imagery.tile_estimate(info, 10, 19), imagery.tile_estimate(info, 10, 18) + 40)
        before = tiles(self.merged)
        path = photo(imagery.folder(self.data, "incoming", "b.tif"), X0 + 300, Y0, GREEN, w=1200, h=1200)
        with mock.patch.object(imagery, "free", return_value=3 << 20), self.assertRaises(imagery.Refused) as e:
            imagery.import_photo(self.data, "b.tif", jobs=2)
        self.assertIn("Not enough free storage. The import needs about 0.2 GB, but only 0.0 GB is free.", str(e.exception))
        # Room for 3 times the file, but not for the tiles its pixels can give at their worst.
        with mock.patch.object(imagery, "TILE_BYTES", 10 ** 15), self.assertRaises(imagery.Refused) as e:
            imagery.import_photo(self.data, "b.tif", jobs=2)
        self.assertRegex(str(e.exception), r"^Not enough free storage\. This orthophoto has 1,200 x 1,200 pixels: up to \d+ tiles "
                                           r"at zoom 10-18, which can need about [\d.]+ GB, but only [\d.]+ GB is free\.")
        with mock.patch.object(imagery, "MAX_PIXELS", 1000 * 1000), self.assertRaises(imagery.Refused) as e:
            imagery.import_photo(self.data, "b.tif", jobs=2)
        self.assertIn("1,200 x 1,200 pixels", str(e.exception))
        self.assertTrue(os.path.exists(path))                                   # a refused file waits on
        self.assertEqual(tiles(self.merged), before)

    def test_the_reserve_of_a_build_stays_free(self):
        photo(os.path.join(self.src, "a.tif"), X0, Y0, RED)
        with mock.patch.dict(os.environ, {"BUILD_RESERVE_GB": "100000000"}), self.assertRaises(imagery.Refused) as e:
            imagery.import_photo(self.data, os.path.join(self.src, "a.tif"), jobs=2)
        self.assertIn("and 1e+08 GB must stay free for the system", str(e.exception))
        self.assertEqual(imagery.reserve(), 0)
        with mock.patch.dict(os.environ, {"BUILD_RESERVE_GB": "5"}):
            self.assertEqual(imagery.reserve(), 5 * 1024 ** 3)

    def test_the_tile_writing_stops_before_the_drive_is_full(self):
        self.add("a", X0, Y0, RED, "2026-05-01")
        before, index = tiles(self.merged), imagery.read_index(self.data)
        calls = []

        def low(data):
            calls.append(data)
            if len(calls) > 2:
                raise imagery.Refused("nearly full")
        photo(imagery.folder(self.data, "incoming", "b.tif"), X0 + 60, Y0, GREEN)
        with mock.patch.object(imagery, "room_left", low), self.assertRaises(imagery.Refused):
            imagery.import_photo(self.data, "b.tif", jobs=2)
        self.assertEqual(len(calls), 3)                                         # asked between the blocks
        self.assertEqual([n for n in os.listdir(imagery.folder(self.data, "tmp")) if n.endswith((".mbtiles", ".tmp"))], [])
        self.assertEqual(tiles(self.merged), before)
        self.assertEqual(imagery.read_index(self.data), index)
        self.assertTrue(os.path.exists(imagery.folder(self.data, "incoming", "b.tif")))
        with mock.patch.object(imagery, "free", return_value=imagery.LOW - 1), self.assertRaises(imagery.Refused) as e:
            imagery.room_left(self.data)
        self.assertIn("nearly full", str(e.exception))
        imagery.room_left(self.data)

    # ---- a run that was killed, and files that are lost

    def kill_a_writer(self):
        """A process that is killed in the middle of a change of the merged file, after SQLite has
        written some of it: its journal stays beside the file."""
        code = ("import os, signal, sqlite3, sys\n"
                "db = sqlite3.connect(sys.argv[1])\n"
                "db.execute('DELETE FROM metadata')\n"
                "for n in range(600):\n"
                "    db.execute('INSERT OR REPLACE INTO tiles VALUES (18, ?, 7, ?)', (n, os.urandom(9000)))\n"
                "os.kill(os.getpid(), signal.SIGKILL)\n")
        done = subprocess.run([sys.executable, "-c", code, self.merged])
        self.assertEqual(done.returncode, -signal.SIGKILL)
        self.assertTrue(os.path.exists(self.merged + "-journal"))

    def sound(self):
        db = sqlite3.connect(self.merged)
        try:
            return db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            db.close()

    def test_killed_in_the_change_of_the_layer_the_next_run_takes_it_back(self):
        self.add("a", X0, Y0, RED, "2026-05-01")
        self.add("b", X0 + 60, Y0, GREEN, "2026-06-01")
        before, index = tiles(self.merged), imagery.read_index(self.data)
        self.kill_a_writer()
        self.assertFalse(imagery.in_step(self.data, index))                     # a reader cannot take it back
        imagery.prepare(self.data)
        self.assertFalse(os.path.exists(self.merged + "-journal"))
        self.assertTrue(self.sound())
        self.assertEqual(tiles(self.merged), before)
        self.assertTrue(imagery.in_step(self.data, index))

    def test_a_journal_never_meets_a_file_that_was_made_again(self):
        self.add("a", X0, Y0, RED, "2026-05-01")
        self.add("b", X0 + 60, Y0, GREEN, "2026-06-01")
        before = tiles(self.merged)
        self.kill_a_writer()
        imagery.rebuild(self.data)                                              # without prepare(): the old file's journal goes with it
        self.assertFalse(os.path.exists(self.merged + "-journal"))
        db = sqlite3.connect(self.merged)                                       # an open for writing: it would take a journal in
        db.execute("UPDATE metadata SET value = value")
        db.commit()
        db.close()
        self.assertTrue(self.sound())
        self.assertEqual(tiles(self.merged), before)

    def test_a_journal_with_nothing_to_take_back_does_not_stay(self):
        self.add("a", X0, Y0, RED, "2026-05-01")
        before = tiles(self.merged)
        open(self.merged + "-journal", "wb").close()                            # killed before SQLite wrote to the file
        imagery.prepare(self.data)
        self.assertFalse(os.path.exists(self.merged + "-journal"))
        self.assertEqual(tiles(self.merged), before)

    def test_a_first_import_that_was_killed_before_the_list_is_done_again(self):
        real = imagery.write_index
        calls = []

        def write(data, items):
            calls.append(len(items))
            if items:
                raise KeyboardInterrupt                                         # killed: the flight's file is in items/, the list does not have it
            real(data, items)

        imagery.write_index = write
        try:
            with self.assertRaises(KeyboardInterrupt):
                self.add("a", X0, Y0, RED, "2026-05-01")
        finally:
            imagery.write_index = real
        self.assertEqual(calls, [0, 1], "an empty list is written before the first import")
        self.assertEqual(imagery.prepare(self.data), [])                        # not a lost list: the file the list does not have is deleted
        self.assertEqual(imagery.item_files(self.data), [])

    def test_others_read_the_layer_while_a_change_is_worked_out(self):
        self.add("a", X0, Y0, RED, "2026-05-01")

        def reads(db):
            big = [(18, n, 7, os.urandom(9000)) for n in range(600)]           # more than SQLite's own cache of 2 MB
            db.executemany("INSERT OR REPLACE INTO tiles VALUES (?, ?, ?, ?)", big)
            reader = imagery.read_only(self.merged)
            try:
                return reader.execute("SELECT count(*) FROM tiles").fetchone()[0]
            except sqlite3.OperationalError:
                return None
            finally:
                reader.close()
                db.rollback()
                db.close()
        self.assertIsNone(reads(imagery.connect(self.merged)))                  # locked out
        self.assertEqual(reads(imagery.connect(self.merged, cache_mb=imagery.MERGE_CACHE_MB)), len(tiles(self.merged)))

    def run_tool(self, *args):
        with mock.patch.object(sys, "argv", ["imagery.py", *args]), mock.patch.dict(os.environ, {"FIELDMAP_DATA": self.data}):
            imagery.main()

    def test_a_lost_list_is_not_no_flights_and_rebuild_makes_it_again(self):
        a = self.add("a", X0, Y0, RED, "2026-05-01")
        b = self.add("b", X0 + 60, Y0, GREEN, "2026-06-01")
        imagery.rename(self.data, a["id"], "North Field")
        imagery.set_date(self.data, a["id"], "2026-07-01")
        before, index = tiles(self.merged), imagery.read_index(self.data)
        path = imagery.folder(self.data, "index.json")
        for lost in ("missing", "unreadable"):
            with self.subTest(lost=lost):
                if lost == "missing":
                    os.remove(path)
                else:
                    with open(path, "w") as f:
                        f.write("{\"items\": [")
                for what in (lambda: imagery.rename(self.data, b["id"], "x"), lambda: imagery.remove(self.data, a["id"]),
                             lambda: imagery.prepare(self.data), lambda: imagery.listing(self.data)):
                    with self.assertRaises(imagery.IndexLost) as e:
                        what()
                self.assertIn("The tiles of 2 orthophotos are still there", str(e.exception))
                self.assertEqual(len(os.listdir(imagery.folder(self.data, "items"))), 2)       # nothing deleted
                self.assertEqual(tiles(self.merged), before)
                self.run_tool("rebuild")
                again = imagery.read_index(self.data)
                clean = lambda items: sorted(({k: v for k, v in i.items() if k != "bytes"} for i in items), key=lambda i: i["id"])
                self.assertEqual(clean(again), clean(index))                    # with the new name and date
                self.assertEqual(tiles(self.merged), before)
                self.assertTrue(imagery.in_step(self.data, again))
        # A flight's file that does not say which flight it is: nothing is written, nothing deleted.
        os.remove(path)
        db = sqlite3.connect(imagery.item_path(self.data, b))
        db.execute("DELETE FROM metadata WHERE name = 'fieldmap_item'")
        db.commit()
        db.close()
        with self.assertRaises(SystemExit):
            with mock.patch.object(sys, "stderr", sys.stdout):
                self.run_tool("rebuild")
        self.assertFalse(os.path.exists(path))
        self.assertEqual(len(os.listdir(imagery.folder(self.data, "items"))), 2)
        # No list and no flights: a new server.
        self.tearDown()
        self.setUp()
        self.assertEqual(imagery.prepare(self.data), [])

    def test_a_flight_whose_tiles_are_lost_is_named_and_can_be_removed(self):
        a = self.add("a", X0, Y0, RED, "2026-05-01")
        b = self.add("b", X0 + 60, Y0, GREEN, "2026-06-01")
        c = self.add("c", X0 + 400, Y0, BLUE, "2026-06-02")
        os.remove(imagery.item_path(self.data, a))
        with open(imagery.item_path(self.data, c), "w") as f:
            f.write("not a tile file")
        photo(imagery.folder(self.data, "incoming", "d.tif"), X0 + 800, Y0, RED)
        for what in (lambda: imagery.import_photo(self.data, "d.tif", jobs=2), lambda: imagery.rebuild(self.data),
                     lambda: imagery.set_date(self.data, b["id"], "2026-06-03")):
            with self.assertRaises(imagery.Refused) as e:
                what()
            self.assertRegex(str(e.exception), r'^The tiles of the orthophoto "[ac]" are missing or cannot be read')
        self.assertEqual(len(imagery.read_index(self.data)), 3)
        # Remove works for each lost one, whatever the other is (the first says that another is lost too);
        # the layer is then the one that is left.
        with self.assertRaises(imagery.Refused) as e:
            imagery.remove(self.data, a["id"])
        self.assertIn('The tiles of the orthophoto "c" are missing', str(e.exception))
        self.assertEqual([i["id"] for i in imagery.read_index(self.data)], [b["id"], c["id"]])
        imagery.remove(self.data, c["id"])
        self.assertEqual([i["id"] for i in imagery.read_index(self.data)], [b["id"]])
        self.assertEqual(os.listdir(imagery.folder(self.data, "items")), [b["id"] + ".mbtiles"])
        self.assertTrue(imagery.in_step(self.data, imagery.read_index(self.data)))
        self.assertIsNone(self.at(X0 + 20, Y0 + 60))
        self.assertTrue(near(self.at(X0 + 150, Y0 + 60), GREEN))
        imagery.import_photo(self.data, "d.tif", jobs=2)
        self.assertTrue(near(self.at(X0 + 860, Y0 + 60), RED))

    def test_whole_tiles_are_copied_not_encoded_again(self):
        a = self.add("a", X0, Y0, RED, "2026-05-01", w=1200, h=1200)
        own = tiles(imagery.item_path(self.data, a))
        self.add("b", X0 + 300, Y0, GREEN, "2026-06-01", w=1200, h=1200)
        merged = tiles(self.merged)
        b = imagery.read_index(self.data)[-1]
        own_b = tiles(imagery.item_path(self.data, b))
        db = sqlite3.connect(imagery.item_path(self.data, b))
        fading = set(db.execute("SELECT zoom_level, tile_column, tile_row FROM weights"))
        db.close()
        whole = [k for k, d in own_b.items() if not imagery.has_alpha(d) and k not in fading]
        self.assertTrue(whole)
        self.assertTrue(fading)
        for k in whole:
            self.assertEqual(merged[k], own_b[k])                               # the newer flight's, at full weight
        alone = [k for k in own if k not in own_b]
        self.assertTrue(alone)
        for k in alone:
            self.assertEqual(merged[k], own[k])                                 # the older one's, where it is alone

    # Where flights overlap, the upper one fades into the lower one before its own edge.
    def test_blend_at_the_edge_of_the_upper_flight(self):
        self.add("old", X0, Y0, RED, "2026-05-01")                              # X0 .. X0+120
        self.add("new", X0 + 60, Y0, GREEN, "2026-06-01")                       # X0+60 .. X0+180: fades over 10 m
        y = Y0 + 60
        mix = lambda k: tuple(round(r * (1 - k) + g * k) for r, g in zip(RED, GREEN))
        close = lambda got, want: got is not None and all(abs(a - b) <= 30 for a, b in zip(got, want))
        self.assertTrue(near(self.at(X0 + 58, y), RED))                         # before the new one's edge
        self.assertTrue(close(self.at(X0 + 61.5, y), mix(0.15)), self.at(X0 + 61.5, y))
        self.assertTrue(close(self.at(X0 + 65, y), mix(0.5)), self.at(X0 + 65, y))
        self.assertTrue(close(self.at(X0 + 68.5, y), mix(0.85)), self.at(X0 + 68.5, y))
        self.assertTrue(near(self.at(X0 + 72, y), GREEN))                       # past the blend: the new one alone
        self.assertTrue(near(self.at(X0 + 119, y), GREEN))                      # the old one's edge is under full weight
        # No step anywhere along the line: each half metre differs little from the one before.
        last = self.at(X0 + 40, y)
        for i in range(1, 200):
            now = self.at(X0 + 40 + i * 0.5, y)
            self.assertIsNotNone(now)
            self.assertLessEqual(max(abs(a - b) for a, b in zip(now, last)), 30, f"step at {40 + i * 0.5} m")
            last = now
        # The layer itself is never half see-through: a pixel has picture, or has none.
        for data in tiles(self.merged).values():
            alpha = imagery.decode(data)[..., 3]
            self.assertTrue(((alpha == 0) | (alpha == 255)).all())

    def test_blend_where_the_lower_flight_ends_inside_it(self):
        # The old one ends 4 m inside the new one: the new one takes over before that edge.
        self.add("old", X0 - 56, Y0, RED, "2026-05-01")                         # .. X0+64
        self.add("new", X0 + 60, Y0, GREEN, "2026-06-01")                       # X0+60 ..
        y = Y0 + 60
        self.assertTrue(near(self.at(X0 + 58, y), RED))
        self.assertTrue(near(self.at(X0 + 66, y), GREEN))
        last = self.at(X0 + 50, y)
        for i in range(1, 60):
            now = self.at(X0 + 50 + i * 0.5, y)
            self.assertLessEqual(max(abs(a - b) for a, b in zip(now, last)), 75, f"step at {50 + i * 0.5} m")
            last = now

    def test_three_flights_blend_in_order(self):
        self.add("a", X0, Y0, RED, "2026-05-01")
        self.add("b", X0 + 40, Y0, GREEN, "2026-05-02")
        self.add("c", X0 + 80, Y0, BLUE, "2026-05-03")
        y = Y0 + 60
        for x, color in ((20, RED), (60, GREEN), (100, BLUE), (150, BLUE), (190, BLUE)):
            self.assertTrue(near(self.at(X0 + x, y), color), x)
        grown = tiles(self.merged)
        imagery.rebuild(self.data)
        self.assertEqual(tiles(self.merged), grown)

    def test_no_blend_with_zero_metres(self):
        os.environ["IMAGERY_BLEND_M"] = "0"
        try:
            self.add("old", X0, Y0, RED, "2026-05-01")
            new = self.add("new", X0 + 60, Y0, GREEN, "2026-06-01")
        finally:
            del os.environ["IMAGERY_BLEND_M"]
        self.assertTrue(near(self.at(X0 + 58, Y0 + 60), RED))
        self.assertTrue(near(self.at(X0 + 62, Y0 + 60), GREEN))                 # a hard edge
        db = sqlite3.connect(imagery.item_path(self.data, new))
        self.assertEqual(db.execute("SELECT count(*) FROM weights").fetchone()[0], 0)
        db.close()

if __name__ == "__main__":
    unittest.main()

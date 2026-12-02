"""Tests for tools/tilewriter.py's reading of a mosaic at low zooms, and for elevation-tiles.py
end to end on a small mosaic of two resolutions (as the USGS tiles over the Copernicus cells).
Needs GDAL's Python bindings (the tool container has them): skipped without.
Run: python3 -m unittest tools/test_tilewriter.py"""
import math
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    import numpy as np
    from osgeo import gdal
    import tilewriter
except ImportError:
    gdal = None

WEST, SOUTH = -76, 40                # the mosaic: 2 x 2 degrees from here


def height(lon, lat):
    """A smooth surface, the same whatever the grid it is sampled on."""
    return 300 + 120 * np.sin(np.radians(lon * 40)) + 80 * np.cos(np.radians(lat * 55))


def tile(path, lon, lat, n, nodata=None, hole=False):
    ds = gdal.GetDriverByName("GTiff").Create(path, n, n, 1, gdal.GDT_Float32, options=["TILED=YES", "COMPRESS=DEFLATE"])
    ds.SetGeoTransform((lon, 1 / n, 0, lat + 1, 0, -1 / n))
    ds.SetProjection("EPSG:4326")
    xs, ys = lon + (np.arange(n) + 0.5) / n, lat + 1 - (np.arange(n) + 0.5) / n
    arr = height(xs[None, :], ys[:, None]).astype(np.float32)
    band = ds.GetRasterBand(1)
    if nodata is not None:
        band.SetNoDataValue(nodata)
        if hole:
            arr[n // 4:n // 2, n // 4:n // 2] = nodata      # the coarse tile shows through
    band.WriteArray(arr)
    ds.BuildOverviews("AVERAGE", [2, 4, 8, 16])


def block(z, lon, lat, tiles):
    """Web Mercator bounds of `tiles` x `tiles` tiles at zoom z whose north-west tile holds lon, lat."""
    k, o = 2 ** z, tilewriter.ORIGIN
    x = int((lon + 180) / 360 * k)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * k)
    size = 2 * o / k
    return (-o + x * size, o - (y + tiles) * size, -o + (x + tiles) * size, o - y * size)


@unittest.skipIf(gdal is None, "GDAL's Python bindings are not installed")
class MosaicTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        coarse, fine = [], []
        for i in range(2):
            for j in range(2):
                c, f = (os.path.join(cls.tmp.name, f"{kind}-{i}{j}.tif") for kind in ("coarse", "fine"))
                tile(c, WEST + i, SOUTH + j, 600)
                tile(f, WEST + i, SOUTH + j, 1800, nodata=-999999.0, hole=(i, j) == (0, 1))
                coarse.append(c)
                fine.append(f)
        cls.mosaic = os.path.join(cls.tmp.name, "mosaic.vrt")
        gdal.BuildVRT(cls.mosaic, coarse + fine, resolution="highest", resampleAlg="bilinear", allowProjectionDifference=True)
        cls.plain = os.path.join(cls.tmp.name, "plain.vrt")
        gdal.BuildVRT(cls.plain, coarse)

    @classmethod
    def tearDownClass(cls):
        tilewriter._open.clear()
        cls.tmp.cleanup()

    def warp(self, src, bounds, size):
        ds = gdal.Warp("", src, format="MEM", dstSRS="EPSG:3857", outputBounds=bounds, width=size, height=size,
                       resampleAlg="average", dstNodata=-32768.0)
        return ds.GetRasterBand(1).ReadAsArray()

    def test_a_mosaic_of_two_resolutions_shows_no_overviews_but_one_resolution_does(self):
        self.assertFalse(tilewriter.has_overviews(self.mosaic), "why the warper reads it at full resolution")
        self.assertTrue(tilewriter.has_overviews(self.plain))

    def test_a_low_zoom_is_read_reduced_and_gives_the_same_heights(self):
        bounds = block(8, WEST + 0.1, SOUTH + 1.5, 1)       # one tile: 256 px over about 1.4 degrees
        small = tilewriter.reduced(self.mosaic, bounds, 256, 256)
        self.assertIsNotNone(small)
        full = gdal.Open(self.mosaic)
        step = small.GetGeoTransform()[1]
        self.assertGreaterEqual(step, 2 * full.GetGeoTransform()[1], "coarser than the mosaic: read from overviews")
        self.assertLess(small.RasterXSize * small.RasterYSize, full.RasterXSize * full.RasterYSize / 4)
        direct, quick = self.warp(self.mosaic, bounds, 256), self.warp(small, bounds, 256)
        inside = (direct > -30000) & (quick > -30000)
        self.assertGreater(inside.mean(), 0.6, "most of the tile lies in the mosaic")
        self.assertLess(np.abs(direct - quick)[inside].max(), 0.5, "metres, on a surface that rises 200 m")
        # The same pixels have data, but for the one row or column at the mosaic's edge.
        self.assertLess(((direct > -30000) != (quick > -30000)).mean(), 0.01)

    def test_nothing_to_gain_or_nothing_there_is_left_to_the_warper(self):
        self.assertIsNone(tilewriter.reduced(self.mosaic, block(13, WEST + 0.5, SOUTH + 1.5, 8), 2048, 2048),
                          "block pixels about as fine as the mosaic's")
        self.assertIsNone(tilewriter.reduced(self.mosaic, block(8, 10.0, 50.0, 1), 256, 256), "misses the mosaic")

    def test_elevation_tiles_end_to_end(self):
        out = os.path.join(self.tmp.name, "elevation.mbtiles")
        env = {**os.environ, "BUILD_MEMORY": "2g"}
        done = subprocess.run([sys.executable, os.path.join(HERE, "elevation-tiles.py"), "--minzoom", "7", "--maxzoom", "11",
                               "--encoding", "mapbox", "--format", "webp", "--jobs", "3", self.mosaic, out],
                              capture_output=True, text=True, env=env, timeout=300)
        self.assertEqual(0, done.returncode, done.stderr[-2000:])
        self.assertRegex(done.stdout, r"\d processes.*, \d+ MB read cache each", "the plan is in the build log")
        db = sqlite3.connect(out)
        zooms = dict(db.execute("SELECT zoom_level, count(*) FROM tiles GROUP BY zoom_level"))
        self.assertEqual({7, 8, 9, 10, 11}, set(zooms))
        self.assertGreater(zooms[11], zooms[9])
        # One low-zoom tile decoded: the surface's heights (mapbox terrain-RGB), not no data.
        z, x, y, data = db.execute("SELECT zoom_level, tile_column, tile_row, tile_data FROM tiles WHERE zoom_level = 8 "
                                   "ORDER BY length(tile_data) DESC").fetchone()
        gdal.FileFromMemBuffer("/vsimem/t.webp", bytes(data))
        rgb = gdal.Open("/vsimem/t.webp").ReadAsArray().astype(np.float64)
        h = -10000 + (rgb[0] * 65536 + rgb[1] * 256 + rgb[2]) * 0.1
        have = h > -9000
        self.assertGreater(have.sum(), 100)
        self.assertTrue(100 <= h[have].min() and h[have].max() <= 500, (h[have].min(), h[have].max()))
        gdal.Unlink("/vsimem/t.webp")


if __name__ == "__main__":
    unittest.main()

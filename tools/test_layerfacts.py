#!/usr/bin/env python3
"""Tests for tools/layerfacts.py: the facts the Map Builder shows under each installed layer, read from
old-style metadata (what builds wrote before) and new-style (the fieldmap:* rows), from files that are
missing, empty or not MBTiles at all, and the stamping that new builds do.
Run: python3 -m unittest tools/test_layerfacts.py"""
import importlib.util
import json
import os
import sqlite3
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
spec = importlib.util.spec_from_file_location("layerfacts", os.path.join(HERE, "layerfacts.py"))
lf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lf)

USGS = "USGS 3D Elevation Program; Copernicus DEM (c) ESA"
COPERNICUS = "Copernicus DEM (c) ESA"
WORLD = "-180,-85.05113,180,85.05113"


def mbtiles(path, **meta):
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE metadata (name text, value text)")
    db.executemany("INSERT INTO metadata VALUES (?, ?)", [(k.replace("__", ":"), str(v)) for k, v in meta.items()])
    db.commit()
    db.close()


def fields(*names):
    return json.dumps({"vector_layers": [{"id": "contours_major", "fields": {n: "Number" for n in names}}]})


class FactsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def file(self, _file="layer.mbtiles", **meta):
        path = os.path.join(self.tmp.name, _file)
        mbtiles(path, **meta)
        return path

    def show(self, key, **meta):
        return lf.describe(key, self.file(f"{key}-{len(os.listdir(self.tmp.name))}.mbtiles", **meta))

    # ---------- contour lines ----------

    def test_old_contours_from_the_10_m_data_in_feet(self):
        got = self.show("contours", name="Contours (ft)", attribution=USGS, minzoom=8, maxzoom=14, json=fields("elev_ft"))
        self.assertEqual(["Elevation data: 10 m USGS, with 30 m satellite data where USGS has none",
                          "Interval 40 ft, index lines every 200 ft", "Highest zoom: 14"], got)

    def test_old_contours_from_the_30_m_data_in_meters(self):
        got = self.show("contours", name="Contours (m)", attribution=COPERNICUS, maxzoom=14)
        self.assertEqual(["Elevation data: 30 m satellite", "Interval 20 m, index lines every 100 m", "Highest zoom: 14"], got)

    def test_old_contours_units_from_the_tile_fields_when_the_name_says_nothing(self):
        self.assertIn("Interval 40 ft, index lines every 200 ft", self.show("contours", name="Contours", attribution=COPERNICUS, json=fields("elev_ft")))
        self.assertIn("Interval 20 m, index lines every 100 m", self.show("contours", name="x", attribution=COPERNICUS, json=fields("elev_m")))

    def test_what_an_old_file_does_not_say_is_left_out_not_guessed(self):
        # A contour file from another builder: no attribution, no units anywhere, no zoom.
        self.assertEqual([], self.show("contours", name="terrain", json=fields("ele")))
        self.assertEqual(["Highest zoom: 14"], self.show("contours", name="terrain", maxzoom=14))
        # Both unit fields: unclear, so nothing is said of the units.
        self.assertEqual([], self.show("contours", name="x", json=fields("elev_ft", "elev_m")))

    def test_new_contours_say_what_they_were_stamped_with_over_what_the_attribution_says(self):
        got = self.show("contours", attribution=COPERNICUS, maxzoom=14, fieldmap__dem="usgs", fieldmap__units="m")
        self.assertEqual(["Elevation data: 10 m USGS, with 30 m satellite data where USGS has none",
                          "Interval 20 m, index lines every 100 m", "Highest zoom: 14"], got)

    # ---------- hillshade, the very high resolution area, elevation ----------

    def test_hillshade_old_and_new(self):
        self.assertEqual(["Elevation data: 10 m USGS, with 30 m satellite data where USGS has none", "Highest zoom: 12"],
                         self.show("hillshade", name="Hillshade", attribution=USGS, maxzoom=12))
        self.assertEqual(["Elevation data: 30 m satellite", "Highest zoom: 12"],
                         self.show("hillshade", attribution="x", maxzoom=12, fieldmap__dem="copernicus"))
        self.assertEqual(["Highest zoom: 12"], self.show("hillshade", name="Hillshade", maxzoom=12))

    def test_the_very_high_resolution_area_says_its_size_and_centre_from_its_bounds(self):
        # 20 km by 20 km at 45 degrees north (a made-up place).
        half_lat = 10 / 111.32
        half_lon = half_lat / 0.70710678
        bounds = f"{10 - half_lon:.5f},{45 - half_lat:.5f},{10 + half_lon:.5f},{45 + half_lat:.5f}"
        got = self.show("detail", name="Hillshade", attribution="USGS 3D Elevation Program", bounds=bounds, maxzoom=17)
        self.assertEqual(["1 m USGS lidar", "About 20 × 20 km, centered at 45.000° N, 10.000° E", "Highest zoom: 17"], got)

    def test_the_very_high_resolution_area_without_bounds_still_says_what_it_is(self):
        self.assertEqual(["1 m USGS lidar", "Highest zoom: 17"], self.show("detail", maxzoom=17))
        self.assertEqual(["1 m USGS lidar"], self.show("detail", bounds="nonsense"))

    def test_elevation_data_from_its_source_row(self):
        self.assertEqual(["Elevation data: 10 m USGS, with 30 m satellite data where USGS has none", "Highest zoom: 13"],
                         self.show("elevation", fieldmap__source="USGS 3DEP 1/3 arc-second (bare ground); Copernicus GLO-30 where USGS has no data",
                                   fieldmap__source_date="x", maxzoom=13))
        self.assertEqual(["Elevation data: 30 m satellite", "Highest zoom: 12"],
                         self.show("elevation", fieldmap__source="Copernicus GLO-30", maxzoom=12))
        self.assertEqual(["Source: Some Other Survey", "Highest zoom: 12"],
                         self.show("elevation", fieldmap__source="Some Other Survey", maxzoom=12))

    # ---------- base map ----------

    def test_old_base_map_with_the_world_overview(self):
        got = self.show("basemap", name="OpenMapTiles", bounds=WORLD, planetiler__osm__osmosisreplicationtime="2026-11-20T21:21:30Z")
        self.assertEqual(["OpenStreetMap data from 2026-11-20", "World Overview included"], got)

    def test_old_base_map_of_a_region_only_and_nothing_else_known(self):
        self.assertEqual(["No World Overview"], self.show("basemap", name="OpenMapTiles", bounds="-76,38,-74,40"))
        self.assertEqual([], self.show("basemap", name="OpenMapTiles"))

    def test_new_base_map_says_the_date_the_world_overview_and_the_language(self):
        got = self.show("basemap", bounds="-76,38,-74,40", fieldmap__osm_date="2026-12-01", fieldmap__world="yes", fieldmap__language="en")
        self.assertEqual(["OpenStreetMap data from 2026-12-01", "World Overview included", "Place names in English"], got)
        got = self.show("basemap", fieldmap__world="no", fieldmap__language="all")
        self.assertEqual(["No World Overview", "Place names in all languages"], got)
        self.assertEqual(["No World Overview"], self.show("basemap", fieldmap__world="no", fieldmap__language="tlh"))

    # ---------- other layers, and files that are not what they should be ----------

    def test_layers_with_nothing_to_say_say_nothing(self):
        for key in ("extras", "usdata", "routing", "nonsense"):
            self.assertEqual([], self.show(key, attribution=USGS, maxzoom=14), key)

    def test_a_file_that_is_missing_empty_or_not_a_database_gives_no_facts(self):
        self.assertEqual([], lf.describe("contours", os.path.join(self.tmp.name, "nothing.mbtiles")))
        empty = os.path.join(self.tmp.name, "empty.mbtiles")
        open(empty, "w").close()
        self.assertEqual([], lf.describe("contours", empty))
        text = os.path.join(self.tmp.name, "text.mbtiles")
        with open(text, "w") as f:
            f.write("this is not a database " * 50)
        self.assertEqual([], lf.describe("contours", text))
        none = os.path.join(self.tmp.name, "none.mbtiles")
        db = sqlite3.connect(none)
        db.execute("CREATE TABLE tiles (zoom_level integer)")
        db.commit()
        db.close()
        self.assertEqual([], lf.describe("contours", none))
        self.assertEqual([], lf.describe("contours", self.tmp.name), "a folder")
        self.assertEqual([], self.show("contours"), "a file with an empty metadata table")

    def test_reading_changes_nothing_and_makes_nothing(self):
        before = os.listdir(self.tmp.name)
        lf.describe("contours", os.path.join(self.tmp.name, "nothing.mbtiles"))
        self.assertEqual(before, os.listdir(self.tmp.name))
        path = self.file("x.mbtiles", attribution=USGS)
        mtime = os.path.getmtime(path)
        lf.describe("hillshade", path)
        self.assertEqual(mtime, os.path.getmtime(path))
        self.assertEqual(["x.mbtiles"], [n for n in os.listdir(self.tmp.name) if n.startswith("x")], "no journal left")

    def test_the_answer_follows_the_file_when_it_is_replaced(self):
        path = os.path.join(self.tmp.name, "c.mbtiles")
        mbtiles(path, name="Contours (ft)")
        self.assertIn("Interval 40 ft, index lines every 200 ft", lf.describe("contours", path))
        os.remove(path)
        mbtiles(path, name="Contours (m)", maxzoom=14)
        self.assertEqual(["Interval 20 m, index lines every 100 m", "Highest zoom: 14"], lf.describe("contours", path))


class AboutTest(unittest.TestCase):
    """Where a layer's data comes from, when it was built, and where the very high resolution area is."""

    def test_the_source_follows_the_data_the_file_names(self):
        self.assertEqual("Calculated from USGS 3D Elevation Program (10 m), with Copernicus DEM (30 m satellite) where USGS has none",
                         lf.source_of("contours", {"attribution": USGS}))
        self.assertEqual("Calculated from Copernicus DEM, a 30 m satellite elevation model", lf.source_of("hillshade", {"attribution": COPERNICUS}))
        self.assertEqual("USGS 3D Elevation Program, 1 m lidar (bare ground)", lf.source_of("detail", {}))
        self.assertEqual("Copernicus DEM, a 30 m satellite elevation model", lf.source_of("elevation", {"fieldmap:source": "Copernicus GLO-30"}))
        self.assertEqual("Some Survey", lf.source_of("elevation", {"fieldmap:source": "Some Survey"}))
        self.assertIsNone(lf.source_of("contours", {"name": "terrain"}), "not guessed")
        self.assertEqual("OpenStreetMap contributors", lf.source_of("basemap", {}))
        self.assertEqual("OpenStreetMap contributors", lf.source_of("extras", None))

    def test_us_government_data_names_its_credits_without_markup(self):
        self.assertEqual("US public domain: FAA DOF, USGS GNIS", lf.source_of("usdata", {"attribution": "US public domain: <b>FAA DOF</b>, USGS GNIS"}))
        self.assertEqual("US government data", lf.source_of("usdata", {}))

    def test_built_and_box(self):
        self.assertEqual("2026-11-20", lf.built_of({"fieldmap:built": "2026-11-20"}))
        self.assertIsNone(lf.built_of({"fieldmap:built": "last week"}))
        self.assertIsNone(lf.built_of(None))
        self.assertEqual([9.9, 44.9, 10.1, 45.1], lf.box_of("detail", {"bounds": "9.9,44.9,10.1,45.1"}))
        self.assertIsNone(lf.box_of("contours", {"bounds": "9.9,44.9,10.1,45.1"}), "only the very high resolution area is shown")
        self.assertIsNone(lf.box_of("detail", {"bounds": "10,45,9,44"}))
        self.assertIsNone(lf.box_of("detail", {}))


class StampTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "c.mbtiles")
        mbtiles(self.path, name="Contours (ft)", attribution=USGS, maxzoom=14)

    def rows(self):
        db = sqlite3.connect(self.path)
        try:
            return dict(db.execute("SELECT name, value FROM metadata"))
        finally:
            db.close()

    def test_stamping_writes_the_rows_and_replaces_older_ones(self):
        lf.stamp(self.path, {"dem": "usgs", "units": "ft"})
        lf.stamp(self.path, {"dem": "copernicus"})
        rows = self.rows()
        self.assertEqual(("copernicus", "ft"), (rows["fieldmap:dem"], rows["fieldmap:units"]))
        self.assertEqual("Contours (ft)", rows["name"], "the rest of the metadata stays")
        db = sqlite3.connect(self.path)
        self.assertEqual(1, db.execute("SELECT count(*) FROM metadata WHERE name = 'fieldmap:dem'").fetchone()[0])
        db.close()

    def test_a_stamped_file_is_read_back_the_same(self):
        lf.stamp(self.path, {"dem": "copernicus", "units": "m"})
        self.assertEqual(["Elevation data: 30 m satellite", "Interval 20 m, index lines every 100 m", "Highest zoom: 14"],
                         lf.facts("contours", lf.read_metadata(self.path)))

    def test_only_known_facts_with_known_values_are_written(self):
        for bad in ({"dem": "lidar"}, {"units": "yd"}, {"osm_date": "last week"}, {"language": "xx"}, {"mystery": "1"}, {"world": "maybe"}):
            with self.assertRaises(ValueError, msg=bad):
                lf.stamp(self.path, bad)
        self.assertNotIn("fieldmap:mystery", self.rows())
        lf.stamp(self.path, {"osm_date": "2026-12-01", "language": "all", "world": "yes"})

    def test_the_command_line_stamps_and_never_fails_a_build(self):
        run = lambda *args: subprocess.run(["python3", os.path.join(HERE, "layerfacts.py"), *args], capture_output=True, text=True)
        done = run("stamp", self.path, "dem=usgs", "units=ft")
        self.assertEqual(0, done.returncode)
        self.assertEqual("usgs", self.rows()["fieldmap:dem"])
        for args in (("stamp", os.path.join(self.tmp.name, "nothing.mbtiles"), "dem=usgs"), ("stamp", self.path, "dem=bogus")):
            done = run(*args)
            self.assertEqual(0, done.returncode, done.stderr)
            self.assertIn("Note:", done.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "nothing.mbtiles")), "not made by a stamp")
        done = run("show", "contours", self.path)
        self.assertIn("Interval 40 ft", done.stdout)


class BuildScriptsTest(unittest.TestCase):
    """The scripts that build the layers write the facts, and nothing they write can fail a build."""

    def text(self, name):
        with open(os.path.join(REPO, "scripts", name)) as f:
            return f.read()

    def test_each_layer_script_stamps_its_file(self):
        self.assertIn('stamp_layer "$OUT_DIR/contours.mbtiles" "dem=$DEM_SOURCE" "units=$UNITS"', self.text("build-contours.sh"))
        self.assertIn('stamp_layer "$OUT_DIR/hillshade.mbtiles" "dem=$DEM_SOURCE"', self.text("build-hillshade.sh"))
        self.assertIn('stamp_layer "$OUT_DIR/hillshade-detail.mbtiles" dem=usgs1m', self.text("build-detail.sh"))
        self.assertIn('stamp_layer "$OUT_DIR/elevation.mbtiles" "dem=$DEM_SOURCE"', self.text("build-elevation.sh"))
        lib = self.text("lib.sh")
        self.assertIn("stamp_basemap", lib)
        self.assertIn("|| true", lib[lib.index("stamp_layer() {"):lib.index("stamp_layer() {") + 200])

    def bash(self, script, **env):
        full = {**os.environ, "REPO_DIR": REPO, "FIELDMAP_BUILD_LOCKED": "1", "IN_TOOLS": "1", **env}
        return subprocess.run(["bash", "-c", "set -euo pipefail; source " + os.path.join(REPO, "scripts/lib.sh") + "; " + script],
                              capture_output=True, text=True, env=full, cwd=REPO)

    def test_the_base_map_gets_its_date_world_overview_and_language(self):
        with tempfile.TemporaryDirectory() as data:
            os.makedirs(os.path.join(data, "sources"))
            with open(os.path.join(data, "sources", "area.osm.date"), "w") as f:
                f.write("2026-12-01\n")
            out = os.path.join(data, "basemap.mbtiles")
            mbtiles(out, name="OpenMapTiles", bounds="-76,38,-74,40")
            done = self.bash(f'stamp_basemap "{out}" area.osm.pbf yes', FIELDMAP_DATA=data, LANGUAGE="en")
            self.assertEqual(0, done.returncode, done.stderr)
            self.assertEqual(["OpenStreetMap data from 2026-12-01", "World Overview included", "Place names in English"],
                             lf.describe("basemap", out))
            # No language chosen: all languages; no date file: no date.
            os.remove(os.path.join(data, "sources", "area.osm.date"))
            mbtiles(out + ".2", name="x")
            self.bash(f'stamp_basemap "{out}.2" area.osm.pbf no', FIELDMAP_DATA=data, LANGUAGE="")
            self.assertEqual(["No World Overview", "Place names in all languages"], lf.describe("basemap", out + ".2"))

    def test_a_file_that_cannot_be_stamped_does_not_fail_the_build_step(self):
        with tempfile.TemporaryDirectory() as data:
            done = self.bash(f'stamp_layer "{data}/nothing.mbtiles" dem=usgs; echo went on', FIELDMAP_DATA=data)
            self.assertEqual((0, "went on"), (done.returncode, done.stdout.strip()))


if __name__ == "__main__":
    unittest.main()

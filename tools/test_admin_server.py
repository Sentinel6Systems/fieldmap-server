#!/usr/bin/env python3
"""Tests for tools/admin-server.py: Pi mode, the RAM check, the free-space reserve and the services a
build stops, Free Up Storage, Software Update, Aerial Imagery. Run: python3 -m unittest tools/test_admin_server.py"""
import importlib.util
import io
import json
import os
import subprocess
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS = ("PI_MODE", "BUILD_MEMORY", "BUILD_RESERVE_GB", "FIELDMAP_PAUSE_UNITS", "FIELDMAP_DATA")


class AdminServerBase(unittest.TestCase):
    """The page's module, loaded against a throwaway folder."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = self.dir.name
        self.data = os.path.join(self.root, "data")
        os.makedirs(os.path.join(self.data, "admin"))
        env = {k: v for k, v in os.environ.items() if k not in SETTINGS}
        env.update(FIELDMAP_DATA=self.data, FIELDMAP_PAUSE_STATE=os.path.join(self.root, "paused.json"),
                   FIELDMAP_PAUSE_HELPER=os.path.join(self.root, "pause-services"))
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        spec = importlib.util.spec_from_file_location("admin_server", os.path.join(HERE, "admin-server.py"))
        self.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.m)
        del os.environ["FIELDMAP_DATA"]          # from .env below, as on a real server
        self.m.ROOT = self.root                  # .env is read from here
        self.ram = 3.7                           # a 4 GB Raspberry Pi
        self.m.ram_gb = lambda: self.ram
        self.write_env("")

    def tearDown(self):
        self.dir.cleanup()

    def write_env(self, text):
        with open(os.path.join(self.root, ".env"), "w") as f:
            f.write(text)

    def selection(self, regions=("us/delaware",), layers=("basemap", "contours", "hillshade", "elevation", "routing"),
                  **options):
        return {"regions": list(regions), "layers": list(layers), "options": options}

    def estimate(self, body, free_gb=500):
        usage = mock.Mock(free=free_gb * 1024 ** 3, total=1000 * 1024 ** 3)
        with mock.patch.object(self.m.shutil, "disk_usage", return_value=usage):
            return self.m.estimate(*self.m.check_selection(body))


class AdminServerTest(AdminServerBase):
    # ---------- Pi mode ----------

    # ---------- what is installed ----------

    def test_installed_names_only_while_the_file_is_the_built_one(self):
        path = os.path.join(self.data, "basemap.mbtiles")
        with open(path, "wb") as f:
            f.write(b"x" * 100)
        built = int(time.time())
        os.utime(path, (built - 5, built - 5))
        mtime = self.m.layer_mtime("basemap")
        self.m.write_json(self.m.STATE, {"basemap": {"names": ["Delaware"], "built": built, "mtime": mtime}})
        self.assertEqual(self.m.layers_status()["basemap"]["names"], ["Delaware"])
        os.utime(path, (built + 3600, built + 3600))          # a larger region copied over it
        now = self.m.layers_status()["basemap"]
        self.assertTrue(now["present"])
        self.assertNotIn("names", now)                         # "built outside the Map Builder"

    def test_installed_layers_say_what_their_files_hold(self):
        import sqlite3
        path = os.path.join(self.data, "contours.mbtiles")
        db = sqlite3.connect(path)
        db.execute("CREATE TABLE metadata (name text, value text)")
        db.executemany("INSERT INTO metadata VALUES (?, ?)", [("name", "Contours (ft)"), ("attribution", "USGS 3D Elevation Program; Copernicus DEM (c) ESA"), ("maxzoom", "14")])
        db.commit()
        db.close()
        facts = self.m.layers_status()["contours"]["facts"]
        self.assertEqual(["Elevation data: 10 m USGS, with 30 m satellite data where USGS has none", "Interval 40 ft, index lines every 200 ft", "Highest zoom: 14"], facts)
        # From the file, not from the record or the options: a file copied in says the same.
        self.m.write_json(self.m.STATE, {"contours": {"names": ["Delaware"], "built": 1, "options": {"terrain": "30m"}}})
        self.assertEqual(facts, self.m.layers_status()["contours"]["facts"])
        # No file, a placeholder, a file that is not a database: no facts, and no error.
        self.assertEqual([], self.m.layers_status()["hillshade"]["facts"])
        with open(os.path.join(self.data, "hillshade.mbtiles"), "w") as f:
            f.write("not a database " * 20)
        self.assertEqual([], self.m.layers_status()["hillshade"]["facts"])
        os.makedirs(os.path.join(self.data, "routing"))
        self.assertEqual([], self.m.layers_status()["routing"]["facts"])

    def layer_file(self, _file, **meta):
        import sqlite3
        db = sqlite3.connect(os.path.join(self.data, _file))
        db.execute("CREATE TABLE metadata (name text, value text)")
        db.executemany("INSERT INTO metadata VALUES (?, ?)", [(k.replace("__", ":"), str(v)) for k, v in meta.items()])
        db.commit()
        db.close()
        return os.path.join(self.data, _file)

    def test_map_data_has_an_entry_for_each_installed_layer_and_only_those(self):
        self.m.MAP_DATA["at"] = 0
        base = self.layer_file("basemap.mbtiles", bounds="-180,-85.05113,180,85.05113", fieldmap__osm_date="2026-12-01", fieldmap__language="en")
        self.layer_file("contours.mbtiles", name="Contours (m)", attribution="Copernicus DEM (c) ESA", maxzoom="14", fieldmap__built="2026-11-20")
        with open(os.path.join(self.data, "hillshade.mbtiles"), "w") as f:
            f.write("not a database")                  # present, but says nothing: still an entry, with nothing to say
        built = int(time.time()) - 86400 * 3
        os.utime(base, (built, built))
        self.m.write_json(self.m.STATE, {"basemap": {"names": ["Alpha", "Beta"], "built": built, "mtime": self.m.layer_mtime("basemap")}})
        entries = {e["key"]: e for e in self.m.map_data()}
        self.assertEqual(["basemap", "contours", "hillshade"], list(entries), "in the Map Builder's order; the others are not installed")
        self.assertEqual(
            {"key": "basemap", "name": "Base Map", "what": "Roads, towns, rivers, borders and place names.", "source": "OpenStreetMap contributors",
             "area": ["Alpha", "Beta"], "facts": ["OpenStreetMap data from 2026-12-01", "World Overview included", "Place names in English"],
             "built": time.strftime("%Y-%m-%d", time.gmtime(built))}, entries["basemap"])
        c = entries["contours"]
        self.assertEqual(("Calculated from Copernicus DEM, a 30 m satellite elevation model", None, "2026-11-20"), (c["source"], c["area"], c["built"]))
        self.assertEqual(["Elevation data: 30 m satellite", "Interval 20 m, index lines every 100 m", "Highest zoom: 14"], c["facts"])
        h = entries["hillshade"]
        self.assertEqual(([], None, None, None), (h["facts"], h["source"], h["area"], h["built"]))

    def test_the_map_opens_on_the_regions_that_were_built(self):
        regions = {"area-a": {"bbox": [10.0, 20.0, 12.5, 22.0]}, "area-b": {"bbox": [170.0, -10.0, -175.0, -5.0]}, "area-c": {"bbox": [0, 0, 1, 1]}}
        with mock.patch.object(self.m, "REGIONS", regions):
            self.assertEqual([], self.m.built_regions(), "nothing installed")
            path = self.layer_file("basemap.mbtiles", bounds="-180,-85.05113,180,85.05113")
            self.assertEqual([], self.m.built_regions(), "a base map nobody recorded (copied in): no regions known")
            record = {"regions": ["area-a", "area-b", "gone", 7], "names": ["A", "B"], "built": int(time.time()), "mtime": self.m.layer_mtime("basemap")}
            self.m.write_json(self.m.STATE, {"basemap": record})
            self.assertEqual([[10.0, 20.0, 12.5, 22.0], [170.0, -10.0, -175.0, -5.0]], self.m.built_regions(),
                             "the boxes of the regions of the record; an unknown one is left out, a box across the 180th meridian is kept as it is")
            os.utime(path, (record["built"] + 7200, record["built"] + 7200))
            self.assertEqual([], self.m.built_regions(), "the record is about an older file: the file was copied over it")
            self.m.write_json(self.m.STATE, {"basemap": {**record, "regions": "area-a", "mtime": self.m.layer_mtime("basemap")}})
            self.assertEqual([], self.m.built_regions(), "a record that is not one")

    def test_the_map_opens_on_the_regional_layers_when_no_regions_are_recorded(self):
        self.layer_file("basemap.mbtiles", bounds="-180,-85.05113,180,85.05113")          # the World Overview is merged in
        self.layer_file("contours.mbtiles", bounds="10.0,20.0,12.5,22.0")
        self.layer_file("hillshade.mbtiles", bounds="11,21,14,23")
        self.layer_file("elevation.mbtiles", bounds="-180,-85.05113,180,85.05113")          # says it covers the world: no help
        self.layer_file("extras.mbtiles", bounds="not,numbers")
        self.layer_file("usdata.mbtiles", bounds="14,23,11,21")                             # upside down
        self.layer_file("hillshade-detail.mbtiles", bounds="11.1,21.1,11.2,21.2")           # the 1 m area is not a regional layer
        self.assertEqual([], self.m.built_regions(), "no record")
        self.assertEqual([[10.0, 20.0, 12.5, 22.0], [11.0, 21.0, 14.0, 23.0]], self.m.layer_areas())

    def test_an_empty_placeholder_or_missing_file_gives_no_area(self):
        self.assertEqual([], self.m.layer_areas())
        with open(os.path.join(self.data, "contours.mbtiles"), "w") as f:
            f.write("not a database")
        self.assertEqual([], self.m.layer_areas())

    def test_the_very_high_resolution_area_can_be_shown_on_the_map(self):
        self.m.MAP_DATA["at"] = 0
        self.layer_file("hillshade-detail.mbtiles", bounds="9.9,44.9,10.1,45.1", maxzoom="17")
        entry = self.m.map_data()[0]
        self.assertEqual(("detail", "Very High Resolution Area", [9.9, 44.9, 10.1, 45.1]), (entry["key"], entry["name"], entry["box"]))

    def test_map_data_holds_nothing_about_the_machine(self):
        self.m.MAP_DATA["at"] = 0
        self.layer_file("basemap.mbtiles", bounds="-76,38,-74,40", attribution="x")
        self.m.write_json(self.m.STATE, {"basemap": {"names": ["Alpha"], "built": 1, "options": {"terrain": "1m", "language": "en"}, "mtime": self.m.layer_mtime("basemap")}})
        text = json.dumps(self.m.map_data())
        for private in (self.data, self.root, "size_gb", "options", "terrain", "pause", "free_gb", "mtime", "/"):
            self.assertNotIn(private, text.replace("Roads, towns, rivers, borders and place names.", "").replace("2026", ""), private)

    def test_the_endpoint_is_open_but_the_rest_still_asks_for_the_access_code(self):
        import http.client
        self.m.MAP_DATA["at"] = 0
        self.layer_file("basemap.mbtiles", bounds="-76,38,-74,40")
        os.environ["ADMIN_PIN"] = "1234"
        server = self.m.ThreadingHTTPServer(("127.0.0.1", 0), self.m.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def get(path):
            c = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
            c.request("GET", path)
            r = c.getresponse()
            body = r.read()
            c.close()
            return r.status, body
        status, body = get("/api/mapdata")
        self.assertEqual(200, status)
        self.assertEqual(["basemap"], [e["key"] for e in json.loads(body)["layers"]])
        self.assertEqual(([], []), (json.loads(body)["regions"], json.loads(body)["areas"]), "nothing recorded, so no region, and a base map alone gives no area")
        self.assertEqual(401, get("/api/status")[0])
        self.assertEqual(401, get("/api/update")[0])
        self.assertEqual(401, get("/api/cleanup")[0])
        self.assertEqual(401, get("/api/first-visit")[0], "the setting is the owner's to read and change")
        self.assertIsNone(json.loads(body)["first"])

    def test_the_first_visit_view_is_saved_read_and_cleared_over_http(self):
        import http.client
        self.m.MAP_DATA["at"] = 0
        os.environ["ADMIN_PIN"] = "1234"
        server = self.m.ThreadingHTTPServer(("127.0.0.1", 0), self.m.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def call(method, path, body=None, cookie=None):
            c = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
            headers = {"Content-Type": "application/json"}
            if cookie:
                headers["Cookie"] = cookie
            c.request(method, path, json.dumps(body) if body is not None else None, headers)
            r = c.getresponse()
            data = r.read()
            cookie_out = r.getheader("Set-Cookie")
            c.close()
            return r.status, json.loads(data or b"{}"), cookie_out
        self.assertEqual(401, call("POST", "/api/first-visit", {"address": "10/20/30"})[0], "not without the Access Code")
        self.assertIsNone(self.m.first_visit())
        status, _, cookie = call("POST", "/api/login", {"pin": "1234"})
        cookie = cookie.split(";")[0]
        status, body, _ = call("POST", "/api/first-visit", {"address": "http://box.example/map/#10.5/45.25/-100.75"}, cookie)
        self.assertEqual((200, {"view": {"zoom": 10.5, "lat": 45.25, "lng": -100.75}}), (status, body))
        self.assertEqual({"view": {"zoom": 10.5, "lat": 45.25, "lng": -100.75}}, call("GET", "/api/first-visit", cookie=cookie)[1])
        self.assertEqual({"zoom": 10.5, "lat": 45.25, "lng": -100.75}, call("GET", "/api/mapdata")[1]["first"], "open to the map, which needs no sign-in")
        self.assertTrue(os.path.isfile(os.path.join(self.data, "admin", "first-visit.json")), "kept in the data folder")
        status, body, _ = call("POST", "/api/first-visit", {"address": "nonsense"}, cookie)
        self.assertEqual(400, status)
        self.assertIn("not an address of the map", body["error"])
        self.assertEqual(10.5, self.m.first_visit()["zoom"], "a refused value changes nothing")
        self.assertEqual((200, {"view": None}), call("POST", "/api/first-visit", {"clear": True}, cookie)[:2])
        self.assertIsNone(call("GET", "/api/mapdata")[1]["first"])
        self.assertEqual(200, call("POST", "/api/first-visit", {"clear": True}, cookie)[0], "clearing nothing is fine")

    def test_what_the_owner_pastes_is_read_the_ways_the_map_writes_it(self):
        want = {"zoom": 12.0, "lat": 45.5, "lng": -100.25}
        for text in ("12/45.5/-100.25", "#12/45.5/-100.25", " 12/45.5/-100.25\n", "http://box.example/map/#12/45.5/-100.25",
                     "https://box.example/map/?print#12/45.5/-100.25/0/0", "http://192.0.2.7/map/#12/45.5/-100.25/35.5/20"):
            self.assertEqual(want, self.m.parse_view(text), text)
        self.assertEqual({"zoom": 9.46, "lat": 45.12346, "lng": 1.00001}, self.m.parse_view("9.456/45.123456/1.000012"))

    def test_a_value_that_is_not_a_place_is_refused_in_plain_words(self):
        for text in ("", None, "map", "12/45", "12/45/abc", "http://box.example/map/", "http://box.example/map/#", "12/45.5/-100.25/x",
                     "20/45/10", "-1/45/10", "12/90/10", "12/-85.5/10", "12/45/181", "12/45/-200", "99/0/0", "12/45/10; rm -rf /"):
            with self.assertRaises(self.m.BadRequest, msg=repr(text)):
                self.m.parse_view(text)
        with self.assertRaisesRegex(self.m.BadRequest, "zoom must be between 0 and 19"):
            self.m.parse_view("25/0/0")
        with self.assertRaisesRegex(self.m.BadRequest, "latitude"):
            self.m.parse_view("5/89/0")
        with self.assertRaisesRegex(self.m.BadRequest, "longitude"):
            self.m.parse_view("5/0/190")

    def test_a_saved_setting_that_is_not_one_means_the_automatic_choice(self):
        for text in ("not json", "[]", "null", '{"zoom": 5}', '{"zoom": 99, "lat": 1, "lng": 1}', '{"zoom": "a", "lat": 1, "lng": 1}'):
            with open(self.m.FIRST_VISIT, "w") as f:
                f.write(text)
            self.assertIsNone(self.m.first_visit(), text)
        self.m.set_first_visit({"address": "7/1.5/2.5"})
        self.assertEqual({"zoom": 7.0, "lat": 1.5, "lng": 2.5}, self.m.first_visit())

    def test_installed_names_of_an_older_record(self):
        path = os.path.join(self.data, "basemap.mbtiles")
        with open(path, "wb") as f:
            f.write(b"x" * 100)
        built = int(time.time())
        self.m.write_json(self.m.STATE, {"basemap": {"names": ["Delaware"], "built": built}})   # no "mtime"
        os.utime(path, (built - 600, built - 600))             # written by that build
        self.assertEqual(self.m.layers_status()["basemap"]["names"], ["Delaware"])
        os.utime(path, (built + 3600, built + 3600))           # copied in later
        self.assertNotIn("names", self.m.layers_status()["basemap"])

    def test_pi_mode_from_ram(self):
        self.assertTrue(self.m.pi_mode())
        self.ram = 7.6                           # an 8 GB machine
        self.assertFalse(self.m.pi_mode())

    def test_pi_mode_from_env(self):
        self.write_env("PI_MODE=no\n")
        self.assertFalse(self.m.pi_mode())
        self.ram = 31
        self.write_env('PI_MODE="yes"\n')
        self.assertTrue(self.m.pi_mode())
        # The environment wins over .env, as in scripts/lib.sh.
        with mock.patch.dict(os.environ, {"PI_MODE": "no"}):
            self.assertFalse(self.m.pi_mode())

    def test_memory_cap_and_reserve(self):
        self.assertEqual(self.m.build_memory_gb(), 3.0)
        self.assertEqual(self.m.reserve_gb(), 5)
        self.write_env("BUILD_MEMORY=2048m\nBUILD_RESERVE_GB=8\n")
        self.assertEqual(self.m.build_memory_gb(), 2)
        self.assertEqual(self.m.reserve_gb(), 8)
        self.ram = 64
        self.write_env("")
        self.assertIsNone(self.m.build_memory_gb())
        self.assertEqual(self.m.reserve_gb(), 0)
        self.write_env("BUILD_MEMORY=12g\n")     # a cap on a large machine too, when set
        self.assertEqual(self.m.build_memory_gb(), 12)

    def test_data_folder_from_env_file(self):
        self.write_env(f"FIELDMAP_DATA={self.data}\n")
        self.assertEqual(self.m.setting("FIELDMAP_DATA"), self.data)
        self.assertEqual(self.m.DATA, self.data)

    # ---------- 30 m only ----------

    def test_pi_mode_refuses_fine_terrain(self):
        for terrain in ("10m", "1m"):
            with self.assertRaises(self.m.BadRequest) as e:
                self.m.check_selection(self.selection(terrain=terrain))
            self.assertIn("Standard", str(e.exception))
        self.m.check_selection(self.selection(terrain="30m"))
        self.ram = 16
        self.m.check_selection(self.selection(terrain="10m"))

    def test_region_file_in_pi_mode(self):
        regions, layers, options = self.m.check_selection(self.selection())
        text = self.m.region_file(regions, options)
        self.assertIn('DEM_SOURCE="copernicus"', text)
        self.assertIn('PLANETILER_MEMORY="2048m"', text)       # two thirds of 3.0 GB
        self.ram = 32
        regions, layers, options = self.m.check_selection(self.selection(terrain="10m"))
        self.assertIn('PLANETILER_MEMORY="16g"', self.m.region_file(regions, options))

    def test_pi_mode_refuses_world_overview_it_cannot_build(self):
        with self.assertRaises(self.m.BadRequest) as e:
            self.m.check_selection(self.selection(world=True))
        self.assertIn("World Overview", str(e.exception))
        open(os.path.join(self.data, "world-z0-8.mbtiles"), "w").close()      # copied in from elsewhere
        self.m.check_selection(self.selection(world=True))
        # Without the base map, the option does not matter.
        os.remove(os.path.join(self.data, "world-z0-8.mbtiles"))
        self.m.check_selection(self.selection(layers=["contours"], world=True))

    # ---------- the RAM check ----------

    def test_small_region_fits_in_pi_mode(self):
        e = self.estimate(self.selection())
        self.assertEqual(e["memory_problem"], "")
        self.assertTrue(e["ok"])
        self.assertTrue(e["pi"])
        self.assertEqual(e["memory_gb"], 3.0)

    def test_large_base_map_is_refused_before_it_starts(self):
        e = self.estimate(self.selection(regions=["germany"]))
        self.assertFalse(e["ok"])
        self.assertTrue(e["space_ok"])
        self.assertIn("too large for this server to build the base map", e["memory_problem"])
        self.assertIn("4.5 GB", e["memory_problem"])
        with self.assertRaises(self.m.BadRequest) as err:
            self.m.check_build(e, {})
        self.assertEqual(str(err.exception), e["memory_problem"])
        # The same regions without the layers that run Planetiler: the terrain works cell by cell.
        e = self.estimate(self.selection(regions=["germany"], layers=["contours", "hillshade"]))
        self.assertEqual(e["memory_problem"], "")
        # The printed map details run Planetiler too.
        e = self.estimate(self.selection(regions=["germany"], layers=["extras"]))
        self.assertIn("printed map details", e["memory_problem"])

    def test_no_ram_check_without_a_cap(self):
        self.ram = 64
        e = self.estimate(self.selection(regions=["germany"]))
        self.assertEqual(e["memory_problem"], "")
        self.assertIsNone(e["memory_gb"])

    def test_machine_with_less_ram_than_the_cap(self):
        self.ram = 1.8
        e = self.estimate(self.selection())
        self.assertIn("1.8 GB of RAM", e["memory_problem"])
        self.assertIn("BUILD_MEMORY", e["memory_problem"])

    def test_pi_pace_is_slower(self):
        # A large region: on a small one the fixed start of each step is most of the time.
        body = self.selection(regions=["germany"])
        work = lambda e: sum(i["hours"] for i in e["items"] if i["key"] not in ("osm", "dem", "routing"))
        pi = work(self.estimate(body))
        self.ram = 7.6
        pc = work(self.estimate(body))
        self.assertGreater(pi, pc * 2)

    # ---------- the free-space reserve ----------

    def test_reserve_is_kept_free(self):
        e = self.estimate(self.selection(), free_gb=500)
        need = e["need_gb"]
        e = self.estimate(self.selection(), free_gb=need + 4)          # fits, but leaves under 5 GB
        self.assertFalse(e["space_ok"])
        self.assertFalse(e["ok"])
        with self.assertRaises(self.m.BadRequest) as err:
            self.m.check_build(e, {})
        self.assertIn("5 GB must stay free", str(err.exception))
        self.assertTrue(self.estimate(self.selection(), free_gb=need + 6)["ok"])

    # ---------- services stopped during a build ----------

    def test_pause_list_shown_and_confirmed(self):
        self.write_env("FIELDMAP_PAUSE_UNITS=jellyfin calibre-web docker:kiwix nginx\n")
        p = self.m.pause_list()
        self.assertEqual(p["services"], ["jellyfin", "calibre-web", "kiwix"])
        self.assertEqual([r["name"] for r in p["refused"]], ["nginx"])
        self.assertEqual(p["stopped"], [])
        self.assertFalse(p["ready"])
        e = self.estimate(self.selection())
        with self.assertRaises(self.m.BadRequest) as err:
            self.m.check_build(e, {"pause_ok": True})
        self.assertIn("not set up", str(err.exception))
        open(self.m.PAUSE_HELPER, "w").close()
        with self.assertRaises(self.m.BadRequest) as err:
            self.m.check_build(e, {})
        self.assertIn("jellyfin, calibre-web, kiwix", str(err.exception))
        self.m.check_build(e, {"pause_ok": True})
        self.write_env("")
        self.m.check_build(e, {})                # nothing to stop: nothing to confirm

    def test_status_shows_what_is_stopped(self):
        with open(self.m.PAUSE_STATE, "w") as f:
            json.dump({"since": 1, "stopped": [{"kind": "unit", "name": "jellyfin.service", "label": "jellyfin"}]}, f)
        with mock.patch.object(self.m, "on_sd_card", return_value=True):
            s = self.m.status()
        self.assertEqual(s["pause"]["stopped"], ["jellyfin"])
        self.assertTrue(s["pi"])
        self.assertTrue(s["sd_card"])
        self.assertEqual(s["memory_gb"], 3.0)

    def test_restore_runs_the_helper_only_when_something_is_stopped(self):
        calls = []

        def run(args, **_kw):
            calls.append(args)
            os.remove(self.m.PAUSE_STATE)
            return mock.Mock(returncode=0, stdout="Started again: jellyfin.\n")

        with mock.patch.object(self.m.subprocess, "run", side_effect=run):
            self.assertTrue(self.m.restore_services(say=lambda _l: None))
            self.assertEqual(calls, [])
            open(self.m.PAUSE_STATE, "w").close()
            said = []
            self.assertTrue(self.m.restore_services(say=said.append))
        self.assertEqual(calls, [["sudo", "-n", self.m.PAUSE_HELPER, "restore"]])
        self.assertEqual(said, ["Started again: jellyfin."])

    def test_dead_build_starts_the_services_again(self):
        self.m.write_json(self.m.JOB, {"state": "running", "pid": 999999999, "started": 1,
                                       "request": {"layers": ["basemap"], "names": ["Delaware"]}})
        restored = []
        with mock.patch.object(self.m, "restore_services", side_effect=lambda **_kw: restored.append(1)):
            job = self.m.job_status()
            for t in list(self.m.threading.enumerate()):
                if t is not self.m.threading.current_thread() and t.daemon:
                    t.join(5)
        self.assertEqual(job["state"], "failed")
        self.assertEqual(restored, [1])

    # ---------- the drive ----------

    def test_sd_card_from_device_number(self):
        with mock.patch.object(self.m.os, "stat", return_value=mock.Mock(st_dev=os.makedev(179, 2))):
            self.assertTrue(self.m.on_sd_card("/srv/maps"))

    def test_sd_card_from_mount_source(self):
        mountinfo = ("22 1 0:21 / / rw,relatime - ext4 /dev/sda2 rw\n"
                     "30 22 0:33 / /srv/maps rw,relatime - btrfs /dev/mmcblk0p3 rw\n")
        st = mock.Mock(st_dev=os.makedev(0, 33))
        with mock.patch.object(self.m.os, "stat", return_value=st), \
                mock.patch.object(self.m.os.path, "realpath", side_effect=lambda p: p), \
                mock.patch("builtins.open", mock.mock_open(read_data=mountinfo)):
            self.assertTrue(self.m.on_sd_card("/srv/maps/data"))
            self.assertFalse(self.m.on_sd_card("/opt/fieldmap-server/data"))


    # ---------- Free Up Storage ----------

    def put(self, rel, size):
        path = os.path.join(self.data, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.truncate(size)                     # sparse: the size counts, nothing is written
        return path

    def post(self, path, body=b"{}"):
        h = self.m.Handler.__new__(self.m.Handler)
        h.path, h.rfile = path, io.BytesIO(body)
        h.headers = {"Content-Type": "application/json", "Content-Length": str(len(body))}
        sent = []
        h.send = lambda code, data, *a, **k: sent.append((code, data))
        h.do_POST()
        return sent[0]

    def test_cleanup_deletes_downloads_and_build_files_only(self):
        mb = 100 * 1024 ** 2
        self.put("sources/extracts/delaware-latest.osm.pbf", 3 * mb)
        self.put("cache/dem/Copernicus_DSM_COG_10_N38_00_W076_00_DEM.tif", 2 * mb)
        self.put("tmp/feature.db", mb)
        self.put("incoming/basemap.mbtiles", mb)
        maps = [self.put("basemap.mbtiles", mb), self.put("routing/W80_N35.rd5", mb), self.put("admin/job.json", 10)]
        elsewhere = os.path.join(self.root, "elsewhere")
        os.makedirs(elsewhere)
        os.symlink(elsewhere, os.path.join(self.data, "cache", "linked"))
        before = self.m.cleanup_status()
        self.assertAlmostEqual(0.684, before["gb"], places=3)
        self.assertAlmostEqual(0.293, before["parts"]["sources"], places=3)
        self.assertEqual(0, before["planet_gb"])
        self.assertTrue(self.m.staged())
        self.assertEqual([], self.m.clean_up())
        self.assertEqual(0, self.m.cleanup_status()["gb"])
        self.assertFalse(self.m.staged())
        for k in self.m.CLEANUP:
            self.assertEqual([], os.listdir(os.path.join(self.data, k)))      # the folders themselves stay
        self.assertTrue(all(os.path.exists(p) for p in maps))
        self.assertTrue(os.path.isdir(elsewhere))                              # a link is removed, not followed

    def test_cleanup_names_the_world_planet(self):
        self.put("sources/planet-z0-8.osm.pbf", 512 * 1024 ** 2)
        self.assertEqual(0.5, self.m.cleanup_status()["planet_gb"])

    def wait_cleanup(self):
        for _ in range(500):
            if not self.m.CLEANING["running"]:
                return
            time.sleep(0.01)
        self.fail("Free Up Storage did not finish")

    def test_cleanup_runs_in_the_background_with_the_build_lock(self):
        path = self.put("sources/extracts/delaware-latest.osm.pbf", 10)
        deleting = threading.Event()
        release = threading.Event()

        def slow():
            deleting.set()
            release.wait(5)
            return []

        with mock.patch.object(self.m, "clean_up", side_effect=slow):
            self.assertEqual((200, {"ok": True}), self.post("/api/cleanup"))
            deleting.wait(5)
            self.assertEqual({"running": True}, self.m.cleanup_status())
            self.assertTrue(self.m.build_locked())                 # a build from the command line waits
            code, data = self.post("/api/cleanup")
            self.assertEqual(400, code)
            release.set()
            self.wait_cleanup()
        self.assertFalse(self.m.build_locked())
        self.assertTrue(os.path.exists(path))                      # clean_up was replaced above
        self.assertEqual((200, {"ok": True}), self.post("/api/cleanup"))
        self.wait_cleanup()
        self.assertFalse(os.path.exists(path))

    def test_cleanup_waits_for_a_running_build(self):
        path = self.put("sources/extracts/delaware-latest.osm.pbf", 10)
        with mock.patch.object(self.m, "job_status", return_value={"state": "running"}):
            code, data = self.post("/api/cleanup")
        self.assertEqual(400, code)
        self.assertIn("build is in progress", data["error"])
        # A build started on the command line holds the lock (scripts/lib.sh).
        lock = self.m.build_lock()
        try:
            code, data = self.post("/api/cleanup")
            self.assertEqual(400, code)
            self.assertIn("command line", data["error"])
        finally:
            lock.close()
        self.assertTrue(os.path.exists(path))

    def test_the_build_lock_is_shared_with_the_scripts(self):
        lib = os.path.join(os.path.dirname(HERE), "scripts", "lib.sh")
        script = f'set -euo pipefail; REPO_DIR="{os.path.dirname(HERE)}"; source "{lib}"; echo locked'
        env = dict(os.environ, FIELDMAP_DATA=self.data)
        env.pop("FIELDMAP_BUILD_LOCKED", None)
        run = lambda e: subprocess.run(["bash", "-c", script], env=e, capture_output=True, text=True)
        self.assertEqual("locked", run(env).stdout.strip())
        lock = self.m.build_lock()                                  # a build from this page
        try:
            r = run(env)
            self.assertEqual(1, r.returncode)
            self.assertIn("another build", r.stderr)
            self.assertEqual(0, run(dict(env, FIELDMAP_BUILD_LOCKED="1")).returncode)   # build-region.sh's own steps
        finally:
            lock.close()


class SoftwareUpdateTest(AdminServerBase):
    """The page's side of Software Update: what it shows, when the press is refused, and that the
    press only touches a file."""

    def setUp(self):
        super().setUp()
        t = self.root
        self.env_git = {**os.environ, "HOME": t, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
                        "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                        "GIT_COMMITTER_NAME": "T", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
        origin, self.clone = os.path.join(t, "origin.git"), os.path.join(t, "clone")
        self.git(t, "init", "-q", "--bare", "-b", "main", origin)
        self.git(t, "clone", "-q", origin, self.clone)
        with open(os.path.join(self.clone, "app.txt"), "w") as f:
            f.write("one\n")
        self.git(self.clone, "add", "app.txt")
        self.git(self.clone, "commit", "-q", "-m", "First")
        self.git(self.clone, "push", "-q", "origin", "main")
        self.m.ROOT = self.clone
        self.m.UPDATE_REQUESTED["at"] = None
        patcher = mock.patch.object(self.m.updater, "installed", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        state = mock.patch.object(self.m.updater, "STATE_DIR", os.path.join(t, "state"))
        state.start()
        self.addCleanup(state.stop)
        self.m.update_config = lambda: self.m.updater.Config(self.clone, "someone", self.data, os.path.join(t, "state"), drop=[])
        self.request = os.path.join(self.data, "admin", "update-request")

    def git(self, cwd, *args):
        done = subprocess.run(["git", "-C", cwd, *args], env=self.env_git, capture_output=True, text=True)
        self.assertEqual(0, done.returncode, done.stderr)

    def test_it_says_when_update_is_not_set_up_yet(self):
        with mock.patch.object(self.m.updater, "installed", return_value=False):
            s = self.m.update_status()
            self.assertFalse(s["can_start"])
            self.assertIn("not set up", s["blocked"])
            with self.assertRaises(self.m.BadRequest):
                self.m.start_update()
        self.assertFalse(os.path.exists(self.request))

    def test_the_version_and_the_state_are_shown(self):
        s = self.m.update_status()
        self.assertEqual(("First", "main", "origin/main", 0, 0), (s["version"]["subject"], s["branch"], s["upstream"], s["behind"], s["ahead"]))
        self.assertTrue(s["can_start"])
        self.assertEqual("idle", s["state"])
        self.assertIn("./scripts/install.sh", s["by_hand"])
        self.write_env("FIELDMAP_NGINX_DIR=/etc/nginx/x.d\n")
        self.m.ROOT = self.clone
        with open(os.path.join(self.clone, ".env"), "w") as f:
            f.write("FIELDMAP_NGINX_DIR=/etc/nginx/x.d\n")
        self.assertIn("install-nginx.sh", self.m.update_status()["by_hand"])

    def test_the_press_touches_one_file_and_a_second_press_is_refused(self):
        self.m.start_update()
        self.assertTrue(os.path.exists(self.request))
        self.assertEqual("requested", self.m.update_status()["state"])
        self.assertTrue(self.m.update_busy())
        with self.assertRaises(self.m.BadRequest) as why:
            self.m.start_update()
        self.assertIn("already running", str(why.exception))

    def test_a_build_or_free_up_storage_refuses_the_press_and_the_other_way_round(self):
        with mock.patch.object(self.m, "job_status", return_value={"state": "running"}):
            with self.assertRaises(self.m.BadRequest) as why:
                self.m.start_update()
        self.assertIn("map build", str(why.exception))
        self.assertFalse(os.path.exists(self.request))
        self.m.start_update()
        with self.assertRaises(self.m.BadRequest) as why:
            self.m.start_cleanup()
        self.assertIn("software update", str(why.exception))

    def test_changes_of_its_own_refuse_the_press_with_the_reason(self):
        with open(os.path.join(self.clone, "app.txt"), "w") as f:
            f.write("edited\n")
        s = self.m.update_status()
        self.assertFalse(s["can_start"])
        self.assertIn("changed on this server", s["blocked"])
        with self.assertRaises(self.m.BadRequest):
            self.m.start_update()
        self.assertFalse(os.path.exists(self.request))

    def test_the_status_carries_the_one_result_area(self):
        self.assertIsNone(self.m.update_status()["result"], "nothing to say before the first update")
        self.m.start_update()
        r = self.m.update_status()["result"]
        self.assertEqual(("working", "Starting Update"), (r["tone"], r["heading"]))
        with open(os.path.join(self.clone, "app.txt"), "w") as f:
            f.write("edited\n")
        self.m.UPDATE_REQUESTED["at"] = None
        r = self.m.update_status()["result"]
        self.assertEqual(("failed", "Update Not Possible"), (r["tone"], r["heading"]))
        self.assertIn("changed on this server", r["sentence"])
        with mock.patch.object(self.m.updater, "installed", return_value=False):
            self.assertIsNone(self.m.update_status()["result"], "the Not Set Up Yet card is the area then")

    def test_the_page_never_runs_anything_of_its_own_for_an_update(self):
        real = self.m.subprocess.Popen
        with mock.patch.object(self.m.subprocess, "Popen", wraps=real) as popen:
            self.m.start_update()
        # Only read-only git (and systemctl is-active) is run by the page: no fetch, merge or installer.
        self.assertTrue(popen.call_args_list)
        for call in popen.call_args_list:
            argv = [str(a) for a in call.args[0]]
            self.assertIn(argv[0], ("git", "systemctl", "ps", "pgrep"), argv)
            self.assertFalse({"fetch", "merge", "pull", "checkout", "reset"} & set(argv), argv)
            self.assertFalse(any("install" in a for a in argv), argv)


class ImageryTest(AdminServerBase):
    """Aerial Imagery in the Map Builder: the upload in parts, the list, the jobs and what they may not
    run beside, and the outlines the map gets."""

    ORIGIN = "http://maps.example"

    def setUp(self):
        super().setUp()
        self.incoming = os.path.join(self.data, "imagery", "incoming")
        self.disk(500)

    def disk(self, free_gb):
        usage = mock.Mock(free=int(free_gb * 1024 ** 3), total=1000 * 1024 ** 3)
        patcher = mock.patch.object(self.m.shutil, "disk_usage", return_value=usage)
        patcher.start()
        self.addCleanup(patcher.stop)

    def put(self, rel, size=10, age=60):
        path = os.path.join(self.data, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.truncate(size)
        os.utime(path, (time.time() - age,) * 2)
        return path

    def post(self, path, body=None):
        body = json.dumps(body or {}).encode()
        h = self.m.Handler.__new__(self.m.Handler)
        h.path, h.rfile = path, io.BytesIO(body)
        h.headers = {"Content-Type": "application/json", "Content-Length": str(len(body))}
        sent = []
        h.send = lambda code, data, *a, **k: sent.append((code, data))
        h.do_POST()
        return sent[0]

    def send_part(self, name, offset, total, data, length=None, origin=ORIGIN, host="maps.example", token=None, rfile=None):
        h = self.m.Handler.__new__(self.m.Handler)
        h.path, h.rfile = f"/api/imagery/upload/{name}?offset={offset}&total={total}", rfile or io.BytesIO(data)
        h.headers = {"Host": host}
        if token:
            h.headers["X-Upload-Token"] = token
        if length != "":
            h.headers["Content-Length"] = str(len(data) if length is None else length)
        if origin:
            h.headers["Origin"] = origin
        sent = []
        h.send = lambda code, data, *a, **k: sent.append((code, data))
        h.do_PUT()
        self.unread = len(data) - h.rfile.tell()
        self.closed = getattr(h, "close_connection", False)
        return sent[0]

    def first_part(self, name, total, data):
        """The part that starts an upload: the token the server made for it."""
        code, answer = self.send_part(name, 0, total, data)
        self.assertEqual((200, len(data)), (code, answer.get("offset")), answer)
        return answer["token"]

    def flight(self, ident, name, date, imported):
        return {"id": ident, "name": name, "date": date, "imported": imported, "bounds": [-75.01, 40.0, -75.0, 40.01],
                "outline": {"type": "Polygon", "coordinates": [[[-75.01, 40.0], [-75.0, 40.0], [-75.0, 40.01], [-75.01, 40.0]]]},
                "minzoom": 14, "maxzoom": 20, "pixel_cm": 5.0, "area_m2": 1000.0, "tiles": 10, "bytes": 1000,
                "file": "north_field.tif", "file_bytes": 5000}

    def index(self, *items):
        os.makedirs(os.path.join(self.data, "imagery"), exist_ok=True)
        with open(self.m.IMAGERY_INDEX, "w") as f:
            json.dump({"version": 1, "items": list(items)}, f)

    def layer(self, *items):
        """imagery.mbtiles as tools/imagery.py leaves it: it says which orthophotos it was made from."""
        import sqlite3
        if os.path.exists(self.m.IMAGERY_LAYER):
            os.remove(self.m.IMAGERY_LAYER)
        db = sqlite3.connect(self.m.IMAGERY_LAYER)
        db.execute("CREATE TABLE metadata (name TEXT, value TEXT)")
        db.execute("INSERT INTO metadata VALUES ('fieldmap_items', ?)", (json.dumps([[i["id"], i["date"], i["imported"]] for i in items]),))
        db.commit()
        db.close()

    def running(self, **job):
        """An imagery job that runs: its record names this test's own process, which is not a job's."""
        record = {"state": "running", "pid": os.getpid(), "started": 1, "action": "import", "label": "North",
                  "request": {"file": "north.tif", "name": "North", "date": ""}, **job}
        self.m.write_json(self.m.IMAGERY_JOB, record)
        patcher = mock.patch.object(self.m, "is_build_process", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    A, B = "0123456789ab", "ba9876543210"

    # ---------- the upload ----------

    def test_an_upload_arrives_in_parts_and_carries_on_after_a_break(self):
        data = bytes(range(256)) * 40                                  # 10,240 bytes, in parts of 4,000
        self.assertEqual({"offset": 0, "done": False, "other": False}, self.m.upload_state("north.tif"))
        code, answer = self.send_part("north.tif", 0, len(data), data[:4000])
        token = answer.pop("token")
        self.assertEqual((200, {"ok": True, "offset": 4000}), (code, answer))
        self.assertGreaterEqual(len(token), 20)
        self.assertEqual([{"file": "north.tif", "bytes": 4000}], self.m.imagery_status()["uploads"])
        self.assertEqual([], self.m.imagery_status()["incoming"], "not ready before its last part")
        # The page lost an answer and does not know where the server is: it is told.
        part = lambda offset, end=None: self.send_part("north.tif", offset, len(data), data[offset:end], token=token)
        self.assertEqual((409, {"offset": 4000}), part(0, 4000))
        self.assertEqual((409, {"offset": 4000}), part(8000))
        self.assertEqual(4000, os.path.getsize(os.path.join(self.incoming, "north.tif.part")), "a refused part adds nothing")
        self.assertEqual({"offset": 4000, "done": False, "other": False}, self.m.upload_state("north.tif", token))
        self.assertEqual((200, {"ok": True, "offset": 8000}), part(4000, 8000), "only the first answer has the token")
        self.assertEqual((200, {"ok": True, "offset": len(data), "done": True}), part(8000))
        with open(os.path.join(self.incoming, "north.tif"), "rb") as f:
            self.assertEqual(data, f.read())
        self.assertEqual(["north.tif"], os.listdir(self.incoming), "nothing is kept of the upload beside its file")
        self.assertEqual({"offset": 0, "done": True, "other": False}, self.m.upload_state("north.tif", token))
        self.assertEqual({"offset": 0, "done": True, "other": True}, self.m.upload_state("north.tif"), "a file of this name, to another page")
        ready = self.m.imagery_status()["incoming"]
        self.assertEqual([("north.tif", len(data), True)], [(r["file"], r["bytes"], r["name_ok"]) for r in ready],
                         "a finished upload is ready at once")
        code, answer = self.send_part("north.tif", 0, len(data), data[:4000])
        self.assertEqual(400, code)
        self.assertIn("already has a file with this name (north.tif). Import it or delete it under Ready to Import", answer["error"])

    # One upload is one sender's: the token the first part got, and the size it gave.
    def test_an_upload_is_not_carried_on_by_another_sender(self):
        mine, theirs = b"a" * 9000, b"b" * 9000
        token = self.first_part("north.tif", 9000, mine[:3000])
        part = os.path.join(self.incoming, "north.tif.part")
        with open(part + ".json") as f:
            self.assertEqual({"token": token, "total": 9000}, json.load(f), "kept beside the part: a restart of the service keeps it")
        refused = (409, {"error": self.m.NOT_THIS_UPLOAD, "other": True})
        # Another page with a file of the same name: its first part, a part at the right place, its own token.
        for offset, total, tok in ((0, 9000, None), (3000, 9000, None), (3000, 9000, "x" * 22), (3000, 9000, token[:-1]),
                                   (3000, 9001, token), (3000, 20 * 1024 ** 3, token), (6000, 9000, None)):
            self.assertEqual(refused, self.send_part("north.tif", offset, total, theirs[:3000], token=tok), (offset, total, tok))
            self.assertEqual(0, self.unread, "read to its end, and dropped")
        self.assertNotIn("offset", refused[1], "not the answer that says: carry on from here")
        self.assertEqual(3000, os.path.getsize(part))
        self.assertEqual({"offset": 3000, "done": False, "other": True}, self.m.upload_state("north.tif"))
        self.assertEqual({"offset": 3000, "done": False, "other": True}, self.m.upload_state("north.tif", "x" * 22))
        self.assertEqual({"offset": 3000, "done": False, "other": False}, self.m.upload_state("north.tif", token))
        # The other page does not delete it while it arrives; its own page does (Cancel Upload), and anyone once it has stopped.
        code, answer = self.post("/api/imagery/discard", {"file": "north.tif.part"})
        self.assertEqual(400, code)
        self.assertIn("in progress from another page", answer["error"])
        self.assertEqual(400, self.post("/api/imagery/discard", {"file": "north.tif.part", "token": ["x"]})[0])
        self.assertEqual(200, self.send_part("north.tif", 3000, 9000, mine[3000:6000], token=token)[0])
        self.assertEqual((200, {"ok": True}), self.post("/api/imagery/discard", {"file": "north.tif.part", "token": token}))
        self.assertEqual([], os.listdir(self.incoming))
        # Its sender is told that it is gone, also after another upload of the name has started.
        self.assertEqual(refused, self.send_part("north.tif", 6000, 9000, mine[6000:], token=token))
        other = self.first_part("north.tif", 9000, theirs[:3000])
        self.assertNotEqual(token, other)
        self.assertEqual(refused, self.send_part("north.tif", 3000, 9000, mine[3000:6000], token=token))
        for offset in (3000, 6000):
            self.assertEqual(200, self.send_part("north.tif", offset, 9000, theirs[offset:offset + 3000], token=other)[0])
        with open(os.path.join(self.incoming, "north.tif"), "rb") as f:
            self.assertEqual(theirs, f.read(), "one sender's bytes only")
        # An upload that has stopped for a minute is anyone's to delete.
        self.first_part("south.tif", 9000, mine[:3000])
        os.utime(os.path.join(self.incoming, "south.tif.part"), (time.time() - 61,) * 2)
        self.assertEqual((200, {"ok": True}), self.post("/api/imagery/discard", {"file": "south.tif.part"}))
        self.assertEqual(["north.tif"], os.listdir(self.incoming))

    def test_a_part_with_nothing_kept_of_it_starts_the_upload_again(self):
        # The first part broke: the part is empty, and the token was never given out.
        self.assertEqual(400, self.send_part("north.tif", 0, 100, b"a" * 10, length=40)[0])
        self.assertEqual(0, os.path.getsize(os.path.join(self.incoming, "north.tif.part")))
        self.assertEqual({"offset": 0, "done": False, "other": False}, self.m.upload_state("north.tif"))
        self.assertEqual((200, {"ok": True}), self.post("/api/imagery/discard", {"file": "north.tif.part"}), "Cancel Upload, with no token yet")
        self.assertEqual([], os.listdir(self.incoming))
        token = self.first_part("north.tif", 100, b"a" * 40)
        self.assertEqual((200, {"ok": True, "offset": 100, "done": True}), self.send_part("north.tif", 40, 100, b"b" * 60, token=token))
        # A file of one part: the token comes with "done".
        code, answer = self.send_part("one.tif", 0, 4, b"abcd")
        self.assertEqual((200, True, 4), (code, answer["done"], answer["offset"]))
        self.assertEqual({"offset": 0, "done": True, "other": False}, self.m.upload_state("one.tif", answer["token"]))
        # A part with no list beside it (copied in by hand) is nobody's upload.
        self.put("imagery/incoming/hand.tif.part", 40)
        self.assertEqual(409, self.send_part("hand.tif", 40, 100, b"b" * 60, token="x" * 22)[0])
        self.assertTrue(self.m.upload_state("hand.tif", "x" * 22)["other"])

    def test_a_sender_that_is_too_slow_does_not_hold_the_upload(self):
        token = self.first_part("north.tif", 1 << 20, b"a" * 1000)

        class Trickle:
            """A sender that gives a byte at each read, for as long as it is asked."""
            sent = 0

            def read1(self, n):
                Trickle.sent += 1
                return b"x"

            def tell(self):
                return 0
        clock = iter(range(0, 10 ** 9, 5))                              # each look at the time: 5 seconds later
        with mock.patch.object(self.m.time, "monotonic", side_effect=lambda: next(clock)):
            code, answer = self.send_part("north.tif", 1000, 1 << 20, b"", length=500_000, token=token, rfile=Trickle())
        self.assertEqual(400, code)
        self.assertIn("did not arrive in time", answer["error"])
        self.assertLess(Trickle.sent, 20, "a part of 500 kB has a minute, not a minute for each byte")
        self.assertTrue(self.closed, "the rest of the part is not read: the connection ends with the answer")
        self.assertEqual(1000, os.path.getsize(os.path.join(self.incoming, "north.tif.part")), "half a part is taken back")
        self.assertIsNone(self.m.UPLOADING["file"])
        self.assertTrue(self.m.UPLOADS.acquire(blocking=False), "the next upload can start")
        self.m.UPLOADS.release()
        self.assertEqual(200, self.send_part("north.tif", 1000, 1 << 20, b"b" * 1000, token=token)[0], "and this one carries on")
        # A larger part has more time: 16 kB a second at least.
        self.assertEqual(16 << 10, self.m.PART_MIN_RATE)

    def test_an_upload_with_an_unsafe_name_is_refused(self):
        for name in (".north.tif", "-north.tif", "north.txt", "north.tif.part", "a%2Fnorth.tif", "..%2Fnorth.tif", "north%20field.tif", "n" * 101 + ".tif"):
            code, answer = self.send_part(name, 0, 4, b"abcd")
            self.assertEqual(400, code, name)
            self.assertIn("file name", answer["error"])
            self.assertEqual(0, self.unread, "the refused part was read to its end first")
        self.assertFalse(os.path.exists(self.incoming) and os.listdir(self.incoming))
        self.assertEqual(200, self.send_part("North_Field-2.TIFF", 0, 4, b"abcd")[0])

    def test_an_upload_from_another_site_or_from_no_page_is_refused(self):
        for origin in (None, "http://other.example", "null"):
            code, answer = self.send_part("north.tif", 0, 4, b"abcd", origin=origin)
            self.assertEqual(400, code, origin)
            self.assertIn("did not come from the Map Builder page", answer["error"])
        self.assertEqual(400, self.send_part("north.tif", 0, 4, b"abcd", origin="http://maps.example", host="maps.example:8080")[0])
        self.assertFalse(os.path.exists(os.path.join(self.incoming, "north.tif")))
        self.assertEqual(200, self.send_part("north.tif", 0, 4, b"abcd", origin="https://maps.example:8443", host="maps.example:8443")[0])

    def test_the_upload_and_the_rest_ask_for_the_access_code(self):
        import http.client
        os.environ["ADMIN_PIN"] = "1234"
        server = self.m.ThreadingHTTPServer(("127.0.0.1", 0), self.m.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]

        def call(method, path, body=None, cookie=None, kind="application/json", token=None):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            headers = {"Content-Type": kind, "Origin": f"http://127.0.0.1:{port}"}
            if cookie:
                headers["Cookie"] = cookie
            if token:
                headers["X-Upload-Token"] = token
            c.request(method, path, body, headers)
            r = c.getresponse()
            data, cookie_out = r.read(), r.getheader("Set-Cookie")
            c.close()
            return r.status, json.loads(data or b"{}"), cookie_out
        data = b"0123456789"
        put = lambda offset, part, cookie=None, token=None: call("PUT", f"/api/imagery/upload/north.tif?offset={offset}&total=10", part, cookie,
                                                                 "application/octet-stream", token)
        self.assertEqual((401, {"error": "pin"}), put(0, data[:6])[:2])
        self.assertFalse(os.path.exists(self.incoming) and os.listdir(self.incoming), "nothing is kept of it")
        for method, path, body in (("GET", "/api/imagery", None), ("GET", "/api/imagery/log", None),
                                   ("GET", "/api/imagery/upload/north.tif", None),
                                   ("POST", "/api/imagery/import", '{"file": "north.tif"}'),
                                   ("POST", "/api/imagery/discard", '{"file": "north.tif"}'),
                                   ("POST", "/api/imagery/rename", '{"id": "0123456789ab", "name": "x"}'),
                                   ("POST", "/api/imagery/cancel", "{}")):
            self.assertEqual((401, {"error": "pin"}), call(method, path, body)[:2], path)
        cookie = call("POST", "/api/login", '{"pin": "1234"}')[2].split(";")[0]
        status, first, _ = put(0, data[:6], cookie)
        token = first.pop("token")
        self.assertEqual((200, {"ok": True, "offset": 6}), (status, first))
        self.assertEqual((200, {"offset": 6, "done": False, "other": True}), call("GET", "/api/imagery/upload/north.tif", cookie=cookie)[:2])
        self.assertEqual((200, {"offset": 6, "done": False, "other": False}),
                         call("GET", "/api/imagery/upload/north.tif", cookie=cookie, token=token)[:2], "the token comes in a header")
        self.assertEqual(409, put(6, data[6:], cookie)[0])
        self.assertEqual((200, {"ok": True, "offset": 10, "done": True}), put(6, data[6:], cookie, token)[:2])
        with open(os.path.join(self.incoming, "north.tif"), "rb") as f:
            self.assertEqual(data, f.read())
        status, body, _ = call("GET", "/api/imagery", cookie=cookie)
        self.assertEqual((200, ["north.tif"]), (status, [r["file"] for r in body["incoming"]]))
        self.assertEqual((200, {"from": 0, "next": 0, "text": ""}), call("GET", "/api/imagery/log?from=0", cookie=cookie)[:2])
        self.assertEqual(400, call("GET", "/api/imagery/upload/.hidden.tif", cookie=cookie)[0])

    def test_an_upload_that_is_too_large_is_refused_before_it_is_read(self):
        code, answer = self.send_part("north.tif", 0, 10, b"abcd", length="")
        self.assertEqual((411, 4), (code, self.unread))
        code, answer = self.send_part("north.tif", 0, 1 << 30, b"abcd", length=(16 << 20) + 1)
        self.assertEqual((413, 4), (code, self.unread))
        self.assertIn("16 MB", answer["error"])
        self.assertEqual(413, self.send_part("north.tif", 0, 10, b"")[0])
        self.assertEqual(200, self.send_part("edge.tif", 0, 1 << 30, b"x" * 100, length=None)[0])
        # The size of the whole file: IMAGERY_MAX_UPLOAD_GB, 20 without the setting.
        code, answer = self.send_part("north.tif", 0, 20 * 1024 ** 3 + 1, b"abcd")
        self.assertEqual((413, 0), (code, self.unread))
        self.assertIn("larger than 20 GB", answer["error"])
        self.assertIn("data/imagery/incoming", answer["error"])
        self.write_env("IMAGERY_MAX_UPLOAD_GB=0.5\n")
        self.assertEqual(413, self.send_part("north.tif", 0, 1024 ** 3, b"abcd")[0])
        self.assertEqual(0.5, self.m.imagery_status()["max_upload_gb"])
        # Parts that cannot be parts of this file.
        for offset, total in ((8, 10), (-1, 10), (0, 0), ("x", 10)):
            self.assertEqual(400, self.send_part("north.tif", offset, total, b"abcd")[0], (offset, total))
        self.assertEqual(["edge.tif.part", "edge.tif.part.json"], sorted(os.listdir(self.incoming)))

    def test_an_upload_needs_room_for_the_file_and_its_import(self):
        self.ram = 16                                                  # no Pi mode: no reserve
        gb = 1024 ** 3
        self.disk(4.1)
        code, answer = self.send_part("north.tif", 0, gb, b"abcd")     # 4 x 1 GB + 200 MB
        self.assertEqual((400, 0), (code, self.unread))
        self.assertIn("The upload and its import need about 4.2 GB, but only 4.1 GB is free", answer["error"])
        self.assertFalse(os.path.exists(os.path.join(self.incoming, "north.tif.part")))
        self.disk(4.3)
        token = self.first_part("north.tif", gb, b"abcd")
        # Every part asks, for the bytes that are still to come: other work fills the drive too.
        self.disk(0.9)
        code, answer = self.send_part("north.tif", 4, gb, b"abcd", token=token)
        self.assertEqual((400, 0), (code, self.unread))
        self.assertIn("Not enough free storage. The rest of the upload needs about 1.0 GB, but only 0.9 GB is free", answer["error"])
        self.assertEqual(4, os.path.getsize(os.path.join(self.incoming, "north.tif.part")))
        self.disk(1.1)
        self.assertEqual(200, self.send_part("north.tif", 4, gb, b"abcd", token=token)[0])
        self.ram = 3.7                                                 # Pi mode: 5 GB stay free
        self.disk(9)
        code, answer = self.send_part("south.tif", 0, gb, b"abcd")
        self.assertEqual(400, code)
        self.assertIn("5 GB must stay free for the system", answer["error"])
        self.disk(5.9)                                                 # the reserve counts at every part
        code, answer = self.send_part("north.tif", 8, gb, b"abcd", token=token)
        self.assertEqual(400, code)
        self.assertIn("The rest of the upload needs about 1.0 GB, and 5 GB must stay free for the system, but only 5.9 GB is free", answer["error"])

    def test_only_one_upload_runs_at_a_time(self):
        self.assertTrue(self.m.UPLOADS.acquire(blocking=False))        # another upload's part is being written
        try:
            code, answer = self.send_part("north.tif", 0, 10, b"abcd")
        finally:
            self.m.UPLOADS.release()
        self.assertEqual((400, 0), (code, self.unread))
        self.assertIn("Another upload is in progress", answer["error"])
        self.assertFalse(os.path.exists(os.path.join(self.incoming, "north.tif.part")))
        token = self.first_part("north.tif", 10, b"abcd")              # the lock is given back after each part
        self.assertEqual(200, self.send_part("north.tif", 4, 10, b"abcd", token=token)[0])
        self.assertIsNone(self.m.UPLOADING["file"])

    def test_a_part_that_stops_short_is_taken_back(self):
        token = self.first_part("north.tif", 100, b"a" * 40)
        code, answer = self.send_part("north.tif", 40, 100, b"b" * 25, length=60, token=token)     # the sender went after 25 bytes
        self.assertEqual(400, code)
        self.assertIn("stopped before the end of a part", answer["error"])
        self.assertEqual(40, os.path.getsize(os.path.join(self.incoming, "north.tif.part")))
        self.assertEqual({"offset": 40, "done": False, "other": False}, self.m.upload_state("north.tif", token))
        self.assertEqual((200, {"ok": True, "offset": 100, "done": True}), self.send_part("north.tif", 40, 100, b"c" * 60, token=token))
        with open(os.path.join(self.incoming, "north.tif"), "rb") as f:
            self.assertEqual(b"a" * 40 + b"c" * 60, f.read())

    def test_a_name_that_differs_in_capitals_only_is_the_same_file(self):
        self.put("imagery/incoming/North.tif")
        code, answer = self.send_part("north.tif", 0, 10, b"abcd")
        self.assertEqual(400, code)
        self.assertIn("(North.tif)", answer["error"])
        self.put("imagery/incoming/South.TIF.part")
        self.assertEqual(400, self.send_part("south.tif", 0, 10, b"abcd")[0])
        self.assertEqual(["North.tif", "South.TIF.part"], sorted(os.listdir(self.incoming)))

    def test_discard_deletes_an_upload_finished_or_not(self):
        part, ready = self.put("imagery/incoming/north.tif.part"), self.put("imagery/incoming/south.tif")
        other = self.put("imagery/index.json")
        for file in ("../index.json", "index.json", "missing.tif", "", None, "-x.tif", "north.tif"):
            code, answer = self.post("/api/imagery/discard", {"file": file})
            self.assertEqual(400, code, file)
            self.assertIn("not in the server's import folder", answer["error"])
        self.m.UPLOADING["file"] = "north.tif"
        self.assertIn("This file is being uploaded. Press Cancel Upload first.", self.post("/api/imagery/discard", {"file": "north.tif.part"})[1]["error"])
        self.m.UPLOADING["file"] = None
        self.running(request={"file": "south.tif"})
        self.assertIn("being imported", self.post("/api/imagery/discard", {"file": "south.tif"})[1]["error"])
        self.assertEqual((200, {"ok": True}), self.post("/api/imagery/discard", {"file": "north.tif.part"}), "an upload is not part of the job")
        os.remove(self.m.IMAGERY_JOB)
        # scripts/imagery.sh on the command line may be importing the file (it holds the build lock).
        lock = self.m.build_lock()
        try:
            code, answer = self.post("/api/imagery/discard", {"file": "south.tif"})
        finally:
            lock.close()
        self.assertEqual((400, self.m.COMMAND_LINE + " Delete the file when it has finished."), (code, answer["error"]))
        self.assertTrue(os.path.exists(ready))
        self.assertEqual((200, {"ok": True}), self.post("/api/imagery/discard", {"file": "south.tif"}))
        self.assertFalse(os.path.exists(part) or os.path.exists(ready))
        self.assertTrue(os.path.exists(other))
        # While an imagery job of the page runs on another file, the lock is its own: a waiting file can go.
        ready = self.put("imagery/incoming/west.tif")
        self.running(request={"file": "south.tif"})
        lock = self.m.build_lock()
        try:
            self.assertEqual((200, {"ok": True}), self.post("/api/imagery/discard", {"file": "west.tif"}))
        finally:
            lock.close()

    # ---------- the list ----------

    def test_the_list_has_the_newest_flight_first_and_what_waits(self):
        old, new, same_day = self.flight(self.A, "North", "2026-01-10", 300.0), self.flight(self.B, "South", "2026-02-01", 100.0), self.flight("00000000000c", "West", "2026-01-10", 200.0)
        self.index(old, new, same_day)
        self.layer(same_day, old, new)                                 # bottom to top
        self.put("imagery/incoming/ready.tif", 3000)
        self.put("imagery/incoming/half.tif.part", 2000)
        self.put("imagery/incoming/North Field (1).tif", 10)           # copied in by hand
        self.put("imagery/incoming/notes.txt", 10)
        self.put("imagery/tmp/x.mbtiles", 10)
        with mock.patch.object(self.m, "build_lock", side_effect=AssertionError("the list never looks at the build lock")):
            got = self.m.imagery_status()
        self.assertEqual(["South", "North", "West"], [i["name"] for i in got["items"]], "on one date the later import is on top")
        self.assertEqual(old, got["items"][1], "each with all the list keeps")
        self.assertEqual([("North Field (1).tif", 10, False), ("ready.tif", 3000, True)],
                         [(r["file"], r["bytes"], r["name_ok"]) for r in got["incoming"]])
        self.assertEqual([{"file": "ready.tif", "bytes": 3000, "name_ok": True}], got["incoming"][1:], "and nothing else of a file")
        self.assertEqual([{"file": "half.tif", "bytes": 2000}], got["uploads"])
        self.assertEqual({"bytes": os.path.getsize(self.m.IMAGERY_LAYER), "in_step": True, "free_gb": 500,
                          "max_upload_gb": 20, "part_mb": 8, "uploading": None, "busy": None, "job": None},
                         {k: v for k, v in got.items() if k not in ("items", "incoming", "uploads")})

    def test_a_server_with_no_imagery_has_an_empty_list(self):
        got = self.m.imagery_status()                                  # not even the folder
        self.assertEqual(([], [], [], 0, True, None), tuple(got[k] for k in ("items", "incoming", "uploads", "bytes", "in_step", "job")))
        subprocess.run(["bash", os.path.join(os.path.dirname(HERE), "scripts", "data-placeholders.sh")], check=True,
                       capture_output=True, env=dict(os.environ, FIELDMAP_DATA=self.data))
        got = self.m.imagery_status()                                  # the empty file of a new server
        self.assertEqual(([], 0, True), (got["items"], got["bytes"], got["in_step"]))
        with open(self.m.IMAGERY_INDEX, "w") as f:
            f.write("{ half a file")
        self.assertEqual([], self.m.imagery_status()["items"])

    def test_a_file_that_is_still_being_copied_is_not_ready(self):
        path = self.put("imagery/incoming/north.tif", 1000, age=0)     # written just now
        self.assertEqual([], self.m.imagery_status()["incoming"])
        with mock.patch.object(self.m, "start_imagery") as start:
            code, answer = self.post("/api/imagery/import", {"file": "north.tif"})
            self.assertEqual(400, code)
            self.assertIn("still being copied", answer["error"])
            start.assert_not_called()
            os.utime(path, (time.time() - 6,) * 2)                     # quiet for more than 5 seconds
            self.assertEqual(["north.tif"], [r["file"] for r in self.m.imagery_status()["incoming"]])
            with mock.patch.object(self.m.shutil, "which", return_value="/usr/bin/docker"):
                self.assertEqual((200, {"ok": True}), self.post("/api/imagery/import", {"file": "north.tif"}))
            start.assert_called_once()

    def test_a_layer_that_does_not_match_the_list_is_told_but_not_during_a_job(self):
        a, b = self.flight(self.A, "North", "2026-01-10", 100.0), self.flight(self.B, "South", "2026-02-01", 200.0)
        self.index(a, b)
        self.layer(a)                                                  # a run was killed before the layer had both
        self.assertFalse(self.m.imagery_status()["in_step"])
        self.layer(a, dict(b, date="2026-03-01"))
        self.assertFalse(self.m.imagery_status()["in_step"], "the flight date counts too")
        os.remove(self.m.IMAGERY_LAYER)
        self.assertFalse(self.m.imagery_status()["in_step"])
        self.running()
        self.assertTrue(self.m.imagery_status()["in_step"], "the layer is written first, the list a moment later")

    # ---------- what the page asks for ----------

    def start(self, path, body):
        """A POST with Docker there: the answer, and what would have started."""
        with mock.patch.object(self.m, "start_imagery") as start, \
                mock.patch.object(self.m.shutil, "which", return_value="/usr/bin/docker"):
            answer = self.post(path, body)
        return answer, [c.args for c in start.call_args_list]

    def test_an_import_is_checked_before_it_starts(self):
        self.put("imagery/incoming/north.tif", 1000)
        self.put("imagery/incoming/half.tif.part", 1000)
        self.put("imagery/incoming/North Field.tif", 1000)
        self.put("imagery/north.tif", 1000)
        os.symlink(os.path.join(self.data, "imagery", "north.tif"), os.path.join(self.incoming, "link.tif"))
        os.makedirs(os.path.join(self.incoming, "folder.tif"))
        for file in ("missing.tif", "../north.tif", "half.tif.part", "half.tif", "North Field.tif", "link.tif", "folder.tif", "--keep", "", None, 7):
            answer, started = self.start("/api/imagery/import", {"file": file, "name": "North", "date": "2026-01-10"})
            self.assertEqual((400, []), (answer[0], started), file)
            self.assertIn("not in the server's import folder", answer[1]["error"])
        for date in ("10.01.2026", "2026-1-10", "2026-13-01", "20260110", "2026-01-10T10:00", "--keep", "2026-01-10 --keep"):
            answer, started = self.start("/api/imagery/import", {"file": "north.tif", "name": "North", "date": date})
            self.assertEqual((400, []), (answer[0], started), date)
            self.assertIn("YEAR-MONTH-DAY", answer[1]["error"])
        for name in ("-north", "--keep", "North\x00", "North\x1b[31m"):
            answer, started = self.start("/api/imagery/import", {"file": "north.tif", "name": name, "date": ""})
            self.assertEqual((400, []), (answer[0], started), name)
        answer, started = self.start("/api/imagery/import", {"file": "north.tif", "name": "  North \n field\t2 ", "date": " 2026-01-10 "})
        self.assertEqual((200, {"ok": True}), answer)
        self.assertEqual([("import", "North field 2", {"file": "north.tif", "name": "North field 2", "date": "2026-01-10"})], started)
        # No name and no date: the importer takes the file's name, and the date the file itself carries.
        answer, started = self.start("/api/imagery/import", {"file": "north.tif"})
        self.assertEqual([("import", "north.tif", {"file": "north.tif", "name": "", "date": ""})], started)
        answer, started = self.start("/api/imagery/import", {"file": "north.tif", "name": "N" * 200})
        self.assertEqual("N" * 80, started[0][2]["name"])

    def test_an_import_needs_room_for_its_tiles(self):
        self.ram = 16
        self.put("imagery/incoming/north.tif", 1024 ** 3)
        self.disk(3.1)                                                 # 3 x 1 GB + 200 MB
        answer, started = self.start("/api/imagery/import", {"file": "north.tif"})
        self.assertEqual((400, []), (answer[0], started))
        self.assertIn("The import needs about 3.2 GB, but only 3.1 GB is free", answer[1]["error"])
        self.disk(3.3)
        self.assertEqual(200, self.start("/api/imagery/import", {"file": "north.tif"})[0][0])

    def test_remove_date_and_rebuild_are_checked_before_they_start(self):
        self.index(self.flight(self.A, "North", "2026-01-10", 100.0))
        for path in ("/api/imagery/remove", "/api/imagery/date", "/api/imagery/rename"):
            for ident in (self.B, "0123456789AB", "0123456789a", self.A + "0", "--keep", "../" + self.A, "", None, 5, [self.A]):
                answer, started = self.start(path, {"id": ident, "date": "2026-01-11", "name": "x"})
                self.assertEqual((400, []), (answer[0], started), (path, ident))
                self.assertIn("not in the imagery layer anymore", answer[1]["error"])
        for date in ("", None, "11.01.2026", "-1"):
            answer, started = self.start("/api/imagery/date", {"id": self.A, "date": date})
            self.assertEqual((400, []), (answer[0], started), date)
        self.assertEqual(((200, {"ok": True}), [("remove", "North", {"id": self.A})]), self.start("/api/imagery/remove", {"id": self.A}))
        self.assertEqual(((200, {"ok": True}), [("date", "North", {"id": self.A, "date": "2026-01-11"})]),
                         self.start("/api/imagery/date", {"id": self.A, "date": "2026-01-11"}))
        self.assertEqual(((200, {"ok": True}), [("rebuild", "", {})]), self.start("/api/imagery/rebuild", {}))
        self.assertEqual(((404, {"error": "not found"}), []), self.start("/api/imagery/merge", {}))
        with mock.patch.object(self.m, "start_imagery") as start, mock.patch.object(self.m.shutil, "which", return_value=None):
            code, answer = self.post("/api/imagery/rebuild", {})
        self.assertEqual(400, code)
        self.assertIn("Docker is not installed", answer["error"])
        start.assert_not_called()

    def test_a_new_name_is_also_written_to_the_orthophotos_own_file(self):
        a = self.flight(self.A, "North", "2026-01-10", 100.0)
        self.index(a)
        path = os.path.join(self.m.IMAGERY, "items", self.A + ".mbtiles")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        db = sqlite3.connect(path)
        db.execute("CREATE TABLE metadata (name TEXT, value TEXT)")
        db.execute("INSERT INTO metadata VALUES ('fieldmap_item', ?)", (json.dumps(a),))
        db.commit()
        db.close()
        with mock.patch.object(self.m.shutil, "which", return_value=None):
            self.assertEqual(200, self.post("/api/imagery/rename", {"id": self.A, "name": "North field"})[0])
        db = sqlite3.connect(path)
        rows = db.execute("SELECT value FROM metadata WHERE name = 'fieldmap_item'").fetchall()
        db.close()
        self.assertEqual([dict(a, name="North field")], [json.loads(r[0]) for r in rows], "a list made again from the files has the new name")

    def test_a_new_name_is_written_at_once_with_the_build_lock(self):
        a, b = self.flight(self.A, "North", "2026-01-10", 100.0), self.flight(self.B, "South", "2026-02-01", 200.0)
        self.index(a, b)
        seen = []
        real = self.m.write_imagery_index

        def write(index):
            seen.append(self.m.build_locked())
            real(index)

        with mock.patch.object(self.m.subprocess, "Popen") as popen, mock.patch.object(self.m, "restart_tileserver") as restart, \
                mock.patch.object(self.m, "write_imagery_index", side_effect=write), \
                mock.patch.object(self.m.shutil, "which", return_value=None):          # it needs no Docker
            self.assertEqual((200, {"ok": True, "name": "North field"}), self.post("/api/imagery/rename", {"id": self.A, "name": " North  field "}))
            popen.assert_not_called()                                  # not a job
            restart.assert_not_called()                                # the name is not in the tiles
        self.assertEqual([True], seen, "written with the lock held")
        self.assertFalse(self.m.build_locked(), "and the lock is given back")
        with open(self.m.IMAGERY_INDEX) as f:
            index = json.load(f)
        self.assertEqual({"version": 1, "items": [dict(a, name="North field"), b]}, index, "nothing else changes")
        self.assertFalse(os.path.exists(self.m.IMAGERY_INDEX + ".tmp"))
        self.assertFalse(os.path.exists(self.m.IMAGERY_JOB), "the last job's record stays as it is")
        for name in ("", "   ", None, "-x", "a\x07b"):
            self.assertEqual(400, self.post("/api/imagery/rename", {"id": self.A, "name": name})[0], name)
        lock = self.m.build_lock()                                     # scripts/imagery.sh on the command line
        try:
            code, answer = self.post("/api/imagery/rename", {"id": self.A, "name": "Other"})
        finally:
            lock.close()
        self.assertEqual(400, code)
        self.assertIn("command line", answer["error"])
        self.assertEqual("North field", self.m.imagery_items()[0]["name"])

    # ---------- the job ----------

    def test_a_job_starts_as_its_own_process_with_its_own_record_and_log(self):
        build = {"state": "done", "pid": 1, "started": 1, "request": {"regions": ["us/delaware"], "names": ["Delaware"], "layers": ["basemap"], "options": {}}}
        self.m.write_json(self.m.JOB, build)
        with open(self.m.LOG, "w") as f:
            f.write("the last build\n")
        open(self.m.CANCEL, "w").close()                               # left by an earlier Cancel
        with mock.patch.object(self.m.subprocess, "Popen", return_value=mock.Mock(pid=4321)) as popen:
            self.m.start_imagery("import", "North", {"file": "north.tif", "name": "North", "date": ""})
        argv = popen.call_args.args[0]
        self.assertEqual([os.path.abspath(self.m.__file__), "run-imagery-job"], argv[1:])
        self.assertEqual(self.root, popen.call_args.kwargs["cwd"])
        self.assertTrue(popen.call_args.kwargs["start_new_session"], "it carries on when the page's server stops")
        self.assertEqual(self.m.IMAGERY_LOG, popen.call_args.kwargs["stdout"].name)
        job = self.m.read_json(self.m.IMAGERY_JOB, None)
        self.assertEqual(("running", 4321, "import", "North", {"file": "north.tif", "name": "North", "date": ""}),
                         tuple(job[k] for k in ("state", "pid", "action", "label", "request")))
        self.assertFalse(os.path.exists(self.m.CANCEL))
        self.assertEqual(build, self.m.read_json(self.m.JOB, None), "the last map build's record is not touched")
        with open(self.m.LOG) as f:
            self.assertEqual("the last build\n", f.read())

    def run_job(self, action, request, code=0, log="", restart=True, during=None, containers=(), at_restart=None):
        """The job's own process, with the script, Docker and the tile server replaced. Gives the record it leaves,
        the script's Popen call and the restart's calls. during(cancel): what happens while the script runs;
        cancel() is the Cancel button (the job's SIGTERM). containers: what each look for the job's
        containers finds (then none). at_restart(cancel): while the tile server restarts.
        self.seen: in their order, "settle", "script", and what was killed."""
        self.m.write_json(self.m.IMAGERY_JOB, {"state": "running", "pid": None, "started": 5.5, "action": action,
                                               "label": "North", "request": request})
        with open(self.m.IMAGERY_LOG, "w") as f:
            f.write(log)
        held, locks, take, looks = [], [], self.m.build_lock, list(containers)
        seen = self.seen = []
        settle = self.m.settle_layer
        child = mock.Mock(pid=4321, poll=lambda: None if seen[-1:] == ["script"] else code)

        def wait():
            held.append(self.m.build_locked())
            if during:
                during(lambda: heard.call_args.args[1](self.m.signal.SIGTERM, None))
            seen.append("ended")
            return code

        def docker(*args, **_kw):
            if args[0] == "kill":
                seen.append(args)
            return mock.Mock(stdout=looks.pop(0) if args[0] == "ps" and looks else "", returncode=0)

        def restarted(*_):
            if at_restart:
                at_restart(lambda: heard.call_args.args[1](self.m.signal.SIGTERM, None))
            return restart

        child.wait = wait
        with mock.patch.object(self.m, "build_lock", side_effect=lambda: locks.append(take()) or locks[-1]), \
                mock.patch.object(self.m.subprocess, "Popen", side_effect=lambda *a, **k: seen.append("script") or child) as popen, \
                mock.patch.object(self.m, "docker", side_effect=docker), \
                mock.patch.object(self.m, "settle_layer", side_effect=lambda: seen.append("settle") or settle()), \
                mock.patch.object(self.m.os, "killpg", side_effect=lambda *a: seen.append(("killpg", *a))), \
                mock.patch.object(self.m, "restart_tileserver", side_effect=restarted) as restarts, \
                mock.patch.object(self.m.os, "nice") as nice, mock.patch.object(self.m.signal, "signal") as heard, \
                mock.patch.object(self.m.time, "sleep"), mock.patch("builtins.print"), self.assertRaises(SystemExit):
            self.m.run_imagery_job()
        for f in filter(None, locks):                                  # the job's process ends with its lock open
            f.close()
        if popen.called:
            self.assertEqual([True], held, "the build lock is held while the script runs")
            nice.assert_called_once_with(10)
            self.assertEqual(self.m.signal.SIGTERM, heard.call_args.args[0])
        return self.m.read_json(self.m.IMAGERY_JOB, None), popen.call_args, restarts.call_count

    def test_the_job_gives_the_script_each_value_as_one_argument(self):
        script = os.path.join(self.root, "scripts", "imagery.sh")
        job, call, restarts = self.run_job("import", {"file": "north.tif", "name": "North field --keep", "date": "2026-01-10"})
        self.assertEqual([script, "import", os.path.join(self.incoming, "north.tif"), "--name=North field --keep", "--date=2026-01-10"], call.args[0])
        env = call.kwargs["env"]
        self.assertEqual(("1", "1"), (env["FIELDMAP_BUILD_LOCKED"], env["IMAGERY_NO_HINT"]), "the script shares the lock, and leaves the restart to the job")
        self.assertEqual(1, len(call.kwargs["pass_fds"]), "the open lock file goes along")
        self.assertEqual((self.root, True), (call.kwargs["cwd"], call.kwargs["start_new_session"]))
        self.assertNotIn("shell", call.kwargs)
        self.assertEqual(("done", "The orthophoto is in the imagery layer.", True, 1), (job["state"], job["message"], job["ready"], restarts))
        self.assertFalse(self.m.build_locked())
        self.assertEqual(["settle", "script", "ended"], self.seen, "what an earlier run left half-written is taken back first")
        self.assertTrue(callable(call.kwargs["preexec_fn"]), "the script hears a Cancel though the job held it back while it started")
        # Without a name and a date the importer chooses.
        self.assertEqual(["import", os.path.join(self.incoming, "north.tif")], self.run_job("import", {"file": "north.tif", "name": "", "date": ""})[1].args[0][1:])
        for action, request, argv in (("remove", {"id": self.A}, ["remove", self.A]),
                                      ("date", {"id": self.A, "date": "2026-01-11"}, ["date", self.A, "2026-01-11"]),
                                      ("rebuild", {}, ["rebuild"])):
            job, call, restarts = self.run_job(action, request)
            self.assertEqual(([script] + argv, "done", 1), (call.args[0], job["state"], restarts), action)
        self.assertFalse(os.path.exists(os.path.join(self.root, "paused.json")), "no other service is stopped for it")

    def test_a_refused_import_says_why_in_the_importers_own_words(self):
        log = "Error: an older line\nOrthophoto: x\nError: This file has no position on the Earth.\n"
        job, _, restarts = self.run_job("import", {"file": "north.tif", "name": "", "date": ""}, code=2, log=log)
        self.assertEqual(("failed", "This file has no position on the Earth.", 0), (job["state"], job["message"], restarts))
        job, _, restarts = self.run_job("import", {"file": "north.tif", "name": "", "date": ""}, code=137, log=log)
        self.assertEqual(("failed", 0), (job["state"], restarts))
        self.assertIn("The log shows the error", job["message"])
        job, _, _ = self.run_job("remove", {"id": self.A}, restart=False)
        self.assertEqual("done", job["state"])
        self.assertIn("the map server did not restart", job["message"])

    def test_a_job_does_not_start_beside_a_build_on_the_command_line(self):
        self.m.write_json(self.m.IMAGERY_JOB, {"state": "running", "pid": None, "started": 5.5, "action": "rebuild", "label": "", "request": {}})
        lock = self.m.build_lock()
        try:
            with mock.patch.object(self.m.subprocess, "Popen") as popen, mock.patch("builtins.print"), self.assertRaises(SystemExit):
                self.m.run_imagery_job()
        finally:
            lock.close()
        popen.assert_not_called()
        job = self.m.read_json(self.m.IMAGERY_JOB, None)
        self.assertEqual("failed", job["state"])
        self.assertIn("command line", job["message"])

    def test_a_cancel_before_the_script_started_starts_no_script(self):
        open(self.m.CANCEL, "w").close()                               # pressed before the job could hear it
        job, call, restarts = self.run_job("rebuild", {}, containers=["abc123\n"])
        self.assertIsNone(call)
        self.assertEqual(["settle", ("kill", "abc123"), "settle"], self.seen)
        self.assertEqual(("cancelled", "Canceled. The list shows what the imagery layer holds now.", 0), (job["state"], job["message"], restarts))
        self.assertFalse(os.path.exists(self.m.IMAGERY_LAYER), "a missing layer is not made by the check after a stop")

    def test_cancel_stops_the_script_and_its_containers(self):
        # The container is only starting when Cancel comes: the first looks find none, a later one does.
        job, call, restarts = self.run_job("import", {"file": "north.tif", "name": "", "date": ""}, during=lambda cancel: cancel(),
                                           containers=["", "", "late1\n", "late1\n", ""])
        self.assertEqual(["settle", "script", ("killpg", 4321, self.m.signal.SIGTERM), ("kill", "late1"), ("kill", "late1"), "settle"], self.seen,
                         "the script, then its containers until none is left, then the layer")
        self.assertEqual(("cancelled", "Canceled. The list shows what the imagery layer holds now.", 0), (job["state"], job["message"], restarts))

    def test_a_second_cancel_does_not_interrupt_the_first(self):
        def twice(cancel):
            self.m.settle_layer.side_effect = lambda: cancel()         # pressed again while the first is at work
            cancel()
        job, _, _ = self.run_job("rebuild", {}, during=twice)
        self.assertEqual(1, len([s for s in self.seen if s[:1] == ("killpg",)]))
        self.assertEqual("cancelled", job["state"])

    def test_a_cancel_after_the_script_has_finished_changes_nothing(self):
        job, _, restarts = self.run_job("remove", {"id": self.A}, at_restart=lambda cancel: cancel())
        self.assertEqual(("done", "The orthophoto is removed from the imagery layer.", 1), (job["state"], job["message"], restarts))
        self.assertEqual(["settle", "script", "ended"], self.seen, "nothing is stopped: nothing is left to stop")

    def test_a_container_that_cannot_be_stopped_is_not_called_canceled(self):
        job, _, restarts = self.run_job("rebuild", {}, during=lambda cancel: cancel(), containers=["abc123\n"] * 50)
        self.assertEqual(("failed", 0), (job["state"], restarts))
        self.assertIn("Cancel did not stop the work: its container is still running on the server.", job["message"])
        self.assertEqual(20, self.seen.count(("kill", "abc123")), "it tried for ten seconds")

    # The script changes the layer before it is stopped or fails (it repairs the layer first, and a
    # Cancel can come after its last write): the tile server must read the file again.
    def test_the_map_server_restarts_after_a_stopped_or_failed_job_that_changed_the_layer(self):
        a = self.flight(self.A, "North", "2026-01-10", 100.0)
        self.layer()
        request = {"file": "north.tif", "name": "", "date": ""}

        def replaced(cancel=None):
            self.layer(a)                                              # a new file in its place
            if cancel:
                cancel()
        job, _, restarts = self.run_job("import", request, during=replaced)
        self.assertEqual(("cancelled", "Canceled. The list shows what the imagery layer holds now.", 1), (job["state"], job["message"], restarts))
        job, _, restarts = self.run_job("import", request, during=replaced, restart=False)
        self.assertEqual(("cancelled", 1), (job["state"], restarts))
        self.assertEqual("Canceled. The list shows what the imagery layer holds now. But the map server did not restart. "
                         "On the server, run: docker compose up -d", job["message"])
        log = "Error: This file is not a GeoTIFF.\n"
        job, _, restarts = self.run_job("import", request, code=2, log=log, during=lambda cancel: replaced())
        self.assertEqual(("failed", "This file is not a GeoTIFF.", 1), (job["state"], job["message"], restarts))
        job, _, restarts = self.run_job("import", request, code=1, during=lambda cancel: replaced(), restart=False)
        self.assertEqual(("failed", 1), (job["state"], restarts))
        self.assertTrue(job["message"].endswith("But the map server did not restart. On the server, run: docker compose up -d"))
        # A layer that is as before: no restart.
        job, _, restarts = self.run_job("import", request, code=2, log=log)
        self.assertEqual(("failed", "This file is not a GeoTIFF.", 0), (job["state"], job["message"], restarts))
        job, _, restarts = self.run_job("import", request, during=lambda cancel: cancel())
        self.assertEqual(("cancelled", 0), (job["state"], restarts))

    def half_written_layer(self):
        """imagery.mbtiles as a writer that was killed leaves it: SQLite's journal is beside it."""
        self.layer(self.flight(self.A, "North", "2026-01-10", 100.0))
        code = ("import os, signal, sqlite3, sys\n"
                "db = sqlite3.connect(sys.argv[1])\n"
                "db.execute('CREATE TABLE tiles (n INTEGER, d BLOB)')\n"
                "db.execute('DELETE FROM metadata')\n"
                "for n in range(600):\n"
                "    db.execute('INSERT INTO tiles VALUES (?, ?)', (n, os.urandom(9000)))\n"
                "os.kill(os.getpid(), signal.SIGKILL)\n")
        subprocess.run([sys.executable, "-c", code, self.m.IMAGERY_LAYER])
        self.assertTrue(os.path.exists(self.m.IMAGERY_LAYER + "-journal"))
        self.assertFalse(self.m.imagery_in_step([self.flight(self.A, "North", "2026-01-10", 100.0)]), "a reader cannot take it back")

    def test_a_half_written_layer_is_taken_back_before_a_job_and_when_nobody_works_on_it(self):
        a = self.flight(self.A, "North", "2026-01-10", 100.0)
        self.half_written_layer()
        job, _, restarts = self.run_job("import", {"file": "north.tif", "name": "", "date": ""}, code=2, log="Error: refused\n")
        self.assertFalse(os.path.exists(self.m.IMAGERY_LAYER + "-journal"))
        self.assertTrue(self.m.imagery_in_step([a]))
        self.assertEqual(("failed", "refused", 1), (job["state"], job["message"], restarts), "the tile server could not read it before")
        # The start of the service, and a job whose process is gone: with the build lock, then the tile server.
        self.half_written_layer()
        seen = []
        with mock.patch.object(self.m, "restart_tileserver", side_effect=lambda: seen.append(self.m.build_locked())) as restart, \
                mock.patch.object(self.m.shutil, "which", return_value="/usr/bin/docker"):
            lock = self.m.build_lock()                                 # a script is at work on the layer: it settles it itself
            try:
                self.m.settle_idle()
            finally:
                lock.close()
            self.assertTrue(os.path.exists(self.m.IMAGERY_LAYER + "-journal"))
            restart.assert_not_called()
            self.m.settle_idle()
            self.assertFalse(os.path.exists(self.m.IMAGERY_LAYER + "-journal"))
            self.assertTrue(self.m.imagery_in_step([a]))
            self.assertEqual([False], seen, "restarted once, after the lock is given back")
            self.m.settle_idle()                                       # nothing half-written: nothing restarts
            self.assertEqual(1, restart.call_count)
        with open(os.path.join(os.path.dirname(HERE), "tools", "admin-server.py")) as f:
            self.assertIn("threading.Thread(target=settle_idle, daemon=True).start()\n    print(\"Map Builder:", f.read(), "at the service's start")

    def test_cancel_signals_only_the_imagery_jobs_own_process(self):
        self.running(ready=True, pid=4321)
        with mock.patch.object(self.m.os, "kill") as kill:
            self.assertEqual((200, {"ok": True}), self.post("/api/imagery/cancel"))
        kill.assert_called_once_with(4321, self.m.signal.SIGTERM)
        self.m.is_build_process.assert_called_with(4321, "run-imagery-job")
        self.assertTrue(os.path.exists(self.m.CANCEL))
        os.remove(self.m.CANCEL)
        self.m.write_json(self.m.IMAGERY_JOB, {"state": "done", "pid": 4321, "started": 1, "action": "rebuild", "label": "", "request": {}})
        with mock.patch.object(self.m.os, "kill") as kill:
            self.assertEqual((200, {"ok": True}), self.post("/api/imagery/cancel"))
        kill.assert_not_called()
        self.assertFalse(os.path.exists(self.m.CANCEL))

    def test_a_job_whose_process_is_gone_is_shown_as_failed(self):
        self.m.write_json(self.m.IMAGERY_JOB, {"state": "running", "pid": 999999999, "started": 1, "action": "import",
                                               "label": "North", "request": {"file": "north.tif"}})
        settled = threading.Event()
        with mock.patch.object(self.m, "settle_idle", side_effect=settled.set):
            job = self.m.imagery_job_status()
            self.assertTrue(settled.wait(5), "what it left half-written in the layer is taken back")
            settled.clear()
            self.m.imagery_job_status()
            self.assertFalse(settled.wait(0.2), "once")
        self.assertEqual("failed", job["state"])
        self.assertEqual("The work on the aerial imagery stopped unexpectedly. Was the server shut down? "
                         "The next change of the aerial imagery checks the imagery layer first, and repairs it.", job["message"])
        self.assertEqual("failed", self.m.read_json(self.m.IMAGERY_JOB, None)["state"])
        self.assertIsNone(self.m.busy())
        # A process of the other kind is not this job: a build's process number says nothing about an imagery job.
        me = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "admin-server.py", "run-job"])
        self.addCleanup(me.wait)
        self.addCleanup(me.kill)
        for _ in range(500):                                           # until the new process has its own command line
            if self.m.is_build_process(me.pid):
                break
            time.sleep(0.01)
        self.assertTrue(self.m.is_build_process(me.pid))
        self.assertFalse(self.m.is_build_process(me.pid, "run-imagery-job"))

    def test_the_progress_is_read_from_the_log(self):
        self.running(started=7.25)
        nothing = {"step": None, "steps": 2, "done": None, "total": None}
        self.assertEqual((nothing, 0), tuple(self.m.imagery_job_status()[k] for k in ("progress", "log_size")))
        with open(self.m.IMAGERY_LOG, "w") as f:
            f.write("Map Builder: aerial imagery, import of North\nStep 1/2: write the tiles (zoom 14-20)\n  120 blocks of up to 16 x 16 tiles\n  50/120 blocks, 1,234 tiles, 8 s\n  100/120 bl")
        job = self.m.imagery_job_status()
        self.assertEqual({"step": 1, "steps": 2, "done": 50, "total": 120}, job["progress"], "a line that is not complete yet does not count")
        self.assertEqual(os.path.getsize(self.m.IMAGERY_LOG), job["log_size"])
        with open(self.m.IMAGERY_LOG, "a") as f:
            f.write("ocks, 2,468 tiles, 16 s\n")
        self.assertEqual({"step": 1, "steps": 2, "done": 100, "total": 120}, self.m.imagery_job_status()["progress"])
        with open(self.m.IMAGERY_LOG, "a") as f:
            f.write("  120/120 blocks, 3,000 tiles, 20 s\nStep 2/2: add the tiles to the imagery layer\n")
        self.assertEqual({"step": 2, "steps": 2, "done": None, "total": None}, self.m.imagery_job_status()["progress"])
        # The next job's log starts at its first byte again.
        self.running(started=8.5, action="remove")
        with open(self.m.IMAGERY_LOG, "w") as f:
            f.write("Removed \"North\" from the imagery layer.\n")
        job = self.m.imagery_job_status()
        self.assertEqual((nothing, os.path.getsize(self.m.IMAGERY_LOG)), (job["progress"], job["log_size"]))

    def test_the_logs_are_read_by_one_request_at_a_time(self):
        # Requests come on threads of their own, and both readers keep how far they have read.
        self.running(started=9.5)
        lines = 4000
        with open(self.m.IMAGERY_LOG, "w") as f, open(self.m.LOG, "w") as g:
            for n in range(lines):
                f.write(f"  {n}/{lines} blocks, 1 tiles, 1 s\n")
                g.write(f"=== step{n} finished\n")
        real = open

        def slow(path, *a, **k):
            time.sleep(0.01)                                           # the others get their turn inside a read
            return real(path, *a, **k)
        with mock.patch("builtins.open", side_effect=slow):
            threads = [threading.Thread(target=fn, args=(9.5,)) for fn in (self.m.imagery_progress, self.m.log_steps) * 8]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(os.path.getsize(self.m.IMAGERY_LOG), self.m._imagery_log["offset"])
        self.assertEqual(lines - 1, self.m.imagery_progress(9.5)["done"])
        self.assertEqual(os.path.getsize(self.m.LOG), self.m._steps["offset"])
        self.assertEqual(lines, len(self.m.log_steps(9.5)[0]), "each line counted one time")
        with mock.patch.object(self.m, "_imagery_progress", side_effect=lambda _job: self.m.LOG_READ.locked()), \
                mock.patch.object(self.m, "_log_steps", side_effect=lambda _job: self.m.LOG_READ.locked()):
            self.assertEqual((True, True), (self.m.imagery_progress(9.5), self.m.log_steps(9.5)))

    # ---------- one thing at a time ----------

    def refused(self, path, body=None):
        with mock.patch.object(self.m, "start_imagery") as start, mock.patch.object(self.m, "start_build") as build, \
                mock.patch.object(self.m.shutil, "which", return_value="/usr/bin/docker"):
            code, answer = self.post(path, body)
        self.assertEqual(400, code, path)
        start.assert_not_called()
        build.assert_not_called()
        return answer["error"]

    def test_nothing_of_imagery_starts_beside_a_build_an_update_free_up_storage_or_the_command_line(self):
        self.index(self.flight(self.A, "North", "2026-01-10", 100.0))
        self.put("imagery/incoming/north.tif")
        asks = (("/api/imagery/import", {"file": "north.tif"}), ("/api/imagery/remove", {"id": self.A}),
                ("/api/imagery/date", {"id": self.A, "date": "2026-01-11"}), ("/api/imagery/rebuild", {}),
                ("/api/imagery/rename", {"id": self.A, "name": "Other"}))
        with mock.patch.object(self.m, "job_status", return_value={"state": "running"}):
            for path, body in asks:
                self.assertIn("A map build is in progress.", self.refused(path, body))
        self.m.CLEANING["running"] = True
        for path, body in asks:
            self.assertIn("Free Up Storage is deleting files.", self.refused(path, body))
        self.m.CLEANING["running"] = False
        with mock.patch.object(self.m, "update_busy", return_value=True):
            for path, body in asks:
                self.assertIn("A software update is running.", self.refused(path, body))
        lock = self.m.build_lock()
        try:
            for path, body in asks:
                self.assertIn("command line", self.refused(path, body))
        finally:
            lock.close()
        self.running()
        for path, body in asks:
            self.assertIn("The aerial imagery is being updated.", self.refused(path, body))
        self.assertEqual("North", self.m.imagery_items()[0]["name"])

    def test_nothing_else_starts_beside_an_imagery_job(self):
        self.running()
        self.assertEqual("The aerial imagery is being updated.", self.m.busy())
        self.assertIn("The aerial imagery is being updated. Start the build", self.refused("/api/build", self.selection()))
        self.assertIn("The aerial imagery is being updated. Delete the downloaded data", self.refused("/api/cleanup"))
        self.assertFalse(self.m.CLEANING["running"])
        self.assertEqual("The aerial imagery is being updated. Update when it has finished.", self.m.update_building())
        with mock.patch.object(self.m, "update_busy", return_value=False), \
                mock.patch.object(self.m, "update_status", side_effect=lambda: {"can_start": False, "blocked": self.m.update_building()}):
            self.assertIn("The aerial imagery is being updated.", self.refused("/api/update"))
        self.assertEqual(("running", "import", "North"), tuple(self.m.status()["imagery_job"][k] for k in ("state", "action", "label")),
                         "the page's own guards see it")
        os.remove(self.m.IMAGERY_JOB)
        self.assertIsNone(self.m.busy())
        self.assertIsNone(self.m.update_building())
        self.assertIsNone(self.m.status()["imagery_job"])

    def test_the_list_says_what_the_buttons_wait_for_without_a_look_at_the_build_lock(self):
        self.assertIsNone(self.m.imagery_status()["busy"])
        with mock.patch.object(self.m, "job_status", return_value={"state": "running"}):
            self.assertEqual("A map build is in progress.", self.m.imagery_status()["busy"])
        self.m.CLEANING["running"] = True
        self.assertEqual("Free Up Storage is deleting files.", self.m.imagery_status()["busy"])
        self.m.CLEANING["running"] = False
        with mock.patch.object(self.m, "update_busy", return_value=True):
            self.assertEqual("A software update is running.", self.m.imagery_status()["busy"])
        # The page asks every few seconds: a look at the lock takes it for a moment, and a job that starts then fails.
        # So none of its polls looks: not with a layer that does not match the list either, and not for Software Update.
        self.index(self.flight(self.A, "North", "2026-01-10", 100.0))
        self.layer()
        with mock.patch.object(self.m, "build_lock", side_effect=AssertionError("a poll looked at the build lock")) as lock, \
                mock.patch.object(self.m.shutil, "which", return_value="/usr/bin/docker"):
            got = self.m.imagery_status()
            self.assertEqual((None, False), (got["busy"], got["in_step"]))
            for path in ("/api/imagery", "/api/status", "/api/update", "/api/cleanup", "/api/imagery/upload/north.tif", "/api/imagery/log"):
                h = self.m.Handler.__new__(self.m.Handler)
                h.path, h.headers, sent = path, {}, []
                h.send = lambda code, data, *a, **k: sent.append(code)
                h.do_GET()
                self.assertEqual([200], sent, path)
        lock.assert_not_called()
        # At the press the lock is looked at: a script on the command line is told then.
        held = self.m.build_lock()
        try:
            self.assertIsNone(self.m.update_status(lock=False)["blocked"] and self.m.update_building(lock=False))
            self.assertEqual(self.m.COMMAND_LINE + " Update when it has finished.", self.m.update_building())
            self.assertFalse(self.m.imagery_status()["in_step"], "no look: the page shows the layer as it is")
        finally:
            held.close()
        self.running()
        self.assertEqual("The aerial imagery is being updated.", self.m.imagery_status()["busy"])

    def test_free_up_storage_leaves_the_imagery_alone(self):
        kept = [self.put("imagery/items/0123456789ab.mbtiles"), self.put("imagery/index.json"), self.put("imagery.mbtiles"),
                self.put("imagery/incoming/north.tif"), self.put("imagery/incoming/half.tif.part")]
        gone = self.put("incoming/basemap.mbtiles")                    # a build's own "incoming" is another folder
        self.assertEqual([], self.m.clean_up())
        self.assertTrue(all(os.path.exists(p) for p in kept))
        self.assertFalse(os.path.exists(gone))

    # ---------- the map ----------

    def test_the_map_gets_the_outlines_and_nothing_about_the_files(self):
        self.m.MAP_DATA["at"] = 0
        self.assertEqual([], self.m.map_imagery())
        a, b = self.flight(self.A, "North", "2026-01-10", 100.0), self.flight(self.B, "South", "2026-02-01", 200.0)
        self.index(a, b)
        got = self.m.map_imagery()
        self.assertEqual([{k: i[k] for k in ("id", "name", "date", "bounds", "outline")} for i in (b, a)], got)
        text = json.dumps(got)
        for private in ("north_field", ".tif", "file", "bytes", "imported", "tiles", "pixel_cm", self.data, self.root):
            self.assertNotIn(private, text, private)
        self.index(a)                                                  # read at each call: no wait after a change
        self.assertEqual([self.A], [i["id"] for i in self.m.map_imagery()])
        h = self.m.Handler.__new__(self.m.Handler)
        h.path, h.headers, sent = "/api/mapdata", {}, []
        h.send = lambda code, data, *a, **k: sent.append((code, data))
        h.do_GET()
        self.assertEqual((200, ["layers", "regions", "areas", "first", "imagery"]), (sent[0][0], list(sent[0][1])))
        self.assertEqual(self.m.map_imagery(), sent[0][1]["imagery"])

    # ---------- the web front ----------

    def test_the_web_front_passes_an_upload_on_as_it_arrives(self):
        repo = os.path.dirname(HERE)
        for rel, socket in (("web/nginx.conf", "/run/fieldmap-admin/admin.sock"),
                            ("pi/nginx/mapadmin-nginx.conf", "/opt/fieldmap-server/data/admin/admin.sock")):
            with open(os.path.join(repo, rel)) as f:
                text = f.read()
            block = text.split("location /mapadmin/api/imagery/upload/ {")[1].split("\n}" if rel.startswith("pi") else "\n    }")[0]
            for line in ("client_max_body_size 16m;", "proxy_request_buffering off;", "proxy_set_header Host $http_host;",
                         f"proxy_pass http://unix:{socket}:/api/imagery/upload/;", "error_page 502 503 504 = @no_mapadmin;"):
                self.assertIn(line, block, rel)
            self.assertEqual("/run/" in socket, "if (-f /run/fieldmap-admin/no-builder) { return 404; }" in block, rel)
            plain = text.split("location /mapadmin/ {")[1].split("\n}" if rel.startswith("pi") else "\n    }")[0]
            self.assertNotIn("client_max_body_size", plain, "only the upload takes more than nginx's 1 MB")
            self.assertLess(self.m.PART_MB << 20, 16 << 20)
            self.assertEqual(16 << 20, self.m.PART_MAX)
        with open(os.path.join(repo, "scripts", "install-nginx.sh")) as f:
            installer = f.read()
        self.assertIn('-o "$BUILD_USER" -g "$(id -gn "$BUILD_USER")" "$DATA/imagery" "$DATA/imagery/incoming"', installer,
                      "the Map Builder's user writes the uploads")


if __name__ == "__main__":
    unittest.main()

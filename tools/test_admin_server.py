#!/usr/bin/env python3
"""Tests for tools/admin-server.py: Pi mode, the RAM check, the free-space reserve and the services a
build stops, Free Up Storage. Run: python3 -m unittest tools/test_admin_server.py"""
import importlib.util
import io
import json
import os
import subprocess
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


if __name__ == "__main__":
    unittest.main()

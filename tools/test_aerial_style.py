#!/usr/bin/env python3
"""Tests for styles/aerial.json and its generator, tools/make-aerial.py: the aerial imagery over the
ground of topo-usgs, under the roads of overlay and the names. And for what the tile server reads
at its start, which no build checks: that every data file of config.json has its empty placeholder,
and that every style names only data that config.json has.
Run: python3 -m unittest tools/test_aerial_style.py"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
GROUP = "fieldmap:group"
GROUND = {"base", "hillshade", "landuse", "woodland", "ground", "water", "seasonal-water"}
ON_TOP = {"roads", "trails", "railways", "road-names", "water-names", "place-names"}


def load(*parts):
    with open(os.path.join(REPO, *parts)) as f:
        return json.load(f)


class AerialStyleTest(unittest.TestCase):
    def setUp(self):
        self.style = load("styles", "aerial.json")
        self.layers = self.style["layers"]

    def test_the_first_layer_is_the_background(self):
        # The web map and the tile server's own page offer JPEG tile addresses only then.
        self.assertEqual("background", self.layers[0]["type"])
        self.assertEqual("Aerial", self.style["name"])

    def test_the_imagery_is_over_the_ground_and_under_the_roads_and_names(self):
        groups = [l["metadata"][GROUP] for l in self.layers]
        at = groups.index("imagery")
        self.assertEqual(1, groups.count("imagery"))
        self.assertEqual("imagery", self.layers[at]["id"])
        self.assertEqual("raster", self.layers[at]["type"])
        self.assertTrue(groups[:at])
        self.assertLessEqual(set(groups[:at]), GROUND)
        self.assertEqual(ON_TOP, set(groups[at + 1:]))
        self.assertNotIn("symbol", {l["type"] for l in self.layers[:at]})
        self.assertNotIn("contours", groups)
        # The web map's Ink = B&W greys a raster layer through its paint: the photo has one, as the hillshade has.
        self.assertEqual({"raster-opacity": 1}, self.layers[at].get("paint"))

    def test_no_waterway_has_its_name_two_times(self):
        # The names of streams and of rivers are two layers of topo-usgs that never take the same line.
        names = [l for l in self.layers if l["type"] == "symbol" and l.get("source-layer") == "waterway"]
        self.assertEqual(["waterway-name", "river-name"], [l["id"] for l in names])
        topo = {l["id"]: l for l in load("styles", "topo-usgs.json")["layers"]}
        for l in names:
            self.assertEqual(topo[l["id"]], l, "as in topo-usgs, not the one of overlay")
        self.assertIn('["!", ["match", ["get", "class"], ["river"], true, false]]', json.dumps(names[0]["filter"]), "streams: not a river")
        self.assertIn('["match", ["get", "class"], ["river"], true, false]', json.dumps(names[1]["filter"]))
        self.assertEqual({"water-names"}, {l["metadata"][GROUP] for l in names})

    def test_every_layer_has_a_group_and_a_source_of_the_style(self):
        ids = [l["id"] for l in self.layers]
        self.assertEqual(len(ids), len(set(ids)))
        for l in self.layers:
            self.assertTrue(l.get("metadata", {}).get(GROUP), l["id"])
            if l["type"] != "background":
                self.assertIn(l["source"], self.style["sources"], l["id"])
        used = {l["source"] for l in self.layers if "source" in l}
        self.assertEqual(used, set(self.style["sources"]), "no source that no layer reads")
        # The web map opens on the area of the first vector source.
        self.assertEqual("openmaptiles", next(iter(self.style["sources"])))

    def test_the_imagery_tiles_are_drawn_at_their_own_size(self):
        # 512 is the size a raster source has when it names none: the photo would be one zoom coarser.
        self.assertEqual({"type": "raster", "url": "mbtiles://imagery", "tileSize": 256}, self.style["sources"]["imagery"])

    def test_every_image_and_font_is_there(self):
        self.assertEqual("/sprites/usgs", self.style["sprite"])
        images = set(load("sprites", "usgs.json"))
        self.assertEqual(images, set(load("sprites", "usgs@2x.json")))
        fonts = set(os.listdir(os.path.join(REPO, "fonts")))
        seen = 0
        for l in self.layers:
            both = {**l.get("layout", {}), **l.get("paint", {})}
            for key in ("icon-image", "fill-pattern", "line-pattern", "background-pattern"):
                if key not in both:
                    continue
                self.assertIsInstance(both[key], str, f"{l['id']}: an expression is not checked here")
                # "{network}_{ref_length}": the part that is a feature's value can be anything.
                name = re.compile(re.sub(r"\\\{[^}]*\\\}", ".+", re.escape(both[key])) + "$")
                self.assertTrue(any(name.match(i) for i in images), f"{l['id']}: {both[key]}")
                seen += 1
            for font in both.get("text-font", []):
                self.assertIsInstance(font, str, l["id"])
                self.assertIn(font, fonts, l["id"])
        self.assertGreater(seen, 5)

    def test_the_generator_gives_the_file_in_the_repository(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.mkdir(os.path.join(tmp, "styles"))
            for name in ("topo-usgs.json", "overlay.json"):
                shutil.copy(os.path.join(REPO, "styles", name), os.path.join(tmp, "styles", name))
            done = subprocess.run([sys.executable, os.path.join(HERE, "make-aerial.py")], cwd=tmp, capture_output=True, text=True)
            self.assertEqual(0, done.returncode, done.stderr)
            self.assertIn("styles/aerial.json:", done.stdout)
            with open(os.path.join(tmp, "styles", "aerial.json"), "rb") as made, open(os.path.join(REPO, "styles", "aerial.json"), "rb") as kept:
                self.assertEqual(kept.read(), made.read(), "run: python3 tools/make-aerial.py")


class TileServerFilesTest(unittest.TestCase):
    """TileServer GL stops at its start when a file that config.json lists is missing."""

    def setUp(self):
        self.config = load("config.json")

    def test_every_data_file_has_its_placeholder(self):
        with open(os.path.join(REPO, "scripts", "data-placeholders.sh")) as f:
            made = set(re.findall(r"^placeholder (\S+) ", f.read(), re.M))
        self.assertEqual({d["mbtiles"] for d in self.config["data"].values()}, {name + ".mbtiles" for name in made})

    def test_every_style_is_a_file_that_reads_only_data_of_the_configuration(self):
        for config in ("config.json", "config-basic.json"):
            c = load(config)
            for ident, entry in c["styles"].items():
                path = os.path.join(REPO, "styles", entry["style"])
                self.assertTrue(os.path.isfile(path), f"{config}: {ident}")
                with open(path) as f:
                    for data in re.findall(r'"mbtiles://([^"]*)"', f.read()):
                        self.assertIn(data, c["data"], f"{config}: {entry['style']}")

    def test_the_aerial_style_and_the_imagery_are_served(self):
        self.assertEqual({"style": "aerial.json", "serve_rendered": True}, self.config["styles"]["aerial"])
        # sparse: a tile the imagery does not have is "not found", so a deeper zoom falls back to the
        # enlarged tile above it where one flight is coarser than another.
        self.assertEqual({"mbtiles": "imagery.mbtiles", "sparse": True}, self.config["data"]["imagery"])
        self.assertNotIn("aerial", load("config-basic.json")["styles"])

    def test_a_browser_does_not_keep_imagery_tiles(self):
        # The tile server gets its own address: under /maps/ the snippet takes that part off.
        for path, prefix, server in (("web/nginx.conf", "", "http://tileserver:8080;"),
                                     ("pi/nginx/maps-nginx.conf", "/maps", "http://127.0.0.1:8080{};")):
            with open(os.path.join(REPO, path)) as f:
                text = f.read()
            for where in ("/data/imagery", "/styles/aerial/"):
                m = re.search(r"location " + re.escape(prefix + where) + r" \{(.*?)\n\s*\}", text, re.S)
                self.assertIsNotNone(m, f"{path}: {where}")
                self.assertIn('add_header Cache-Control "no-cache";', m.group(1))
                self.assertIn("proxy_set_header Host $http_host;", m.group(1))
                self.assertIn("proxy_pass " + server.format(where), m.group(1))


if __name__ == "__main__":
    unittest.main()

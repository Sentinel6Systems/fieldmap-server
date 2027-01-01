#!/usr/bin/env python3
"""Generate styles/aerial.json: the aerial imagery (data/imagery.mbtiles, tools/imagery.py)
as the ground of a map, with roads, trails, railways and names on top.

It is put together from two styles that are there already, bottom to top:

    the ground of topo-usgs    paper, hillshade, land use, woodland, water: what shows where
                               there is no imagery. No contours, no roads, no symbols
    the imagery                one raster layer, group "imagery"
    the lines of overlay       roads, trails and railways with their names and shields. Not its
                               water: the ground has it, and it would tint the photo. And not its
                               waterway names: see below
    the names of topo-usgs     place names and water names

Water names come from one style only, topo-usgs: its "waterway-name" (streams and canals) and
"river-name" (rivers) are a pair that never labels the same line, in the same blue italic type as
its lake names. overlay's own "waterway-name" labels every waterway, rivers too; with it, a river
had its name two times, in two typefaces.

So the roads are drawn one time for the complete map, on the photo and off it. Run from the
repository root, after make-topo-usgs.py when that one changed:

    python3 tools/make-aerial.py

Every layer carries metadata "fieldmap:group", for switching groups on and off; the layers of
overlay get theirs here, from their names. The imagery tiles are 256 px, and the source says so:
without it the photo is drawn one zoom coarser than it is. The imagery layer has a paint object
(the default opacity): the web map's Ink = B&W greys a raster layer through its paint, as it does
the hillshade. The first layer stays the background,
so the style gets JPEG tile addresses. The sprite is the one of topo-usgs: it has the ground's
patterns and also every image of overlay's own sprite.
"""
import json

GROUP = "fieldmap:group"
GROUND = {"base", "hillshade", "landuse", "woodland", "ground", "water", "seasonal-water"}
NAMES = {"place-names", "water-names"}
OVERLAY_WATER = {"waterway_tunnel", "waterway-other", "waterway-stream-canal", "waterway-river", "water-offset", "water",
                 "waterway-name"}


def overlay_group(layer):
    """The group of a layer of overlay, which has none of its own, from its name."""
    name = layer["id"]
    if layer["type"] == "symbol":
        return "road-names"
    if "rail" in name or "cablecar" in name:
        return "railways"
    if ("path" in name or "track" in name) and "service" not in name:
        return "trails"
    return "roads"


with open("styles/topo-usgs.json") as f:
    topo = json.load(f)
with open("styles/overlay.json") as f:
    overlay = json.load(f)

ground = [l for l in topo["layers"] if l["metadata"][GROUP] in GROUND and l["type"] != "symbol"]
imagery = {"id": "imagery", "type": "raster", "metadata": {GROUP: "imagery"}, "source": "imagery", "paint": {"raster-opacity": 1}}
lines = [{**l, "metadata": {GROUP: overlay_group(l)}} for l in overlay["layers"] if l["id"] not in OVERLAY_WATER]
taken = {l["id"] for l in lines}
# Only names that read the base map: the style has no other vector source.
names = [l for l in topo["layers"] if l["metadata"][GROUP] in NAMES and l["type"] == "symbol"
         and l["source"] == "openmaptiles" and l["id"] not in taken]
layers = ground + [imagery] + lines + names

used = {l["source"] for l in layers if "source" in l}
sources = {k: v for k, v in topo["sources"].items() if k in used}          # openmaptiles stays the first
sources["imagery"] = {"type": "raster", "url": "mbtiles://imagery", "tileSize": 256}

style = {
    "version": 8,
    "name": "Aerial",
    "metadata": {
        "fieldmap:generator": "tools/make-aerial.py",
        "fieldmap:attribution": topo["metadata"]["fieldmap:attribution"],
    },
    "center": [0.0, 0.0],
    "zoom": 2,
    "bearing": 0,
    "pitch": 0,
    "sources": sources,
    "sprite": topo["sprite"],
    "glyphs": topo["glyphs"],
    "layers": layers,
}
ids = [l["id"] for l in layers]
assert len(ids) == len(set(ids)), [i for i in ids if ids.count(i) > 1]
assert layers[0]["type"] == "background" and used <= set(sources), used
with open("styles/aerial.json", "w") as f:
    f.write(json.dumps(style, indent=2) + "\n")
groups = sorted({l["metadata"][GROUP] for l in layers})
print(f"styles/aerial.json: {len(layers)} layers ({len(ground)} ground, the imagery, {len(lines)} of overlay, "
      f"{len(names)} names) in {len(groups)} groups: {', '.join(groups)}")

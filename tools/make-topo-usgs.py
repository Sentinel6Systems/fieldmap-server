#!/usr/bin/env python3
"""Generate styles/topo-usgs.json: a paper style in the manner of a USGS
topographic quadrangle (white paper, green woodland, brown contours, red and
black cased roads, railway ties, blue water with italic names, banded
protected-land and military boundaries, monospace numbers).

It reads the same three tile sets as topo-print (basemap, contours, hillshade),
so the two can be swapped freely. Run from the repository root:

    python3 tools/make-topo-usgs.py

Sizes are given in millimetres on paper at the reference print zoom (13.25,
which is 1:24,000 at mid latitudes; the print tool draws 100 CSS px per inch)
and scale gently with zoom, so smaller scales get proportionally finer lines.
Every layer carries metadata "fieldmap:group", for switching groups on and off.
"""
import json

OMT, TER, EXT, USD = "openmaptiles", "terrain", "extras", "usdata"
PX_PER_MM = 100 / 25.4

# Fonts
REG, BOLD, ITAL = ["Roboto Condensed Regular"], ["Roboto Condensed Bold"], ["Roboto Condensed Italic"]
MONO, MONOB = ["Atkinson Hyperlegible Mono Regular"], ["Atkinson Hyperlegible Mono Bold"]

# Colours
C = dict(
    paper="#ffffff", wood="#86b04a", ice="#e6f1fa", contour="#b5803f", contour_text="#8a5a26",
    water="#bcd6ee", shore="#2a6db8", water_text="#1b4a86", red="#cf2a33", red2="#9c1f2b",
    black="#000000", casing="#ffffff", grey="#8c8c8c", closed="#9a9a96", park="#6d3fa6",
    military="#b0307a", admin="#3f3a4d", built="#ead9d4", industrial="#ddd3ea", commercial="#f3dfcb",
    civic="#ece1bd", peak="#6b4a2b", power="#d9572b", pipeline="#7d3c98", spring="#1d5aaa",
    noaccess="#b35a2e", flood="#2a6db8", obstacle="#14285a",
)

layers = []


def add(id, type, group, source=None, source_layer=None, filter=None, minzoom=None, maxzoom=None, layout=None, paint=None):
    l = {"id": id, "type": type, "metadata": {"fieldmap:group": group}}
    if source: l["source"] = source
    if source_layer: l["source-layer"] = source_layer
    if minzoom is not None: l["minzoom"] = minzoom
    if maxzoom is not None: l["maxzoom"] = maxzoom
    if filter is not None: l["filter"] = filter
    if layout: l["layout"] = layout
    if paint: l["paint"] = paint
    layers.append(l)


def w(mm, ramp=False):
    """Line width: `mm` on paper at z13.25, finer when zoomed out, wider when zoomed in."""
    px = mm * PX_PER_MM
    def out(f):
        v = round(px * f, 3)
        return ["case", ["==", ["get", "ramp"], 1], round(v * 0.7, 3), v] if ramp else v
    return ["interpolate", ["exponential", 1.4], ["zoom"], 9, out(0.45), 11.25, out(0.65), 13.25, out(1.0), 15, out(1.7), 18, out(4.5)]


def size(px, lo=0.9, hi=1.15):
    return ["interpolate", ["linear"], ["zoom"], 11, round(px * lo, 2), 13.25, px, 15, round(px * hi, 2)]


def cls(*names):
    return ["match", ["get", "class"], list(names), True, False]


def halo(color="#ffffff", width=1.4):
    return {"text-halo-color": color, "text-halo-width": width}


# Labels are English only: the English name, else the Latin-script name. Names that exist
# only in another script are not shown.
NAME = ["coalesce", ["get", "name:en"], ["get", "name:latin"], ""]
LINE = ["==", ["geometry-type"], "LineString"]
POLY = ["==", ["geometry-type"], "Polygon"]
POINT = ["==", ["geometry-type"], "Point"]
BRUNNEL = ["coalesce", ["get", "brunnel"], ""]
SEASONAL = ["==", ["get", "intermittent"], 1]
PERENNIAL = ["!=", ["get", "intermittent"], 1]

# ------------------------------------------------------------------ ground

add("paper", "background", "base", paint={"background-color": C["paper"]})
HILLSHADE = {"raster-opacity": 0.55, "raster-brightness-min": 0.15, "raster-brightness-max": 0.85,
             "raster-saturation": 0.0, "raster-contrast": 0.5, "raster-resampling": "linear"}
add("hillshade", "raster", "hillshade", source="hillshade", minzoom=5, maxzoom=18, paint=HILLSHADE)
# The optional small area of 1 m hillshade (build-detail.sh): zooms above the hillshade's own,
# drawn over it. An empty file elsewhere.
add("hillshade-detail", "raster", "hillshade", source="hillshade-detail", minzoom=5, maxzoom=18, paint=dict(HILLSHADE))

add("built-up", "fill", "landuse", OMT, "landuse", ["match", ["get", "class"], ["residential", "suburb", "neighbourhood"], True, False],
    maxzoom=13, paint={"fill-color": C["built"], "fill-opacity": ["interpolate", ["linear"], ["zoom"], 11, 0.8, 13, 0.0]})
add("landuse-industrial", "fill", "landuse", OMT, "landuse", cls("industrial", "garages", "railway"),
    paint={"fill-color": C["industrial"], "fill-opacity": 0.55})
add("landuse-commercial", "fill", "landuse", OMT, "landuse", cls("commercial", "retail"),
    paint={"fill-color": C["commercial"], "fill-opacity": 0.55})
add("landuse-civic", "fill", "landuse", OMT, "landuse", cls("school", "college", "university", "kindergarten", "hospital"),
    paint={"fill-color": C["civic"], "fill-opacity": 0.55})
add("landuse-sports", "fill", "landuse", OMT, "landuse", cls("stadium", "pitch", "playground", "track"),
    paint={"fill-color": "#d6e8c2", "fill-opacity": 0.6})

add("wood", "fill", "woodland", OMT, "landcover", cls("wood"),
    paint={"fill-color": C["wood"], "fill-opacity": 0.38, "fill-antialias": False})
add("ice", "fill", "ground", OMT, "landcover", cls("ice"),
    paint={"fill-color": C["ice"], "fill-opacity": 0.8, "fill-outline-color": C["shore"]})
add("sand", "fill", "ground", OMT, "landcover", cls("sand"), paint={"fill-color": "#f6ecc9", "fill-opacity": 0.6})
add("sand-pattern", "fill", "ground", OMT, "landcover", cls("sand"), minzoom=11, paint={"fill-pattern": "pat_sand"})
add("rock-pattern", "fill", "ground", OMT, "landcover", cls("rock"), minzoom=11, paint={"fill-pattern": "pat_rock"})
add("wetland", "fill", "ground", OMT, "landcover", cls("wetland"), paint={"fill-color": "#d4e6f4", "fill-opacity": 0.35})
add("wetland-pattern", "fill", "ground", OMT, "landcover", cls("wetland"), minzoom=11, paint={"fill-pattern": "pat_marsh"})

add("cemetery", "fill", "landuse", OMT, "landuse", cls("cemetery"), minzoom=12, paint={"fill-pattern": "pat_cemetery"})
add("cemetery-edge", "line", "landuse", OMT, "landuse", cls("cemetery"), minzoom=12,
    paint={"line-color": C["black"], "line-width": w(0.12)})
add("quarry", "fill", "landuse", OMT, "landuse", cls("quarry"), paint={"fill-color": "#d8d0c6", "fill-opacity": 0.6})
add("quarry-edge", "line", "landuse", OMT, "landuse", cls("quarry"),
    paint={"line-color": "#6b5a4a", "line-width": w(0.3), "line-dasharray": [3, 1.5]})
add("dam-area", "fill", "landuse", OMT, "landuse", cls("dam"), paint={"fill-color": "#3c3c3c", "fill-opacity": 0.8})

# Banded boundaries: a wide translucent band just inside the edge, and the edge itself.
def banded(prefix, group, layer, flt, color, dash):
    add(f"{prefix}-band", "line", group, OMT, layer, flt, minzoom=8, layout={"line-join": "round"},
        paint={"line-color": color, "line-opacity": 0.17, "line-width": w(2.2), "line-offset": w(1.1)})
    edge = {"line-color": color, "line-width": w(0.22)}
    if dash: edge["line-dasharray"] = dash
    add(f"{prefix}-edge", "line", group, OMT, layer, flt, minzoom=7, layout={"line-join": "round"}, paint=edge)

banded("park", "parks", "park", POLY, C["park"], [4, 2])
banded("military", "landuse", "landuse", cls("military"), C["military"], None)

# ------------------------------------------------------------------ US data (data/usdata.mbtiles)

# PAD-US public access: open and unknown land purple, restricted purple with a dashed edge,
# closed land (Pub_Access XA) rust.
# Parcels under 10 acres (school grounds, pocket parks) only from z14.
ACCESS_CLR = ["match", ["get", "Pub_Access"], "XA", C["noaccess"], C["park"]]
BIG_ENOUGH = ["any", [">=", ["zoom"], 14], [">=", ["coalesce", ["get", "GIS_Acres"], 0], 10]]
add("protected-band", "line", "public-land", USD, "protected", BIG_ENOUGH, minzoom=8, layout={"line-join": "round"},
    paint={"line-color": ACCESS_CLR, "line-opacity": 0.12, "line-width": w(1.5), "line-offset": w(0.75)})
add("protected-edge", "line", "public-land", USD, "protected", ["all", BIG_ENOUGH, ["!=", ["get", "Pub_Access"], "RA"]], minzoom=8,
    layout={"line-join": "round"}, paint={"line-color": ACCESS_CLR, "line-opacity": 0.7, "line-width": w(0.15)})
add("protected-edge-restricted", "line", "public-land", USD, "protected", ["all", BIG_ENOUGH, ["==", ["get", "Pub_Access"], "RA"]], minzoom=8,
    layout={"line-join": "round"}, paint={"line-color": ACCESS_CLR, "line-opacity": 0.7, "line-width": w(0.15), "line-dasharray": [3, 2]})

# FEMA flood zones: ruled floodway, dotted edge of the 100-year zone.
FLOODWAY = ["in", "FLOODWAY", ["coalesce", ["get", "ZONE_SUBTY"], ""]]
add("floodway", "fill", "flood", USD, "flood", FLOODWAY, minzoom=11, paint={"fill-pattern": "pat_floodway", "fill-opacity": 0.8})
add("flood-zone-edge", "line", "flood", USD, "flood", ["==", ["get", "SFHA_TF"], "T"], minzoom=11,
    layout={"line-cap": "round", "line-join": "round"},
    paint={"line-color": C["flood"], "line-opacity": 0.8, "line-width": w(0.2), "line-dasharray": [0.1, 2.2]})

# ------------------------------------------------------------------ contours

add("contour", "line", "contours", TER, "contours_minor", minzoom=12,
    paint={"line-color": C["contour"], "line-opacity": 0.85, "line-width": w(0.11)})
add("contour-index", "line", "contours", TER, "contours_major", minzoom=9,
    paint={"line-color": C["contour"], "line-opacity": 0.9, "line-width": w(0.26)})

# ------------------------------------------------------------------ water

add("water", "fill", "water", OMT, "water", PERENNIAL, paint={"fill-color": C["water"]})
add("water-seasonal", "fill", "water", OMT, "water", SEASONAL, paint={"fill-color": C["water"], "fill-opacity": 0.45})
add("water-shore", "line", "water", OMT, "water", PERENNIAL, minzoom=9,
    paint={"line-color": C["shore"], "line-width": w(0.14)})
add("water-shore-seasonal", "line", "water", OMT, "water", SEASONAL, minzoom=9,
    paint={"line-color": C["shore"], "line-width": w(0.14), "line-dasharray": [4, 2]})

STREAM_W = ["match", ["get", "class"], "river", 0.9, "canal", 0.6, 1]
for name, flt, mm, dash in (
    ("river", ["all", cls("river", "canal"), PERENNIAL, ["!=", BRUNNEL, "tunnel"]], 0.34, None),
    ("stream", ["all", ["!", cls("river", "canal")], PERENNIAL, ["!=", BRUNNEL, "tunnel"]], 0.15, None),
    ("river-seasonal", ["all", cls("river", "canal"), SEASONAL], 0.3, [8, 3, 1, 3]),
    ("stream-seasonal", ["all", ["!", cls("river", "canal")], SEASONAL], 0.17, [8, 3, 1, 3]),
    ("waterway-tunnel", ["==", BRUNNEL, "tunnel"], 0.15, [2, 2]),
):
    p = {"line-color": C["shore"], "line-width": w(mm)}
    if dash: p["line-dasharray"] = dash
    add(f"waterway-{name}" if not name.startswith("waterway") else name, "line",
        "seasonal-water" if "seasonal" in name else "water", OMT, "waterway", flt,
        layout={"line-cap": "butt" if dash else "round", "line-join": "round"}, paint=p)

# ------------------------------------------------------------------ aeroway, areas under roads

add("aeroway-area", "fill", "airfields", OMT, "aeroway", ["all", POLY, cls("runway", "taxiway", "apron")], minzoom=11,
    paint={"fill-color": ["match", ["get", "class"], "apron", "#dcdcdc", C["grey"]], "fill-outline-color": "#3c3c3c"})
add("aeroway-line", "line", "airfields", OMT, "aeroway", ["all", LINE, cls("runway", "taxiway")], minzoom=10,
    paint={"line-color": C["grey"], "line-width": ["interpolate", ["exponential", 1.5], ["zoom"], 10,
           ["match", ["get", "class"], "runway", 1.5, 0.5], 13.25, ["match", ["get", "class"], "runway", 5, 1.6], 16,
           ["match", ["get", "class"], "runway", 30, 8]]})
add("pier-area", "fill", "roads", OMT, "transportation", ["all", POLY, cls("pier")], paint={"fill-color": "#cfcfcf", "fill-outline-color": "#3c3c3c"})
add("pier-line", "line", "roads", OMT, "transportation", ["all", LINE, cls("pier")], paint={"line-color": "#3c3c3c", "line-width": w(0.3)})
add("road-area", "fill", "roads", OMT, "transportation", ["all", POLY, ["!", cls("pier")]], minzoom=13,
    paint={"fill-color": "#ececec", "fill-outline-color": "#9a9a9a"})

# ------------------------------------------------------------------ buildings

add("building", "fill", "buildings", OMT, "building", minzoom=13,
    paint={"fill-color": "#1a1a1a", "fill-outline-color": "#000000", "fill-opacity": 0.9})
# Large buildings (5,000 m² and up, from data/extras.mbtiles) grey, as on USGS sheets.
add("building-large", "fill", "buildings", EXT, "building_large", minzoom=13,
    paint={"fill-color": "#8c8c8c", "fill-outline-color": "#000000"})

# ------------------------------------------------------------------ extras: barriers (data/extras.mbtiles)

add("barrier-hedge", "line", "barriers", EXT, "barrier", ["all", LINE, cls("hedge")], minzoom=14,
    paint={"line-color": "#4f7a2e", "line-width": w(0.3)})
add("barrier-wall", "line", "barriers", EXT, "barrier", ["all", LINE, cls("wall", "retaining_wall")], minzoom=14,
    paint={"line-color": "#3a3a3a", "line-width": w(0.22)})
add("barrier-fence", "line", "barriers", EXT, "barrier", ["all", LINE, cls("fence", "guard_rail")], minzoom=14,
    paint={"line-color": C["black"], "line-opacity": 0.8, "line-width": w(0.08)})
add("barrier-fence-ticks", "line", "barriers", EXT, "barrier", ["all", LINE, cls("fence")], minzoom=14,
    paint={"line-color": C["black"], "line-opacity": 0.8, "line-width": w(0.45), "line-dasharray": [0.12, 6]})

# ------------------------------------------------------------------ roads and rail

# class group, fill colour, fill mm, extra mm for the black outline (0 = none), extra mm for the white casing, minzoom
ROADS = [
    ("track",     ["track"],                None,       0.20, 0,    0.30, 11),
    ("service",   ["service"],              C["black"], 0.16, 0,    0.26, 13),
    ("minor",     ["minor"],                C["black"], 0.27, 0,    0.32, 11),
    ("tertiary",  ["tertiary"],             C["black"], 0.36, 0,    0.36, 10),
    ("secondary", ["secondary"],            C["red2"],  0.44, 0.16, 0.44, 8),
    ("primary",   ["primary"],              C["red"],   0.54, 0.16, 0.46, 6),
    ("motorway",  ["motorway", "trunk"],    C["red"],   0.68, 0.18, 0.50, 4),
]
ACCESS = ["case", ["==", ["get", "access"], "no"], C["closed"], C["black"]]
UNPAVED = ["==", ["get", "surface"], "unpaved"]

for level, lflt, alpha in (
    ("tunnel", ["==", BRUNNEL, "tunnel"], 0.4),
    ("ground", ["match", BRUNNEL, ["tunnel", "bridge"], False, True], 1),
    ("bridge", ["==", BRUNNEL, "bridge"], 1),
):
    def road(suffix, name, classes, minzoom, paint, extra=None, cap="butt"):
        flt = ["all", LINE, lflt, cls(*classes)] + ([extra] if extra else [])
        add(f"{level}-{name}{suffix}", "line", "trails" if name in ("track", "path") else "roads", OMT, "transportation", flt,
            minzoom=minzoom, layout={"line-cap": cap, "line-join": "round"}, paint=paint)

    if level == "bridge":   # black edges either side of the deck
        road("-deck", "path", ["path"], 12, {"line-color": C["black"], "line-width": w(0.16 + 0.55)})
        for name, classes, col, mm, ol, cs, mz in ROADS:
            road("-deck", name, classes, max(mz, 11), {"line-color": C["black"], "line-width": w(mm + cs + 0.3, True)})
    for name, classes, col, mm, ol, cs, mz in ROADS:
        p = {"line-color": C["casing"], "line-width": w(mm + cs, True)}
        if level == "tunnel": p["line-dasharray"] = [3, 1.5]
        road("-casing", name, classes, mz, p)
    if level == "bridge":
        road("-casing", "path", ["path"], 12, {"line-color": C["casing"], "line-width": w(0.16 + 0.3)})
    for name, classes, col, mm, ol, cs, mz in ROADS:
        if ol:
            road("-outline", name, classes, mz, {"line-color": C["black"], "line-opacity": 0.7 * alpha, "line-width": w(mm + ol, True)})
    road("", "path", ["path"], 11, {"line-color": ACCESS, "line-opacity": alpha, "line-width": w(0.15), "line-dasharray": [3, 2]})
    for name, classes, col, mm, ol, cs, mz in ROADS:
        if name == "track":
            road("", name, classes, mz, {"line-color": ACCESS, "line-opacity": alpha, "line-width": w(mm), "line-dasharray": [5, 2.5]})
            continue
        road("", name, classes, mz, {"line-color": col, "line-opacity": alpha, "line-width": w(mm, True)}, cap="round" if level == "ground" else "butt")
        if name in ("service", "minor", "tertiary"):   # unpaved: broken white centre
            road("-unpaved", name, classes, 12, {"line-color": C["casing"], "line-width": w(mm * 0.5), "line-dasharray": [3, 3]}, extra=UNPAVED)

    # Railways: main lines with cross-ties, sidings and yards thin, transit lighter.
    def rail(suffix, flt, paint, minzoom=None):
        add(f"{level}-rail{suffix}", "line", "railways", OMT, "transportation", ["all", LINE, lflt] + flt, minzoom=minzoom,
            layout={"line-join": "round"}, paint=paint)
    MAIN = [cls("rail"), ["!", ["has", "service"]]]
    rail("-yard", [cls("rail"), ["has", "service"]], {"line-color": C["black"], "line-opacity": 0.75 * alpha, "line-width": w(0.13)}, 12)
    rail("-transit", [cls("transit")], {"line-color": "#444444", "line-opacity": alpha, "line-width": w(0.2), "line-dasharray": [4, 1]}, 11)
    rail("-casing", MAIN, {"line-color": C["casing"], "line-width": w(0.55)})
    rail("", MAIN, {"line-color": C["black"], "line-opacity": alpha, "line-width": w(0.26)})
    rail("-ties", MAIN, {"line-color": C["black"], "line-opacity": alpha, "line-width": w(1.0), "line-dasharray": [0.13, 1.3]}, 11)

add("ferry", "line", "roads", OMT, "transportation", ["all", LINE, cls("ferry")],
    paint={"line-color": C["shore"], "line-width": w(0.18), "line-dasharray": [6, 3]})
add("aerialway", "line", "roads", OMT, "transportation", ["all", LINE, cls("aerialway")], minzoom=12,
    paint={"line-color": C["black"], "line-width": w(0.13)})
add("aerialway-ticks", "line", "roads", OMT, "transportation", ["all", LINE, cls("aerialway")], minzoom=12,
    paint={"line-color": C["black"], "line-width": w(0.8), "line-dasharray": [0.15, 2.5]})

# ------------------------------------------------------------------ extras: power and pipelines

add("power-area", "fill", "power", EXT, "power", ["all", POLY, cls("substation", "plant")], minzoom=12,
    paint={"fill-color": C["power"], "fill-opacity": 0.12})
add("power-area-edge", "line", "power", EXT, "power", ["all", POLY, cls("substation", "plant")], minzoom=12,
    paint={"line-color": C["power"], "line-width": w(0.15)})
add("pipeline", "line", "pipelines", EXT, "pipeline", None, minzoom=11,
    paint={"line-color": C["pipeline"], "line-width": w(0.2), "line-dasharray": [9, 2, 1.5, 2],
           "line-opacity": ["match", ["get", "location"], ["underground", "underwater"], 0.55, 1]})
# Power lines: dashed, on a white casing, heavier at 115 kV and above.
HIGH_V = ["==", ["get", "high"], True]
def power_w(extra_mm):
    """Line width in mm like w(), chosen per feature: 115 kV+, other lines, minor lines."""
    stops = []
    for z, f in ((9, 0.45), (11.25, 0.65), (13.25, 1.0), (15, 1.7), (18, 4.5)):
        px = lambda mm: round((mm + extra_mm) * PX_PER_MM * f, 3)
        stops += [z, ["case", HIGH_V, px(0.32), ["==", ["get", "class"], "minor_line"], px(0.14), px(0.22)]]
    return ["interpolate", ["exponential", 1.4], ["zoom"], *stops]
add("power-line-casing", "line", "power", EXT, "power", ["all", LINE, cls("line", "minor_line")], minzoom=10,
    paint={"line-color": C["casing"], "line-width": power_w(0.3)})
add("power-line", "line", "power", EXT, "power", ["all", LINE, cls("line", "minor_line")],
    paint={"line-color": C["power"], "line-dasharray": [6, 1.5], "line-width": power_w(0)})
add("power-cable", "line", "power", EXT, "power", ["all", LINE, cls("cable")], minzoom=12,
    paint={"line-color": C["power"], "line-opacity": 0.55, "line-width": w(0.15), "line-dasharray": [1.5, 2]})
add("power-tower", "circle", "power", EXT, "power", ["all", POINT, cls("tower", "portal")], minzoom=13.5,
    paint={"circle-color": C["power"], "circle-radius": ["interpolate", ["linear"], ["zoom"], 13.5, 1.8, 16, 3.5],
           "circle-stroke-color": C["casing"], "circle-stroke-width": 0.8})

# ------------------------------------------------------------------ boundaries

LAND = ["!=", ["get", "maritime"], 1]
def admin(name, level, mm, dash, ribbon=None, minzoom=0):
    flt = ["all", ["==", ["get", "admin_level"], level], LAND]
    if ribbon:
        add(f"admin-{name}-ribbon", "line", "boundaries", OMT, "boundary", flt, minzoom=minzoom,
            paint={"line-color": C["admin"], "line-opacity": 0.16, "line-width": w(ribbon)})
    add(f"admin-{name}", "line", "boundaries", OMT, "boundary", flt, minzoom=minzoom, layout={"line-join": "round"},
        paint={"line-color": C["admin"], "line-width": w(mm), "line-dasharray": dash})
admin("county", 6, 0.3, [7, 2.5], ribbon=1.4, minzoom=9)
admin("state", 4, 0.4, [6, 2, 1, 2], ribbon=1.9, minzoom=3)
admin("country", 2, 0.55, [7, 2, 1, 2, 1, 2], ribbon=2.2)
add("admin-local", "line", "boundaries", OMT, "boundary", ["all", [">=", ["get", "admin_level"], 7], ["<=", ["get", "admin_level"], 8], LAND],
    minzoom=12, paint={"line-color": C["admin"], "line-width": w(0.14), "line-dasharray": [1, 3]})
add("admin-maritime", "line", "boundaries", OMT, "boundary", ["all", ["<=", ["get", "admin_level"], 4], ["==", ["get", "maritime"], 1]],
    paint={"line-color": C["shore"], "line-opacity": 0.5, "line-width": w(0.2), "line-dasharray": [6, 3]})

# ------------------------------------------------------------------ terrain features

add("cliff", "line", "peaks", OMT, "mountain_peak", ["all", LINE, cls("cliff", "arete")], minzoom=12,
    paint={"line-color": C["peak"], "line-width": w(0.2)})

# ------------------------------------------------------------------ symbols and text

def sym(id, group, layer, flt, layout, paint, minzoom=None, maxzoom=None, source=OMT):
    add(id, "symbol", group, source, layer, flt, minzoom, maxzoom, layout, paint)

# Flow arrows: rivers and canals from 1:100k, named streams from 1:50k, every stream from 1:24k,
# about every 1 cm along the line on paper. They may overlap other symbols and never push labels
# away, so collisions do not thin them out.
sym("flow-arrow", "flow-arrows", "waterway",
    ["all", LINE, PERENNIAL, ["!=", BRUNNEL, "tunnel"],
     ["any", cls("river", "canal"), ["all", ["has", "name"], [">=", ["zoom"], 12]], [">=", ["zoom"], 13]]],
    {"symbol-placement": "line", "symbol-spacing": ["interpolate", ["linear"], ["zoom"], 11, 35, 13.25, 40, 15, 60],
     "icon-image": "sym_flow",
     # Full size from 1:24k (z13.25), smaller at 1:50k (z12.2) and 1:100k (z11.2).
     "icon-size": ["interpolate", ["linear"], ["zoom"],
                   11.2, ["match", ["get", "class"], ["river", "canal"], 0.6, 0.5],
                   12.2, ["match", ["get", "class"], ["river", "canal"], 0.8, 0.65],
                   13.25, ["match", ["get", "class"], ["river", "canal"], 1.35, 1.1]],
     "icon-rotation-alignment": "map", "icon-allow-overlap": True, "icon-ignore-placement": True}, {}, minzoom=11)

# US data labels come first in the symbol list, so OSM labels win any collision.
sym("gnis-terrain", "terrain-names", "gnis", ["==", ["get", "kind"], "terrain"],
    {"text-field": ["get", "name"], "text-font": ITAL, "text-size": size(8.5), "text-max-width": 7, "text-letter-spacing": 0.08,
     "text-padding": 4}, {"text-color": "#222222", **halo()}, minzoom=12, source=USD)
sym("gnis-water", "water-names", "gnis", ["all", ["==", ["get", "kind"], "water"], ["!=", ["get", "class"], "spring"]],
    {"text-field": ["get", "name"], "text-font": ITAL, "text-size": size(8.5), "text-max-width": 7, "text-letter-spacing": 0.08,
     "text-padding": 4}, {"text-color": C["water_text"], **halo()}, minzoom=12, source=USD)
sym("gnis-spring", "springs", "gnis", ["==", ["get", "class"], "spring"],
    {"icon-image": "sym_spring", "icon-size": 0.9, "text-field": ["get", "name"], "text-font": ITAL, "text-size": size(8.5),
     "text-optional": True, "text-variable-anchor": ["left", "right", "top"], "text-radial-offset": 0.7, "text-justify": "auto"},
    {"text-color": C["water_text"], **halo()}, minzoom=12, source=USD)
sym("survey-benchmark", "survey-marks", "survey_mark", ["==", ["get", "kind"], "benchmark"],
    {"icon-image": "sym_spot", "icon-size": 0.8, "text-font": MONO, "text-size": size(7.5), "text-anchor": "left", "text-offset": [0.6, 0],
     "text-field": ["concat", "BM ", ["to-string", ["get", "elev_ft"]]], "text-optional": True}, {"text-color": "#222222", **halo()},
    minzoom=13, source=USD)
sym("survey-horizontal", "survey-marks", "survey_mark", ["!=", ["get", "kind"], "benchmark"],
    {"icon-image": "sym_survey", "icon-size": 0.75, "text-font": MONO, "text-size": size(7.5), "text-anchor": "left", "text-offset": [0.6, 0],
     "text-field": ["case", ["has", "elev_ft"], ["to-string", ["get", "elev_ft"]], ""], "text-optional": True},
    {"text-color": "#222222", **halo()}, minzoom=13, source=USD)
# Obstacles under 150 ft only from z14 (1:12k), where there is room for them.
sym("obstacle", "obstacles", "obstacle", ["any", [">=", ["zoom"], 14], [">=", ["coalesce", ["get", "agl_ft"], 0], 150]],
    {"icon-image": "sym_obstacle", "icon-size": ["interpolate", ["linear"], ["get", "agl_ft"], 100, 0.75, 500, 1.1],
     "text-field": ["case", ["has", "agl_ft"], ["to-string", ["get", "agl_ft"]], ""], "text-font": MONOB, "text-size": size(7.5),
     "text-optional": True, "text-anchor": "left", "text-offset": [0.7, 0.1], "symbol-sort-key": ["-", 0, ["coalesce", ["get", "agl_ft"], 0]]},
    {"text-color": C["obstacle"], **halo()}, minzoom=11, source=USD)

sym("contour-label", "contours", "contours_major", None,
    {"symbol-placement": "line", "symbol-spacing": 420,
     "text-field": ["to-string", ["coalesce", ["get", "elev_ft"], ["get", "elev_m"]]],
     "text-font": MONO, "text-size": size(8.5), "text-keep-upright": True, "text-rotation-alignment": "map", "text-padding": 4},
    {"text-color": C["contour_text"], **halo(width=1.6)}, minzoom=12, source=TER)

sym("waterway-name", "water-names", "waterway", ["all", LINE, ["has", "name"], ["!", cls("river")]],
    {"symbol-placement": "line", "symbol-spacing": 380, "text-field": NAME, "text-font": ITAL, "text-size": size(9),
     "text-letter-spacing": 0.08, "text-offset": [0, -0.7], "text-rotation-alignment": "map"},
    {"text-color": C["water_text"], **halo()}, minzoom=13)
sym("river-name", "water-names", "waterway", ["all", LINE, ["has", "name"], cls("river")],
    {"symbol-placement": "line", "symbol-spacing": 420, "text-field": NAME, "text-font": ITAL, "text-size": size(10.5),
     "text-letter-spacing": 0.12, "text-offset": [0, -0.8], "text-rotation-alignment": "map"},
    {"text-color": C["water_text"], **halo()}, minzoom=10.5)
sym("lake-name-line", "water-names", "water_name", LINE,
    {"symbol-placement": "line", "symbol-spacing": 500, "text-field": NAME, "text-font": ITAL, "text-size": size(11),
     "text-letter-spacing": 0.15, "text-rotation-alignment": "map"},
    {"text-color": C["water_text"], **halo()}, minzoom=9)
sym("water-name", "water-names", "water_name", POINT,
    {"text-field": NAME, "text-font": ITAL, "text-max-width": 6, "text-letter-spacing": 0.1,
     "text-size": ["match", ["get", "class"], ["ocean", "sea"], 14, 10.5]},
    {"text-color": C["water_text"], **halo()})

sym("oneway", "roads", "transportation", ["all", LINE, ["==", ["get", "oneway"], 1], cls("motorway", "trunk", "primary", "secondary", "tertiary", "minor")],
    {"symbol-placement": "line", "symbol-spacing": 220, "icon-image": "oneway", "icon-size": 0.6, "icon-rotation-alignment": "map",
     "icon-padding": 2}, {"icon-opacity": 0.6}, minzoom=15)

ROAD_TEXT = {"symbol-placement": "line", "text-field": NAME, "text-rotation-alignment": "map", "text-letter-spacing": 0.03}
sym("trail-name", "trail-names", "transportation_name", cls("path", "track"),
    {**ROAD_TEXT, "text-font": ITAL, "text-size": size(8.5), "symbol-spacing": 300, "text-offset": [0, -0.75]},
    {"text-color": C["black"], **halo()}, minzoom=13)
sym("road-name-minor", "road-names", "transportation_name", cls("minor", "service"),
    {**ROAD_TEXT, "text-font": REG, "text-size": size(8.5), "symbol-spacing": 280, "text-offset": [0, -0.8]},
    {"text-color": C["black"], **halo()}, minzoom=13)
sym("road-name-major", "road-names", "transportation_name", cls("motorway", "trunk", "primary", "secondary", "tertiary"),
    {**ROAD_TEXT, "text-font": REG, "text-size": size(9.5), "symbol-spacing": 340, "text-offset": [0, -0.9]},
    {"text-color": C["black"], **halo()}, minzoom=11)

# Route shields: the three shield families in the topo sprite, numbers in the monospace face.
def shield(id, flt, image, minzoom, color):
    sym(id, "road-names", "transportation_name", ["all", LINE, ["has", "ref"], ["<=", ["get", "ref_length"], 6], flt],
        {"symbol-placement": "line", "symbol-spacing": 420, "icon-image": image, "icon-rotation-alignment": "viewport",
         "icon-size": 0.95, "text-field": ["get", "ref"], "text-font": MONOB, "text-size": 8, "text-rotation-alignment": "viewport",
         "text-letter-spacing": -0.03, "icon-padding": 6}, {"text-color": color}, minzoom=minzoom)
shield("shield-interstate", ["==", ["get", "network"], "us-interstate"], ["concat", "usgs-interstate_", ["to-string", ["get", "ref_length"]]], 7, "#ffffff")
shield("shield-us", ["match", ["get", "network"], ["us-highway", "us-state"], True, False],
       ["concat", ["get", "network"], "_", ["to-string", ["get", "ref_length"]]], 9, "#000000")
shield("shield-other", ["match", ["coalesce", ["get", "network"], ""], ["us-interstate", "us-highway", "us-state"], False, True],
       ["concat", "road_", ["to-string", ["get", "ref_length"]]], 9, "#000000")

# Motorway exit numbers and runway lengths (data/extras.mbtiles), monospace.
sym("exit-number", "road-names", "exit", ["has", "ref"],
    {"text-field": ["get", "ref"], "text-font": MONOB, "text-size": size(7.5), "text-padding": 2, "text-anchor": "left",
     "text-offset": [0.5, 0]}, {"text-color": C["black"], **halo(width=1.6)}, minzoom=12, source=EXT)
sym("runway-length", "airfields", "runway", ["has", "length_ft"],
    {"symbol-placement": "line-center", "text-field": ["concat", ["to-string", ["get", "length_ft"]], " ft"], "text-font": MONO,
     "text-size": size(7.5), "text-rotation-alignment": "map", "text-keep-upright": True, "text-offset": [0, -0.9]},
    {"text-color": "#333333", **halo()}, minzoom=12.5, source=EXT)

sym("ridge-name", "terrain-names", "mountain_peak", ["all", LINE, ["has", "name"]],
    {"symbol-placement": "line", "symbol-spacing": 450, "text-field": NAME, "text-font": ITAL, "text-size": size(9),
     "text-letter-spacing": 0.2}, {"text-color": C["peak"], **halo()}, minzoom=12)

HEIGHT = ["case", ["has", "ele_ft"], ["to-string", ["get", "ele_ft"]], ""]
sym("spot-height", "peaks", "mountain_peak", ["all", POINT, ["!", ["has", "name"]], ["has", "ele_ft"]],
    {"icon-image": "sym_spot", "text-field": HEIGHT, "text-font": MONO, "text-size": size(8.5), "text-optional": True,
     "text-variable-anchor": ["left", "right", "top", "bottom"], "text-radial-offset": 0.5, "text-justify": "auto",
     "symbol-sort-key": ["get", "rank"]}, {"text-color": "#4a2f17", **halo(width=1.6)}, minzoom=12)
sym("peak", "peaks", "mountain_peak", ["all", POINT, ["has", "name"]],
    {"icon-image": "sym_peak", "text-optional": True, "text-max-width": 7,
     "text-field": ["format", NAME, {}, ["case", ["has", "ele_ft"], "\n", ""], {}, HEIGHT, {"text-font": ["literal", MONO], "font-scale": 0.92}],
     "text-font": ITAL, "text-size": size(9.5), "text-variable-anchor": ["top", "bottom", "left", "right"],
     "text-radial-offset": 0.6, "text-justify": "auto", "symbol-sort-key": ["get", "rank"]},
    {"text-color": C["peak"], **halo(width=1.6)}, minzoom=10)

# Extras: towers and masts with height, springs and waterfalls, other landmarks.
FEET = ["to-string", ["round", ["*", ["get", "height"], 3.28084]]]
sym("tower", "towers", "tower", POINT,
    {"icon-image": "sym_tower", "icon-size": ["match", ["get", "class"], ["mast", "communications_tower"], 1, 0.85],
     "text-field": ["case", ["has", "height"], ["concat", FEET, " ft"], ""], "text-font": MONO, "text-size": size(7.5),
     "text-optional": True, "text-variable-anchor": ["right", "left", "top"], "text-radial-offset": 0.6, "text-justify": "auto",
     "symbol-sort-key": ["-", 0, ["coalesce", ["get", "height"], 0]]},
    {"text-color": "#222222", **halo()}, minzoom=12.5, source=EXT)
sym("spring", "springs", "landmark", ["all", POINT, cls("spring", "waterfall")],
    {"icon-image": "sym_spring", "icon-size": 0.9, "text-field": NAME, "text-font": ITAL, "text-size": size(8.5),
     "text-optional": True, "text-variable-anchor": ["left", "right", "top"], "text-radial-offset": 0.7, "text-justify": "auto"},
    {"text-color": C["water_text"], **halo()}, minzoom=12, source=EXT)
sym("survey-mark", "landmarks", "landmark", ["all", POINT, cls("survey_point")],
    {"icon-image": "sym_survey", "icon-size": 0.8, "text-field": ["case", ["has", "ele"], ["to-string", ["round", ["*", ["get", "ele"], 3.28084]]], ""],
     "text-font": MONO, "text-size": size(7.5), "text-optional": True, "text-anchor": "left", "text-offset": [0.7, 0]},
    {"text-color": "#222222", **halo()}, minzoom=13, source=EXT)
sym("landmark", "landmarks", "landmark", ["all", POINT, ["!", cls("spring", "waterfall", "survey_point")]],
    {"text-field": ["format", ["match", ["get", "class"], "cave_entrance", "Cave", "sinkhole", "Sinkhole", "water_well", "Well",
                               "cairn", "Cairn", "viewpoint", "View", "mineshaft", "Shaft", "adit", "Adit", "ruins", "Ruins", "stone", "Boulder", ""],
                    {"font-scale": 0.9}, ["case", ["!=", NAME, ""], ["concat", "\n", NAME], ""], {}],
     "text-font": ITAL, "text-size": size(8), "text-max-width": 8, "text-padding": 3},
    {"text-color": "#333333", **halo()}, minzoom=13.5, source=EXT)

EMERGENCY = ["hospital", "fire_station", "police", "pharmacy", "shelter", "drinking_water", "fuel", "ranger_station"]
POI_LAYOUT = {"icon-image": ["concat", ["get", "class"], "_11"], "icon-size": 0.8, "text-field": NAME, "text-anchor": "top",
              "text-offset": [0, 0.7], "text-max-width": 8, "text-optional": True, "text-padding": 2}
sym("poi-minor", "pois", "poi", ["all", POINT, [">=", ["get", "rank"], 13], ["match", ["get", "class"], EMERGENCY, False, True]],
    {**POI_LAYOUT, "text-font": REG, "text-size": 8}, {"text-color": "#222222", **halo()}, minzoom=14.5)
sym("poi", "pois", "poi", ["all", POINT, ["<=", ["get", "rank"], 12], ["has", "name"], ["match", ["get", "class"], EMERGENCY, False, True]],
    {**POI_LAYOUT, "text-font": REG, "text-size": 8.5}, {"text-color": "#222222", **halo()}, minzoom=13)
sym("poi-emergency", "pois", "poi", ["all", POINT, ["match", ["get", "class"], EMERGENCY, True, False]],
    {**POI_LAYOUT, "icon-size": 0.95, "text-font": BOLD, "text-size": 8.5,
     "symbol-sort-key": ["match", ["get", "class"], "hospital", 0, "fire_station", 1, "police", 2, "shelter", 3, "drinking_water", 4, "pharmacy", 5, 6]},
    {"text-color": "#8b0000", **halo(width=1.6)}, minzoom=12)

AIRPORT = {"text-anchor": "top", "text-offset": [0, 0.7], "text-max-width": 9, "text-optional": True}
sym("airfield", "airfields", "aerodrome_label", ["!", ["has", "iata"]],
    {**AIRPORT, "icon-image": "airfield_11", "text-size": size(8.5), "text-font": REG,
     "text-field": ["format", NAME, {}, ["case", ["has", "icao"], "\n", ""], {}, ["coalesce", ["get", "icao"], ""], {"text-font": ["literal", MONO]}]},
    {"text-color": C["black"], **halo()}, minzoom=11)
sym("airport", "airfields", "aerodrome_label", ["has", "iata"],
    {**AIRPORT, "icon-image": "airport_11", "text-size": size(10.5), "text-font": BOLD,
     "text-field": ["format", NAME, {}, "\n", {}, ["get", "iata"], {"text-font": ["literal", MONOB]}]},
    {"text-color": C["black"], **halo(width=1.8)}, minzoom=9)

sym("park-name", "parks", "park", ["all", POINT, ["has", "name"]],
    {"text-field": NAME, "text-font": ITAL, "text-size": size(10), "text-max-width": 8, "text-letter-spacing": 0.05,
     "symbol-sort-key": ["get", "rank"]}, {"text-color": "#4f2a80", **halo(width=1.6)}, minzoom=9)

# Places. Lower-ranked places appear as you zoom in; bigger places are placed first.
def place(id, flt, font, px, minzoom, maxzoom=None, color="#000000", upper=False, spacing=0.02, extra=None):
    lay = {"text-field": NAME, "text-font": font, "text-size": px, "text-max-width": 7, "text-letter-spacing": spacing,
           "symbol-sort-key": ["coalesce", ["get", "rank"], 20]}
    if upper: lay["text-transform"] = "uppercase"
    if extra: lay.update(extra)
    sym(id, "place-names", "place", flt, lay, {"text-color": color, **halo(width=1.8)}, minzoom=minzoom, maxzoom=maxzoom)

place("place-locality", cls("locality", "isolated_dwelling"), ITAL, 8.5, 12.5, color="#333333")
place("place-island", cls("island", "islet"), ITAL, 9.5, 10, color="#333333")
place("place-neighbourhood", cls("neighbourhood", "quarter"), REG, 9, 13, color="#555555", upper=True, spacing=0.1)
place("place-suburb", cls("suburb"), REG, 10, 11.5, color="#444444", upper=True, spacing=0.1)
place("place-hamlet", cls("hamlet"), REG, 9.5, 12)
place("place-village", cls("village"), REG, size(11), 10)
place("place-town", cls("town"), BOLD, ["interpolate", ["linear"], ["zoom"], 7, 9.5, 13.25, 13], 7, upper=True)
place("place-city", ["all", cls("city"), ["<=", ["coalesce", ["get", "rank"], 10], ["step", ["zoom"], 2, 4, 4, 5, 6, 6, 20]]],
      BOLD, ["interpolate", ["linear"], ["zoom"], 3, 9.5, 8, 12, 13.25, 16], 2, upper=True, spacing=0.05)
place("place-state", cls("state", "province"), ITAL, ["interpolate", ["linear"], ["zoom"], 3, 9, 7, 13], 3, maxzoom=9,
      color=C["admin"], upper=True, spacing=0.2)
place("place-country", cls("country"), BOLD, ["interpolate", ["linear"], ["zoom"], 1, 9, 6, 15], 0, maxzoom=8,
      color=C["admin"], upper=True, spacing=0.15)
place("place-continent", cls("continent"), BOLD, 12, 0, maxzoom=2, color=C["admin"], upper=True, spacing=0.3)

style = {
    "version": 8,
    "name": "Topo USGS",
    "metadata": {
        "fieldmap:generator": "tools/make-topo-usgs.py",
        "fieldmap:reference-zoom": 13.25,
        "fieldmap:px-per-mm": round(PX_PER_MM, 4),
        "fieldmap:attribution": "© OpenMapTiles © OpenStreetMap contributors",
        "fieldmap:extras": "planetiler/extras.yml (data/extras.mbtiles, empty unless built)",
        "fieldmap:usdata": "tools/us-data.py (data/usdata.mbtiles, empty unless built)",
    },
    "center": [0.0, 0.0],
    "zoom": 2,
    "bearing": 0,
    "pitch": 0,
    "sources": {
        "openmaptiles": {"type": "vector", "url": "mbtiles://basemap"},
        "terrain": {"type": "vector", "url": "mbtiles://contours"},
        "hillshade": {"type": "raster", "url": "mbtiles://hillshade"},
        "hillshade-detail": {"type": "raster", "url": "mbtiles://hillshade-detail"},
        "extras": {"type": "vector", "url": "mbtiles://extras"},
        "usdata": {"type": "vector", "url": "mbtiles://usdata"},
    },
    "sprite": "/sprites/usgs",
    "glyphs": "{fontstack}/{range}.pbf",
    "layers": layers,
}
ids = [l["id"] for l in layers]
assert len(ids) == len(set(ids)), [i for i in ids if ids.count(i) > 1]
with open("styles/topo-usgs.json", "w") as f:
    f.write(json.dumps(style, indent=2) + "\n")
groups = sorted({l["metadata"]["fieldmap:group"] for l in layers})
print(f"styles/topo-usgs.json: {len(layers)} layers in {len(groups)} groups: {', '.join(groups)}")

# ------------------------------------------------------------------ one style per print scale band
# The style above sizes lines and text by zoom, and the zoom of a given scale shifts with
# latitude (1:24,000 is about z13.25 at 40°N and z12.6 in Alaska). The print tool uses these
# variants instead: every zoom-driven size is fixed at its value for the band's scale at 40°N,
# so a 1:24,000 sheet has the same line weights everywhere. What is shown (minzoom, maxzoom,
# zoom filters) still follows the zoom.
import copy
import math

BANDS = {"12k": 12000, "24k": 24000, "50k": 50000, "100k": 100000}


def nominal_zoom(scale, lat=40.0):
    metres_per_css_px = scale * 0.0254 / 100
    return math.log2(40075016.686 / 512 * math.cos(math.radians(lat)) / metres_per_css_px)


def freeze(v, z):
    """Replace ["interpolate", type, ["zoom"], ...] and ["step", ["zoom"], ...] by their value at zoom z."""
    if not isinstance(v, list) or not v:
        return v
    if v[0] == "interpolate" and v[2] == ["zoom"]:
        kind, stops = v[1], v[3:]
        pairs = [(stops[i], freeze(stops[i + 1], z)) for i in range(0, len(stops), 2)]
        if z <= pairs[0][0]:
            return pairs[0][1]
        if z >= pairs[-1][0]:
            return pairs[-1][1]
        for (z0, a), (z1, b) in zip(pairs, pairs[1:]):
            if z0 <= z <= z1:
                base = kind[1] if kind[0] == "exponential" else 1
                t = (z - z0) / (z1 - z0) if base == 1 else (base ** (z - z0) - 1) / (base ** (z1 - z0) - 1)
                if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                    return round(a + (b - a) * t, 3)
                return ["+", ["*", a, round(1 - t, 4)], ["*", b, round(t, 4)]]
    if v[0] == "step" and v[1] == ["zoom"]:
        out = v[2]
        for i in range(3, len(v), 2):
            if z >= v[i]:
                out = v[i + 1]
        return freeze(out, z)
    return [freeze(x, z) for x in v]


for band, scale in BANDS.items():
    z = nominal_zoom(scale)
    variant = copy.deepcopy(style)
    variant["name"] = f"Topo USGS 1:{scale:,}"
    variant["metadata"]["fieldmap:print-scale"] = scale
    variant["metadata"]["fieldmap:frozen-zoom"] = round(z, 3)
    for layer in variant["layers"]:
        for key in ("paint", "layout"):
            if key in layer:
                layer[key] = {k: freeze(v, z) for k, v in layer[key].items()}
    with open(f"styles/topo-usgs-{band}.json", "w") as f:
        f.write(json.dumps(variant, indent=2) + "\n")
print(f"styles/topo-usgs-{{{','.join(BANDS)}}}.json: sizes fixed for each print scale")

# ------------------------------------------------------------------ night: styles/topo-usgs-dark.json
# The same map for use at night, as Topo USGS Dark: dark paper, light lines and text, the same
# hues. Every colour above is turned round by lightness (white paper goes dark, black lines go
# light), with the main colours chosen by hand. The symbols and patterns come from
# sprites/usgs-dark (make-usgs-sprite.py), made the same way. Route shields keep their colours.
import colorsys

NIGHT = {
    "#ffffff": "#1b1f26",          # paper, casings, halos
    "#000000": "#d6d3c8",          # roads, rail, text
    C["wood"]: "#2f4d28", C["water"]: "#213a52", C["ice"]: "#34404c",
    C["built"]: "#3a3330", C["industrial"]: "#36323f", C["commercial"]: "#3d342b", C["civic"]: "#3b3828",
    "#1a1a1a": "#a7a49a",          # buildings
    "#8c8c8c": "#6c6a64",          # large buildings, aeroways
    "#ececec": "#34373d", "#dcdcdc": "#3a3d43", "#cfcfcf": "#3f4247", "#3c3c3c": "#8e8c86",
}


def night(c):
    """A colour of the day style for the night style: lightness turned round, hue kept, a little less vivid."""
    if not (isinstance(c, str) and c.startswith("#") and len(c) == 7):
        return c
    if c in NIGHT:
        return NIGHT[c]
    r, g, b = (int(c[i:i + 2], 16) / 255 for i in (1, 3, 5))
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    l = 0.12 + (1 - l) * 0.76         # never pure black or white
    s *= 0.85
    return "#" + "".join(f"{round(v * 255):02x}" for v in colorsys.hls_to_rgb(h, l, s))


def night_all(v):
    if isinstance(v, list):
        return [night_all(x) for x in v]
    if isinstance(v, dict):
        return {k: night_all(x) for k, x in v.items()}
    return night(v)


dark = copy.deepcopy(style)
dark["name"] = "Topo USGS Dark"
dark["sprite"] = "/sprites/usgs-dark"
for layer in dark["layers"]:
    if layer["id"].startswith("shield-"):
        layer["paint"]["icon-opacity"] = 0.8     # the sprite's own white shields, less bright at night
        continue                       # their numbers stay white and black
    if "paint" in layer:
        layer["paint"] = {k: night_all(v) if "color" in k else v for k, v in layer["paint"].items()}
    if layer["id"].startswith("hillshade"):
        # Shadows darken the paper; the lit slopes lighten it only a little.
        layer["paint"].update({"raster-opacity": 0.45, "raster-brightness-min": 0.0, "raster-brightness-max": 0.45,
                               "raster-contrast": 0.3})
    if layer["id"] == "wood":
        layer["paint"]["fill-opacity"] = 0.55
    if layer["id"] == "building":
        layer["paint"]["fill-opacity"] = 0.7
with open("styles/topo-usgs-dark.json", "w") as f:
    f.write(json.dumps(dark, indent=2) + "\n")
print("styles/topo-usgs-dark.json: the same layers in night colours")

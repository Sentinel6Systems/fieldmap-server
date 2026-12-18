// Unit tests for where the map opens (src/startview.js): the address, the saved view, the built regions, the world.
// The places are made up. Run: npm test.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { chooseStart, fitFirstVisit, regionBox, parseAddress, parseSavedView, loadView, saveView, VIEW_KEY } from "../src/startview.js";

const SAVED = { lng: 31.5, lat: -12.25, zoom: 9.5 };
const REGIONS = [[10, 20, 12.5, 22], [11, 21, 14, 23]];
const WORLD = [-180, -85.05, 180, 85.05];

class Storage {
  constructor(items = {}) { this.items = { ...items }; }
  getItem(k) { return k in this.items ? this.items[k] : null; }
  setItem(k, v) { this.items[k] = String(v); }
}
const refusing = { getItem() { throw new Error("denied"); }, setItem() { throw new Error("denied"); } };

test("a place in the address wins over everything", () => {
  const start = chooseStart({ hash: "#12.5/45.25/-100.75", saved: SAVED, regions: REGIONS, base: [1, 2, 3, 4] });
  assert.deepEqual(start, { from: "address", center: [-100.75, 45.25], zoom: 12.5 });
});

test("without a place in the address, the view of this browser", () => {
  for (const hash of ["", "#", "#map", "#x/1/2", "#99/10/10", "#5/95/10", "#5/10/600"]) {
    assert.deepEqual(chooseStart({ hash, saved: SAVED, regions: REGIONS, base: [1, 2, 3, 4] }), { from: "saved", center: [31.5, -12.25], zoom: 9.5 }, hash);
  }
});

test("a saved view far from every region is still honored", () => {
  const far = { lng: -120, lat: 60, zoom: 4 };
  assert.deepEqual(chooseStart({ hash: "", saved: far, regions: REGIONS, base: WORLD }), { from: "saved", center: [-120, 60], zoom: 4 });
});

test("the first time: the regions that were built, not the world overview", () => {
  const start = chooseStart({ hash: "", saved: null, regions: REGIONS, base: WORLD });
  assert.deepEqual(start, { from: "regions", bounds: [[10, 20], [14, 23]] });
});

test("with no regions known, the base map's bounds, as before", () => {
  assert.deepEqual(chooseStart({ hash: "", regions: [], base: [-76, 38, -74, 40] }), { from: "basemap", bounds: [[-76, 38], [-74, 40]] });
  assert.deepEqual(chooseStart({ hash: "", regions: null, base: [-76, 38, -74, 40] }), { from: "basemap", bounds: [[-76, 38], [-74, 40]] });
});

test("an empty server, or only the world: the world, as before", () => {
  assert.deepEqual(chooseStart({ hash: "", saved: null, regions: [], base: WORLD }), { from: "world" });
  assert.deepEqual(chooseStart({ hash: "", saved: null }), { from: "world" });
  assert.deepEqual(chooseStart(), { from: "world" });
  assert.deepEqual(chooseStart({ hash: "", regions: [[1, 2]], base: [3, 3, 3, 3] }), { from: "world" }, "boxes that are not boxes");
});

test("regions that together span the world are the world", () => {
  assert.equal(regionBox([[-170, -50, -60, 60], [-50, -40, 40, 70], [50, -30, 175, 60]]), null);
  assert.deepEqual(chooseStart({ hash: "", regions: [[-170, -50, -60, 60], [-50, -40, 40, 70], [50, -30, 175, 60]], base: WORLD }), { from: "world" });
});

test("a region across the 180th meridian is one box, not the world", () => {
  assert.deepEqual(regionBox([[170, -10, -175, -5]]), [170, -10, 185, -5]);
  assert.deepEqual(regionBox([[170, -10, -175, -5], [-178, -20, -170, -12]]), [170, -20, 190, -5]);
  assert.deepEqual(regionBox([[-179, 1, -170, 2], [175, 3, 179, 4]]), [175, 1, 190, 4], "the shorter way round");
});

test("boxes that cannot be right are left out", () => {
  assert.deepEqual(regionBox([[10, 20, 12, 22], [NaN, 0, 1, 1], "x", [1, 2, 3], [0, 5, 1, 5], [0, -95, 1, 0], [200, 0, 1, 1], null]), [10, 20, 12, 22]);
  assert.equal(regionBox("not a list"), null);
  assert.equal(regionBox(undefined), null);
});

test("the address is read as before, and only when it is a place", () => {
  assert.deepEqual(parseAddress("#14/45.5/-100.25"), { lng: -100.25, lat: 45.5, zoom: 14 });
  assert.deepEqual(parseAddress("#3/0/190"), { lng: -170, lat: 0, zoom: 3 }, "east of 180 wraps");
  assert.equal(parseAddress(""), null);
  assert.equal(parseAddress(undefined), null);
  assert.equal(parseAddress("#14/45.5"), null);
});

test("a view that was kept comes back as it was", () => {
  const storage = new Storage();
  assert.equal(loadView(storage), null, "nothing yet");
  assert.equal(saveView(storage, { lng: 31.123456789, lat: -12.987654321, zoom: 9.456789 }), true);
  assert.ok(VIEW_KEY.startsWith("fieldmap.print."));
  assert.deepEqual(JSON.parse(storage.items[VIEW_KEY]), { lng: 31.12346, lat: -12.98765, zoom: 9.46 });
  assert.deepEqual(loadView(storage), { lng: 31.12346, lat: -12.98765, zoom: 9.46 });
  saveView(storage, { lng: 190, lat: 1, zoom: 2 });
  assert.equal(loadView(storage).lng, -170, "kept inside -180 to 180");
});

test("a garbled saved view is ignored and the next choice is taken", () => {
  for (const text of [null, "", "not json", "[]", "null", "5", '"x"', "{}", '{"lng":1,"lat":2}', '{"lng":"1","lat":2,"zoom":3}',
    '{"lng":1,"lat":95,"zoom":3}', '{"lng":1,"lat":2,"zoom":-1}', '{"lng":1,"lat":2,"zoom":40}', '{"lng":1e9,"lat":2,"zoom":3}', '{"lng":null,"lat":2,"zoom":3}']) {
    assert.equal(parseSavedView(text), null, String(text));
    const storage = new Storage({ [VIEW_KEY]: text });
    assert.equal(loadView(storage), null, String(text));
    assert.equal(chooseStart({ hash: "", saved: loadView(storage), regions: REGIONS }).from, "regions", String(text));
  }
});

test("a browser that refuses storage breaks nothing", () => {
  assert.equal(loadView(refusing), null);
  assert.equal(saveView(refusing, SAVED), false);
  assert.equal(loadView(undefined), null);
  assert.equal(saveView(new Storage(), { lng: NaN, lat: 0, zoom: 1 }), false);
  assert.equal(saveView(new Storage(), null), false);
  const full = new Storage();
  full.setItem = () => { throw new DOMException("quota", "QuotaExceededError"); };
  assert.equal(saveView(full, SAVED), false);
});

test("without built regions, the area of the regional layers' files comes before the base map", () => {
  const areas = [[10, 20, 12.5, 22], [11, 21, 14, 23]];
  assert.deepEqual(chooseStart({ hash: "", regions: [], areas, base: [-76, 38, -74, 40] }), { from: "areas", bounds: [[10, 20], [14, 23]] });
  assert.deepEqual(chooseStart({ hash: "", regions: undefined, areas, base: WORLD }), { from: "areas", bounds: [[10, 20], [14, 23]] });
  assert.equal(chooseStart({ hash: "", regions: REGIONS, areas: [[50, 50, 60, 60]] }).from, "regions", "the built regions first");
  assert.equal(chooseStart({ hash: "", saved: SAVED, areas }).from, "saved");
  assert.deepEqual(chooseStart({ hash: "", areas: [[-170, -50, 170, 60]], base: [-76, 38, -74, 40] }).from, "basemap", "layers that span the world say nothing");
  assert.deepEqual(chooseStart({ hash: "", areas: [], base: WORLD }), { from: "world" });
});

// ---- the first visit as the page runs it ----

const MAPDATA = { layers: [], regions: REGIONS, areas: [[1, 2, 3, 4]] };
const run = (start, { base = { bounds: WORLD }, built = MAPDATA } = {}) => {
  const calls = { base: 0, built: 0, fits: [], places: [] };
  const answer = (v, k) => () => { calls[k]++; if (v instanceof Error) throw v; return v; };
  return fitFirstVisit({ start, loadBase: answer(base, "base"), loadBuilt: answer(built, "built"), place: (c) => { calls.places.push(c); if (c.bounds) calls.fits.push(c.bounds); } }).then((data) => ({ data, calls }));
};

test("a first visit on a server with the World Overview fits the built regions, not the world", async () => {
  const start = chooseStart({ hash: "", saved: null });            // nothing known yet: the world
  assert.equal(start.from, "world");
  const { data, calls } = await run(start);
  assert.deepEqual(calls.fits, [[[10, 20], [14, 23]]]);
  assert.deepEqual(data, { bounds: WORLD }, "the base map's file is handed back (the placeholder notice reads it)");
});

test("the map has written its own place (#2/0/0) into the address by then: that is not a place somebody asked for", () => {
  // What the page used to do, and why it never fitted: the second look at the address found the map's own.
  assert.equal(chooseStart({ hash: "#2/0/0", saved: null, regions: REGIONS, base: WORLD }).from, "address");
  const main = readFileSync(new URL("../src/main.js", import.meta.url), "utf8");
  assert.equal([...main.matchAll(/chooseStart\(/g)].length, 1, "the page asks once, before the map exists");
  assert.match(main, /chooseStart\(\{ hash: location\.hash, saved: loadView\(localStorage\) \}\)/);
  assert.match(main, /fitFirstVisit\(\{\s*start,/);
  assert.match(main, /map\.jumpTo\(\{ center: c\.center, zoom: c\.zoom \}\)/);
  assert.ok(!/fitFirstVisit[^;]*location\.hash/s.test(main.slice(main.indexOf("fitFirstVisit({"))), "and not again with the address");
});

test("the first visit falls back by what the server answers", async () => {
  assert.deepEqual((await run({ from: "world" }, { built: { regions: [], areas: [[1, 2, 3, 4]] } })).calls.fits, [[[1, 2], [3, 4]]]);
  assert.deepEqual((await run({ from: "world" }, { built: { layers: [] }, base: { bounds: [-76, 38, -74, 40] } })).calls.fits, [[[-76, 38], [-74, 40]]]);
  assert.deepEqual((await run({ from: "world" }, { built: null })).calls.fits, [], "no Map Builder: the world, as before");
  assert.deepEqual((await run({ from: "world" }, { built: new Error("404"), base: new Error("down") })).calls.fits, [], "nothing answers: the map stays where it is");
  assert.deepEqual((await run({ from: "world" }, { built: { regions: "x", areas: 5 } })).calls.fits, []);
});

test("an address or a saved view is not moved, and the server's list of maps is not even asked for", async () => {
  for (const start of [{ from: "address", center: [1, 2], zoom: 3 }, { from: "saved", center: [1, 2], zoom: 3 }]) {
    const { calls } = await run(start);
    assert.deepEqual([calls.built, calls.fits], [0, []], start.from);
  }
});

test("the address the page asks for is the one nginx hands to the Map Builder, which answers it", () => {
  const read = (p) => readFileSync(new URL(`../../${p}`, import.meta.url), "utf8");
  assert.match(read("print/src/main.js"), /fetch\("\/mapadmin\/api\/mapdata"/);
  assert.match(read("web/nginx.conf"), /location \/mapadmin\/ \{[\s\S]*?proxy_pass http:\/\/unix:\/run\/fieldmap-admin\/admin\.sock:\/;/s);
  assert.match(read("tools/admin-server.py"), /url\.path == "\/api\/mapdata"/);
  assert.match(read("tools/admin-server.py"), /"regions": built_regions\(\), "areas": layer_areas\(\),\s*"first": first_visit\(\)/);
});

test("the owner's First Visit View comes after the address and this browser's view, and before everything the server built", () => {
  const first = { lng: -100.75, lat: 45.25, zoom: 10.5 };
  const everything = { regions: REGIONS, areas: [[1, 2, 3, 4]], base: [-76, 38, -74, 40] };
  assert.deepEqual(chooseStart({ hash: "", saved: null, first, ...everything }), { from: "first-visit", center: [-100.75, 45.25], zoom: 10.5 });
  assert.equal(chooseStart({ hash: "#5/1/2", saved: SAVED, first, ...everything }).from, "address");
  assert.equal(chooseStart({ hash: "", saved: SAVED, first, ...everything }).from, "saved");
  for (const bad of [null, undefined, {}, { lng: 1, lat: 2 }, { lng: "1", lat: 2, zoom: 3 }, { lng: 1, lat: 95, zoom: 3 }, { lng: 181, lat: 2, zoom: 3 }, { lng: 1, lat: 2, zoom: 30 }, "x"]) {
    assert.equal(chooseStart({ hash: "", saved: null, first: bad, ...everything }).from, "regions", JSON.stringify(bad));
  }
  const order = ["address", "saved", "first-visit", "regions", "areas", "basemap", "world"];
  const picks = [
    [{ hash: "#5/1/2", saved: SAVED, first, ...everything }, 0], [{ hash: "", saved: SAVED, first, ...everything }, 1],
    [{ hash: "", first, ...everything }, 2], [{ hash: "", ...everything }, 3], [{ hash: "", areas: everything.areas, base: everything.base }, 4],
    [{ hash: "", base: everything.base }, 5], [{ hash: "" }, 6]];
  assert.deepEqual(picks.map(([input]) => chooseStart(input).from), picks.map(([, i]) => order[i]));
});

test("a first visit with a First Visit View set jumps there, whatever else is known", async () => {
  const { calls } = await run({ from: "world" }, { built: { ...MAPDATA, first: { lng: -100.75, lat: 45.25, zoom: 10.5 } } });
  assert.deepEqual(calls.places, [{ from: "first-visit", center: [-100.75, 45.25], zoom: 10.5 }]);
  assert.deepEqual(calls.fits, []);
});

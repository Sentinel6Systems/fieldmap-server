// Unit tests for where the map opens (src/startview.js): the address, the saved view, the built regions, the world.
// The places are made up. Run: npm test.
import { test } from "node:test";
import assert from "node:assert/strict";
import { chooseStart, regionBox, parseAddress, parseSavedView, loadView, saveView, VIEW_KEY } from "../src/startview.js";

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

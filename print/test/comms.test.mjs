// What the header and the map page say about Comms (messages with the devices on this server). They need a
// browser to run, so these read the source: the label, the address, and that the older address still lands in Comms.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");
const nav = read("../ui/nav.js"), main = read("src/main.js"), page = read("public/index.html"), css = read("public/style.css");

test("the header says Comms, in its long and its short form", () => {
  assert.match(nav, /\["comms", "Comms", "Comms"\]/);
  assert.doesNotMatch(nav, /\["messages", "Messages"/);
});

test("Comms is at ?comms, and the older ?messages still opens it", () => {
  assert.match(nav, /own \+ "\?comms"/);
  assert.match(nav, /asked\.has\("comms"\) \|\| asked\.has\("messages"\)/);
  assert.match(main, /qs\.has\("comms"\) \|\| qs\.has\("messages"\) \? "comms" : "map"/);
  assert.match(main, /name === "comms" \? "\?comms" : ""/);
});

test("the Unavailable tag keeps its meaning: the sharing switch is what turns Comms off", () => {
  assert.match(nav, /share\.enabled === false\) found\.comms = "off"/);
  assert.match(nav, /found\.comms === "off" && here !== "comms"/);
  assert.match(nav, /Comms is disabled on this server\. Enable Location Sharing and Messages in Admin > Services\./);
});

test("the page's view, title and unread count follow the name", () => {
  assert.match(main, /view === "comms" \? "Comms" : "Map"/);
  assert.match(main, /a\[data-page="comms"\]/);
  assert.match(css, /\.view-comms #panel/);
  assert.match(page, /<h1>Comms<\/h1>/);
  assert.match(page, /<h2 class="comms-part">Messages<\/h2>/);
  for (const old of ['data-page="messages"', 'view-messages', 'showView("messages")']) {
    assert.ok(!main.includes(old) && !css.includes(old), old);
  }
});

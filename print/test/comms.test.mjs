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
  assert.match(page, /<h2 id="messages-title" class="comms-part">Messages<\/h2>/);
  for (const old of ['data-page="messages"', 'view-messages', 'showView("messages")']) {
    assert.ok(!main.includes(old) && !css.includes(old), old);
  }
});

test("Push-to-Talk is a part of Comms that is hidden until the server has it on, and says that it listens only", () => {
  assert.match(page, /<section id="ptt" class="fm-card comms-card ptt" aria-labelledby="ptt-title" hidden>/);
  assert.match(page, /<h2 id="ptt-title" class="comms-part">Push-to-Talk<\/h2>/);
  assert.match(page, /This page listens only\. Talking is done from the app\./);
  assert.match(page, /shows in the app's list of connected people/);
  assert.match(main, /initPtt\(\{ \$, uid: browserUid\(\)/);
  assert.match(main, /ptt\.show\(name === "comms"\)/);
  assert.match(main, /ptt\.suppress\(!!openConversation \|\| picking\)/);
  assert.match(main, /ptt\.renamed\(\)/);
  assert.doesNotMatch(page, /Hold to Talk|id="ptt-talk"/);
});

test("the voice code only listens: its one message is the hello, and it has no microphone", () => {
  const voice = read("src/voice.js"), ptt = read("src/ptt.js"), codec = read("src/codec2.js");
  // Everything the page sends goes through send(): once, with the hello.
  assert.equal([...voice.matchAll(/\.send\(/g)].length, 1);
  assert.match(voice, /socket\.send\(JSON\.stringify\(hello\(uid, name\)\)\)/);
  for (const [name, text] of [["voice.js", voice], ["ptt.js", ptt], ["codec2.js", codec]]) {
    assert.doesNotMatch(text, /getUserMedia|MediaRecorder|AudioWorklet|createMediaStreamSource|codec2_encode\(|"talk"|"release"/, name);
  }
  // The addresses are the ones the app uses, on the page's own host: no other host, no other port.
  assert.doesNotMatch(voice + ptt, /(?:https?|wss?):\/\/[^$`"' ]/);
  const paths = [...(voice + ptt).matchAll(/["'`](\/[a-z][^"'`]*)["'`]/g)].map((m) => m[1]).filter((p) => p.includes("mapvoice"));
  assert.deepEqual([...new Set(paths)], ["/mapvoice/"]);
  assert.match(voice, /\$\{loc\.host\}\$\{BASE\}talk/);
});

test("Comms has two cards, Messages and Push-to-Talk, apart from each other, under the name they share", () => {
  const comms = page.slice(page.indexOf('<main id="messages-page"'), page.indexOf("</main>"));
  const cards = [...comms.matchAll(/<section id="([a-z-]+)" class="fm-card comms-card[^"]*"[^>]*>/g)].map((m) => m[1]);
  assert.deepEqual(cards, ["messages-card", "ptt"]);
  const at = (needle) => comms.indexOf(needle);
  // The name and My Location come first and belong to neither card; each card has its own heading (h2, Title Case).
  assert.ok(at('id="display-name"') < at('id="messages-card"') && at('id="my-location"') < at('id="messages-card"'));
  assert.ok(at('id="messages-card"') < at('id="ptt"'));
  assert.match(comms, /<section id="messages-card"[^>]*>\s*<h2 id="messages-title" class="comms-part">Messages<\/h2>/);
  const messages = comms.slice(at('id="messages-card"'), at('id="ptt"')), ptt = comms.slice(at('id="ptt"'));
  for (const id of ["conversations", "new-message", "pick-list", "conversation-list", "message-text", "message-send"]) assert.ok(messages.includes(`id="${id}"`), id);
  for (const id of ["display-name", "ptt-listen", "ptt-strip"]) assert.ok(!messages.includes(`id="${id}"`), id);
  // Push-to-Talk: the strip, then the button, then the line that this page listens only; Recordings is a part of the card.
  const order = ['id="ptt-strip"', 'id="ptt-listen"', "This page listens only.", 'id="ptt-note"', "<h3>Recordings</h3>", 'id="ptt-clips"'].map((n) => ptt.indexOf(n));
  assert.ok(order.every((n, i) => n > 0 && (i === 0 || n > order[i - 1])), String(order));
  assert.doesNotMatch(comms, /comms-part">Recordings/);
});

test("the Push-to-Talk card really is hidden while voice is off, and the cards are laid out for a phone", () => {
  // A class that sets display would otherwise win over the hidden attribute.
  assert.match(css, /\.comms-card\[hidden\] \{ display: none; \}/);
  assert.match(css, /\.comms-card \{[^}]*display: flex;[^}]*min-width: 0;/);
  assert.match(css, /\.messages-page > section \{[^}]*padding: 16px 16px 24px;/);
  assert.match(css, /#ptt-listen \{ align-self: flex-start; \}/, "a normal button, not a bar across the card");
  assert.match(css, /\.messages-page \.comms-card > h2\.comms-part \{[^}]*font: 600 20px/);
  assert.match(read("src/ptt.js"), /\$\("ptt"\)\.hidden = !available \|\| suppressed;/);
});

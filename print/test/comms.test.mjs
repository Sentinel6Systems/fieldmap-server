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

test("Push-to-Talk is a part of Comms that is hidden until the server has it on, and says that it listens only", () => {
  assert.match(page, /<div id="ptt" class="ptt" hidden>/);
  assert.match(page, /<h2 class="comms-part">Push-to-Talk<\/h2>/);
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

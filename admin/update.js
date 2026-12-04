// Software Update page. Plain JavaScript, no build step; the server is tools/admin-server.py
// (GET and POST api/update) and tools/updater.py. The page asks the server to start an update with
// one press and then only watches: nothing it sends is read as a command.
"use strict";

const $ = id => document.getElementById(id);
const el = (tag, props = {}, ...kids) => {
  const n = Object.assign(document.createElement(tag), props);
  n.append(...kids);
  return n;
};

async function api(path, body) {
  const r = await fetch(path, body === undefined ? { cache: "no-store" } : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await r.json().catch(() => ({}));
  if (r.status === 401) { showLogin(); throw new Error("pin"); }
  if (!r.ok) throw new Error(data.error || "The server did not respond.");
  return data;
}

function showLogin() {
  $("login").hidden = false;
  $("update").hidden = true;
  $("pin").focus();
}

$("login-form").addEventListener("submit", async e => {
  e.preventDefault();
  $("login-error").textContent = "";
  try {
    await api("api/login", { pin: $("pin").value });
    $("login").hidden = true;
    start();
  } catch (err) {
    if (err.message !== "pin") $("login-error").textContent = err.message;
  }
});

const day = iso => (iso ? new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" }) : "");
const ago = t => {
  const m = Math.round((Date.now() / 1000 - t) / 60);
  return m < 2 ? "just now" : m < 90 ? `${m} minutes ago` : m < 2880 ? `${Math.round(m / 60)} hours ago` : `${Math.round(m / 1440)} days ago`;
};
const when = t => new Date(t * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

let last = null, pressed = false, lost = 0, timer = 0, override = null, shownKey = "";

function fact(name, ...value) {
  return [el("dt", { textContent: name }), el("dd", {}, ...value)];
}

// The result area. One place says how it went: tone working, ok or failed, each with its own icon,
// colour and words (the heading), a sentence of what happened and what to do next, and the log, folded
// unless it failed. The server (tools/updater.py describe) says what the heading and sentence are.
const MARKS = { working: "", ok: "✓", failed: "✕" };
function showResult(r) {
  const card = $("result");
  card.hidden = !r;
  if (!r) { shownKey = ""; return; }
  const key = JSON.stringify([r.tone, r.heading, r.sentence]);
  const box = $("result-box");
  if (key !== shownKey) {
    shownKey = key;
    box.className = `result ${r.tone}`;
    // A failure is announced at once; the rest politely.
    box.setAttribute("role", r.tone === "failed" ? "alert" : "status");
    box.setAttribute("aria-live", r.tone === "failed" ? "assertive" : "polite");
    box.setAttribute("aria-busy", r.tone === "working" ? "true" : "false");
    $("result-mark").textContent = MARKS[r.tone] || "";
    $("result-heading").textContent = r.heading;
    $("result-sentence").textContent = r.sentence;
    $("log-box").open = !!r.log_open;          // not again at each poll: a person may open or close it
  }
}

function draw(s) {
  last = s;
  lost = 0;
  $("update").hidden = false;
  const v = s.version;
  $("version").replaceChildren(...(v ? [
    ...fact("Version", el("b", { textContent: v.short }), ` · ${day(v.date)}`),
    ...fact("Latest Change", v.subject || "–"),
    ...fact("Branch", s.branch || v.branch || "–"),
  ] : fact("Version", "Unknown")));

  const behind = s.behind;
  $("origin").textContent = !v ? "" : s.problem ? ""
    : behind > 0 ? `${plural(behind, "new change", "new changes")} on origin${s.checked ? ` (checked ${ago(s.checked)})` : ""}.`
    : s.checked ? `Up to date when last checked, ${ago(s.checked)}. Update Now asks origin again.` : "Update Now asks origin whether there is anything new.";

  $("by-hand").hidden = s.installed;
  $("by-hand-command").textContent = s.by_hand;
  const go = $("go");
  go.disabled = !s.can_start || pressed;
  go.textContent = s.busy || pressed ? "Updating…" : "Update Now";
  $("what").textContent = s.installed
    ? "Update Now gets the newest software from origin, installs it and restarts the services. It never discards changes made on this server, and it stops if there are any. It cannot run while a map build is running."
    : "";

  if (s.busy) override = null;
  let r = s.result;
  if (pressed && !s.busy && !override) r = { tone: "working", heading: "Starting Update", sentence: "Waiting for the server to start the update.", log_open: false };
  else if (override && !s.busy) r = override;
  showResult(r);
  const lines = s.log || [];
  $("log-box").hidden = !r || !lines.length;
  const log = $("log");
  const text = lines.join("\n");
  if (log.textContent !== text) {
    log.textContent = text;
    log.scrollTop = log.scrollHeight;
  }
}

async function poll() {
  clearTimeout(timer);
  let again = 30000;
  try {
    const s = await api("api/update");
    if (pressed && (s.busy || s.state !== "idle")) pressed = false;
    draw(s);
    if (s.busy || pressed) again = 2000;
  } catch (err) {
    if (err.message === "pin") return;
    // The page is served by a service that the installer restarts: carry on until it answers.
    lost++;
    again = 3000;
    if (last && (last.busy || pressed)) {
      showResult({ tone: "working", heading: "Update Running", sentence: "The server is restarting its services. Waiting for it to come back…", log_open: false });
    } else if (lost > 2) {
      showResult({ tone: "failed", heading: "No Answer From Server", sentence: "The server does not answer. Check that it is on and that the Map Builder service is running, then reload this page.", log_open: false });
    }
  }
  timer = setTimeout(poll, again);
}

$("go").onclick = async () => {
  override = null;
  $("go").disabled = true;
  pressed = true;
  try {
    await api("api/update", {});
  } catch (err) {
    pressed = false;
    override = { tone: "failed", heading: "Update Not Possible", sentence: err.message, log_open: false };
  }
  poll();
};

function start() { poll(); }
start();

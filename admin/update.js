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

let last = null, pressed = false, lost = 0, timer = 0;

function fact(name, ...value) {
  return [el("dt", { textContent: name }), el("dd", {}, ...value)];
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

  $("blocked").textContent = s.busy ? "" : (s.blocked || "");
  $("by-hand").hidden = s.installed;
  $("by-hand-command").textContent = s.by_hand;
  const go = $("go");
  go.disabled = !s.can_start || pressed;
  go.textContent = s.busy || pressed ? "Updating…" : "Update Now";
  $("what").textContent = s.installed
    ? "Update Now gets the newest software from origin, installs it and restarts the services. It never discards changes made on this server, and it stops if there are any. It cannot run while a map build is running."
    : "";

  const panel = $("progress");
  const show = s.busy || pressed || s.state === "done" || s.state === "current" || s.state === "failed";
  panel.hidden = !show;
  if (!show) return;
  const working = s.busy || pressed;
  $("progress-title").textContent = working ? "Updating…" : s.state === "done" ? "Updated" : s.state === "current" ? "Up to Date" : "Update Failed";
  const lines = [];
  if (working) lines.push(s.state === "requested" || (pressed && !s.busy) ? "Starting…" : s.step || "Working…");
  else {
    if (s.message) lines.push(s.message);
    if (s.state === "done" && v) lines.push(`Now on version ${v.short} (${day(v.date)}).`);
    if (s.finished) lines.push(`Finished ${when(s.finished)}.`);
  }
  $("progress-text").textContent = lines.join(" ");
  $("progress-note").hidden = !working;
  const log = $("log");
  const text = (s.log || []).join("\n");
  if (log.textContent !== text) {
    log.textContent = text;
    log.scrollTop = log.scrollHeight;
  }
  if (s.state === "failed") $("log-box").open = true;
}

async function poll() {
  clearTimeout(timer);
  let again = 30000;
  try {
    const s = await api("api/update");
    if (pressed && (s.busy || s.state !== "idle") && s.state !== "requested") pressed = false;
    if (pressed && !s.busy && s.state === "failed") pressed = false;
    draw(s);
    if (s.busy || pressed) again = 2000;
  } catch (err) {
    if (err.message === "pin") return;
    // The page is served by a service that the installer restarts: carry on until it answers.
    lost++;
    again = 3000;
    if (last && (last.busy || pressed)) {
      $("progress").hidden = false;
      $("progress-title").textContent = "Updating…";
      $("progress-text").textContent = "The server is restarting its services. Waiting for it to come back…";
    } else if (lost > 2) {
      $("blocked").textContent = "The server does not answer. Check that the Map Builder service is running on the server.";
    }
  }
  timer = setTimeout(poll, again);
}

$("go").onclick = async () => {
  $("blocked").textContent = "";
  $("go").disabled = true;
  pressed = true;
  try {
    await api("api/update", {});
  } catch (err) {
    pressed = false;
    $("blocked").textContent = err.message;
  }
  poll();
};

function start() { poll(); }
start();

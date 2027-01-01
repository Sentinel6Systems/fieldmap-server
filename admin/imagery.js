// Map builder page: the Aerial Imagery section. Plain JavaScript, no build step; loaded after app.js and
// uses its helpers ($, el, api, showLogin, gb, ago, mercY, mapBase, poll). The server is tools/admin-server.py
// (its routes under api/imagery).
"use strict";

let imagery = null;                 // the last answer of GET api/imagery
let imageryAsk = null;              // the request for it that is on its way
let imageryDrawn = "";              // what the two lists were last drawn from
let imageryEdit = null;             // {id, field: "name" | "date", value, focus}: the cell of the table that is being changed
let imageryUp = null;               // the upload that runs from this page: {file, name, size, sent, done, token, label, date, stop, stopped}
let imageryPicked = null;           // the file selected with Import Orthophoto, before the upload starts
let imageryDismissed = sessionStorage.getItem("imagery-dismissed");   // the finished job the user has closed
let imageryWasRunning = false;
let imageryLogAt = 0, imageryLogFor = null;
const imageryDrafts = new Map();    // file -> {name, date}: what was typed for a file that waits for its import

// ---------- small helpers ----------

const pause = ms => new Promise(done => setTimeout(done, ms));
const MB = 1024 * 1024;
// Sizes in bytes. An orthophoto's tiles are often a few MB, which gb() of app.js shows as "under 50 MB".
const bytesText = b => b >= 1024 * MB ? gb(b / 1024 / MB) : b >= 10 * MB ? `${Math.round(b / MB)} MB` : b >= MB / 10 ? `${(b / MB).toFixed(1)} MB` : "under 0.1 MB";
const digits = v => v >= 100 ? `${Math.round(v)}` : v >= 10 ? v.toFixed(1) : v >= 1 ? v.toFixed(2) : v.toFixed(3);
// Metric first, then the US unit in parentheses, as for the very high resolution area.
const areaText = m2 => { const acres = m2 / 4046.86; return `${digits(m2 / 1e6)} km² (${acres >= 10 ? Math.round(acres) : acres.toFixed(1)} acres)`; };
// A flight date is a day with no time: noon keeps it on that day in every time zone.
const flightDay = iso => { const d = new Date(`${iso}T12:00:00`); return isNaN(d) ? String(iso || "") : d.toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" }); };
// The name an orthophoto gets when the person types none: the file name, as words.
const nameFromFile = file => file.replace(/\.tiff?$/i, "").replace(/_/g, " ").replace(/^[-.\s]+/, "").trim().slice(0, 80);
// The buttons that start something: they wait while a build, an update or another imagery change runs (imageryGuard).
const guarded = button => { button.dataset.guard = "1"; return button; };

// A file name the server takes (ORTHOPHOTO in tools/admin-server.py): letters, digits, "-", "_" and ".".
function imageryFileName(name) {
  const base = name.replace(/\.tiff?$/i, "").normalize("NFKD").replace(/[\u0300-\u036f]/g, "").replace(/\s+/g, "_")
    .replace(/[^A-Za-z0-9_.-]/g, "-").replace(/^[^A-Za-z0-9_]+/, "").slice(0, 90);
  return (base || "orthophoto") + (/\.tiff$/i.test(name) ? ".tiff" : ".tif");
}

// Show on Map: the map in the Aerial style, at the orthophoto. The size of the map's window is not known
// here, so 800 × 600 is assumed; the map counts its zoom in tiles of 512 pixels.
function aerialLink(bounds) {
  if (!Array.isArray(bounds) || bounds.length !== 4 || !bounds.every(Number.isFinite)) return null;
  const [w, s, e, n] = bounds;
  const zoom = Math.log2(360 / 512 * Math.min(800 / Math.max(e - w, 1e-6), 600 / Math.max(mercY(s) - mercY(n), 1e-6)));
  return `${mapBase()}/map/?style=aerial#${Math.max(10, Math.min(19, Math.floor(zoom)))}/${((s + n) / 2).toFixed(5)}/${((w + e) / 2).toFixed(5)}`;
}

function imageryError(err, where = "imagery-error") {
  if (err.message !== "pin") $(where).textContent = err.message;
}

// ---------- the section ----------

// One request at a time. fresh: the caller has just changed something on the server. An answer that is
// on its way may be older than the change, so the caller waits for it and then asks again.
async function loadImagery(fresh = false) {
  if (imageryAsk) {
    await imageryAsk;
    if (!fresh) return;
    if (imageryAsk) return imageryAsk;      // asked again meanwhile, after the change: that answer will do
  }
  imageryAsk = askImagery();
  return imageryAsk;
}

async function askImagery() {
  try {
    imagery = await api("api/imagery");
    $("imagery-load-error").textContent = "";
  } catch (err) {
    // Nothing to show yet: say why (later, the last answer stays on the page, as for the rest of the page).
    if (err.message !== "pin" && !imagery) $("imagery-load-error").textContent = err.message === "not found"
      ? "Aerial Imagery is not available: the Map Builder service on the server is older than this page. Restart the service on the server, then reload this page."
      : err.message;
    return;
  } finally {
    imageryAsk = null;
  }
  drawImagery();
}

function drawImagery() {
  $("imagery-body").hidden = false;
  drawImageryJob();
  drawImageryLists();
  drawImageryTotal();
  imageryGuard();
}

// The buttons wait while something else runs; the server says what (and refuses at the press too).
function imageryGuard() {
  const why = imagery.busy || "", running = !!imagery.job && imagery.job.state === "running";
  for (const b of $("imagery").querySelectorAll("[data-guard]")) b.disabled = !!why;
  $("imagery-pick").disabled = !!why || !!imageryUp;
  $("imagery-new-start").disabled = !!why;
  // An imagery job of its own is shown above, with its progress: no second sentence for it.
  $("imagery-why").hidden = !why || running;
  $("imagery-why").textContent = why ? `${why} You can change the aerial imagery when it has finished.` : "";
  $("imagery-repair").hidden = imagery.in_step || !!why;
}

// ---------- the running or last imagery job ----------

const IMAGERY_NOW = { import: "Importing Orthophoto…", remove: "Removing Orthophoto…", date: "Changing Flight Date…", rebuild: "Rebuilding Imagery Layer…" };
const IMAGERY_WORK = { import: "Import", remove: "Removal", date: "Flight Date Change", rebuild: "Rebuild" };
const IMAGERY_END = { done: "Complete", failed: "Failed", cancelled: "Canceled" };

function drawImageryJob() {
  const job = imagery.job, running = !!job && job.state === "running";
  const show = !!job && (running || String(job.started) !== imageryDismissed);
  if (imageryWasRunning !== running) poll();       // free storage, and the build buttons of step 4
  imageryWasRunning = running;
  $("imagery-job").hidden = !show;
  if (!show) return;
  $("imagery-job").classList.toggle("warn", job.state === "failed");
  $("imagery-job-title").textContent = running ? IMAGERY_NOW[job.action] || "Working…"
    : `${IMAGERY_WORK[job.action] || "Change"} ${IMAGERY_END[job.state] || ""}`;
  const p = job.progress || {};
  const text = !running ? job.message || ""
    : job.action !== "import" ? "The server changes the imagery layer. This can take a few minutes."
    : p.step === 1 ? "Step 1/2: the server writes the tiles" + (p.total ? ` (${p.done} of ${p.total} blocks, ${Math.floor(100 * p.done / p.total)}%).` : ".")
    : p.step === 2 ? "Step 2/2: the server adds the tiles to the imagery layer."
    : "The server prepares the import. The first import can take several minutes.";
  $("imagery-job-text").replaceChildren(...(job.label ? [el("b", { textContent: job.label }), ": "] : []), text);
  $("imagery-job-note").textContent = running
    ? `Started ${ago(job.started)}. You can close this page; the work continues. The map shows the change when it is complete.`
    : job.finished ? `Finished ${ago(job.finished)}.` : "";
  $("imagery-cancel").hidden = !running;
  $("imagery-cancel").textContent = job.action === "import" ? "Cancel Import" : "Cancel";
  $("imagery-close").hidden = running;
  if (job.state === "failed") $("imagery-details").open = true;
  // A new job: show its last 200 kB, where a failure is explained, not its beginning.
  if (imageryLogFor !== job.started) {
    imageryLogFor = job.started;
    imageryLogAt = Math.max(0, job.log_size - 200000);
    $("imagery-log").textContent = imageryLogAt ? "… (earlier lines omitted)\n" : "";
  }
  if ($("imagery-details").open && job.log_size > imageryLogAt) readImageryLog();
}

// As readLog of app.js, for the imagery job's own log.
async function readImageryLog() {
  const pre = $("imagery-log"), bottom = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 30;
  const part = await api(`api/imagery/log?from=${imageryLogAt}`).catch(() => null);
  if (!part || part.from !== imageryLogAt) return;
  imageryLogAt = part.next;
  pre.textContent = (pre.textContent + part.text.replace(/\x1b\[[0-9;]*m/g, "")).split("\n").map(l => l.split("\r").pop()).join("\n").slice(-300000);
  if (bottom) pre.scrollTop = pre.scrollHeight;
}
$("imagery-details").addEventListener("toggle", () => { if ($("imagery-details").open && imagery && imagery.job) readImageryLog(); });

$("imagery-cancel").onclick = async () => {
  const importing = imagery.job && imagery.job.action === "import";
  if (!confirm(importing ? "Cancel the import? The file stays on the server, under Ready to Import."
    : "Cancel this change? The list then shows what the imagery layer holds.")) return;
  await api("api/imagery/cancel", {}).catch(() => {});
  loadImagery(true);
};
$("imagery-close").onclick = () => {
  imageryDismissed = String(imagery.job.started); sessionStorage.setItem("imagery-dismissed", imageryDismissed);
  drawImageryJob();
};

// Starts an imagery job (import, remove, date, rebuild) and shows it. True when it started.
async function imageryJob(what, body, where) {
  $("imagery-error").textContent = $("imagery-list-error").textContent = "";
  try {
    await api(`api/imagery/${what}`, body);
  } catch (err) {
    imageryError(err, where);
    return false;
  }
  imageryDismissed = null; sessionStorage.removeItem("imagery-dismissed");
  await loadImagery(true);
  $("imagery").scrollIntoView({ behavior: "smooth" });
  return true;
}

// ---------- Import Orthophoto: select a file, name it, upload it in parts, then import it ----------

$("imagery-pick").onclick = () => $("imagery-file").click();
$("imagery-file").onchange = () => {
  const file = $("imagery-file").files[0];
  $("imagery-file").value = "";               // the same file can be selected again, to continue its upload
  if (!file) return;
  const refuse = text => { $("imagery-error").textContent = text; };
  refuse("");
  $("imagery-new").hidden = true;
  if (!/\.tiff?$/i.test(file.name)) return refuse("Select a GeoTIFF file. Its name ends in .tif or .tiff.");
  if (!file.size) return refuse("This file is empty.");
  if (file.size > imagery.max_upload_gb * 1024 * MB)
    return refuse(`This file is larger than ${imagery.max_upload_gb} GB, the largest upload. Copy it to the server's import folder, data/imagery/incoming.`);
  const name = imageryFileName(file.name);
  imageryPicked = { file, name };
  $("imagery-new-file").replaceChildren("File: ", el("b", { textContent: file.name }), ` (${bytesText(file.size)}).`,
    name !== file.name ? ` The server keeps it as ${name}.` : "");
  $("imagery-new-name").value = nameFromFile(file.name);
  $("imagery-new-date").value = "";
  $("imagery-new").hidden = false;
  $("imagery-new-name").focus();
};
$("imagery-new-cancel").onclick = () => { imageryPicked = null; $("imagery-new").hidden = true; };
$("imagery-new-name").onkeydown = e => { if (e.key === "Enter") $("imagery-new-start").click(); };

function drawImageryUpload() {
  const u = imageryUp;
  $("imagery-upload").hidden = !u;
  $("imagery-pick").disabled = !!u || !!(imagery && imagery.busy);
  if (!u) return;
  const share = u.sent / u.size;
  $("imagery-meter-done").style.width = `${Math.min(100, share * 100)}%`;
  $("imagery-meter").setAttribute("aria-label", `${Math.floor(share * 100)}% uploaded`);
  $("imagery-upload-text").textContent = `Uploading ${u.name}: ${Math.floor(share * 100)}% (${Math.round(u.sent / MB)} MB of ${Math.round(u.size / MB)} MB). ` +
    "Keep this page open until the upload is complete.";
}

// Signed out in mid-upload (the Map Builder service was restarted): the Access Code form is open. Wait for it.
async function imagerySignedIn() {
  while (!$("login").hidden) await pause(500);
}

// A request of the upload: when the server asks for the Access Code first, it is sent again after the sign-in.
async function imagerySigned(ask) {
  for (;;) {
    try {
      return await ask();
    } catch (err) {
      if (err.message !== "pin") throw err;
      await imagerySignedIn();
    }
  }
}

// An upload is one sender's. The server gives it a token with its first part, and takes the next parts,
// says how far it is, and deletes it while it arrives, only for that token. This browser keeps the token
// with the file's name, size and date (one mark for each file name), so that a broken upload of the
// same file carries on here, and a file with the same name that it did not send is never taken for it.
const imageryMarkKey = name => `imagery-upload:${name}`;
function imageryMark(name) {
  try { return JSON.parse(localStorage.getItem(imageryMarkKey(name)) || "null"); } catch { return null; }
}
function imageryKeepMark(u) {
  try { localStorage.setItem(imageryMarkKey(u.name), JSON.stringify({ size: u.size, modified: u.file.lastModified, token: u.token })); } catch { /* no storage: no resume */ }
}
const imageryDropMark = name => { try { localStorage.removeItem(imageryMarkKey(name)); } catch { /* no storage */ } };
const imageryToken = u => (u.token ? { "X-Upload-Token": u.token } : {});
const imageryPath = u => `api/imagery/upload/${encodeURIComponent(u.name)}`;

// An error that ends the upload: what the server has under this name is not this upload.
const imageryNotThis = text => Object.assign(new Error(text), { ends: true });
const IMAGERY_OTHER_UPLOAD = "This upload cannot continue: the server does not have it anymore, or has another upload of a file with this name. " +
  "Delete the unfinished upload under Ready to Import when it has stopped, or rename your file, then start again.";
const imageryHasFile = name => `The server already has a file with the name ${name}. Import it or delete it under Ready to Import, or rename your file.`;

// What the server has of this upload (the bytes, and whether it is complete), asked with the upload's token.
const imageryServerHas = u => imagerySigned(() => api(imageryPath(u), undefined, imageryToken(u)));

// Carry on from what the server has. Never from fewer bytes than it confirmed before, and never when it
// says that what it has is another upload: both mean that this upload is not the one on the server.
function imageryFollow(u, have) {
  const at = have.done ? u.size : have.offset;
  if (have.other) throw imageryNotThis(have.done ? imageryHasFile(u.name) : IMAGERY_OTHER_UPLOAD);
  if (!Number.isFinite(at) || at < u.sent || at > u.size) throw imageryNotThis(IMAGERY_OTHER_UPLOAD);
  u.sent = at;
  u.done = !!have.done;
  drawImageryUpload();
}

// The parts, one after the other, from what the server has, until the server says that the file is
// complete. A part that got no answer is not sent again blindly: the server is asked what it has.
async function imagerySendParts(u) {
  const part = (imagery.part_mb || 8) * MB;
  let fails = 0;
  while (!u.done) {
    if (u.stopped) return;
    let r = null, data = null;
    try {
      r = await fetch(`${imageryPath(u)}?offset=${u.sent}&total=${u.size}`, { method: "PUT", headers: imageryToken(u),
        body: u.file.slice(u.sent, u.sent + part), signal: u.stop.signal });
      data = await r.json().catch(() => null);
    } catch {
      if (u.stopped) return;                    // Cancel Upload
    }
    const at = data && Number.isFinite(data.offset) ? data.offset : null;
    if (r && r.ok && at !== null && at > u.sent && at <= u.size) {
      // The answer to the first part has the upload's token.
      if (data.token) { u.token = data.token; imageryKeepMark(u); }
      u.sent = at;
      u.done = !!data.done;
      fails = 0;
      drawImageryUpload();
      continue;
    }
    if (r && r.status === 409 && data && data.other) throw imageryNotThis(data.error || IMAGERY_OTHER_UPLOAD);
    // The server has more of this upload than this page thought (an answer was lost): carry on from there.
    if (r && r.status === 409 && at !== null) { imageryFollow(u, { offset: at }); continue; }
    if (r && r.status === 401) {
      showLogin();
      await imagerySignedIn();
      imageryFollow(u, await imageryServerHas(u));
      continue;
    }
    // The web front's own answer (a page, not the service's words): its limit for one request is too small.
    if (r && r.status === 413 && !(data && data.error))
      throw new Error("The server's web front did not take a part of the upload. Run the installer on the server again, then try again.");
    if (r && data && data.error) throw new Error(data.error);
    // No answer, or an error page of the web front: wait, ask the server what it has, and carry on from there.
    if (++fails > 5) throw new Error("The upload stopped: the server did not answer. Check the connection, then select the same file again. The upload continues from where it stopped.");
    await pause(2000 * fails);
    try {
      // The server may still wait for the rest of the part that broke; it takes no other part until then.
      for (let i = 0; i < 40 && !u.stopped && (await api("api/imagery")).uploading === u.name; i++) await pause(2000);
      imageryFollow(u, await imageryServerHas(u));
    } catch (err) {
      if (err.ends) throw err;                  // else still no answer: the next try counts it
    }
  }
}

$("imagery-new-start").onclick = async () => {
  if (!imageryPicked || imageryUp) return;
  const { file, name } = imageryPicked;
  const u = imageryUp = { file, name, size: file.size, sent: 0, done: false, token: "", label: $("imagery-new-name").value.trim(),
    date: $("imagery-new-date").value, stop: new AbortController(), stopped: false };
  imageryPicked = null;
  $("imagery-new").hidden = true;
  $("imagery-error").textContent = "";
  drawImageryUpload();
  // What this browser kept of an upload with this name (imageryMark): of this same file, or of another one.
  const mark = imageryMark(name);
  const same = !!mark && mark.size === file.size && mark.modified === file.lastModified;
  let complete = false;
  try {
    if (mark && typeof mark.token === "string") u.token = mark.token;
    const have = await imageryServerHas(u);
    if (have.done && (have.other || !same)) throw new Error(imageryHasFile(name));
    if (!have.done && have.offset && have.other)
      throw new Error(`The server has an unfinished upload of a file with the name ${name} that this browser did not start. ` +
        "An upload continues only in the browser that started it. Delete the unfinished upload under Ready to Import when it has stopped, or rename your file.");
    if (have.done || (same && have.offset)) imageryFollow(u, have);
    else {
      // This browser's own earlier upload of another file with this name: it starts again.
      if (have.offset) await imagerySigned(() => api("api/imagery/discard", { file: `${name}.part`, token: u.token }));
      u.token = "";
      imageryDropMark(name);
    }
    await imagerySendParts(u);
    complete = !u.stopped && u.done;
    if (complete) imageryDropMark(name);
  } catch (err) {
    if (!u.stopped) imageryError(err);
  }
  imageryUp = null;
  drawImageryUpload();
  if (!complete) return loadImagery(true);
  // Kept for the file's row under Ready to Import, in case the import cannot start now.
  imageryDrafts.set(name, { name: u.label || nameFromFile(name), date: u.date });
  await imageryJob("import", { file: name, name: u.label, date: u.date }, "imagery-error");
  loadImagery(true);
};

$("imagery-upload-cancel").onclick = async () => {
  const u = imageryUp;
  if (!u) return;
  u.stopped = true;
  u.stop.abort();
  $("imagery-upload-cancel").disabled = true;
  // The server may still hold the part it was writing: ask again for a few seconds.
  let deleted = false, why = null;
  for (let i = 0; i < 6 && !deleted; i++) {
    try {
      await api("api/imagery/discard", { file: `${u.name}.part`, token: u.token });
      deleted = true;
    } catch (err) {
      why = err;
      if (err.message === "pin") break;
      await pause(500);
    }
  }
  if (!deleted && why.message !== "pin") {
    // The last part arrived before the upload stopped: the server has the complete file. Delete that.
    try {
      const have = await api(imageryPath(u), undefined, imageryToken(u));
      if (have.done && !have.other) await api("api/imagery/discard", { file: u.name });
      else if (have.offset) imageryError(why);
    } catch (err) {
      imageryError(err);
    }
  }
  imageryDropMark(u.name);
  $("imagery-upload-cancel").disabled = false;
  loadImagery(true);
};
// An upload does not carry on without its page (a build or an import does).
window.addEventListener("beforeunload", e => { if (imageryUp) { e.preventDefault(); e.returnValue = ""; } });

// ---------- Ready to Import, Imported Orthophotos ----------

// Drawn again only when what they show has changed, and not while the person types in one of their fields.
function drawImageryLists(now = false) {
  const job = imagery.job, importing = job && job.state === "running" && job.action === "import" ? job.request.file : null;
  // From what is drawn: not the bytes of this page's own upload (they change with each part), not what is typed.
  const uploads = imagery.uploads.filter(f => !(imageryUp && imageryUp.name === f.file));
  const key = JSON.stringify([imagery.items, imagery.incoming, uploads, imageryEdit && [imageryEdit.id, imageryEdit.field], importing]);
  const active = document.activeElement;
  const typing = !!active && active.tagName === "INPUT" && !!active.closest("#imagery-ready, #imagery-table");
  if (key === imageryDrawn || (typing && !now)) return;
  imageryDrawn = key;
  drawImageryReady(importing);
  drawImageryTable();
  imageryGuard();
}

function drawImageryReady(importing) {
  const list = $("imagery-ready");
  list.replaceChildren();
  for (const f of imagery.incoming) {
    const li = el("li", {}, el("span", { className: "name" }, f.file, el("small", { textContent: bytesText(f.bytes) })));
    list.append(li);
    if (!f.name_ok) {
      li.querySelector("small").textContent += ". The Map Builder cannot use this file name. Rename the file on the server: letters, digits, \"-\", \"_\" and \".\" only.";
      continue;
    }
    if (f.file === importing) {
      li.querySelector("small").textContent += ". The import of this file is in progress.";
      continue;
    }
    if (!imageryDrafts.has(f.file)) imageryDrafts.set(f.file, { name: nameFromFile(f.file), date: "" });
    const draft = imageryDrafts.get(f.file);
    const name = el("input", { type: "text", value: draft.name, maxLength: 80, autocomplete: "off", oninput: () => { draft.name = name.value; } });
    const date = el("input", { type: "date", value: draft.date, oninput: () => { draft.date = date.value; } });
    li.append(el("label", {}, "Name", name), el("label", {}, "Flight Date", date),
      guarded(el("button", { className: "primary", textContent: "Import", title: `Import ${f.file}`,
        onclick: () => imageryJob("import", { file: f.file, name: draft.name.trim(), date: draft.date }, "imagery-error") })),
      el("button", { textContent: "Delete File", title: `Delete ${f.file} from the server`,
        onclick: () => discardImagery(f.file, `Delete the file ${f.file} from the server? It is not imported.`) }));
  }
  for (const f of imagery.uploads) {
    if (imageryUp && imageryUp.name === f.file) continue;       // this page's own upload: its progress is above
    list.append(el("li", {}, el("span", { className: "name" }, f.file,
      el("small", { textContent: `Unfinished upload, ${bytesText(f.bytes)} on the server. To continue it, select the same file again with Import Orthophoto, in the browser that started it.` })),
      el("button", { textContent: "Delete File", title: `Delete the uploaded part of ${f.file} from the server`,
        onclick: () => discardImagery(`${f.file}.part`, `Delete the unfinished upload of ${f.file} from the server?`) })));
  }
  if (!list.children.length) list.append(el("li", { className: "empty", textContent: "No files wait for their import." }));
}

async function discardImagery(file, question) {
  if (!confirm(question)) return;
  $("imagery-error").textContent = "";
  try {
    await api("api/imagery/discard", { file });
    imageryDrafts.delete(file);
  } catch (err) {
    imageryError(err);
  }
  loadImagery(true);
}

function drawImageryTable() {
  const body = $("imagery-table").tBodies[0];
  let focus = null;
  body.replaceChildren();
  $("imagery-none").hidden = !!imagery.items.length;
  $("imagery-have").hidden = !imagery.items.length;
  // focus: the cell was opened just now. A later redraw keeps what is typed and leaves the focus where the person put it.
  const edit = (id, field) => { imageryEdit = id ? { id, field, value: null, focus: true } : null; $("imagery-list-error").textContent = ""; drawImageryLists(true); };
  for (const item of imagery.items) {
    const editing = imageryEdit && imageryEdit.id === item.id ? imageryEdit.field : null;
    const cell = (field, type, shown, button, save) => {
      if (editing !== field) return el("td", {}, shown, guarded(el("button", { textContent: button, title: `${button}: ${item.name}`, onclick: () => edit(item.id, field) })));
      const input = el("input", { type, value: imageryEdit.value ?? (item[field] || ""), ariaLabel: field === "name" ? "Name" : "Flight Date",
        oninput: () => { imageryEdit.value = input.value; } });
      if (imageryEdit.focus) focus = input;
      if (type === "text") input.maxLength = 80;
      input.onkeydown = e => { if (e.key === "Enter") save(input.value); else if (e.key === "Escape") edit(null); };
      return el("td", {}, input, guarded(el("button", { className: "primary", textContent: "Save", onclick: () => save(input.value) })),
        el("button", { textContent: "Cancel", onclick: () => edit(null) }));
    };
    const link = aerialLink(item.bounds);
    body.append(el("tr", {},
      cell("name", "text", item.name, "Rename", value => renameImagery(item, value)),
      cell("date", "date", flightDay(item.date), "Edit", value => redateImagery(item, value)),
      el("td", { textContent: Number.isFinite(item.area_m2) ? areaText(item.area_m2) : "–" }),
      el("td", { textContent: Number.isFinite(item.pixel_cm) ? `${item.pixel_cm.toFixed(1)} cm` : "–" }),
      el("td", { textContent: Number.isFinite(item.bytes) ? bytesText(item.bytes) : "–" }),
      el("td", {},
        ...(link ? [el("a", { className: "button", href: link, target: "_blank", rel: "noopener", textContent: "Show on Map", title: `Opens the map in the Aerial style at ${item.name}` })] : []),
        guarded(el("button", { className: "danger", textContent: "Remove", title: `Remove ${item.name} from the imagery layer`, onclick: () => removeImagery(item) })))));
  }
  if (focus) { imageryEdit.focus = false; focus.focus(); }
}

// A new name is saved at once: it is in the list only, not in the tiles.
async function renameImagery(item, value) {
  $("imagery-list-error").textContent = "";
  try {
    if (value.trim() !== item.name) await api("api/imagery/rename", { id: item.id, name: value });
    imageryEdit = null;
    await loadImagery(true);
    drawImageryLists(true);
  } catch (err) {
    imageryError(err, "imagery-list-error");
  }
}

// A new flight date can change which orthophoto is on top: the server makes the layer again, as a job.
async function redateImagery(item, value) {
  if (!value) { $("imagery-list-error").textContent = "Select a flight date."; return; }
  if (value !== item.date && !await imageryJob("date", { id: item.id, date: value }, "imagery-list-error")) return;
  imageryEdit = null;
  drawImageryLists(true);
}

function removeImagery(item) {
  if (!confirm(`Remove ${item.name} from the imagery layer? An older orthophoto under it shows again. The server does not keep the original file: to get it back, import the file again.`)) return;
  imageryJob("remove", { id: item.id }, "imagery-list-error");
}

$("imagery-rebuild").onclick = () => imageryJob("rebuild", {}, "imagery-list-error");

function drawImageryTotal() {
  const sum = (list, key) => list.reduce((t, i) => t + (Number.isFinite(i[key]) ? i[key] : 0), 0);
  const n = imagery.items.length, own = sum(imagery.items, "bytes"), waiting = sum(imagery.incoming, "bytes") + sum(imagery.uploads, "bytes");
  $("imagery-total").textContent =
    (n ? `${n} orthophoto${n === 1 ? "" : "s"}. ` +
      `Storage used: ${bytesText(own + imagery.bytes)} (the orthophotos' own tiles ${bytesText(own)}, the imagery layer ${bytesText(imagery.bytes)}). ` : "") +
    (waiting ? `Files that wait for their import: ${bytesText(waiting)}. ` : "") +
    `Free storage on the server: ${gb(imagery.free_gb)}.`;
}

// Asks the server every 3 seconds once the page is open (not while the Access Code is asked for), at
// once when the page shows, and at the same pace while the server gives no answer.
let imageryNext = 0;
setInterval(() => {
  if ($("builder").hidden) { imageryNext = 0; return; }
  if (Date.now() < imageryNext) return;
  imageryNext = Date.now() + 3000;
  loadImagery();
}, 500);

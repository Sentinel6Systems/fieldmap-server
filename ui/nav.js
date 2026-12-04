// fieldmap-server: the header every page shares. A page carries
//   <header class="fm-bar" id="fm-bar" data-page="map|comms|guide|access|services|phones|builder|update" data-root="<its own folder>"></header>
// and loads this file right after it. The header shows the name, a link to each page that
// is there (the current one marked), and a Home button when the site sets one.
//
// The Map (printing is one of its tabs), Comms and the User Guide are for everyone. Comms
// (messages with the devices on this server) is a view of the map's own page (/map/?comms; the
// older /map/?messages still opens it): the map switches between the two in place
// (it sets data-page and calls window.fmNavRedraw()); from other pages it is a link. What not everyone
// needs is under the Admin tab: remote access (its switch and how devices come in), the services
// devices use (sharing and messages, push-to-talk), the devices (the app, pairing), the map
// builder and Software Update (a page of the map builder's service). On those pages a second row under the header names them (when there is more than one);
// it stays in view when the page scrolls (fieldmap.css).
//
// Where the other pages are is found out, not configured, on this page's own host:
//   the map           /map/          (its config.json answers)
//   Comms             /map/?comms (when the map is there and its sharing service answers;
//                                    "Unavailable" while sharing is switched off)
//   the User Guide    /guide/        (its fieldmap.css answers)
//   the map builder   /mapadmin/     (answers; "Unavailable" when only its place is there)
//   Software Update   /mapadmin/update.html   (with the map builder: the same service)
//   the Devices page  /phones/       (the Fieldmap app; the same, and only on the box's own network,
//                                    where the page itself answers), with Remote Access and Services
//                                    beside it at /phones/remote.html and /phones/services.html
// A page that is not found gets no link. Home is homeUrl (and homeName) in the map's
// config.json: the address of a landing page in front of these pages, if any.
(() => {
  const bar = document.getElementById("fm-bar");
  if (!bar) return;
  let here = bar.dataset.page;
  const own = new URL(bar.dataset.root || "./", location.href).pathname;
  const onMap = here === "map" || here === "comms";
  const asked = new URLSearchParams(location.search);
  if (here === "map" && (asked.has("comms") || asked.has("messages"))) bar.dataset.page = here = "comms";
  const PAGES = [["map", "Map", "Map"], ["comms", "Comms", "Comms"], ["guide", "User Guide", "Guide"], ["admin", "Admin", "Admin"]];
  // Under Admin, in this order: what the server does first (remote access, its services), then the
  // devices that use it, then the maps. The Admin tab opens the first one that is running.
  const ADMIN = [["access", "Remote Access"], ["services", "Services"], ["phones", "Devices"], ["builder", "Map Builder"], ["update", "Software Update"]];
  const BESIDE = { access: "remote.html", services: "services.html" };     // pages of the Devices service
  const inAdmin = ADMIN.some(([key]) => key === here);
  const CACHE = "fieldmap.nav";

  const el = (tag, props = {}, ...kids) => {
    const n = Object.assign(document.createElement(tag), props);
    n.append(...kids);
    return n;
  };
  const MARK = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">' +
    '<rect x="3" y="3" width="18" height="18"/><path d="M3 10h18M10 3v18"/><circle cx="15.5" cy="15.5" r="1.6" fill="currentColor" stroke="none"/></svg>';

  // Where each page is: its address, "off" (installed, not running) or nothing (not there).
  const place = (found, key) => (key === "comms" && onMap ? (found.comms === "off" && here !== "comms" ? "off" : own + "?comms")
    : key === "map" && onMap ? own : key === here ? (BESIDE[key] || key === "update" ? location.pathname : own) : found[key]);

  let last = {};
  function draw(found) {
    last = found;
    here = bar.dataset.page;
    const mark = el("div", { className: "fm-mark" });
    mark.innerHTML = MARK + "<span>FIELDMAP</span>";
    const nav = el("nav", { className: "fm-nav", ariaLabel: "Pages" });
    for (const [key, long, short] of PAGES) {
      const text = [el("span", { className: "fm-long", textContent: long }), el("span", { className: "fm-short", textContent: short })];
      let href = place(found, key), current = key === here;
      if (key === "admin") {
        const running = ADMIN.map(([k]) => place(found, k)).filter((p) => p && p !== "off");
        current = inAdmin;
        href = inAdmin ? place(found, here) : running[0] || (ADMIN.some(([k]) => found[k] === "off") ? "off" : null);
      }
      // Comms is off with the server's sharing switch: say where it is.
      const why = key === "comms" ? "Comms is disabled on this server. Enable Location Sharing and Messages in Admin > Services."
        : `${long} is unavailable on this server.`;
      if (!current && href === "off") nav.append(el("span", { className: "fm-off", title: why }, ...text, el("small", { textContent: "Unavailable" })));
      else if (current || href) {
        const a = el("a", { href, ariaLabel: long }, ...text);
        a.dataset.page = key;
        if (current) a.ariaCurrent = "page";
        nav.append(a);
      }
    }
    bar.replaceChildren(mark, nav);
    if (found.home) bar.append(el("a", { className: "fm-home", href: found.home.url, ariaLabel: found.home.name }, "‹", el("span", { textContent: found.home.name })));
    drawAdmin(found);
    window.dispatchEvent(new Event("fm-nav"));
  }
  window.fmNavRedraw = () => draw(last);

  // The second row on the Admin pages: each of them, the current one marked.
  function drawAdmin(found) {
    const old = bar.nextElementSibling;
    if (old && old.classList.contains("fm-sub")) old.remove();
    if (!inAdmin) return;
    const items = [];
    for (const [key, long] of ADMIN) {
      const href = place(found, key);
      if (key !== here && href === "off") items.push(el("span", { className: "fm-off", title: `${long} is unavailable on this server.` }, long, el("small", { textContent: "Unavailable" })));
      else if (href) {
        const a = el("a", { href }, long);
        if (key === here) a.ariaCurrent = "page";
        items.push(a);
      }
    }
    if (items.length > 1) bar.after(el("nav", { className: "fm-sub", ariaLabel: "Admin pages" }, ...items));
  }

  const get = async (url) => { try { return await fetch(url, { cache: "no-store" }); } catch { return null; } };
  const json = async (url) => { const r = await get(url); try { return r && r.ok ? await r.json() : null; } catch { return null; } };

  async function find() {
    const found = {};
    const mapRoot = onMap ? own : "/map/";
    const [config, share, guide, builder, phones] = await Promise.all([
      json(mapRoot + "config.json"),
      json("/mapshare/info"),
      here === "guide" ? own : (async () => {
        const r = await get("/guide/fieldmap.css");
        return r && r.ok && (r.headers.get("Content-Type") || "").includes("css") ? "/guide/" : null;
      })(),
      here === "builder" ? own : (async () => {
        const r = await get("/mapadmin/style.css");
        if (r && r.ok && (r.headers.get("Content-Type") || "").includes("css")) return "/mapadmin/";
        return r && r.status === 503 ? "off" : null;
      })(),
      (async () => {
        if (here === "phones" || BESIDE[here]) return own;
        const r = await get("/phones/info");
        let info = null;
        try { info = r && r.ok ? await r.json() : null; } catch { /* not the service */ }
        if (info && info.service === "fieldmap-remote") return "/phones/";
        return r && r.status === 503 ? "off" : null;
      })(),
    ]);
    if (config && typeof config === "object") {
      found.map = mapRoot;
      // Messages go through the sharing service; a server from before messages has none.
      if (share && share.enabled === false) found.comms = "off";
      else if (share && share.messages) found.comms = mapRoot + "?comms";
      // Only a web address: never a script.
      try {
        const url = config.homeUrl && new URL(config.homeUrl, location.href);
        if (url && /^https?:$/.test(url.protocol)) found.home = { url: url.href, name: String(config.homeName || "Home").slice(0, 24) };
      } catch { /* not an address: no Home button */ }
    }
    if (guide) found.guide = guide;
    if (builder) {
      found.builder = builder;
      found.update = builder === "off" ? "off" : builder + "update.html";   // a page of the same service
    }
    if (phones) found.phones = phones;
    // Remote Access and Services are pages of the same service, beside Devices.
    if (phones) for (const [key, file] of Object.entries(BESIDE)) found[key] = phones === "off" ? "off" : phones + file;
    return found;
  }

  // What the last page found is shown at once, then checked again.
  let known = {};
  try { known = JSON.parse(sessionStorage.getItem(CACHE) || "{}"); } catch { /* start empty */ }
  draw(known);
  find().then((found) => {
    const text = JSON.stringify(found);
    if (text !== JSON.stringify(known)) draw(found);
    try { sessionStorage.setItem(CACHE, text); } catch { /* private window: found again on the next page */ }
  });
})();

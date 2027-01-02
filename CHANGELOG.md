# Changelog

## Since v1.0.0

- **Print: 1:3,000 and 1:6,000, and a sheet in the selected map style.** **Scale** in the **Print** tab has two
  larger scales, 1:3,000 and 1:6,000. At these scales the MGRS grid has 100 m lines with the 1 km lines bold and
  three-digit edge numbers (432 is 43.2 km), because a sheet can be less than 1 km wide; the **Grid** line reads
  **MGRS 100 m, 1 km Bold**. The scale bars are then in meters and feet, ground sizes are in meters when a side is
  shorter than 1 km, and the info block of a sheet, the atlas cover and its how-to text name the 100 m grid. The
  scale number of an atlas index page and of the cover locator is rounded finer for large scales and is never 0; the
  grid and the scale bars of the index page follow its exact scale. Eastings are labeled on the top and
  bottom edges only and northings on the left and right; a sheet across the equator keeps one unbroken range of
  northings. 1:3,000 and 1:6,000 use the `12k` print scale band. A sheet is now always printed in the style
  selected under **Layers** > **Map Style**: **Aerial** (with the orthophotos), the dark styles and any other style
  on the tile server no longer print as **Standard**, and the **Map Style** line of the Print tab names the
  selected style. The print scale band `<style>-<band>` is used when the server has one for the selected style. On
  orthophotos and on dark backgrounds the grid lines get a light casing. For paper, the orthophoto tiles are read
  one zoom level deeper (four times the tiles), so an Aerial sheet takes longer, most at **High (300 dpi)**; a dark
  style uses much ink. The info block and the cover print the contour interval only when the style draws contours,
  and the terrain source only with contours or hillshade. A style with no layer groups prints whole. The print map
  now asks for frames until it is idle, so a sheet with orthophoto tiles the server does not have (outside the
  imagery) finishes. New in `print/src/`: `printGridStep`, `indexGridStep`, `edgeLabel`, `labelOnSide`,
  `sheetNorthing`, `stepText`, `printGridText` (`grid.js`); `groundText`, `band`, `printStyleId`, `roundScale`,
  `scaleBars` (`layout.js`); `hasContours`, `hasHillshade`, `darkGround`, `printDetail` (`layers.js`). Tests:
  `print/test/grid.test.mjs`, `print/test/layers.test.mjs`, `print/test/layout.test.mjs`. Not yet printed from a
  browser or on a running server.

- **Aerial Imagery: import orthophotos from the Map Builder.** A new card, **Aerial Imagery**, below the build steps.
  **Import Orthophoto** takes a GeoTIFF (as WebODM makes it from a drone flight), with a **Name** and a **Flight Date**
  (empty: the file name, and the date in the file), uploads it and imports it. The upload goes in parts of 8 MB and
  continues after a break when the same file is selected again in the browser that started it; **Cancel Upload** deletes
  what was uploaded. **Ready to Import** lists uploads that were not imported and files copied to
  `data/imagery/incoming/` (for large files; listed when nothing was written to them for 5 seconds), each with **Import**
  and **Delete File**. **Imported Orthophotos** lists Name, Flight Date, Area, Detail and Size, with **Rename** (at once),
  **Edit** (the flight date), **Show on Map** and **Remove**. A running change shows its progress, **Cancel Import** and
  the **Imagery Log**; **Rebuild Imagery Layer** shows only when a change stopped before its end. The server does not keep
  the GeoTIFF. One thing at a time: a map build, a change of the aerial imagery, Free Up Storage, Software Update and a
  script on the command line refuse each other, so **Start Build** and **Update Now** wait during an imagery change, and the
  refusal texts of the Map Builder, the build scripts and the updater now name the aerial imagery. Free Up Storage does
  not touch `data/imagery/`. New: `admin/imagery.js`; `GET /mapadmin/api/imagery`, `PUT` and `GET
  /mapadmin/api/imagery/upload/<name>` (one upload is one sender's, by a token in `X-Upload-Token`), `POST
  /mapadmin/api/imagery/import`, `remove`, `date`, `rebuild`, `rename`, `discard`, `cancel`, `GET
  /mapadmin/api/imagery/log`; `data/admin/imagery-job.json` and `imagery.log`; the setting `IMAGERY_MAX_UPLOAD_GB` (20).
  New nginx location `/mapadmin/api/imagery/upload/` (16 MB a request, no buffering) in `web/nginx.conf` and
  `pi/nginx/mapadmin-nginx.conf`. **After this update, run the installer** (Software Update does): the web front needs
  the new locations, and the tile server does not start without `data/imagery.mbtiles`, which
  `scripts/data-placeholders.sh` writes empty; `git pull` with a restart of the tile server is not enough. Tests:
  `tools/test_admin_server.py`, `tools/test_imagery.py`. Not yet tried in a browser or on a running server.
- **Aerial: a map style for your own aerial imagery.** **Layers** > **Map Style** > **Aerial** shows the imported
  orthophotos with roads, trails, railways, their names, place names and water names on top; outside the imagery it shows
  the ground of Topo USGS (hillshade, land use, woodland, water; no contour lines). **Map Features** has the heading
  **Imagery** with the switch **Orthophotos**. When the server has orthophotos, **Layers** has the section **Aerial
  Imagery**: **Imagery Outlines** (the outline and name of each orthophoto, off at first, on screen only; Show All Layers
  leaves it as set) and **Go to Imagery**. The map now zooms in to 21 (was 19), in every style. Aerial is in **Tile URLs**
  as JPEG for TAK clients. `styles/aerial.json` is generated by
  `tools/make-aerial.py` from `topo-usgs.json` and `overlay.json`; `config.json` has the style `aerial` and the data
  `imagery` (`sparse`); `scripts/data-placeholders.sh` writes an empty `imagery.mbtiles` (zoom 10-21) and makes
  `data/imagery/incoming/`. New nginx locations `/data/imagery` and `/styles/aerial/` (`/maps/...` in
  `pi/nginx/maps-nginx.conf`) answer with `Cache-Control: no-cache`, because the imagery changes at the same tile
  addresses; not on port 8080 or the app's gateway. `GET /mapadmin/api/mapdata` carries `imagery` (id, name, flight
  date, bounds, outline). Tests: `tools/test_aerial_style.py`, `print/test/imagery.test.mjs`,
  `print/test/layers.test.mjs`. The memory of rendered Aerial tiles on a Raspberry Pi is not measured yet.
- **Aerial imagery: orthophotos imported one by one into one imagery layer.** `./scripts/imagery.sh import
  <orthophoto.tif> [--name] [--date] [--keep]`, `list`, `remove <id>`, `rename <id> <name>`, `date <id> <date>` and
  `rebuild` (`tools/imagery.py`, in the tool container with no network). Each orthophoto keeps its own tiles
  (`data/imagery/items/<id>.mbtiles`, WebP, zoom 10 to at most 21) and the layer the tile server reads,
  `data/imagery.mbtiles`, is merged from them: where orthophotos overlap, the newest flight date is on top (on the same
  date, the later import), and the upper one fades into the lower one over 10 m. An import changes only the tiles of
  the new orthophoto; remove and a new date work the same tiles out again. The list is `data/imagery/index.json`. A
  run that was killed is repaired by the next one, and `rebuild` makes the layer, and a lost list, again from the
  orthophotos' own files. Only GeoTIFF with a coordinate system and 8-bit color (3 bands, or 4 with transparency) is
  taken, at most 10,000,000,000 pixels; an import is refused when its tiles cannot fit in the free storage. The script
  holds the build lock, and says to restart the tile server after a change. Settings: `IMAGERY_MAX_ZOOM` (21),
  `IMAGERY_QUALITY` (80), `IMAGERY_BLEND_M` (10). Limits: without ground control points an orthophoto can be a few
  meters off, and the colors of flights are not matched.
- **Export a route as GPX.** Export GPX in a route's row saves one GPX 1.1 track along the drawn line (routed legs, straight
  legs, off-road ends) with the route's points as waypoints.
- **Ground View.** While 3D is on, a button under 3D: tap the map to stand there 6 ft above the ground (height from the
  finest elevation tiles) and look around by dragging or with the arrow keys; the button or Esc goes back to the map.
  A vertical View Angle slider beside the 3D buttons sets the tilt (straight down to 5 degrees below the horizon;
  in Ground View past it).
  Close points (camps, trailheads) show while standing, and detailed tiles load near the eye.
- **3D Terrain button on the map.** Under the zoom buttons: raises the ground from the elevation tiles and tilts the map;
  Layers > 3D Terrain > Exaggeration sets 1.0x (true height, the default) to 3.0x; works under every tab, carries over a Map Style change, kept per browser. Press again for a flat map. Shown
  only with elevation data; printed maps stay flat.
- **Terrain Analysis: type a point's coordinates.** The Transmitter, Observer, A and B rows have a field: type MGRS,
  UTM, or latitude and longitude (decimal degrees, or degrees, minutes and seconds, with signs or N/S/E/W) and press
  Enter. The map moves to the point when it is out of view. Coordinates it cannot read are refused with a message.
- **Terrain Analysis: radius up to 50 km (31 mi), was 25 km.** Viewshed and Radio Coverage. The viewshed keeps the
  data's full resolution, so at 50 km it takes about four times as long as at 25 km; Radio Coverage coarsens less than before
  (radius / 1000, 50 m at 50 km; was radius / 400): finer, but slower, about 18 s at 50 km in a desktop browser.
- **First Visit View: the owner sets where a first-time visitor of the map lands.** A card on the Map Builder page (behind the
  Access Code): paste the map's address (`.../map/#zoom/lat/lon`, or just `zoom/lat/lon`), **Save**, and the card shows the
  view in words with **Open Map Here**; **Use Built Regions** goes back to the automatic choice. The map opens on a place in the
  address, then this browser's last view, then this setting, then the built regions, the area of the terrain files, the base map's
  bounds, the world. Kept in `data/admin/first-visit.json` (the data folder, so updates and reinstalls keep it) and carried
  in `GET /mapadmin/api/mapdata` as `first`. `GET`/`POST /mapadmin/api/first-visit` read and change it (Access Code).
- **Fix: the map's first visit opened on the world again.** The page asked "is there a place in the address?" a second time,
  after the map had written its own (`#2/0/0`) into it, and took that for a place somebody asked for. It now decides
  once, before the map exists. The first visit also has one more step: with no recorded regions (files built from the
  command line or copied in) it fits the area of the contour, hillshade, elevation and extra-layer files
  (`GET /mapadmin/api/mapdata`, `areas`), before the base map's bounds and the world.
- **Comms: the conversation with everybody is the Team Channel.** It was called **Group (Private)**, which reads like a
  message to one person. **Team Channel** is the name the app uses.
- **Comms: Messages and Push-to-Talk are two cards.** The **Display Name** and **My Location** stay on top for both. **Messages**
  and **Push-to-Talk** each have a card (the card style of the Admin pages) with its own heading and space between them.
  The Push-to-Talk card starts with the status strip and a **Listen** button of normal size (not a bar across the page),
  the line that this page listens only sits under the button, and **Recordings** is a part of that card. The card now
  really is hidden while Push-to-Talk is off on the server (a style had been overriding the hidden state). Nothing else
  changes: unread counts, and the card hiding while a conversation or the list of people is open.
- **The map opens where it was left.** At `/map/`, a place in the address (`#zoom/lat/lon`) still wins, so bookmarks and
  shared links work. Without one, the map opens on the view this browser had last (center and zoom, kept in the browser
  under `fieldmap.print.view`; nothing goes to the server). The first time, with no saved view, it fits the regions that
  were built, not the World Overview that made **Map** always show the whole world: the Map Builder's record of the
  installed base map names them, and `GET /mapadmin/api/mapdata` now also carries their boxes (`regions`). With no known
  regions (an empty server, a base map copied in) it opens on the base map's bounds as before. A saved view outside every
  installed region is kept: it was the person's choice.
- **The app download no longer uses GitHub's API.** `./scripts/app.sh fetch` and the daily check failed with "GitHub answered
  403" on a home network whose public address had used up the 60 unauthenticated API requests an hour (all devices behind
  it share them). They now read the newest release from the redirect of `github.com/<APP_REPO>/releases/latest` and
  download `fieldmap-android-<tag>.apk` and its `.sha256` file from the release; there is no request to `api.github.com`.
  The checksum comes from the `.sha256` file: without it, on a mismatch, or for a file that is not an app, nothing is
  replaced. The version is the tag without its leading `v` (the same version is not downloaded again), and a redirect that
  is not this repository's release tag on github.com replaces nothing and says so in plain words. Everything else is as before.
- **The server looks for a newer Fieldmap app once a day.** Both installers set up `fieldmap-app-check.timer` (daily, a
  random delay of up to 6 hours, and at the next start when the server was off at the time), which runs
  `scripts/app.sh check` as the user of the services, not as root. A new release replaces the file only after the whole
  download has passed the existing checks; an app added by hand stays; `APP_FETCH=off` never downloads and removes the timer
  (`scripts/app.sh schedule` does the installing and the removing). Offline or GitHub down: the run ends quietly with one
  line in the journal and the current app stays offered. Outbound requests only: no port, no firewall change. The Devices
  page has a quiet line under the SHA-256 (**Last checked: ... The server checks once a day.**, or **Automatic download is
  off.**), from `data/app/check.json`, which every fetch writes. The installers no longer report the app as changed
  because of that record.
- **Push-to-Talk in the map's Comms: listen only.** While Push-to-Talk is on at the server, Comms has a **Push-to-Talk** part
  under **Messages**: **Listen** (the browser connects as a device that never talks and shows in the app's list of
  connected people under its Display Name), a strip that names who talks (**RX · Name**, with **(to you)**; the name
  stays 10 seconds, as in the app), and **Recordings** with **Play** and **Stop**. A line says that this page listens only
  and talking is done from the app. Nothing plays or connects before a press. The part is hidden while Push-to-Talk is
  off, the server has none, or the browser is refused. It uses only `/mapvoice/info`, the WebSocket `/mapvoice/talk` and
  `/mapvoice/clips`: no new port, nginx location or firewall rule, and the server still never decodes sound. The voice is
  decoded in the browser by Codec 2 1.2.0 (LGPL-2.1, the release the app uses), built to WebAssembly from its own C sources:
  `print/public/codec2.wasm`, 226 KB, committed with its checksum. A server needs no compiler: `scripts/build-codec2-wasm.sh`
  (Docker, development machines only) builds it again byte for byte, and `--check` tells whether the committed file still is
  what the sources make; `print/codec2/README.md` has the source, licence and build. Tests: the file against its recorded
  checksum, the decoder against what Codec 2 built natively makes of made-up sound in all three modes, the protocol
  (the one message sent is the hello), the strip, the hidden state, and the sound queue.
- **Messages is now Comms, as in the app.** The header's Messages entry and page are **Comms** (at `/map/?comms`; the older
  `/map/?messages` still opens it): one Display Name for all of Comms, and **Messages** as its part, as before. The
  **Unavailable** tag, the unread number and the guide use the new name.
- **Mesh Radio is optional, and off at first.** Admin › Services has a **Mesh Radio** switch, like Location Sharing and
  Push-to-Talk; it needs Location Sharing and Messages, and says so while sharing is off. While it is off the
  **Mesh Radio Channel** block is hidden, `GET /mapshare/mesh` answers 404 and `GET /mapshare/info` leaves out the
  channel's `mesh` rev, so the app hides Mesh Radio; `/info` says `"meshEnabled"` while sharing is on. `POST /admin`
  takes `{"mesh": true|false}`. The stored channel and key are kept, so switching it on again brings back the same
  channel. A server that already had a channel starts with it off. `scripts/remote.sh status` has a Mesh Radio line.
- **Map Data on the map's Layers tab.** A folded section at the foot tells the map's user, for each installed layer, what
  it is, where its data comes from, which regions it covers, what detail it holds (the elevation data, the contour
  interval, the highest zoom, the date of the OpenStreetMap data) and when it was built, with **Show on Map** for the
  Very High Resolution Area. It uses the same reading of the installed files as the Map Builder's lines
  (`tools/layerfacts.py`), through `GET /mapadmin/api/mapdata`, which is open like the map and holds only these facts
  (no path, size, setting or option). On screen only; a server without the Map Builder has no such section.
- **The Map Builder says what level of detail each installed layer holds.** Under "Installed:" in step 2, a line says
  what the layer's file was built from, so nobody has to ask whether the contour lines came from the 30 m or the
  10 m elevation data: the elevation data (Contour Lines, Hillshade, Elevation Data), the contour interval and units,
  the highest zoom, for the Very High Resolution Area that it is 1 m USGS lidar and its size and center, and for the
  Base Map the date of its OpenStreetMap data, the World Overview and the label language. It is read from the file
  itself (`tools/layerfacts.py`), not from the options, so it stays true after they change and for a file copied
  in. New builds write `fieldmap:*` rows into the file (`dem`, `units`, `osm_date`, `language`, `world`); files from
  before are read for what they already say (attribution, name, tile fields, zoom, bounds) and nothing is guessed.
- **Clear All and range cards.** **Clear All** in the map's Markers tab never deleted range cards; the guide, the
  button's tooltip, the **Range Cards** heading and the "Nothing to clear" message now say so, and name the ✕ on a
  range card's row as the way to delete one.
- **Software Update says clearly how it went.** One result area on the page shows an icon (a turning circle, ✓ or ✕),
  a heading in words (**Update Running**, **Update Complete**, **Already Up to Date**, **Update Failed**, **Update Not
  Possible**) and one sentence of what happened and what to do next, for every way it can fail: files changed on the
  server, a copy that has diverged, no connection to origin, a map build running, the installer failing, an interruption.
  The log is folded after a success and open after a failure, and a screen reader hears the result (a failure at once).
  The words come from the server (`describe` in `tools/updater.py`) and are tested. A run that was cut short after the
  files came in now runs the installer again at the next press.
- **A run of the installer by hand and one by Software Update now agree on what changed.** An update that changed
  only the user guide rebuilt the map and restarted the tile server. The installers compare sums of what goes into
  each part with the last run's, and the order of file names depends on the locale: a shell with en_US.UTF-8 puts
  `package.json` before `package-lock.json` and `usgs-dark.json` before `usgs-dark@2x.json`, the update's fixed
  environment (C) the other way round, so the sums of the map (`print/`) and of the tile server's inputs came out
  different, and each run saw "changed" after the other kind. `scripts/common.sh` now sets `LC_ALL=C`, the sum of the
  tile server's inputs is one function there (`tileserver_sum`), and `tools/test_install_env.py` checks that the sums
  are the same in both environments.
- **Software Update under Admin.** **Admin** › **Software Update** shows the installed version and **Update Now**,
  which fetches origin, fast-forwards the clone (`--ff-only`, as the clone's owner: it never discards a change and
  stops on a changed or diverged clone) and runs the installer the server was installed with (`install.sh`, or
  `install-nginx.sh` beside the machine's own nginx), with progress, the new version or the log's last lines, and
  surviving the services' restart. The press carries nothing: it touches one file, a path unit starts a root oneshot
  that runs a root-owned copy of `tools/updater.py` with the clone fixed in it (`scripts/update-setup.sh`); no sudo
  rule, no port. A map build or Free Up Storage and an update refuse each other. The first install that carries this
  is done by hand once. `install.sh` may now run as root when `fieldmap-update.service` says so
  (`FIELDMAP_UPDATE_RUN=1`). See "Software Update" in `docs/how-it-works.md`.
- **Map Builder: Clear All regions.** The page keeps the regions of the last visit, and the only way to start a new
  selection was to press the × on every region. **Clear All**, beside **Selected Regions** (shown only while a
  region is selected), empties the selection in one press. It changes nothing that is installed or downloaded.
- **The map follows six more things of the app.** *Coordinate Format* (Settings in the Markers tab: MGRS, UTM,
  Decimal Degrees, Degrees Minutes Seconds) sets how every position on screen is written, kept in the browser;
  printed sheets stay MGRS. A route's row has *Legs* (distance and magnetic and grid bearing of each leg) and its
  *Start* and *End*, and a *Reverse Route* button that saves and syncs like any edit. *Leg Distances on Map* is a
  switch of its own in Layers › Routes. Terrain areas have *Overlay Opacity* (0 to 50 %) and a line under the
  result naming the *Elevation Data* it came from.
- **A world layer that is not whole is found before the region is built.** A build reused any non-empty
  `data/world-z0-8*.mbtiles`, and a file that held nothing (an empty database of 4096 bytes) failed the build at the
  very end, after the base map had taken an hour. Now the file is checked first (real MBTiles, finished, tiles at
  zoom 0 and 8) and the build stops at once with the reason, leaving the file alone. The merge also opens the world
  layer read-only, which a plain `ATTACH` did not: it made an empty file when there was none.
- **Planetiler keeps its node locations in memory when the heap has room.** They were always in memory-mapped files
  on the data drive, which on a hard disk made the OpenStreetMap ways take 54 minutes instead of 15 when the machine
  had used its memory for other things. With a heap at least twice what they need (about 1.2 times the extract's
  size) they now stay in the heap. `PLANETILER_STORAGE=disk` in `.env` brings the old way back; Pi mode and the
  world layer keep the drive.
- **Builds keep within the machine's memory.** On a 16-CPU PC with 28 GB a build with the 10 m USGS data ran the
  machine out of memory in the elevation step: processes were killed (the desktop with them) and the build then
  waited for ever. Now: every build container has a ceiling (85 % of the RAM when `BUILD_MEMORY` is not set); the
  terrain steps plan their processes and each one's read cache from the memory that is free when they start; a
  killed process no longer hangs the step, which carries on with fewer; and the elevation step reads the low zooms
  through the files' overviews, where it read all of the 10 m data at full resolution for every zoom. See "Memory of
  a build" in `docs/reference.md`.

- **Fewer message requests.** `GET /mapshare/state` carries `messageSeq`, the `seq` of `GET /mapshare/messages`,
  which now also moves when a message is delivered: the app asks for its messages only when it moved.

- **One shared module for the device services.** What the sharing, push-to-talk and remote access services had
  copied three times (who is local, rate limits, the JSON plumbing, files written to the disk at once) is now
  `tools/servicekit.py`. Remote access now also waits until its files are on the disk before it goes on, and
  answers a POST that is not a JSON object with 400. `./scripts/remote.sh setup` restarts the three services when
  this module changes.

- **Push-to-talk is Codec 2 only.** Opus is gone: a transmission or an upload must name its codec
  (`codec2-3200`, `codec2-1600` or `codec2-700c`); one without is refused. `/mapvoice/info` and `welcome` no longer
  carry `codec`. Recordings in Opus are deleted when the service starts. The app needs the version without Opus.

- **Live sound and positions never wait for the disk.** Push-to-talk wrote each recording, and location
  sharing each marker and message, while holding the lock that every sound packet and position needs; on a slow
  SD card a talk going on could stall. The files are now written first, and the lock is held only to change
  what is in memory. A message that could not be written is no longer kept in memory either.

- **Only JSON to the services.** The sharing, push-to-talk and remote access services now refuse a request
  body that is not `Content-Type: application/json` (HTTP 415). Before, a web page on another site, open in a
  browser on the local network, could switch them or add a device with a plain form or text POST. The app and the
  server's own pages already send JSON.

- **Add Device replaces Start Pairing.** Each device now joins with a join code: **Add Device** on the Devices page
  shows a QR code, a link to a new join page (`/join/`: Download App, Open in Fieldmap) and a code to type, valid for
  10 minutes and one device. The app gets the server's address, its team defaults and, while Remote Connectivity is
  enabled, its pairing in one go (`POST /mapremote/join`). Start Pairing, the 10-minute pairing window (also opened by
  enabling Remote Connectivity), `POST /mapremote/enrol` and `./scripts/remote.sh pair` are gone, with no fallback:
  the app needs the version with Join Server. Devices paired before keep working. `REMOTE_PIN` now guards Add Device
  (and the Admin pages), not the device. Incorrect codes are limited per address and overall.
- **Team Defaults** on Admin › Services: whether new devices start with location sharing and push-to-talk on, and
  their Voice Quality (High, Medium, Low: Codec 2 at 3200, 1600, 700 bit/s). Given to a device when it joins, and in
  `/mapremote/info`. Both off, and Medium, until the owner sets them. Advice to the app only: the services' own
  switches are unchanged.

- **Route cache on Debian's nginx.** `install-nginx.sh` makes `/var/cache/nginx`, which Debian's and Raspberry Pi
  OS's nginx do not have; without it nginx refused the route cache and routes were worked out every time. When
  nginx still refuses it, the installer now shows nginx's own reason. Run `sudo ./scripts/install-nginx.sh` again.

- **Push-to-talk in Codec 2.** A device may send a transmission (or an upload) in Codec 2, at 3200, 1600 or 700
  bit/s, instead of Opus: from less than half down to a tenth of the data, for weak links. The codec is chosen per transmission and
  given to the listeners; Codec 2 recordings are kept as `.c2` files, which the app plays itself. The server
  checks that each packet is whole frames, at most 1 s, and never converts between codecs. `/mapvoice/info` lists
  the codecs it takes.

- **Push-to-talk on slow links.** A device may ask, when it connects, for up to 10 seconds instead of 2 before a
  stalled transmission ends, and for sound up to 10 seconds ahead after a stall (`silence`, `ahead`). Old apps keep
  the 2 seconds. A broken download of a recording resumes (HTTP `Range`). Sound is sent on with no delay
  (`TCP_NODELAY`). The server now tells devices to send 8 kbit/s in 120 ms packets; it accepts any Opus as before.
  The app's side: `docs/push-to-talk.md`.
- **Push-to-talk: nothing said is lost.** A device keeps each talk it records and uploads it in parts, resuming
  after a break, when the server got only part of it live or when there was no connection at all: it then replaces
  the partial recording, or is kept as a voice message. The gateway and the server's web server take the upload
  (`PUT /mapvoice/upload/<id>`, in parts of 8 kB). Run the installer (or `./scripts/remote.sh setup`) again.

- **Shared range cards on the map.** A range card shared from the app shows on the map in the browser as range card
  items, not plain markers: its targets as numbered dots, its observation point and sector, and in the Markers tab
  under **Range Cards**, with measured ranges and distance and bearing from the observation point. The map does not
  change them (a change from the map would lose what makes them a range card); deleting a target or a card asks
  first and removes it from all devices.

- **Remove NetBird Connection.** A button on the Remote Access page takes NetBird off the server: the client and its
  identity, the setup key, the management server and the network isolation settings. The server can then join
  another NetBird account as a new peer. The page names what is left to delete in the old account's dashboard.
  Before, only `./scripts/remote.sh netbird-forget` on the server did this.

- **Admin pages reordered; the row of Admin pages stays in view.** The second row of the header (the Admin pages)
  no longer scrolls away. Its pages are now **Remote Access** (with the Remote Connectivity switch, which moved
  here from Devices), **Services** (new: Location Sharing and Messages, the mesh radio channel, Push-to-Talk),
  **Devices** (the app, pairing, paired devices) and **Map Builder**. The mesh radio channel's text now says that
  devices get it on the local network, with no pairing.

- **Map Builder: a real map when zoomed in.** Zoomed in, the region map now shows roads, towns and terrain behind
  the regions, so that a place (the center of the very high resolution area) is easy to find: the server's own map
  where it has one, OpenStreetMap's tiles from the Internet elsewhere. Offline with no map of the place, the map
  is as before.

- **Topo USGS Dark, and no more Topo Light and Topo Dark.** A new style, `topo-usgs-dark`: Topo USGS for use at
  night, with dark paper and light lines and text, made by the same generator. `topo-usgs` and `topo-usgs-dark`
  replace `topo-light` and `topo-dark`, which are removed. TAK clients and other tile users must change their
  address from `/styles/topo-light/` to `/styles/topo-usgs/` (or `/styles/topo-dark/` to `/styles/topo-usgs-dark/`).
  Run the installer again after the update so that the tile server reads the new list of styles.

- **Push-to-talk.** A new service, `fieldmap-voice` (`tools/voice-server.py`), lets the Fieldmap app's devices talk
  like radios: to everybody or to one person, one person at a time, Opus over a WebSocket at `/mapvoice/` on the
  web server and through the gateway (no new port). Each transmission is kept for a week as an Ogg Opus file
  (`VOICE_MAX_MB`, 256). Disabled until enabled under **Admin** › **Devices** › **Push-to-Talk**. The app's side is
  in `docs/push-to-talk.md`; the app does not use it yet. Run the installer (or `./scripts/remote.sh setup`) again.

- **Map Builder: installed layers.** A layer file copied into `data/` by hand (for example a larger region built
  on another machine), or built from the command line, is now listed as built outside the Map Builder instead of
  with the regions of the earlier build it replaced.

- **Routes through Remote Access.** Paired devices away from the local network now reach the route service
  (`/routing/route`) through the gateway, with the same checks and answers as on the web server: 404 with
  X-Route-No-Way for no way, 503 while the route service is not running. The device is checked first, so a failed
  check never comes back as "no way". No route cache in the gateway. Run the installer (or `./scripts/remote.sh
  setup`) again to write the gateway's new configuration.

- **Route service checks.** A request with a second lonlats is refused (the waypoint check read the first, BRouter
  took the last). The "no way" answer carries X-Route-No-Way, so the app keeps only that one as no way and asks
  again after any other error. install-nginx.sh keeps the route cache file it had when nginx refuses a new one.

- **Walking: Use Any Road or Trail.** A new Walking option: the shortest way on any road, track or trail open on
  foot, busy roads too (BRouter's shortest_way). Trail Difficulty, Avoid Steps and Avoid Wet Ground do not apply
  with it. The web server lets profile:shortest_way=1 through; the app has the same option (mesh bit 256).

- **Map: Edit Route.** A route's row has **Edit Route**: drag a point to move it, or the small dot halfway along a
  leg (on the line as drawn) for a new point there; a dashed line follows the pointer and the legs are worked out
  only when it is let go. **Add Points at Start** / **at End**, then tap the map; **Remove Points**, then tap the
  points. **Undo**, **Done**, **Cancel** (puts the route back as it was; Ctrl+Z, Enter, Esc). A tap on the map does
  nothing otherwise, and a route's points no longer drag outside Edit Route.

- **Route cache.** The web server keeps every route leg the route service works out (nginx proxy_cache, up to
  300 MB, an entry goes after 60 days unused), for every browser: a reload or another browser gets the same leg
  at once, and a leg asked twice at the same time is worked out once. Each request carries the routing data's
  date (v, from /routing/index.json), so new routing data starts afresh. With install-nginx.sh the cache's store
  goes into /etc/nginx/conf.d/fieldmap-route-cache.conf when the machine's nginx reads that folder; otherwise
  routes work as before, without the cache.

- **Route Options, Bicycle and danger areas.** A route along roads or trails has **Route Options**: Driving can
  avoid highways, allow dirt tracks, avoid big towns or save fuel; Walking has a Trail Difficulty (Easy, Moderate,
  Hard) and can avoid steps or wet ground. Every such route can avoid the areas in a group (circles, rectangles,
  polygons, 100 m around markers, and arrows as lines across blocked roads), and can take the second, third or
  fourth way. **Bicycle** is a new Route Type (BRouter's trekking profile, added to the route service). The options
  travel with a shared or exported route (fieldmap: options, avoid, alternative). The web server passes on only
  these settings, as numbers. Run the installer again to rebuild the route service with the bicycle profile.

- **User Guide: read and write MGRS coordinates.** A short section under The map, in plain words: the parts of a
  reference, how many digits give how exact a location, how to read one from the map's grid (read right, then
  up), and how to write and say one. Both guides (docs/user-guide.md and the guide page).

- **Map: Clear All clears everything.** It used to delete only the items kept in this browser and did nothing,
  without a word, when every item was shared. It now deletes every marker, arrow, route and shape in every group
  after one warning that says how many are shared (those are removed from all devices too), and says so when
  there is nothing to clear.

- **Map: routes show that they are being worked out.** While the server works out legs, a note at the top of the
  map says how many are left, and the route's row shows a spinner ("working out 2 legs"). A leg still being worked
  out is no longer counted as a straight leg with no way found.

- **Longer route legs.** The route service now gives a leg up to 5 minutes (was 30 seconds) and may use 768 MB
  (was 512 MB), with a Java heap of two thirds of that that shrinks again after a long route. Both are settings in
  `.env`: `ROUTE_TIMEOUT` (seconds, at most 900) and `BROUTER_MEM_LIMIT`. The web server waits up to 900 seconds
  for a leg. Run the installer again (or rebuild the brouter image) to use it.

- **Map: items on top of each other.** A tap on the map where several markers, arrows, routes or shapes overlap
  lists them to choose from; the chosen one opens in the Markers tab (its group opened), and the next drag on that
  spot moves it. A tap on a single item opens its row the same way.

- **Map: grid labels you can read at any zoom; arrow heads that stay.** The MGRS grid's digits now sit upright at
  the top and left edges of the map instead of along the lines, and each 100 km square in view keeps its full name
  (such as 13S DC) in the middle of the part you see, however far you zoom in. The digits follow MGRS: one on
  10 km lines, two on 1 km lines, three on 100 m lines. Arrow heads are drawn as lines again, sized for the zoom
  each time it changes and over the handle at the tip; the head drawn as an icon could fail to show when zoomed
  out.

- **Map: Add and groups in the Markers tab.** The tool bar that floated on the map is gone. **Add** at the top of
  the Markers tab puts a marker, arrow, route, circle, rectangle or polygon on the map, into the group chosen under
  **To**. **New Group** makes a group ("Water Sources", "Egress Routes"); each group's heading shows or hides it on
  the map and in print, folds its list, and exports (⤓), renames (✎) or deletes (✕) it. Each item can be moved to
  another group. **Export All** and **Import** keep the groups; a file from other map software comes in as a
  group named after the file. A shared item carries its group's name (the app does not show groups yet). Terrain
  Analysis is now a **Terrain** tab, and **Set My Location** is in Layers under the Shared switches. While
  something is added, the hint above the map has **Cancel**.

- **Map: arrow heads at every zoom.** An arrow's head is drawn the same size on screen at any zoom, over the handle
  at its tip; before, it was a few meters long on the ground and hidden under the handle when zoomed out.

- **Map: MGRS grid on screen.** **MGRS Grid Lines** (Layers > Map Features) now draws the grid on the map as well as
  on printed sheets: 100 km, 10 km, 1 km or 100 m lines as you zoom in, labeled with their numbers and the 100 km
  square letters, and the grid zones when zoomed far out. Each UTM zone in view gets its own lines.

- **Tile URLs: the right addresses again, JPEG at quality 50.** **Tile URLs** on the map page showed
  `styles/undefined/...png` for every style; it now shows each style's own address, `.jpg` for the maps that fill
  the whole picture and `.png` for the transparent overlay. The print scale styles are no longer listed. JPEG tiles
  are now made at quality 50 (was 60): smaller tiles for devices and weak connections. Restart the tile server to
  use it.

- **Map: Shared switches grayed out while sharing is off.** In **Layers**, **Device Locations** and **Shared
  Markers** are grayed out while location sharing is disabled on the server, as the note under them says.

- **More RAM for Pi builds.** Pi mode now lets a build use 3.0 GB (`BUILD_MEMORY` default 3072m, was 2560m),
  which leaves 1 GB for the system on a 4 GB Pi. The Map Builder now builds a base map from up to about 3.0 GB of
  map data (was 2.3 GB). Set `BUILD_MEMORY=2560m` in `.env` to keep the old cap.

- **Build time estimates closer to real builds.** Measured on an 8-CPU PC with an NVMe drive (15 US states,
  2.8 GB of map data, 900,000 km² of land: about 67 minutes in all), the estimates of the base map, contours,
  hillshade, elevation data, printed map details and US government data were two to ten times too long. The Map
  Builder and the build scripts' own terrain estimates now use the measured rates; a Raspberry Pi still counts
  about three times as long per core.

- **Map Builder: Free Up Storage.** Under step 4, a card shows how much space the downloads and build files take
  (`data/sources`, `cache`, `tmp`, `incoming`), and **Delete Downloads and Build Files** deletes them, for servers
  with little storage. The maps don't change; the next build downloads its data again. The server deletes them in
  the background, so a slow SD card does not time out the page. The card names the World Overview's planet data when
  it is there. A build whose finished steps were deleted offers **Start Again** instead of **Resume Build**.
- **One build at a time.** Every build script holds `data/admin/build.lock` while it runs, and so do builds from the
  Map Builder and Free Up Storage: a second build stops at once with a message, and the Map Builder neither starts a
  build nor deletes files while a build from the command line runs.

- **Map Builder: the size of the finished maps.** Step 3 says how much space the finished maps take, and the
  downloaded source data kept for later builds; **Storage Breakdown** ends with a Total row (final size and time).

- **Builds follow Geofabrik's new download addresses.** Geofabrik now keeps each area in a folder of its own
  (`north-america/us/alaska/alaska.poly`), and its old addresses lead nowhere. The terrain outlines could not be
  downloaded, so contours, hillshade and elevation covered the whole box round all regions instead: for Alaska and the
  East Coast states that was most of Canada as well, and the contour step stopped for lack of disk space (about 600 GB
  asked for, where the page said 147 GB). The outlines and the Geofabrik mirror of the OpenStreetMap downloads now use
  the new addresses, with the old ones as a second try; region files keep the plain paths (`north-america/us/alaska`).
  When an outline still cannot be downloaded, the build stops with a plain message instead of building the whole box.

- **The Map Builder runs on a Raspberry Pi.** On a machine with less than 8 GB of RAM (or `PI_MODE=yes` in `.env`) it
  builds in Pi mode: every build container within `BUILD_MEMORY` (2.5 GB, swap included), Planetiler's node locations
  and working data in memory-mapped files on disk with a heap of two thirds of the cap, contour lines one cell at a
  time, the 30 m terrain only (10 m, 1 m and the world layer are refused), and 5 GB of the drive left free
  (`BUILD_RESERVE_GB`). The estimate also checks RAM: a selection too large for the cap is refused before it starts,
  in plain words, and the build time counts with a Pi's pace. The page warns when the maps are on an SD card.
  `FIELDMAP_PAUSE_UNITS` in `.env` names services (systemd, or `docker:<name>`) that a build stops to free RAM and
  starts again when it ends, fails or is canceled, and after a crash or a reboot in the middle; the page names them
  before the build (**Stop Services and Start Build**) and while it runs. Stopping them is done by a root-owned helper
  that one sudoers rule lets the Map Builder run with `stop` or `restore` only (`scripts/pause-setup.sh`).
  `install-nginx.sh` installs the Map Builder (`/mapadmin/` in `FIELDMAP_NGINX_DIR`), and no longer stops when no maps
  are there yet; `install.sh` on a Pi needs no `--no-builder`. The build scripts read `FIELDMAP_DATA`, and use the
  machine's network when Docker has none of its own.
- **Admin › Devices sets up devices step by step**, and Admin opens on it: 1. Android App, 2. Location Sharing and
  Messages (the sharing switch, moved up: messages need it), 3. Remote Connectivity (optional; its switch moved
  here from Remote Access, with pairing and the connectivity status), 4. Paired Devices. Remote Access keeps the
  connection method, port forwarding, NetBird VPN and auto-disable. A **Messages** tab that is unavailable says
  which switch to enable.
- **One installer for a PC and a Raspberry Pi**, and no more Internet-in-a-Box: `./scripts/install.sh` (as yourself,
  without sudo) installs Docker with Compose v2 where it is missing (Debian 13, Ubuntu 24.04, Raspberry Pi OS 64-bit),
  adds you to the docker group, turns on a Raspberry Pi's memory cgroup for the tile server's cap (from the next
  reboot), builds the web front and the route service only when their sources changed, restarts only what changed,
  ends with checks of the pages and a list of what it changed, and stops with the reason when another program holds
  port 80 or 8080. It also takes away the containers, service and nginx snippets of an earlier install beside nginx in
  the same folder. See [pi/README.md](pi/README.md), also for moving a server off Internet-in-a-Box (keep `data/` and
  `.env`). The tile server image is pinned by digest on every machine now.
- `install-pi.sh` is now `scripts/install-nginx.sh`: for a machine whose own nginx serves port 80 (another
  installer's), and it needs `FIELDMAP_NGINX_DIR`; the old name still runs it. It installs on Raspberry Pi OS Lite
  64-bit, Debian 13 or Ubuntu 24.04 whose own nginx serves port 80, as one step of another installer.
  `FIELDMAP_DATA` puts the data folder outside the repository (every container and service reads it directly), `FIELDMAP_NGINX_DIR` the nginx snippets into a folder
  included inside the server block (rolled back if `nginx -t` fails), `FIELDMAP_PORTS_FILE` tells the machine's own
  firewall what remote access needs from outside; the services then run as their own user `fieldmap`, and only once
  the data folder is mounted. The script installs Docker (and Docker Compose v2 on Ubuntu too) and Node.js where
  they are missing, never asks anything, ends with checks through nginx and a list of what it changed, and a second
  run changes and restarts nothing. See [pi/README.md](pi/README.md).
- The remote gateway's nginx image, NetBird's client and the route service's Java base image are pinned by their
  digests, like the tile server: a newer one comes with an update of this repository, not with the weekly pull.
- **New Random Port** on the Remote Access page works again: the service asks for the port, and `remote.sh setup`
  (run as root) writes it to `.env`, which the service, shut in by systemd, cannot write.
- With `install-nginx.sh`, the route service's image builds: Docker there has no network of its own, so the build
  uses the machine's.

- NetBird **Network Isolation** on Admin › Remote Access, for several servers in one NetBird account: each server
  makes its own groups, an access policy (its devices to its gateway port only) and a setup key for its devices,
  with a NetBird access token that is used once and never stored. Devices paired earlier are moved into the
  server's device group by the NetBird address they connect from. **Check Isolation** reads the account's
  policies and reports the account-wide Default policy, or any other policy that reaches this server's peers; it
  never changes them. **Replace Device Key** makes a new device key and revokes the old one. Nothing changes in
  the app. Each server now joins NetBird as `fieldmap-server-<id>` (unique per installation); a server that
  joined as `fieldmap-box` is renamed when isolation is set up. After `git pull`, run the installer again.
- Documentation split up: a short README, a user guide by task (`docs/user-guide.md`), a reference
  (`docs/reference.md`), design and test notes (`docs/how-it-works.md`) and this changelog.
- A **User Guide** tab (`/guide/`) that works offline and prints. The header is now **Maps**, **Print a map**,
  **User Guide** and **Admin**; **Remote access**, **Devices** and **Map builder** are under Admin.
- NetBird as the other way in from outside, for a box whose router cannot open a port (Starlink, mobile internet, a
  router you cannot change): **Way in** on Admin, Remote access chooses the port on the router (as before, the
  default) or NetBird, one at a time; choosing one closes the other with its firewall rules. For NetBird the owner
  types one setup key of a NetBird network (NetBird's free cloud, or an own server). Paired devices get what they
  need from the box and reach the same gateway, with the same certificate, over NetBird. Nothing of NetBird is
  downloaded before. "From outside" and `./scripts/remote.sh status` say which way is in use and whether a device
  came in through it. The box's firewall lets in only the gateway's port on NetBird's interface, and now runs before
  Docker when the machine starts. After `git pull`,
  run the installer again as under "Updating".
- The header reads **Maps**, **Print a map**, **Devices**, **Admin**. Admin holds what not everyone needs: the map
  builder (where it is installed) and a new **Remote access** page with the remote access switch, "From outside" and
  port forwarding, moved there from the Devices page; a second row on those pages goes between them. Devices keeps
  the app, pairing, the paired devices and sharing.
- The Fieldmap Android app can be installed straight from the box: a **Get the Fieldmap app** card on the Devices
  page, for devices on the box's network. The installers put the newest published release on the box
  (`scripts/app.sh`); a file of your own can be added instead.
- The box's firewall answers nothing from outside the local network and VPNs: pings from outside go unanswered too,
  as do closed ports (dropped, never refused). It is put up by every install, also without remote access, and stays
  when remote access is removed. VPN interfaces of ZeroTier and OpenVPN are let in beside Tailscale and WireGuard.
- The box's own firewall no longer leaves SSH (port 22) open to callers from outside the local network: by
  default nothing but the gateway gets in from outside, and that only while remote access is switched on. Whoever
  logs in to the box from outside directly sets `REMOTE_FIREWALL_ALLOW=22` in `.env` first. The firewall is now
  also put up on a home network that has a private IPv6 prefix of its own (`fd..`), where its rules were refused.
- Sharing positions and markers between phones with the Fieldmap Android app, through the box and off until the
  owner switches it on (Devices page): at home for every phone on the box's network, away from home for the paired
  ones. Positions are held in memory only; shared markers are kept in `data/share/`. No new port, no sign-in, no
  outside service. After `git pull`, run the installer again as under "Updating".
- Remote access for the Fieldmap Android app, off until the owner switches it on: phones paired on the box's
  network can use the maps from anywhere. The box opens a port on its own router (UPnP, NAT-PMP, IPv6), lets in only paired phones through a
  gateway that serves only what the app needs, and puts a firewall on itself. No account or outside service. A new
  **Devices** page in the header switches it on and off, pairs phones and removes them.
  `./scripts/install.sh --no-remote` leaves it out.
- TAK tile addresses end in `.jpg` for the maps that fill the whole picture (the overlay stays `.png`), and
  `config.json` sets JPEG quality 60: about a fifth of the size of PNG tiles. `.png` addresses keep working.
- One look and one header for every page: Maps, Print a map and Map builder link to each other, follow the
  device's light or dark setting, and can carry a Home button back to a landing page of your own (`homeUrl` in
  `print/public/config.json`). The shared files are in `ui/`.
- The Maps page (`/`, or `/maps/` behind Internet-in-a-Box) replaces TileServer GL's front page: the map itself
  with a menu of the styles, starting on the area the base map covers, and the tile addresses for TAK clients
  under "Use in another app". Browsers without WebGL 2 get the same maps as pictures drawn by the server.
- Print tool on a phone: the folded panel stays at the bottom. Map builder on a phone: the layer list and the
  space table fit the screen.
- Builds run at low CPU priority, so the maps stay usable while they run.
- OpenStreetMap extracts are downloaded anew after 30 days, or at once with the map builder's "Get the newest map
  data" box (`OSM_REFRESH=yes`); the page shows how old the data on the device is.
- Print tool: save the markers, arrows and shapes to a GeoJSON file and load them again (also from other map
  software).
- Print tool: the list page is now a key page, with the map symbols the sheet shows at the top.
- US interstate, US highway and state route shields were drawn at half size in the high-resolution sprites (the
  ones printing and sharp screens use); fixed in `sprites/topo@2x.png` and `sprites/usgs@2x.png`.
- Map builder: "Repeat the last build" fills in the last build's choices; downloads that break off are retried, and
  damaged 1 m elevation tiles are found and downloaded again.

- Terrain builds follow the region's Geofabrik outlines instead of its box (no neighbouring countries), skip
  known open-sea cells, handle the 180° line, print size and time estimates first, and write hillshade as lossy
  WebP by default. `regions/us-all.env` builds the whole world at low zoom plus all 50 states; `build-usdata.sh`
  takes the wider side of a box across the 180° line. The terrain disk checks run after the elevation download
  and count only cells with land.
- `scripts/install.sh`: one command installs or updates everything and keeps it running across reboots, the map
  builder page included, which is at `/mapadmin/` beside the print tool.
- Map builder page (`scripts/admin.sh`): choose regions on a world map, tick the layers, see the disk space and time
  the build needs, and start it from the browser. `build-region.sh --staged` (which the page uses) swaps all new
  files in together at the end and leaves the old ones in place if the build fails.
- `DEM_SOURCE="usgs"`: contours, hillshade and elevation tiles from the USGS 3DEP 10 m bare-ground data in the
  United States, with Copernicus wherever USGS has none. `build-detail.sh` / `DETAIL_BBOX`: one small area of
  hillshade from the USGS 1 m lidar data, as its own tile set (`hillshade-detail.mbtiles`) over the hillshade.
- Contours are computed one elevation cell at a time, in parallel, and a stopped build resumes (the tiling too):
  under half the time and about a third of the working space of the earlier whole-region pass, with the same lines.
  Hillshade is shaded in chunks in memory: the same pixels with a third of the working space.
- Terrain analysis in the print tool: viewshed and VHF/UHF radio coverage from a point, point-to-point profiles,
  printed on sheets and atlases with a collar strip and an optional profile page; `build-elevation.sh` writes the
  elevation tiles it uses.
- Print styles: `topo-usgs` (USGS-quadrangle look, generated by `tools/make-topo-usgs.py`) with print-scale bands,
  English-only labels in both print styles, and a Map style menu in the print tool.
- Print tool: circles with an exact radius, rectangles and polygons, with imperial or metric units.
- Magnetic model updates: a notice before the model runs out, an update button, and `tools/wmm-update.py` with
  NOAA plus two mirrors; the model now loads from `data/wmm/` without a rebuild.
- Print tool: Layers panel (group switches, black-and-white ink, hillshade and contour controls, grid lines),
  credit line built from the data sets in use; moved from `/print/` to `/mapprinter/`.
- Extra data: `build-extras.sh`, part of the default build (OSM power, pipelines, barriers, towers, landmarks, large buildings, exits,
  runways) and `build-usdata.sh` (FAA obstacles, GNIS names, NGS survey marks, PAD-US access, FEMA flood zones).
- Builds: world layer for zoom 0-8, single-language labels, download mirrors, disk-space checks, region files.
- Raspberry Pi: one-step `install-pi.sh` with a memory cap for the tile server, restarted when its inputs change.
- `tools/hillshade-webp.py` to shrink hillshade files.

## v1.0.0

- Merged the tile server, the data builders and the print tool into one repository (previously `tileserver-starter`
  v0.3 plus a separate print tool).
- New `web` service: nginx fronts TileServer GL and serves the print tool at `/print/`, built in the image.
- New `topo-print` style.
- Print tool: five paper sizes, tiled rendering for large sheets, markers and arrows, list page, atlas mode with cover
  and index pages.

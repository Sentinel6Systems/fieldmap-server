# How fieldmap-server works

Design notes, security details, limits and test results. For step-by-step instructions, see the
[user guide](user-guide.md); for scripts and options, see the [reference](reference.md).

## Map Builder

A build from the page writes a region file, `data/admin/region.env`, and runs `build-region.sh --staged` with it:
the same scripts as by hand.

- **New files replace the old ones; they are not merged into them.** A device that holds one country and builds
  another then holds only the other, so the page says this before the build starts. Layers that are not ticked stay
  as they are.
- The new files are written to `data/incoming` and moved into `data/` together when every step has finished, and
  the tile server is then restarted (or started, the first time). Until then, and if a step fails or the build is
  stopped, the maps in use stay untouched. The steps that did finish are kept: starting the same build again
  carries on where it stopped (a different selection starts afresh). The page keeps the last build's choices:
  **Rebuild** (or **Repeat Last Build** in step 4) fills them back in and asks before it starts.
  **Reset** in step 4 takes every region off and sets the layers and options back to the first visit's.
- The estimate is made before anything is downloaded, from the bundled list of regions (`admin/regions.json`:
  size of each OpenStreetMap extract, number of 1° elevation cells with land, land area) and the same rates as the
  build scripts' own checks. It is on the safe side; the build scripts still run their own checks at each step.
  It follows every change on the page, and the free space on the device. The steps run one after another, so it
  counts the working room of one step at a time. Elevation data that earlier builds downloaded for the chosen
  regions, and what a build that did not finish left behind, are already on the device and not counted again.
  The sharper terrain (USGS 10 m) needs roughly ten times the space of the standard one, mostly for the download
  (about 0.35 to 0.5 GB per 1° cell) and the contour lines' working room; when it is most of the total, the page
  says what the standard terrain would need.

## Aerial imagery

Orthophotos of drone flights, imported one by one into one imagery layer that the `aerial` style draws
(`scripts/imagery.sh`, `tools/imagery.py`, the Map Builder's **Aerial Imagery** card). Commands, files and settings
are in the [reference](reference.md#aerial-imagery).

- **One file per flight, one merged file.** `data/imagery/items/<id>.mbtiles` holds the tiles of one flight at every
  zoom, see-through outside the photo. These files are the source. `data/imagery.mbtiles`, which the tile server
  reads, is made from them and can always be made again. This is why a flight can be removed or put in another
  order, and why the server does not keep the GeoTIFF.
- **The merge rule.** Tile by tile, with one rule at every zoom: of the flights that have the tile, the one with the
  newest flight date is on top (on the same date, the later import), and the older ones show where it is
  see-through. A tile that only one flight has is copied as it is. Only tiles where flights meet are put together
  and encoded again, always from the flights' own tiles, never from the merged ones, so nothing degrades with time.
- **An import costs only the new flight.** It touches only the tiles of that flight, whatever the size of the layer.
  Removing a flight, or changing its date, works the same tiles out again without it, or in the new order.
- **Low zooms.** Every flight has its own tiles down to zoom 10, so a layer of many small flights shows from far,
  and a far-out tile over two flights is their two overviews laid together by the same rule.
- **The blend.** Where flights overlap, the upper one does not end in a hard line: it fades into the one under it
  over the last `IMAGERY_BLEND_M` meters (10) before its own edge. Each flight has a weight for that: 0 at the edge
  of its picture, 1 from that distance inside (at most an eighth of the photo's shorter side). It is worked out one
  time, from the photo's outline at a small size, and kept with the flight's tiles (one value for each 4 x 4 pixels,
  only for tiles where it is not 1 all over). Over a flight with weight u, the upper one with weight w counts
  max(w, 1 - u): it also takes over fully where the lower one ends, and nothing jumps at either edge.
- **The change is made in place, then the tile server restarts.** A change is written to `imagery.mbtiles` in one
  SQLite transaction, while the tile server goes on reading the file, and then to the list. The tile server reads a
  file's area and zooms at its start only, so it is restarted after each change: by the Map Builder itself, or by
  hand after the script. The tile addresses stay the same while the picture changes, so the web front tells browsers
  to ask again each time (`Cache-Control: no-cache` for the imagery tiles and the Aerial style's raster tiles).
- **A run that was killed.** The merged file keeps, in its metadata, the flights it was made from. When that is not
  what the list says (a run killed between the two), the next run makes the merged file again from the list, and the
  card shows **Rebuild Imagery Layer** until then. A run killed inside the transaction leaves SQLite's journal beside
  the file; the tile server reads from a read-only folder and cannot take the half-written change back itself. So
  every run of the importer opens the file for writing first, and the Map Builder service does the same at its
  start, before each job, after a job that failed or was canceled, and when it finds that a job's process is gone;
  it then restarts the tile server.
- **A lost list or a lost flight file.** Each flight's file also keeps its own entry of the list in its metadata. A
  missing or unreadable `index.json` beside flights' files is refused: it does not mean "no flights", and nothing is
  deleted. `imagery.sh rebuild` then writes the list again from the files. A flight whose own file is lost is named
  in a refusal; `imagery.sh remove <id>` takes it out of the list, and the layer is made again from the others.
- **One lock with the builds.** The script and the Map Builder's imagery job hold `data/admin/build.lock`, the lock
  of the build scripts, Free Up Storage and Software Update. So a map build, a change of the aerial imagery, a
  cleanup and an update never run together, from the page or from the command line. The imagery job has its own
  record and log; the record of the last map build stays as it is.
- **The Aerial style** is generated (`tools/make-aerial.py`) from two styles that are there already, bottom to top:
  the ground of `topo-usgs`, the imagery, the roads, trails and railways of `overlay`, the names of `topo-usgs`. So
  the roads are drawn one time for the complete map, on the photo and off it. Water names come from `topo-usgs`
  only; with `overlay`'s as well, a river had its name two times.
- **The map** gets the list of the orthophotos (id, name, flight date, bounds, outline) with the Map Builder's open
  answer for **Map Data**, and draws the outlines from it. A request that fails changes nothing on the page. A name
  is a person's own text and is handled as data, never as markup.

### Limits

- **Position.** The server puts an orthophoto where its file says. Without ground control points, that can be a few
  meters off: roads and names drawn from OpenStreetMap, and a second flight, may then not line up exactly. A wider
  blend hides a color difference better, but shows a double picture where two flights are not aligned.
- **Color.** The server does not match the colors of flights. Different light or seasons show where flights meet.
- **Files.** Only GeoTIFF, 8-bit, 3 color bands or 4 with transparency, at most 10,000,000,000 pixels.
- **Paper.** A sheet is printed in the Aerial style when it is the selected style. It takes longer than a
  topographic sheet, because the print tool loads the orthophoto tiles one zoom level deeper for paper.
- **No contour lines** in the Aerial style.

### Security notes and tests

- **The orthophoto is a file from outside.** Only GDAL's GeoTIFF driver may open it (a VRT could name any file on
  the machine), GDAL reads and writes no side files beside it (`GDAL_PAM_ENABLED=NO`,
  `GDAL_DISABLE_READDIR_ON_OPEN=EMPTY_DIR`), and the container that reads it has no network and the build's memory
  limit. A name with no folder is a file in `data/imagery/incoming/`, never one in the working folder, and only a
  file in that folder is deleted after its import.
- **The upload** is for a signed-in page only (the Access Code when one is set), and the request must name this
  server as its origin. The file name is checked against a fixed rule before anything is written, the size against
  `IMAGERY_MAX_UPLOAD_GB`, and the free storage at every part. One upload is one sender's: a random token from the
  server, which only that browser has, is needed to add to it, to learn how far it is, and to delete it while it
  arrives. Half a part never counts, and a part that arrives too slowly is dropped, so a stalled sender does not
  hold the upload.
- **Nothing a browser sends is read as a command.** A file name, an id, a date and a name reach the script each as
  one argument, never through a shell, and none can be read as an option (see the
  [reference](reference.md#in-the-map-builder)).
- **The outlines are open like the map.** Anyone who can open the map can read the name, the flight date and the
  outline of each orthophoto. The names of the uploaded files and the sizes stay in the Map Builder.
- **Storage.** The importer refuses a photo that cannot fit, from its pixels and not only from the size of its file
  (a file of repeating content is small), and stops before the drive is full.
- Back up `data/imagery/`. The GeoTIFF files are not on the server.
- Tests: `python3 -m unittest tools/test_imagery.py tools/test_aerial_style.py tools/test_admin_server.py` (the
  first needs GDAL's Python bindings; orthophotos are made up in the tests), and `print/test/imagery.test.mjs` and
  `print/test/layers.test.mjs` for the map. They cover the merge rule, the blend, the repairs after a killed run, a
  lost list and a lost flight file, the storage refusals, the upload with its token, the jobs and their cancel, the
  script with a stand-in for Docker, and the generated style. Not yet tried: the pages in a browser, a running tile
  server and nginx, a Raspberry Pi, the memory of rendered Aerial tiles under `TILESERVER_MEM_LIMIT`, and the look
  of JPEG tiles of a photo in a TAK client.

## Software Update

**Admin** › **Software Update** (`admin/update.html`, `tools/admin-server.py`, `tools/updater.py`) pulls the clone
and runs the installer from a button. The button ends in root running an installer, so what can reach it is small:

1. **The press carries nothing.** `POST /api/update` is a JSON request like the others (same sign-in as the Map
   Builder: the Access Code when one is set; same sender check) and its body is never read. The page only touches
   `<data>/admin/update-request` (the Map Builder's own folder). It is refused while an update runs, while a build,
   a change of the aerial imagery or Free Up Storage holds the build lock, and when the clone has changes of its own
   or has diverged.
2. **A path unit starts a fixed service.** `fieldmap-update.path` watches that one file and starts
   `fieldmap-update.service`, a root oneshot with one `ExecStart`:
   `python3 /usr/local/lib/fieldmap-server/update-run run`. There is no sudo rule, no listening port, no change to
   the firewall, and the web page does not run as root.
3. **The program is a root-owned copy.** `scripts/update-setup.sh` (run by both installers, as root) writes
   `tools/updater.py` there with the clone, its owner and the data folder fixed in it, mode 755, owned by root. It is
   self-contained (standard library only), so root imports nothing from a folder that someone else can write, and an
   update that replaces files in the clone cannot change the running copy; the installer makes a new copy when it
   ends. The unit files are root's, in `/etc/systemd/system/`.
4. **The run chooses everything itself.** It takes the build lock first (the lock builds, changes of the aerial
   imagery and Free Up Storage hold, so they and an update refuse each other), then runs `git fetch` and `git merge --ff-only @{u}` as the clone's owner
   (`runuser`, with the owner's home: never as root, so the clone's own git settings and hooks run as the owner), and
   stops on a dirty clone (tracked files changed), a diverged one, no branch or no upstream. The installer is the one
   `.env` names: `scripts/install-nginx.sh` when `FIELDMAP_NGINX_DIR` is set, else `scripts/install.sh` (with
   `--no-remote` when remote access was left out). No address, branch or path comes from the request.
5. **Status and log are root's.** The run writes `status.json` and `log` in `/var/lib/fieldmap-server/update/`, a
   folder only root can write in. The data folder belongs to the Map Builder's user, so root writes nothing there
   (but the lock file, opened without following links). The page reads them; the page's "running" also needs
   systemd to say the service is active, so an update that was cut short shows as interrupted.

A run by hand and a run by Software Update must agree on what changed, or one of them rebuilds and restarts what the
other left alone. The installers compare sums of each part with the last run's, and file names sort differently in
different locales (`package.json` before `package-lock.json` in en_US.UTF-8, after it in C). So `scripts/common.sh`
sets `LC_ALL=C` for every script that keeps a sum, and the tile server's sum is one function, `tileserver_sum`;
`tools/test_install_env.py` checks the sums in both. Node.js's version is part of the map's sum on purpose: the unit's
`PATH` (`/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin`) is what `sudo` uses on Debian, but a Node.js in
a place only a user's shell finds (nvm, `/snap/bin`) would make the two disagree.

What this does not change: the account that owns the clone is already trusted like root on these machines (it is in
the `docker` group, and it runs the installer with sudo by hand), and an update runs code from origin as root, as a
`sudo ./scripts/install.sh` after a `git pull` does. The path above keeps a *browser* from choosing anything.

`scripts/install.sh` refuses to run as root, because it is meant to be run by the clone's owner, who asks sudo for the
steps that need it. The unit sets `FIELDMAP_UPDATE_RUN=1`, which lets it run as root; the steps that write the
clone's own files then run as the owner (`as_owner`, a no-op for the owner), as `install-nginx.sh` always did.

Install types: a PC or a Raspberry Pi with `install.sh` (Docker web front), and a server beside the machine's own
nginx with `install-nginx.sh`, both with systemd and the Map Builder. A server without systemd, set up with
`--no-builder`, or without a git clone, has no Software Update: the page is not there, and the guide says to update by
hand. Tests: `tools/test_updater.py` (version, dirty and diverged clones, the run against a throwaway origin, the
lock, the installed copy) and `tools/test_admin_server.py` (the page's side).

## Terrain analysis

The print tool's terrain tools run in the browser, in a web worker, from the server's elevation tiles
(`data/elevation.mbtiles`). No internet is needed. The model in detail:

- **Viewshed**: what can be seen by eye from a point. Place the observer (tap **Place**, then the map; drag it to
  move it), set the observer's height above ground (6 ft standing) and the target's (0 ft = can I see the ground there;
  presets 6 ft person and 30 ft building, or any value) and a radius of 1 to 50 km. The overlay shows the ground that
  is visible, and with a target height also where the target is visible but the ground beneath it is not.
- **Radio**: where a handheld, vehicle or base radio can likely reach on VHF and UHF. Frequency presets: MURS 151 MHz,
  2 m amateur 146 MHz, GMRS/FRS 462 MHz, 70 cm amateur 440 MHz and 915 MHz ISM (LoRa, Meshtastic), or any frequency
  from 30 to 3000 MHz; antenna heights handheld 5 ft, vehicle roof 6 ft, mast 30 ft or any value (the receiver's height
  applies to every place on the map). Each place is classed by its path from the transmitter: **clear** (line of
  sight with 60 % of the first Fresnel zone clear), **marginal** (line of sight, Fresnel zone partly blocked),
  **diffraction** (one ridge in the way: extra loss by single knife-edge diffraction, ITU-R P.526, at the worst
  obstacle) or **blocked** (more than 20 dB, or two or more ridges cut the line of sight). Under **Link Budget**
  (transmit power, antenna gains, cable loss, receiver sensitivity; the defaults are a 5 W handheld with its stock
  antenna) the map is colored by link margin instead: received level = power + gains − cable loss − free-space loss
  (ITU-R P.525) − diffraction loss, against the sensitivity, in four bands: comfortable (20 dB or more to spare),
  workable (10-20 dB), unlikely (0-10 dB), none. CB and HF are not offered: their ground wave and skywave are outside
  this model.
- **Line A to B** (both modes): an elevation profile between two points, with the earth's curvature drawn as a bulge,
  the straight sight line or radio path between the antennas, for radio the 60 % and 100 % first Fresnel zone, and the
  worst obstruction marked (also on the map). Read-outs: distance, bearing (true and magnetic), clearance at the worst
  point as a share of the Fresnel zone, free-space and diffraction loss, and the link margin when a budget is set.
- **Advanced**: the earth's curvature with refraction is an earth of k × 6,371 km: k = 7/6 for sight and 4/3 for radio
  by default.
- Heights and distances follow the **Units** setting (feet and miles, or meters and kilometers); points are shown in
  MGRS and latitude/longitude. Settings and points are remembered with the other print settings.
- **On paper**: the overlay, the radius ring and the points print on the sheet and on every atlas page and the index
  (the Layers panel switches them off under "Terrain analysis"; in black and white the overlay prints as hatching and
  stipple, not a tint). The collar gets a strip with the inputs (mode, heights, frequency, radius, k, the link budget),
  a legend or the line's read-outs, the date of the elevation data and its notice. **Print the profile as an extra
  page** adds the A-to-B chart and read-outs after the map, like the list page.

### Limits

The limits are also stated in the panel and on paper. It is a simple terrain-only model: no trees, buildings or clutter
loss, no ground reflection, no ducting, and only single-edge diffraction at the worst obstacle. Real coverage is
usually worse in forest and towns. It is an estimate for planning, not a guarantee. The elevation data is Copernicus
GLO-30, a surface model at 30 m: it holds some of the height of forest and large buildings, smoothed, and none of
anything smaller. A more complete radio model is Longley-Rice (the Irregular Terrain Model, ITM); NTIA's reference
implementation is public domain, and adding it, compiled to WebAssembly, is a possible later step. It is not built.

### How it is computed

The worker fetches the elevation tiles around the point (cached for the session), resamples them to a
square grid in meters around the point at the data's resolution (about 30 m at zoom 12), and runs an R2 viewshed (a
ray from the observer to every edge cell; each cell takes the answer of the ray passing closest to its center) or, for
radio, radials from the transmitter one grid cell apart at the edge, testing the path to every point on them. Radio
work grows with the cube of the radius, so past about 30 km its grid coarsens to radius / 1000 (50 m at 50 km).
A viewshed always uses the data's resolution, so at 50 km it has four times the cells of 25 km and takes longer. Moving a point
or changing an input cancels a run in progress. Measured on a desktop browser (a mid-range phone is perhaps three
times slower; not measured on one): viewshed 10 km 0.2 s, 25 km 0.8 s; radio 10 km 0.9 s,
25 km 1.6 s (before the finer radio grid). Radio at 50 km (31 mi) took 9 s in a desktop
browser with a radius / 800 grid; at radius / 1000 it is about twice that, nearer 18 s.

**Checks** (`cd print && npm test`, Node 22 or later): synthetic terrain with a known answer (cone, conical pit, pit with
vertical walls, single ridge, the radio horizon over flat ground) and the formulas against ITU-R P.525 and P.526 worked
values. Against `gdal_viewshed` on the same 30 m grid, 10 km radius, two areas (flat coastal plain, ridge and valley),
three observer and target settings: 98.8-99.95 % of the cells agree, and the visible areas overlap 82-91 %
(intersection over union); the differences are cells at the edges of visible areas, where the two algorithms
interpolate differently. Built from the tiles instead of the source, the agreement drops by at most 0.3 points. To
repeat it: `tools/viewshed-compare.py` (in the tool container) and `print/test/compare-viewshed.mjs`. A radio profile
across a ridge checked by hand from the source elevation data: diffraction loss 10.5 dB by hand, 10.4 dB in the tool
(the difference is the tiles' 30 m resampling).

## Magnetic model updates

The print tool has the World Magnetic Model built in (WMM-2025, valid to November 2029) and works out declination
for the day you print, so the angles move with time on their own. A model is published every five years. From
180 days before the model in use runs out, a notice at the top of the panel says so, with an **Update magnetic
model** button. The button asks the server's update service (`tools/wmm-update.py serve`; the `wmm` container, or
`fieldmap-wmm.service` on the Pi) to download a newer model. It tries these sources in order:

1. NOAA NCEI, the publisher: the coefficient file and NOAA's official test values
2. PyPI, the `pygeomag` package: a copy of NOAA's coefficient file
3. npm, the `geomagnetism` package: the coefficients as JSON

A downloaded model must pass NOAA's test values (when the download has them) and agree with the model it replaces,
then it is written to `data/wmm/wmm.json`, which the print tool loads at start-up. No rebuild is needed. If NOAA
answers with nothing newer, nothing changes. Without Internet, or when no source answers, the model you have stays
in use, even past its end date: declination is then carried forward at the model's last rate of change, and the
sheet's collar says the model has expired.

## Contour interval

The contours are a fixed set built from the elevation data (`build-contours.sh`: 40 ft with 200 ft index lines,
or meters), and the Layers panel can thin them to index lines only. A contour interval chosen per sheet from the
terrain (about 2.4 mm apart on paper for "sparse", 1.2 mm for "full", rounded to a standard interval and printed
in the collar) would need contour lines computed in the browser from an elevation tile set. That is not built: a
phone would have to fetch and trace elevation tiles for every page of an atlas, and the Pi would serve a third
large tile set. The planned route is two or three pre-built contour sets (for example 20, 40 and 100 ft) and a
choice per scale in the print tool.

## Remote access

- **Pairing with a join code, on the home network only.** The owner's **Add Device** makes a join code for one
  device: 8 characters (about 40 bits), valid for 10 minutes and one use, kept in memory only. The QR code and link
  carry it after `#` in the join page's address (`/join/#CODE`), the part a browser never sends, so no server log
  holds it; the service never writes a code to its log either. The app makes a key in the device's key store (the
  private half cannot be read out again) and sends it with the code (`POST /mapremote/join`); while remote access is
  on, the server gives it a certificate for that key. The server is its own certificate authority; its key stays in
  `data/remote/`. Only callers on the local network are answered: a request from outside, or one that came through
  any proxy or tunnel, is refused. Five incorrect codes from one address lock it out for 10 minutes; 20 incorrect
  codes from anywhere within 10 minutes close every open code.
- **The router opens one port.** The server asks the home router to forward a random outside port to its gateway,
  the way games and video calls do (UPnP or NAT-PMP), renews it every quarter of an hour, and notes the address
  the router has outside. It also offers its own IPv6 address, which needs no forwarding, and opens the router's
  IPv6 firewall where the router lets it (UPnP IGD 2). The device learns all these addresses whenever it is home.
- **The gateway lets in only paired devices.** It is an nginx container that refuses everyone without a
  certificate this server issued, checks every request against the list of paired devices, and serves only what the app
  needs: styles, fonts, symbols and data tiles, the routing data, the route service (`/routing/route`, with the same
  checks as the web server; no route cache of its own), and the few sharing addresses (below). Not the
  pictures the tile server draws, not the print tool, not the Map Builder, nothing else. It limits connections per visitor. Its nginx image is pinned by its digest; nginx's security fixes come with an update of this repository.
- **A firewall on the server itself** (see [Firewall](reference.md#firewall) in the reference) lets nothing in from outside the local network
  and VPNs but the gateway, and answers nothing else. Devices at home, and the server's own connections out, are not
  affected. Where the machine has an iptables firewall already (ufw, for example), the gateway's port is let
  through it too, only while remote access is on; a firewall that reads a ports file is told instead.
- **Nothing gives the server away.** The names in its certificates are random letters.

### Security notes and tests

- Anyone who can open the Devices page can press **Add Device**: on an open hotspot, set `REMOTE_PIN`, which the
  Admin pages (and Add Device) then ask for. A join code itself needs no access code: it is the owner's word for one
  device. A VPN into the home network counts as the home network.
- Joining runs over the home network unencrypted: it assumes that network is trusted at that moment. A join code
  seen by someone else on it can be used by them instead, within its 10 minutes; the Devices page shows who joined.
- A device that was removed is told so the next time it tries from outside, and can be paired again at home.
- The server's firewall closes SSH (port 22) to callers from outside the local network. From the local network, and
  through a VPN into it, SSH works as before. If you log in to the server from outside directly, put
  `REMOTE_FIREWALL_ALLOW=22` in `.env` **before** you update, then run `sudo ./scripts/firewall.sh apply`.
- Back up `data/remote/` with the server. If it is lost, every device has to be paired again.
- The service is `tools/remote-server.py` with `tools/portmap.py` (Python's standard library, `openssl` and `ip`),
  run by `fieldmap-remote.service`. Tests: `python3 -m unittest tools/test_remote_server.py tools/test_portmap.py tools/test_netbird_isolation.py` (network isolation against a fake NetBird API).
- What it shares with the sharing and push-to-talk services (who is local, rate limits, files written to the disk at
  once, the JSON plumbing) is `tools/servicekit.py`. Tests: `python3 -m unittest tools/test_servicekit.py`.
- NetBird: tested against a self-hosted NetBird server (v0.83.1) in containers, with the whole server (systemd, Docker,
  the installers) in a container and a second NetBird member as the device, direct and through NetBird's relay; not
  yet against NetBird's cloud or over a real Starlink line.
- Tested against a pretend router (UPnP and NAT-PMP) and in containers (the firewall), not yet on many real
  routers. If yours behaves differently, `./scripts/remote.sh status` and `journalctl -u fieldmap-remote` say what
  it answered.

### NetBird

- **NetBird is only the road; the lock stays the same.** Devices reach the same gateway, with the same certificate,
  at the server's address in the NetBird network. A member of the NetBird network without a certificate of this server
  gets nothing. NetBird carries only TLS that it cannot read.
- **The setup key is a secret, and only paired devices get it:** in the answer to joining (`POST /mapremote/join`, to a
  device that gets a certificate, on the local network) and through the gateway with a paired certificate (`GET /mapremote/netbird`). Not in
  `/mapremote/info`, not in a log, not on the page after it was saved. It is kept in `data/remote/netbird/setup-key`
  (only the owner of this folder can read it).
- **The client is NetBird's own container** (`netbirdio/netbird`, the `netbird` service in the compose files, profile
  `netbird`; x86 and ARM). It is not downloaded until the owner presses **Connect**; `fieldmap-netbird.path` then runs
  `./scripts/remote.sh netbird-apply` as root, which starts or removes it. It runs on the machine's own network with
  only the right to change network settings, on its own interface `nb-fieldmap`, with NetBird's DNS, routes, firewall
  changes, IPv6, SSH server and remote jobs off (`tools/netbird-run.sh`). Its identity is kept in
  `data/remote/netbird/state/`, so it comes back after a restart with the same address. Its image is pinned by its digest like
  the gateway's. A container (not NetBird's package) keeps everything of NetBird inside this folder and out of the
  machine's package list, and it updates with the rest.
- **Use a NetBird network made only for the server, or network isolation.** A new NetBird account lets all its
  members reach each other (the **Default** policy, All to All). Each paired device becomes a member.
- **Network isolation** (`tools/netbird_isolation.py`) gives each server its own segment in a shared account: groups
  `fieldmap-server-<id>` and `fieldmap-devices-<id>` (`<id>` random, made once), one policy `fieldmap-<id>` (device
  group to server group, one direction, TCP, the gateway port only), and a reusable device setup key whose
  auto-group is the device group (365 days, 100 uses). NetBird gives a peer only the peers a policy links it to, so
  a device's network map holds its own server and nothing else: no device-to-device rule (sharing goes through the
  server) and no server-to-device rule. The group comes from the key inside NetBird; nothing a device sends
  chooses it. The server's own firewall and the gateway's certificate check stay as the next two locks.
- **The NetBird token is used once.** Creating setup keys needs NetBird's Admin role (Network Admin may not), and an
  Admin token can change the whole account, every other server's segment included (NetBird cannot limit a token to
  some groups). So the owner pastes one per run (`POST /phones/netbird/isolation`, local network and access code
  only); it lives in memory for that request and is never written to a file, a log or an answer. A check needs only
  a token that can read (Auditor). What a run did is kept in `data/remote/netbird.json` under `isolation` (ids,
  names, times, results); the device key in `data/remote/netbird/setup-key` as before.
- **Runs are safe to repeat** and never take over a group, policy or key with our name that this server did not
  record. The server's peer and the devices are found by their NetBird address (unique in an account; the API gives
  no public key): the gateway notes the address each paired certificate comes from over NetBird. Names are never
  trusted. Nothing is ever taken out of a group, and no policy but our own is changed.
- **The check** reads the account: any enabled policy other than ours that names our groups, the All group, or one
  of our peers directly makes the page say **Not Isolated** (the Default policy by name); so do a missing or
  changed own policy, a changed gateway port, or another peer in the server group (a copied installation). A failed
  run, a check older than 30 days, or a new server address never shows as verified. Warnings: device-group peers
  that are not paired any more, devices not matched yet, peer approval, peer expose, the device key near expiry.
- **Known limits:** a removed device stays a NetBird peer until the owner deletes it (no token is kept to do it); the
  check reads policies, it sends no test traffic; it runs only when the owner pastes a token; devices that joined
  before isolation are moved only after they connected through NetBird once (with Default still on, or by hand).
- **A lost device:** press **Remove** on the Devices page (the server then refuses it at once), delete it under
  **Peers** in the NetBird dashboard, revoke the setup key there, and give the server a new one (**Change Setup Key**,
  type the new key, **Connect**). Devices that joined before keep working with the identity they have. NetBird does not check
  a new key for a server that is a member already; the page then asks you to see that the key shows as valid in the
  dashboard.

## Sharing positions and markers

- **Its own small service**, `tools/share-server.py` (Python's standard library), run by `fieldmap-share.service`
  apart from the one that pairs devices. It takes what devices send, so it is shut in: it may write only
  `data/share/`, cannot read `data/remote/` (the server's certificate authority and its list of devices), talks to
  nothing but this machine, and has a ceiling on its memory.
- **No new port.** At home the app asks the server's web server, at `/mapshare/`. The service answers only callers
  on the local network there, and refuses a request that came through any other proxy or tunnel. From outside,
  the gateway passes on exactly the [sharing addresses](reference.md#sharing-interface), for paired devices only, a few small requests a second each.
- **Everything is checked and limited:** each field of a position and of a marker, 2 kB for a position and 8 kB
  for a marker, at most 100 people and 2000 markers, and a limit on how often one device may ask.
- **Nothing about people goes into the log:** no names, no places, no addresses.

### Security notes and tests

- **There is no sign-in.** While sharing is on, any device on the local network can read the positions and send
  one, under any name. Leave it off on a network that strangers can join. From outside, only paired devices can.
- Sharing is part of the Devices set-up (`./scripts/remote.sh setup`, run by the installers): a server installed with
  `--no-remote` has neither. `./scripts/remote.sh status` says whether it is on.
- With `REMOTE_PIN` set, the switch asks for the Access Code like the rest of the Devices page.
- Back up `data/share/` if the shared markers matter.
- Tests: `python3 -m unittest tools/test_share_server.py`. Tested with curl against the web server and the gateway
  in containers, not yet under systemd on a real server.

## Push-to-talk

- **A relay, not a phone exchange.** The app encodes the voice as Codec 2 (mono, 3200, 1600 or 700 bit/s, the user's
  Voice Quality) and sends the packets over one WebSocket; `tools/voice-server.py` passes them on to the devices
  that listen, and writes them into a `.c2` file. It never decodes sound, so a Raspberry Pi carries many devices, and nothing has to be downloaded or
  compiled. Python's standard library, like the sharing service.
- **The map listens too, in the browser.** Comms has a listen-only part: it connects to the same WebSocket as a device that
  never talks, and decodes the voice itself, with Codec 2 compiled to WebAssembly (`print/public/codec2.wasm`, 226 KB). The
  file is built from Codec 2's own C sources (`print/codec2/`, `scripts/build-codec2-wasm.sh`) and committed with a checksum
  and a test, so a server needs no compiler and the installers stay as they were; the server still never decodes.
- **No new port, no UDP.** The WebSocket goes over the same web server at home (`/mapvoice/`) and the same gateway
  from outside as everything else, so it works through the server's firewall and through either remote connectivity
  method (port forwarding or NetBird, which lets only the gateway's port in). WebRTC or Mumble would each need ports
  of their own (UDP, or a TURN relay), another set of firewall and NetBird rules, and, for Mumble, a second set of
  accounts and certificates beside the paired devices'.
- **Like a radio.** One person talks at a time to everybody, and to each person; whoever asks while the floor is
  taken is told who has it. A transmission ends after 60 seconds, or 2 seconds after its last packet (a stalled
  network). A device cannot send sound faster than it speaks.
- **Its own service**, `fieldmap-voice.service`, shut in like the sharing service: it may write only `data/voice/`,
  cannot read `data/remote/` or `data/share/`, talks to nothing but this machine, and has a ceiling on its memory.
  A slow device gets its own queue and loses its own sound; it never holds up the others.
- **Recordings**, kept for a week (and at most `VOICE_MAX_MB`), so that a device that was away can play what it
  missed. Nothing about people goes into the log.

### Security notes and tests

- **There is no sign-in at home**, as for location sharing: while push-to-talk is on, anyone on the local network can
  talk, listen, and play the recordings. From outside, only paired devices can. Leave it off on a network that
  strangers can join, and delete the recordings (Devices page) when they should not stay.
- The gateway checks a device's certificate when the WebSocket opens. The service closes a connection from outside
  after 10 minutes, at a moment nobody talks on it, so that the check runs again: a removed device, or remote access
  switched off, ends an open connection within that time (other requests are refused at once).
- Everything is limited: 100 devices, 4 connections per paired device and 25 per address at home, one transmission a
  second, packets of whole Codec 2 frames, at most 1 s (400 bytes), JSON messages of at most 1 kB, no fragments.
- Tests: `python3 -m unittest tools/test_voice_server.py` (real WebSockets against the service in the test
  process, the Codec 2 frames, the floor, the limits, the recordings and their `.c2` header).

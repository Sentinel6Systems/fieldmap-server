# fieldmap-server user guide

This guide covers the everyday tasks, step by step. The server also shows the same guide on its **User Guide**
tab, so you can read it with no internet. Scripts, options and file formats are in the [reference](reference.md);
design and security notes are in [how it works](how-it-works.md).

In this guide, the **server** is the machine that runs fieldmap-server. A **device** is an Android phone or tablet
with the Fieldmap app. The **local network** is the Wi-Fi or wired network the server is on.

## Contents

1. [Set up the server](#set-up-the-server)
2. [Build maps](#build-maps)
3. [Aerial imagery](#aerial-imagery)
4. [The map](#the-map)
5. [Markers, arrows and shapes](#markers-arrows-and-shapes)
6. [Routes](#routes)
7. [Print a map](#print-a-map)
8. [Use the terrain tools](#use-the-terrain-tools)
9. [Install the app and add a device](#install-the-app-and-add-a-device)
10. [Location sharing](#location-sharing)
11. [Messages](#messages)
12. [Push-to-talk](#push-to-talk)
13. [Remote access](#remote-access)
14. [Update the server](#update-the-server)
15. [Back up the server](#back-up-the-server)
16. [Troubleshooting](#troubleshooting)

## Set up the server

You need a Linux machine (x86-64 or ARM64): Debian 13, Ubuntu 24.04 or Raspberry Pi OS (64-bit). Building maps on
the server itself also needs plenty of RAM and disk space (see [Disk space](reference.md#disk-space)). A Raspberry
Pi can serve maps but is too small to build them: see [pi/README.md](../pi/README.md).

1. Get the code and run the installer as yourself, without `sudo`:

   ```bash
   git clone https://github.com/Sentinel6Systems/fieldmap-server.git
   cd fieldmap-server
   cp .env.example .env          # optional: ports and other settings
   ./scripts/install.sh
   ```

   The installer installs Docker if it is missing, starts everything, keeps it running across reboots, checks the
   pages, and prints their addresses at the end. It asks for your password when it needs to change the system.
2. On any computer or device on the local network, open `http://<server-host>/` in a browser.

Every page has the same header:

| Tab | What it is for |
|---|---|
| **Map** | The map: view, draw, plan routes, share, print. |
| **Comms** | Messages with the devices on this server, and listening to Push-to-Talk (the app has the same name for it). Shows the number of unread messages. |
| **User Guide** | This guide, on the server. |
| **Admin** | Pages for whoever runs the server: **Remote Access**, **Services**, **Devices** and **Map Builder**. The row with these stays in view when the page scrolls. |

A tab marked **Unavailable** means that page is installed but its service is stopped (see
[Troubleshooting](#troubleshooting)). If the owner set an **Access Code** (`ADMIN_PIN` and `REMOTE_PIN`, see the
[reference](reference.md)), the Admin pages ask for it.

A new server has no maps yet, so the map shows **No Maps Installed**. Build some next.

## Build maps

The **Map Builder** downloads public map data (OpenStreetMap and elevation data) once and turns it into map files.
After that, the maps work with no internet.

1. Open **Admin** › **Map Builder**.
2. **Select Regions.** Click a region on the map (a country, or a state or province of a large country) to select
   it; click it again to remove it. For a large region you can take all of it or only some parts. You can also use
   **Search Regions**. The map keeps the regions of the last visit; **Clear All**, beside **Selected Regions**,
   removes them all at once (installed layers and downloaded data stay as they are).
3. **Select Layers.** Each line is one layer: the base map, contour lines, hillshade, elevation data (needed for the
   terrain tools), extra map features, **Routing Data** (needed for routes along roads and trails), and US
   government data for regions in the United States. Press **?** beside a line to read about it. Under **Terrain
   Resolution**, choose **Standard (All Regions)**, or **High (United States)** for the sharper USGS terrain.
   Under a layer that is installed, a line in small type says what its file holds, read from the file itself (so it
   stays true after you change the options, and for a file copied in): for **Contour Lines** and **Hillshade** the
   elevation data (**10 m USGS, with 30 m satellite data where USGS has none**, or **30 m satellite**), for contour
   lines the interval (**Interval 40 ft, index lines every 200 ft**, or **20 m** and **100 m**), and the **Highest
   zoom**; for **Very High Resolution Area** that it is **1 m USGS lidar**, its size and the center of the area; for
   **Elevation Data** the same data line; for **Base Map** the date of its OpenStreetMap data, whether the **World
   Overview** is in it, and the language of the place names. A layer built before the Map Builder wrote these facts
   shows what its file already says (for example the elevation data and the interval of contour lines, from their
   attribution and name) and leaves out the rest: the date and language of an older base map, for example, appear
   after its next build.
4. **Storage and Build Time.** The page compares the space the build needs with the free space on the server. It
   won't start a build that doesn't fit. It also says how much space the finished maps take, and the downloaded source
   data the server keeps for later builds; **Storage Breakdown** lists each item with a total.
5. **Build.** Read **Before You Start** and press **Start Build**, then **Start Build** again in **Confirm Build**.
   **Start Build** waits while the aerial imagery is updated (see [Aerial imagery](#aerial-imagery)).

### On a Raspberry Pi

A server with less than 8 GB of RAM, such as a Raspberry Pi, builds in **Pi mode**. Step 3 says so. In Pi mode:

- A build uses at most 3.0 GB of RAM. The page refuses a selection that needs more, before the build starts, and
  says why (for example, regions too large for the base map). Build large regions on a bigger machine and copy the
  files over.
- **Terrain Resolution** offers **Standard** only (30 m), and **Include World Overview** is not offered.
- A build leaves 5 GB of storage free for the system, and the build times allow for the slower processor.
- If the owner listed services to stop during a build (`FIELDMAP_PAUSE_UNITS`, see the
  [reference](reference.md#builds-on-a-raspberry-pi)), step 4 names them under **Services Stopped During Build**,
  and the button in **Confirm Build** is **Stop Services and Start Build**. Those services are unavailable until the
  build ends, and then start again by themselves, also when the build fails or is canceled, or after a restart.
- If the maps are on an SD card, step 3 shows **SD Card Storage**: a build writes many gigabytes, which is slow on an
  SD card and wears it out. Use an SSD.

A small region, such as a US state or a small country, takes a few hours on a Raspberry Pi 4.

> **Note:** A build replaces the layers you select. If the server holds one region and you build another, it then
> holds only the new one. Select every region you want to keep in one build.

A build needs the internet the whole time and can take hours or, for large regions, days. You can close the page;
the build carries on. The old maps keep working until the build has finished. If a build fails or you press
**Cancel Build**, the maps don't change, and starting the same build again resumes where it stopped.
**Repeat Last Build** fills in the last build's choices; **Reset** clears them.

Try a small region first to check that everything works.

### Free up storage

The server keeps the downloads (OpenStreetMap data, elevation data) and the build's work files after a build, so the
next build does not download the same data again. **Free Up Storage**, under step 4, shows how much space they take.
On a server with little storage, such as a Raspberry Pi, press **Delete Downloads and Build Files** after each
build. The maps don't change; the next build downloads its data again. If a build did not finish, this also deletes
its finished steps, so the same build then starts from the beginning (the button then says **Start Again**). If
the server has made a World Overview, this also deletes its planet data: a new World Overview, for example in another
label language, downloads the whole OpenStreetMap planet again. You can't delete them while a build runs, also one
started on the server's command line, or while the aerial imagery is updated. It does not delete the aerial imagery,
or an orthophoto that waits for its import.

**From the command line** you can do the same with a region file:

```bash
./scripts/build-region.sh --staged <region-file>
docker restart tileserver
```

See [Build scripts](reference.md#build-scripts) for region files and the single-step scripts.

## Aerial imagery

An **orthophoto** is one picture of the ground, made from the photos of a drone flight and put in its true
position. WebODM, for example, makes one from a flight and saves it as a GeoTIFF file. The server imports
orthophotos one by one into one imagery layer, and each import adds its area to that layer. The **Aerial** map style
shows the layer with roads, trails and names on top (see [The Aerial map style](#the-aerial-map-style)).

Aerial imagery needs the Map Builder. An import needs no internet. The first import can take several minutes longer:
the server prepares its tools first, and on a server that has never built maps that step needs the internet.

### Import an orthophoto

1. In WebODM, download the orthophoto as a GeoTIFF.
2. Open **Admin** › **Map Builder** and go to **Aerial Imagery**, below the build steps.
3. Press **Import Orthophoto** and select the file.
4. Type a **Name**, or keep the one the page made from the file name.
5. Set the **Flight Date**, or leave it empty: the server then uses the date in the file.
6. Press **Import**.

The page uploads the file and shows how far the upload is. Keep the page open until the upload is complete. The
import then starts by itself, in two steps: the server writes the tiles, then adds them to the imagery layer. You can
close the page during the import; the work continues. **Imagery Log** shows the details. When the import is complete,
the orthophoto is in the list **Imported Orthophotos**, and the map shows it.

- **The file.** It must be a GeoTIFF with position data and 8-bit color: 3 color bands, or 4 with transparency. The
  server refuses any other file and says why. The file name must end in `.tif` or `.tiff`. The server keeps the file
  under a name with letters, digits, `-`, `_` and `.` only: the page changes other characters, and shows the name the
  server keeps.
- **Your own copy.** The server does not keep the GeoTIFF. It deletes the uploaded file after a good import. Keep
  your own copy of the file.
- **An upload that stopped.** The file goes to the server in parts. If the connection breaks, or the page is closed,
  the server keeps the parts it has. To continue, press **Import Orthophoto** and select the same file again, in the
  browser that started the upload: the upload continues from where it stopped. Another browser cannot continue it.
  **Ready to Import** lists an unfinished upload, with **Delete File** to remove it from the server. One upload runs
  at a time.
- **Cancel Upload** stops the upload and deletes what was uploaded from the server.
- **Cancel Import** stops the import. The imagery layer stays as it was, and the file stays on the server, under
  **Ready to Import**.
- **Size.** The largest upload is 20 GB (`IMAGERY_MAX_UPLOAD_GB`, see the
  [reference](reference.md#aerial-imagery)). For a larger file, use the next section.
- **Storage.** The page refuses an upload or an import that does not fit on the server, and says how much is
  needed. An upload with its import needs free storage of about four times the size of the file. The line under the
  list shows the storage the imagery uses and the free storage on the server.

### Copy a large file to the server

A large file, or a file on a slow connection, does not have to go through the browser:

1. Copy the GeoTIFF into the server's import folder, `<repo-dir>/data/imagery/incoming/`, from a USB drive or over
   the network:

   ```bash
   scp <orthophoto.tif> <user>@<server-host>:<repo-dir>/data/imagery/incoming/
   ```

2. Open **Admin** › **Map Builder** › **Aerial Imagery**. The file is under **Ready to Import**.
3. Type a **Name** and set the **Flight Date**. An empty Name gives the file name. An empty Flight Date gives the
   date in the file.
4. Press **Import** in the file's row.

A file that is still being copied is not in the list. It shows when nothing was written to it for 5 seconds. If the
file name has characters other than letters, digits, `-`, `_` and `.`, the page says so: rename the file on the
server. **Delete File** deletes a file that you do not want to import. **Ready to Import** also lists the files that
were uploaded but not imported, for example after **Cancel Import**.

### Where orthophotos overlap

Each import adds its area to the imagery layer, so the imagery grows flight by flight. Where two orthophotos overlap:

- The orthophoto with the newest **Flight Date** shows on top. On the same date, the later import is on top.
- The upper orthophoto does not end in a hard line. It fades into the one under it over the last 10 m before its own
  edge.

So when you fly an area again, import the new orthophoto: it shows where it covers the ground, and the older one
still shows around it. To change which orthophoto is on top, change its Flight Date with **Edit**.

### Imported orthophotos

The list has one row for each orthophoto, the newest Flight Date first:

| Column | What it shows |
|---|---|
| **Name** | The name, with **Rename**. A new name is saved at once. |
| **Flight Date** | The date, with **Edit**. After **Save**, the server works the overlaps out again, which can take a few minutes. |
| **Area** | The ground the orthophoto covers, in km² and acres. |
| **Detail** | The ground size of one pixel, in cm. |
| **Size** | The storage used by this orthophoto's own tiles. |
| **Actions** | **Show on Map** opens the map in the Aerial style at the orthophoto. **Remove** takes the orthophoto out of the imagery layer. |

After **Remove**, an older orthophoto under it shows again, and ground that only this orthophoto covered is empty
again. To get a removed orthophoto back, import its file again.

While the server works on a change, the card shows it at the top, with **Cancel Import** (or **Cancel**) and the
**Imagery Log**. After a cancel, the list shows what the imagery layer holds.

**One change at a time.** A map build, a change of the aerial imagery, **Free Up Storage** and **Software Update**
never run together, also when one of them was started on the server's command line. While one runs, the buttons of
the others wait, and the page says why. For example, **Start Build** waits while the aerial imagery is updated.

**Free Up Storage** does not delete orthophotos, or files that wait under **Ready to Import**.

**If a change stopped before its end,** for example because the server lost power, the card says that the imagery
layer does not match the list, and shows **Rebuild Imagery Layer**. The next change of the aerial imagery repairs
the layer by itself, or press the button to repair it now. Nothing is lost: the server keeps each orthophoto's own
tiles.

### The Aerial map style

On the map, open **Layers** and choose **Aerial** in **Map Style**.

- On the imagery you see the orthophotos. Roads, trails, railways, their names, place names and water names are
  drawn on top.
- Outside the imagery you see the ground of the topographic map: hillshade, woodland, land use and water, with the
  same roads and names. There are no contour lines in this style.
- The map now zooms in to level 21, in every style. Zoomed in further than the detail of an orthophoto, its picture
  is enlarged.
- **Map Features** › **Imagery** › **Orthophotos** hides the orthophotos and shows them again. The other switches
  work as in the other styles.
- When the server has orthophotos, **Layers** has the section **Aerial Imagery**. **Imagery Outlines** draws the
  outline and the name of each orthophoto, in every map style; it is off at first, and on screen only. **Go to
  Imagery** moves the map to the orthophotos. The section reads the list again each time you open **Layers**, so a
  new import shows without a reload.
- A sheet is printed in the Aerial style when it is the selected **Map Style**, with the orthophotos (see
  [Print a map](#print-a-map)). With **Orthophotos** off, the sheet has none.
- **Tile URLs** lists **Aerial** with the other styles, for ATAK and other apps.

> **Note:** Limits. Without ground control points, an orthophoto can be a few meters away from its true position. Roads
> and names can then be beside the picture, and two orthophotos may not join exactly. The server does not change
> the colors of an orthophoto, so flights in different light or seasons look different where they meet; the 10 m
> fade makes the change softer but does not remove it. Only GeoTIFF files with 8-bit color are imported.

**From the command line** you can do the same:

```bash
./scripts/imagery.sh import <orthophoto.tif> --name "<name>" --date <YYYY-MM-DD>
./scripts/imagery.sh list
docker restart tileserver
```

See [Aerial imagery](reference.md#aerial-imagery) in the reference for the other commands and the settings.

## The map

Open **Map**. Drag to move the map, scroll or pinch to zoom (in to level 21), and right-drag or turn two fingers to
rotate or tilt it. The compass button puts north back at the top. The address in the browser keeps the place and the zoom, so you
can bookmark it. A link with a place in it always opens there. Without one, the map opens where this browser last
left it, and the first time on the regions that were built.

**3D Terrain:** the **3D** button under the zoom buttons raises the ground from the elevation data and tilts the map.
It works with every tab: markers, routes and Terrain Analysis results lie on the raised ground. Right-drag (or drag
with two fingers) to change the tilt and turn the map. Press **3D** again for a flat map, straight down.
While 3D is on, the **View Angle** slider beside the buttons sets the tilt: at the bottom the map looks straight down,
at the top 5° below the horizon (in Ground View it goes past the horizon, to look up).
**Layers** › **3D Terrain** › **Exaggeration** sets how high the ground is drawn: 1.0x is true height (the default),
up to 3.0x so gentle ground still shows. This browser keeps both choices.

**Ground View:** while 3D is on, a second button (a standing person) shows under **3D**. Press it and tap the map: you
stand there, 6 ft above the ground, looking the way the map faced. Drag, or use the arrow keys, to look around and up
and down. Press the button again, or Esc, to go back to the map where you left it. It works with every tab, so you
can stand on a Terrain Analysis observer point and see the ridges around it. Close points such as camps and trailheads
show in Ground View too (the flat map shows them only when zoomed in). Near ground looks soft: the map is drawn onto the
ground in pieces whose detail the map engine lowers for ground seen at a low angle, and the shape is as fine as the
elevation data (about 10 m with USGS data). The
button shows only when the server has elevation data. Printed maps are always flat.

**First Visit View:** the owner of the server can choose where someone who has not used the map in this browser yet is
dropped. Open the map, move it to the area, and copy the address from the browser's address bar (it ends with
`#zoom/latitude/longitude`). Then open **Admin** › **Map Builder**, paste it into **Map Address** under **First Visit
View** (the part `zoom/latitude/longitude` alone works too) and press **Save**. The card shows the saved view in words
and has **Open Map Here** to try it. **Use Built Regions** goes back to the automatic choice. It changes nothing for a
browser that already has a last view, or for a link with a place in it.

The panel beside the map has these tabs:

- **Layers**: **Map Style** (for example a light map for the day, a dark one for the night, or **Aerial** for your
  own aerial imagery), the **Shared**
  switches **Device Locations** and **Shared Markers**, and **Map Features**, which switches parts of the map on or
  off (woodland, roads, contour lines, grid lines and so on). **Show All Layers** switches every map feature back on.
  When the server has aerial imagery, **Aerial Imagery** has **Imagery Outlines** and **Go to Imagery** (see
  [The Aerial map style](#the-aerial-map-style)); **Show All Layers** leaves **Imagery Outlines** as you set it.
  **Routes** has **Leg Distances on Map**, which puts each leg's distance as a label along its route (on screen only;
  it is on at first).
  Changes apply on screen and on paper. **MGRS Grid Lines** draws the grid on the map too: 100 km, 10 km, 1 km or
  100 m lines as you zoom in. Each line's digits are at the top and left edges of the map, and the 100 km
  square's name (such as 13S DC) stays in view at every zoom; zoomed far out, it shows the grid zones (such as 13S).
  While location sharing is on, **Set My Location** is under the switches.
  **Map Data**, folded at the foot of the tab, tells you about the maps on this server: for each installed layer, what it
  is, its **Source** (OpenStreetMap, the Copernicus 30 m or USGS 10 m elevation data, USGS 1 m lidar, US government
  data), the regions it **Covers**, its **Detail** (the elevation data, the contour interval and units, the highest
  zoom, the date of the OpenStreetMap data) and when it was **Built**. For the **Very High Resolution Area** it gives its
  size and has **Show on Map**. It is the same reading of the installed files as the Map Builder's lines under each
  layer, and a fact that a layer's file does not hold is left out. The section is on screen only (a print is
  unchanged), and is not there on a server without the Map Builder.
- **Markers**: **Add** puts markers, arrows, routes and shapes on the map, and the groups keep them (next sections).
- **Print**: print sheets and atlases (see [Print a map](#print-a-map)).
- **Terrain**: viewshed and radio coverage, when the server has elevation data (see
  [Use the terrain tools](#use-the-terrain-tools)).

While you add something, a hint above the map says what to tap next; **Cancel** or Esc stops.

### Read and write MGRS coordinates

MGRS is a way to give a location with letters and numbers. Many field maps, radios and TAK apps use it. An MGRS
reference names a square on the map. More digits give a smaller square, and so a more exact location.

**The parts of a reference.** Example: the summit of Pikes Peak, Colorado, is **13S DC 9616 9908**.

| Part | Example | What it is |
|---|---|---|
| Grid zone | 13S | A large area, about 6° wide and 8° high. |
| 100 km square | DC | A square of 100 × 100 km in that zone. |
| Easting | 9616 | How far right (east) in the 100 km square. |
| Northing | 9908 | How far up (north) in the 100 km square. |

The easting always comes first. The easting and the northing always have the same number of digits.

**How exact is it?** Each pair of digits makes the square 10 times smaller:

| Digits | Example | Size of the square |
|---|---|---|
| 2 | 13S DC 9 9 | 10 km |
| 4 | 13S DC 96 99 | 1 km |
| 6 | 13S DC 961 990 | 100 m |
| 8 | 13S DC 9616 9908 | 10 m |
| 10 | 13S DC 96162 99082 | 1 m |

For most uses, 6 digits (100 m) or 8 digits (10 m) are enough.

**Read a location from the map.** Remember the rule: **read right, then up.**

1. In **Layers** › **Map Features**, set **MGRS Grid Lines** on.
2. Zoom in until you see the 1 km lines. Each line has a two-digit number at the edge of the map.
3. Find the name of the 100 km square near the location, for example **13S DC**.
4. Find the vertical line to the left of the location. Read its number at the top edge. Example: **96**.
5. Estimate how far the location is to the right of that line, in tenths of a square. Example: **1**.
6. Find the horizontal line below the location. Read its number at the left edge. Example: **99**.
7. Estimate how far the location is above that line, in tenths. Example: **0**.
8. Write the parts in this order: zone and square, then right, then up. Example: **13S DC 961 990**.

**Get the reference without reading it.** Put a marker on the location (**Markers** › **Add** › **Marker**). The
marker's row shows its reference to 10 m.

**Write and say a reference correctly:**

- Write the zone, the square, the easting and the northing, with a space between each.
- Keep the zeros at the start. Write **0412**, not **412**. A missing zero moves the location.
- Do not change the order. The easting (right) is always first, and the northing (up) is always second.
- On a radio, say each digit separately: "one-three-sierra, delta-charlie, niner-six-one, niner-niner-zero".
- If the other person is in the same 100 km square, you can leave out the zone and square: **961 990**.

| Mistake | Result |
|---|---|
| Northing before easting | The location is wrong, often by many kilometers. |
| Different digit counts in the two halves (961 9908) | Nobody can read it. Use the same number of digits in each half. |
| No zone or square, and the other person is far away | The same numbers also exist in other squares. The location can be wrong. |

**ATAK, WinTAK, iTAK and other map apps** can use the server's maps as an online tile source:

1. In **Layers**, press **Tile URLs**.
2. Press **Copy** beside the style you want. **Aerial** is in the list when the server has that style.
3. In the other app, add a custom map source (often called "XYZ", "custom map" or "map source") and paste the
   address.

The addresses work for devices that reach the server the same way your browser does. See
[Tile addresses](reference.md#tile-addresses-for-tak-and-other-apps) for the address format. These apps keep the
tiles they loaded: after a new import of aerial imagery, such an app can show the old picture until you clear its
stored tiles for this map source.

## Markers, arrows and shapes

1. Open the **Markers** tab. Under **To**, choose the group the new item goes into (or **Ungrouped**).
2. Press **Add** and choose what to add, then follow the hint above the map:
   - **Marker**: tap the map. Markers are named P1, P2, and so on.
   - **Arrow**: tap the start, then the end.
   - **Route**: see [Routes](#routes).
   - **Circle**: tap the center, then the edge. You can type an exact **Radius** in its row later.
   - **Rectangle**: tap one corner, then the opposite corner.
   - **Polygon**: tap each corner. To finish, tap the first corner, press Enter, or press **Finish Shape**.
3. Drag an item (or an arrow's end) to move it.

Tap an item on the map to open its row in the Markers tab. Where several are on top of each other, the tap lists
them: choose one, and the next drag on that spot moves the one you chose.

Each item has a row in its group: its color and kind (press it for another color), its name, **Show on Map**, a
delete button, **Group** (to move it to another group) and **Share with All Devices**. Under **Settings**, **Units**
switches between feet and miles or meters and kilometers, **Coordinate Format** sets how the map writes positions on
screen (**MGRS**, **UTM**, **Decimal Degrees (DD)** or **Degrees Minutes Seconds (DMS)**; this browser keeps the
choice, and printed sheets always use MGRS), **Color for New Items** sets the color of what you add
next, and **Show Measurements** puts lengths and areas on the map. **Clear All** deletes every marker,
arrow, route and shape in every group, after a warning; shared ones are removed from all devices too. It does
not delete range cards: delete a range card with the **Delete** button (✕) on its row under **Range Cards**.

### Groups

Groups keep items together for a task, for example **Water Sources**, **Food Sources**, **Egress Routes** or
**Danger Areas**.

- **New Group** makes one; what you add next goes into it.
- The switch in a group's heading shows or hides the whole group, on the map and on printed sheets.
- **▸** / **▾** folds the group's list away or opens it again.
- **⤓** exports the group to a file, **✎** renames it, and **✕** deletes it with everything in it.

Items you don't share are kept only in this browser. To keep them, or move them to another computer, export them:
**⤓** for one group, **Export All** for every group. **Import** adds a file's items back in their groups; a GeoJSON
file from other map software comes in as a group named after the file. The file is GeoJSON, which other map
software and the Fieldmap app can also open. Shared items are kept on the server and carry their group's name (see
[Location sharing](#location-sharing)); the Fieldmap app does not show groups yet.

## Routes

A route is a line through up to 30 points, along roads and trails or straight between the points.

> **Why 30 points?** A shared route must fit in one Meshtastic radio packet, so that devices off the network can
> still receive it over the mesh; 30 points is about what one packet holds. The app, the server and this map all
> keep to it, so a route looks the same everywhere. **For a longer route, make it as two or more routes that
> follow on from each other:** end the first where the next one starts (for example "Egress 1" and "Egress 2"),
> and keep them in the same group.

1. Press **Add**, then **Route**, and tap the points of the route in order.
2. To finish, tap the last point again, press Enter, or press **Finish Route**. The route is named R1, R2, and so on.
3. In the route's row, choose the **Route Type** (**Driving**, **Walking**, **Bicycle** or **Straight Line**) and
   the **Speed** used for the time estimate. **Route Options** has more choices (see [Route options](#route-options)).

**Legs, Start and End:** a route's row has **Legs**, with the distance and the bearing of each leg
(for example `1 → 2   0.46 mi · 045°M · 040°G`: magnetic and grid, from one point to the next), then the
route's **Start** and **End** in the chosen **Coordinate Format**. The distance is along the road where the leg
follows one, as drawn. Press **Legs** to open the list.

**Reverse a route:** press **Reverse Route** in its row. The last point becomes the first, and the legs are worked
out again from the new start (a one-way road can make the way back different). A shared route is reversed on all
devices.

**Export a route as GPX:** press **Export GPX** in its row. The browser saves `<route name>.gpx` with one track that
follows the line drawn on the map (along roads and trails, and the straight parts where no way was found or the route
leaves the road), and the route's points as waypoints. GPS units, ATAK and most map apps open it. Wait until the route
has been worked out; a straight leg stays straight in the file.

**Edit a route:** press **Edit Route** in its row.

- **Move a point:** drag it. A dashed line follows the pointer; the route is worked out again when you let go.
- **Add a point between two:** each leg has a small dot halfway along it. Drag the dot to where the new point
  goes, and let go.
- **Add points at the start or the end:** press **Add Points at Start** or **Add Points at End**, then tap the map
  for each point. Press the button again to stop.
- **Remove points:** press **Remove Points**, then tap each point to remove. A route keeps at least two.
- **Undo** (Ctrl+Z) takes back the last change, **Done** (Enter) keeps the route, and **Cancel** (Esc) puts it back
  as it was.

A tap on the map does nothing while you edit, unless you pressed Add Points first.

While the server works out the legs, a note at the top of the map says how many are left, and the route's row
shows a spinner; a long leg can take a few minutes. The server keeps every leg it has worked out, for every
browser: when you open the map again, or someone else opens the same route, the legs come back at once. New
routing data starts afresh. Drag a point to move it. The row shows the distance and the
time. Legs along roads and trails are solid lines. A
leg with no way found is drawn straight and dashed, and the row says how many. A point away from the road gets a
line along the road to the nearest place, then a dashed straight line to the point.

Routes along roads and trails need the **Routing Data** layer (see [Build maps](#build-maps)). The server works
out one leg at a time, from one point to the next.

> **Tip: place the points to fit the area.** Each leg between two points is worked out on its own, so the
> route takes the way it finds best between them. In a dense area, with many roads or trails close together (a
> town, a city, a network of paths), put the points closer together, at each turn you care about, to keep the
> route on the course you intend. In a sparse area (open country, a long road with few turns), the points can be
> far apart. If a leg takes a road you don't want, add a point on the road you do want. The route is then easy to
> fix by moving or adding one point, and every device draws the same route from the shared points.

### Route options

Under a route's row, **Route Options** changes which roads and trails the route takes. They are off at first.

| Route Type | Option | What it does |
|---|---|---|
| Driving | **Avoid Highways** | Stays off highways and motorways where it can. |
| Driving | **Allow Dirt Tracks** | Also uses farm and forest tracks. Use it only with a vehicle that can drive them. |
| Driving | **Avoid Big Towns** | Goes around large towns and cities where it can. |
| Driving | **Fuel Saver** | Prefers slower, steadier roads that use less fuel. |
| Walking | **Trail Difficulty** | **Easy**: plain paths only. **Moderate**: normal hiking trails. **Hard**: also rough mountain paths. |
| Walking | **Avoid Steps** | Never uses stairs: for carts, stretchers and wheelchairs. |
| Walking | **Avoid Wet Ground** | Avoids muddy and wet paths, for example after a flood or heavy rain. |
| Walking | **Use Any Road or Trail** | Takes the shortest way on any road, track or trail open on foot, busy roads too. The other Walking options then do not apply. |
| Driving, Walking, Bicycle | **Avoid Areas In** | Goes around everything in a group: its circles, rectangles and polygons, 100 m around its markers, and the roads its arrows cross. |
| Driving, Walking, Bicycle | **Way** | **Best Way**, or the second, third or fourth way. Each one avoids the roads of the ways before it. |

**Avoid danger areas.** Make a group, for example **Danger Areas**. Draw the dangers in it: a circle or a polygon
around a fire or a flood, or an arrow across a blocked road or a broken bridge. Then choose that group under
**Avoid Areas In** for each route. When the group changes, the routes are worked out again. An area that holds
one of the route's own points is not avoided.

**Find another way.** If the route uses a road that you cannot use, choose **Second Way** under **Way**. Each leg
then takes a different road where one exists.

**Bicycle** is a Route Type of its own: it prefers cycle routes and quiet roads, and avoids large roads.

The options stay with the route when you share it or export it. The app uses the same options from its next
release after 0.1.2; an older app draws the route without them. Other devices avoid the areas of their own copy of the group,
so share the group's items too.

## Print a map

Open the **Print** tab in the map's panel. The blue outline on the map is the sheet. (The old address
`/mapprinter/` opens this tab.)

### Print one sheet

1. Choose the **Map Style** (in **Layers**), then **Scale**, **Paper** and **Orientation**. The sheet is printed
   in the selected style, whichever it is: **Standard**, **USGS Quadrangle**, **Aerial**, a dark style or another
   style on the server. **Map Style** in the **Print** tab shows which one. The scales are 1:3,000, 1:6,000,
   1:12,000, 1:24,000, 1:25,000, 1:50,000 and 1:100,000.
2. Drag the blue outline to the area you want, or tap the map outside it to move the sheet there.
3. Type a **Title** if you want one, and choose **Quality**: **Standard (200 dpi)** or **High (300 dpi)**, which is
   sharper but slower.
4. Press **Print** and choose your printer, or press **Download PDF** to save a file.

**Center Sheet Here** moves the sheet to the middle of the screen; **Fit Map to Sheet** zooms the screen to the
sheet. **Ground Area** shows the size of the ground on the sheet. Each sheet is at exact scale, with an MGRS/USNG
grid, scale bars and a declination diagram. **Include Legend Page** adds a page with the map symbols and a list of
your items.

The grid follows the scale, and **Grid** in the **Print** tab shows it:

| Scale | Grid lines | Edge numbers |
|---|---|---|
| 1:3,000, 1:6,000 | Every 100 m, the 1 km lines bold | Three digits (432 is 43.2 km) |
| 1:12,000 | Every 1 km, with 100 m ticks on the edges | Two digits |
| 1:24,000 to 1:50,000 | Every 1 km | Two digits |
| 1:100,000 | Every 1 km, the 10 km lines bold | Two digits |

At 1:3,000 and 1:6,000 the scale bars are in meters and feet, and **Ground Area** is in meters when a side is
shorter than 1 km.

> **Note:** A dark style fills the whole sheet with a dark color and uses much ink or toner. An **Aerial** sheet
> takes longer to make than a topographic sheet, most of all at **High (300 dpi)** quality, because the browser
> loads many more orthophoto tiles. On orthophotos and on dark styles, the grid lines have a light edge so that you
> can read them.

### Print an atlas

An atlas is a set of overlapping sheets with a cover and an index page. In **Pages**, choose a size such as
**Atlas 2 × 2**. For a ring binder, tick **Binder Margin**. Use a laptop or desktop for atlases: the browser draws
every sheet itself and needs a lot of memory.

### Magnetic model

Printed sheets show the angles between true, grid and magnetic north for the print date. When the magnetic model
on the server gets close to its end date, the panel shows a notice with **Update Magnetic Model**. The update needs
an internet connection on the server.

## Use the terrain tools

If the server has elevation data (the elevation layer in the Map Builder), the panel has a **Terrain** tab.
**Analysis Overlay** in it shows or hides the result. Everything
runs in the browser, with no internet.

1. Under **Analysis**, choose **Viewshed** (what can be seen from a point) or **Radio Coverage** (where a VHF or UHF
   radio can probably reach).
2. Under **Mode**, choose **Area Coverage** (everything around one point) or **Point-to-Point** (a profile between
   two points, A and B).
3. Press **Place** and tap the map to set each point, or type its coordinates in the field beside it and press Enter:
   MGRS, UTM, or latitude and longitude in decimal degrees or degrees, minutes and seconds (with signs or N/S/E/W).
   Drag a point to move it.
4. Set the heights and range:
   - Viewshed: **Observer Height (AGL)**, **Target Height (AGL)** (0 means "can I see the ground there") and
     **Radius**, up to 50 km (31 mi). A wide viewshed takes longer: at 50 km about four times as long as at 25 km.
   - Radio Coverage: the frequency (presets for MURS, 2 m and 70 cm amateur, GMRS/FRS and 915 MHz LoRa, or any
     value), **Antenna Height A** and **Antenna Height B**, and **Radius** (up to 50 km; a wide radius takes several seconds).
   - **Overlay Opacity** (Area Coverage): how strongly the colors lie on the map, 0 to 50 % (45 % at first). It
     changes at once and nothing is worked out again; the printed sheet is as before.

Under the result, **Elevation Data** names the data it was worked out from (for example USGS 3DEP or Copernicus
GLO-30), with its date and when the server's tiles were built.

For radio, each place is shown as clear, marginal, behind one ridge, or blocked. Open **Link Budget**, enter the
transmit power, antenna gains, cable loss and receiver sensitivity, and tick **Color by Link Margin** to color the
map by how much signal is to spare. **Point-to-Point** shows the ground profile, the line of sight (and, for radio,
the Fresnel zone), the worst obstruction, the distance, bearing and clearance.

The result prints on the sheet and on every atlas page, with a strip that records the inputs. Tick **Include
Profile Page** to add the point-to-point profile as an extra page.

> **Caution:** The result is an estimate from the shape of the ground only. Trees, buildings and weather usually
> make real coverage worse. Check on the ground before you rely on it. See
> [Terrain analysis](how-it-works.md#terrain-analysis) for the model and its limits.

## Install the app and add a device

The [Fieldmap Android app](https://github.com/Sentinel6Systems/fieldmap-android) shows the server's maps and keeps
offline areas on the device for use with no network. Its own user guide covers the app in detail.

Three **Admin** pages set up devices:

- **Remote Access** (optional): the **Remote Connectivity** switch and how devices reach the server from the
  internet. Only for using the server away from its local network.
- **Services:** the switches for **Location Sharing and Messages** and **Push-to-Talk**, and the **Team Defaults**
  new devices start with (off until you set them).
- **Devices:** in numbered steps, **Android App**, **Add Device** (a join code for each device) and **Paired Devices**.

Devices on the local network need only the app and, for sharing and [messages](#messages), the switch on
**Services**. **Add Device** is the easiest way to set up a device: it brings the app, the server's address and
pairing in one go.

### Get the app from the server

No app store or account is needed.

1. Connect the device to the local network.
2. In the device's browser, open the server and go to **Admin** › **Devices**.
3. Under **Android App** (step 1), press **Download App**, open the file, and allow the browser to install apps when Android
   asks.

To update the app, download it again and install it over the old one. Offline areas and markers stay.

The server looks once a day for a newer release of the app, and keeps the newest one for **Download App**. A new file
replaces the old one only after it has been downloaded whole and checked. The line under the SHA-256 says when the server
last checked. An app you added by hand stays, and **Automatic download is off** when `APP_FETCH=off` is set in `.env`
(see the reference). A server with no internet keeps offering the app it has.

### Connect the app

Open the app, go to **Menu** › **Server**, and press **Find Server**, or type the **Server Address** and press
**Connect**.

### Add a device

A join code sets up one device: it joins the server and, while **Remote Connectivity** is enabled, is paired for
[remote access](#remote-access). A device is paired only this way.

1. On **Admin** › **Devices**, press **Add Device** (step 2). A QR code, a link and a **Join Code** (for example
   `K7Q4-M2XD`) appear. They are valid for 10 minutes, for one device.
2. Connect the device to the local network and scan the QR code with its camera (or open the link). The join page
   opens.
3. Press **Download App** and install it (skip this if Fieldmap is installed), then come back and press **Open in
   Fieldmap**. The app joins the server.

Without the camera, in the app, go to **Menu** › **Server** › **Join Server**, press **Find Server** (or type the
server's address) and enter the **Join Code**.

The Devices page then says who joined. A paired device shows under **Paired Devices**; press **Remove** beside it to
lock it out at once, for example if it is lost. A device that joined while Remote Connectivity was disabled uses the
server on the local network only: to pair it, enable Remote Connectivity and add it again.

Five incorrect codes from one device lock it out for 10 minutes. Many incorrect codes from anywhere close every open
code: press **Add Device** again.

**Team Defaults** (Admin › Services) set what a new device starts with: whether it shares its location, whether it
uses push-to-talk, and the **Voice Quality**. The user still chooses on the device, and devices that already joined
keep their settings.

## Location sharing

Devices and browsers on the server can see each other's locations on the map and share markers, arrows, routes and
shapes. Location sharing is disabled until the server owner enables it, and then each person takes part from their
own app or browser.

1. **On the server:** **Admin** › **Services**, then **Enable** under **Location Sharing and Messages**.
   **Active Devices** lists who is sharing now.
2. **In the app:** **Menu** › **Location Sharing**, enter a **Display Name**, and press **Start Sharing**.
3. **In a browser:** open **Comms**, enter a **Display Name**, then press **Set My Location** in the map's
   **Layers** tab and tap where you are (drag the diamond to move it). **Stop Sharing** on the Comms page takes it off.
4. **To share an item,** tick **Share with All Devices** in its row (on the map) or its panel (in the app). While
   location sharing is on, new items you draw in the browser are shared straight away. Unticking takes the item
   off all devices and keeps it in your browser; deleting a shared item removes it everywhere.
5. **Range cards** shared from the app show on the map: each target as a numbered dot, and the card's observation
   point as a white dot with its sector as two dashed lines. The Markers tab lists them under **Range Cards**, with
   each target's measured range and its distance and bearing from the observation point. The map does not change a
   range card; edit it in the app. A target's or a card's **Delete** button (✕) removes it from all devices, after a
   confirmation; a card's button removes its targets with it. **Clear All** does not delete range cards: this
   button is the only way to remove one on the map. Range cards are not printed.

In **Layers**, the **Device Locations** and **Shared Markers** switches show or hide what others share. They are
grayed out while location sharing is disabled on the server.

On the local network every device can take part; from the internet, only paired devices with remote connectivity
enabled. The server does not store locations: a location disappears about two minutes after a device stops
sending. Shared items stay on the server until someone deletes them.

**Mesh Radio (optional).** Devices with a Meshtastic radio can keep sharing locations, markers and messages over the
radio when they can't reach the server. It is **off at first**, and the app hides Mesh Radio while it is off. Switch
it on under **Admin** › **Services**: **Enable** under **Mesh Radio**, once **Location Sharing and Messages** is
enabled (it needs that; the page says so while sharing is off). The server then gives the devices a private channel,
and under **Mesh Radio**, **Mesh Radio Channel** shows when its key was created. Devices pick it up by themselves when
the app connects to the server on the local network (pairing is not needed; paired devices also get it from
outside). **Disable** hides Mesh Radio in the app again the next time a device connects to the server; the channel and
its key are kept, so enabling it later brings back the same channel and radios that have it keep working. If a radio
is lost, press **New Channel Key** (while Mesh Radio is enabled); each device then has to connect to the server once to
get the new key before it can share over the mesh again.

> **Caution:** There is no sign-in. While location sharing is enabled, anyone on the local network can see the
> shared locations. Don't enable it on a network that strangers can join.

## Messages

Short text messages between the devices and browsers on this server. They need **Location Sharing and Messages**
enabled on the server (Admin › Services). Nobody has to share their own location to send messages.

1. Open **Comms** in the header (its older address, `/map/?messages`, still opens it). Enter a **Display Name** the first
   time: it is your name in all of Comms. **Messages** is the first card of Comms, under it.
2. Choose the conversation: **Team Channel** goes to everybody on this server; or pick one active device for a
   direct message.
3. Type up to 140 characters in **Message** and press **Send** (or Enter).

Each message shows its status: **Waiting**, **Not Sent**, **Sent (Server)**, **Delivered**, or for the group
**Delivered to N**. The server keeps a message until it is delivered; group messages and messages that nobody
picks up are kept for a week. In the app, messages also go over the mesh radio when the server can't be reached.

## Push-to-talk

Devices with the Fieldmap app talk to each other like radios: hold the button and speak, to everybody on the server
or to one person. One person talks at a time; the others hear it at once. It works on the local network, and for
paired devices through remote access too. Push-to-talk is disabled until the server owner enables it.

1. **On the server:** **Admin** › **Services**, then **Enable** under **Push-to-Talk**.
   **Connected Devices** lists who is connected, and who is talking.
2. **In the app:** use push-to-talk once the app supports it.
3. **In a browser:** **Comms** can listen (see below). It cannot talk.

Each transmission is recorded on the server for 7 days, so that users can play what they missed (at most 256 MB
together; the oldest go first). **Delete All Recordings** removes them. **Disable** stops push-to-talk for everyone
and keeps the recordings.

> **Caution:** There is no sign-in. While push-to-talk is enabled, anyone on the local network can listen and play
> the recordings. Don't enable it on a network that strangers can join.

### Listen in a browser

While push-to-talk is enabled on the server, **Comms** has a **Push-to-Talk** card of its own, under the **Messages**
card. It is not there while push-to-talk is disabled. **This page listens only: talking is done from the app.**

1. Enter a **Display Name** (the same one as for messages) and press **Listen**. The browser plays sound only after you
   press **Listen** (or **Play**), as every browser requires.
2. While someone talks to everybody, or to you, the strip shows who: **RX · Bravo** (or **RX · Bravo (to you)**), and the
   voice plays. The name stays for 10 seconds after the voice ends. When two voices overlap, you hear the one meant for
   you, and the other one is only recorded.
3. **Stop Listening** ends it. Closing the page ends it too.
4. **Recordings** lists the transmissions to everybody or to you that the server still keeps. Press **Play** to hear one,
   **Stop** to cut it. Playing a recording does not need **Listen**.

While you listen, this browser shows in the app's list of connected people, under your Display Name. If you open
Comms in a second tab of the same browser and press **Listen** there, the first tab stops listening (it is the same
browser to the server).

The first time you press **Listen** or **Play**, the browser loads a small decoder (about 220 KB) from the server. The
voice is decoded in the browser; the server only passes it on. It needs a current browser (WebAssembly and Web Audio). From outside, a
browser opens the page through the same gateway as the app, and Push-to-Talk follows the same access rule as messages.

## Remote access

Remote access lets paired devices use the server's maps, location sharing and route service over the internet. **Remote
Connectivity** is disabled until you enable it. There are two **Remote Connectivity Method** options, used one at
a time:

- **Port Forwarding** (the default): the server asks your router to open one port (UPnP or NAT-PMP), or you
  forward it yourself. No account or outside service.
- **NetBird VPN**: for internet connections where the router can't open a port, such as Starlink, mobile
  internet, or a router you can't change.

### Enable remote connectivity

1. On the local network, open **Admin** › **Remote Access**.
2. Under **Remote Connectivity**, press **Enable**.
3. Under **Remote Connectivity Method**, keep **Port Forwarding**.
4. Read **Connectivity Status** (the Devices page shows it too): it says whether devices can reach the server from the internet, and if not, why.
   **Retry Port Mapping** asks the router again.
5. On **Admin** › **Devices**, [add](#add-a-device) each device.

Away from the local network the app connects by itself and still shows **Connected**.

If the router doesn't open the port by itself (no UPnP), tick **Manual Port Forwarding** in the **Port
Forwarding** card and add the rule the page shows ("Forward TCP port N to ADDRESS on your router") in your router's
settings. Enter the router's **Public IP Address**, or press **Detect**, then **Save**. **Generate New Port** gives
the server a different port.

**Auto-disable after 90 days without a remote connection** (on by default) switches remote connectivity off by
itself if no device has connected from the internet for 90 days; it is on the Remote Access page. To switch remote
connectivity off yourself, press **Disable** on the Remote Access page: the router's port is closed, and paired devices stay on the list for next time.

### Use NetBird VPN

You need a NetBird network: a free account at [netbird.io](https://netbird.io), or your own NetBird server. Only the
server owner needs an account; people using the devices type nothing. Use a NetBird network made only for this
server, because each paired device becomes a member of it.

1. **Create an account.** Open `app.netbird.io` and sign up. If it offers to add a machine or install NetBird,
   close that.
2. **Create a setup key.** In the NetBird dashboard, go to **Settings** › **Setup Keys** › **Create Key** (or
   **Create Setup Key**). Name it `Fieldmap`, switch on **Make this key reusable**, leave **Usage limit** empty,
   clear **Expires in** so it shows **Unlimited**, and leave **Ephemeral Peers** off. Press **Create Setup Key**
   and copy the key: NetBird shows it only once. Keep it secret.
3. **Connect the server.** On the local network, open **Admin** › **Remote Access** (Remote Connectivity must be
   enabled). Under **Remote Connectivity Method**, choose **NetBird VPN**. Paste the key into **Setup Key**, leave
   **Management URL** as it is, and press **Connect**. The first time, the server downloads NetBird, which takes a
   few minutes. When it's done, the page reports that the server is connected to the NetBird network, and the
   status reads "Method in use: NetBird VPN. Port forwarding is disabled."
4. **Devices.** Devices you pair from now on get what they need when you pair them. Devices paired earlier get it
   the next time they're on the local network with the app open.
5. **Check it.** Take a paired device off the local network (for example, Wi-Fi off, mobile data on) and open the
   app. It should show **Connected**. **Connectivity Status** on the Remote Access page then shows that a device
   connected through NetBird.

> **Note:** Change the connectivity method only while the devices are on the local network or can get to it. A
> device that is away when you change it can't connect until it has been on the local network once.

### Isolate the server in a shared NetBird account

Several Fieldmap servers can share one NetBird account. **Network Isolation** on the Remote Access page gives
this server and its devices a segment of their own: devices reach only this server's gateway port, and nothing of
other servers, their devices, or other machines in the account. It needs NetBird connected (above).

The server makes, in the NetBird account: two groups (`fieldmap-server-<id>` for the server,
`fieldmap-devices-<id>` for its devices), one access policy (`fieldmap-<id>`: devices to the server, TCP, the
gateway port only), and a setup key for its devices that puts every new device in the device group. Devices then
get this key instead of the one you typed. Nobody sets anything up on the devices. Each server joins NetBird as
`fieldmap-server-<id>`, so several servers can be told apart under **Peers**; a server that joined as
`fieldmap-box` before is renamed when you set up isolation (a name you chose yourself is kept).

1. **Create an access token.** In the NetBird dashboard, open **Users** › **Service Users**, create a service user
   named `fieldmap-setup` with the role **Admin**, then create an access token for it that expires in **1** day.
   Copy the token (it starts with `nbp_`). An Admin token can change the whole NetBird account, so the server uses
   it once and never stores it.
2. **Set it up.** On the Remote Access page, in the NetBird VPN card, paste the token into **NetBird Access Token**
   and press **Set Up Network Isolation**. The page shows the groups, the policy and the result of the check.
3. **Move devices paired earlier.** A device that joined NetBird before is moved into the device group by the
   address it connects from, once it has connected through NetBird. Leave the account's **Default** policy on for
   now, let each of those devices connect from outside once, then press **Repair Network Isolation** with a new
   token. **Devices in Group** and the warnings show which devices are not matched yet. (You can also add a device
   to `fieldmap-devices-<id>` by hand under **Peers**.)
4. **Turn off the Default policy.** A new NetBird account has a policy named **Default** that lets every peer reach
   every other peer; while it is on, the page says **Not Isolated**. The server never changes it. In the dashboard,
   open **Access Control** › **Policies**. If other computers in the account need Default, give them policies of
   their own first. Then switch **Default** off.
5. **Check.** Paste a token and press **Check Isolation** (a token with the **Auditor** role is enough). The page
   should say **Verified by policy check**. This checks NetBird's policies; it is not a traffic test.
6. **Clean up.** Revoke the setup key you typed by hand (**Setup Keys**), and delete the token or the service user.

**Later:** press **Check Isolation** about once a month (the page says **Not Recently Verified** after 30 days) and
after you change policies in the dashboard. The device key lasts a year; before it expires, press **Replace Device
Key**. Devices already paired keep working; the old key is revoked. A device you remove on the Devices page stays a
NetBird peer: delete it under **Peers** (the next check lists it). If the page reports a changed or missing group or
policy, press **Repair Network Isolation**. While isolation is set up, **Change Setup Key** is not offered: a key
typed by hand would put new devices outside the segment. To stop, press **Remove NetBird Connection**; the page
then names the groups, policy and key to delete in the dashboard.

**Stop using NetBird:** choose **Port Forwarding** under **Remote Connectivity Method**. The server keeps the key
for later.

**Remove NetBird, or link another NetBird account:** under **Remote Connectivity Method**, press **Remove NetBird
Connection**. The server leaves its NetBird network and deletes the setup key and its network isolation settings;
the method changes to Port Forwarding. The page then names what to delete in the old account's dashboard: the
server's peer (`fieldmap-server-<id>`) under **Peers** and, if network isolation was set up, its groups, policy and
key. To link another account, select **NetBird VPN** and enter that account's setup key. Devices stay paired; each
one must be on the local network once to pick up the new account. (`./scripts/remote.sh netbird-forget` on the
server does the same.)

**A lost device:** press **Remove** beside it on the Devices page, delete it under **Peers** in the NetBird
dashboard, revoke the setup key, create a new one, and enter it on the Remote Access page with **Change Setup Key**
and **Connect** (with network isolation: **Replace Device Key** instead). The other devices keep working.

**Your own NetBird server:** create the setup key on your NetBird server's dashboard, and enter its address (for
example `https://netbird.example.com`) in **Management URL** before you press **Connect**.

## Update the server

**From the Admin pages:** open **Admin** › **Software Update**. It shows the installed version (the short code of the
newest change, and its date) and one button, **Update Now**. Pressing it:

1. asks origin (the place the software came from) for anything new;
2. brings the new files in, only when that is a plain step forward (`git pull --ff-only`: nothing is merged, reset
   or discarded);
3. runs the installer the server was installed with, which rebuilds what changed and restarts the services.

The result is one area on the page, with an icon, a heading and a sentence, so that no log has to be read:

| Heading | Icon | What it says |
|---|---|---|
| **Update Running** (or **Starting Update**) | turning circle | The step it is in, and that you can leave the page. |
| **Update Complete** | ✓ | The new version, and that nothing more is needed. |
| **Already Up to Date** | ✓ | That nothing was changed and nothing more is needed. |
| **Update Failed** | ✕ | What stopped it (files changed on the server, a copy that has diverged from origin, no connection to origin, a map build running, the installer failing) and what to do next. The log opens by itself. |
| **Update Not Possible** | ✕ | Why **Update Now** cannot be pressed now, and what to do. |

The **Update Log** is folded after a success. The page shows the step it is in and, at the end, the new version, or what went wrong with the last lines of the
log. The services restart during an update, so the page may be unavailable for a moment; it carries on by itself.
If the installer fails after the new files came in, fix what the log says and press **Update Now** again: it runs
the installer again.

**Update Now stops, and says so,** when files of the software were changed on the server (it never discards
changes: save or undo them first), when the server's copy has changes that are not on origin and origin has new ones
(update it by hand), when origin cannot be reached, or when a map build, a change of the aerial imagery or **Free Up
Storage** is running (and none of these starts while an update runs). A second press while an update runs is refused. If an **Access Code**
is set, the page asks for it like the Map Builder does.

**The first time, update by hand.** A server gets **Software Update** from the installer, so the update that brings
it is done on the server (below); from then on **Update Now** does it. Until then the page says **Not Set Up Yet** and
shows the command. A server without systemd, one set up with `--no-builder` (it has no Admin pages), and one whose
software was not copied with git have no **Software Update**: update them by hand.

**By hand,** on the server:

```bash
cd <repo-dir>
git pull --ff-only
./scripts/install.sh
```

On a server installed beside the machine's own nginx, run `sudo ./scripts/install-nginx.sh` instead. If you
edited files on the server, run `git stash -u` before `git pull` and `git stash drop` after.

Do not leave the installer out. The update that brings [Aerial imagery](#aerial-imagery), for example, needs it: the
map server does not start without a new data file that the installer makes, and uploads need new settings of the web
front (see the [reference](reference.md#an-update-that-brings-aerial-imagery)).

**Maps built on another machine:** copy the `.mbtiles` files into the server's `data/` folder and restart the tile
server:

```bash
scp data/<name>.mbtiles <user>@<server-host>:<repo-dir>/data/
ssh <user>@<server-host> 'cd <repo-dir> && ./scripts/install.sh'     # or: docker restart tileserver
```

**The app:** the installer fetches the newest published release of the Fieldmap app when the server has internet.
Devices update by downloading it again from the Devices page.

## Back up the server

Keep a copy of these in `<repo-dir>/data/`:

| What | What it holds | If it is lost |
|---|---|---|
| `*.mbtiles` | The maps | Build them again (`imagery.mbtiles`: see the next line) |
| `imagery/` | The aerial imagery: each orthophoto's own tiles (`items/`) and their list (`index.json`) | Import every orthophoto again from your own GeoTIFF files. With this folder, `./scripts/imagery.sh rebuild` makes a lost `imagery.mbtiles` again |
| `remote/` | The server's certificates, the paired devices and the NetBird setup key | Pair every device again |
| `share/` | Shared items, waiting messages and the mesh radio channel key | Shared items and messages are gone; devices pick up a new channel key |
| `routing/` | Routing data | Build it again |
| `admin/` | The Map Builder's last choices | Choose again |

Also keep `.env`, and keep the server's address and any Access Code on paper.

## Troubleshooting

| Problem | What to do |
|---|---|
| The server's pages don't open. | Check the device is on the local network, the address is right, and the server is on. After a restart, wait a few minutes. |
| The map is empty or gray. | Move to a region the server has. A new server has no maps: build some first. |
| A tab shows **Unavailable**. | That service is stopped. Restart the server. If it stays, check `systemctl status fieldmap-admin` (Map Builder) or `fieldmap-remote` (Remote Access, Devices). |
| **Comms** shows **Unavailable**, or the app can't send messages. | Enable **Location Sharing and Messages** (Admin › Services). |
| **Comms** has no **Push-to-Talk** card, or **Listen** stops by itself. | Enable **Push-to-Talk** (Admin › Services). A message under **Listen** says why it stopped: switched off on the server, or listening moved to another tab of the same browser. |
| **Remote Access**, **Services** or **Devices** won't open. | These pages only open from the local network. |
| **Print** does nothing. | The browser blocked the print window. Use **Download PDF** and print the file. |
| An atlas stops or the browser closes. | Use a laptop or desktop, a smaller atlas, or **Standard** quality. |
| My drawings on the map are gone. | Items you didn't share are kept only in the browser that made them. Use the same browser, or import your exported file. |
| A route has dashed straight legs. | No way was found for those legs. Check the server has **Routing Data** for the area, and add points closer together (see [Routes](#routes)). |
| **Comms** says the server has no messages, or sharing is disabled. | Run the installer again after an update, and enable Location Sharing on the Devices page. |
| A build stops with a disk space message. | Free some space, or select fewer regions or layers. Starting the same build again resumes it. |
| An import says **This file is not a GeoTIFF**, that it has no position data, or that it is not 8-bit color. | In WebODM, download the orthophoto again as a GeoTIFF with 8-bit color, not as a picture (PNG or JPEG). |
| An import says **Not enough free storage**. | Free up storage, or ask the owner to set `IMAGERY_MAX_ZOOM` lower (see the [reference](reference.md#aerial-imagery)). |
| An upload says that the server's web front did not take a part of the upload. | The server was updated without its installer. Run the installer on the server again (see [Update the server](#update-the-server)). |
| An upload says that it cannot continue, or that the server has an unfinished upload that this browser did not start. | An upload continues only in the browser that started it. Under **Ready to Import**, press **Delete File** for the unfinished upload when it has stopped for one minute, then start again. |
| The **Aerial** style shows no orthophotos. | Press **Go to Imagery** in **Layers**, or **Show on Map** in the Map Builder. Check that **Orthophotos** is on in **Map Features**. On a new server, import an orthophoto first. |
| **Map Style** has no **Aerial**, or the map is blank after an update by hand. | Run the installer on the server: the map server needs a new file that the installer makes (see [Update the server](#update-the-server)). |
| Roads do not line up with the orthophoto. | An orthophoto without ground control points can be a few meters off. The server does not move it. |
| The app can't pair. | Enable Remote Connectivity (Admin › Remote Access), then press **Add Device** on Admin › Devices and use the new code within 10 minutes. |
| The join code is refused. | It is valid for 10 minutes and one device. Press **Add Device** for a new one. After five incorrect codes, the device must wait 10 minutes. |
| A paired device can't connect from the internet. | Check Remote Connectivity is enabled and read **Connectivity Status**. Bring the device to the local network once so it learns the server's current address and connectivity method. |
| **Connectivity Status** says the router did not open a port. | Turn on UPnP or NAT-PMP in the router, or use **Manual Port Forwarding**. With two routers in a row, forward on both or put the first in bridge mode. |
| **Connectivity Status** mentions a shared address (Starlink, mobile internet). | The router can't be reached from the internet. Use NetBird VPN. |
| NetBird stays on "starting" for more than 10 minutes. | Check the server has internet. Press **Change Setup Key**, then **Connect**. |
| NetBird is connected but a device can't get in. | Bring the device to the local network once with the app open. If the setup key expired, create a new one. |
| Nobody sees my location. | Location Sharing must be enabled on the server and started in the app (or set with **Set My Location** in a browser), and the others must take part too. |

`./scripts/remote.sh status` and `journalctl -u fieldmap-remote` show what the router and NetBird answered.

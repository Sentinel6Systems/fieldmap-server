# Push-to-talk: the app's side

This is the contract between the server (`tools/voice-server.py`) and the Fieldmap Android app for push-to-talk
voice. It is version 1. The server is the reference: where this text and the server differ, the server's tests
(`tools/test_voice_server.py`) decide.

## In short

- One WebSocket per device, at `/mapvoice/talk`. JSON text messages for control, binary messages for sound.
- Sound is Codec 2 (3200, 1600 or 700C bit/s), mono. The app encodes and decodes; the server never decodes, it
  only passes packets on and records them.
- Two ways to talk: to everybody on the server (`"*"`), or to one person (their `uid`), as with messages.
- One person talks at a time: on `"*"`, and to each person. Whoever asks while the floor is taken is told who has it.
- Every transmission of 0.3 s or more is kept on the server for 7 days as a `.c2` file. The app lists and
  plays them over plain HTTP.
- Off by default. The owner switches it on under **Admin > Services > Push-to-Talk**. `GET /mapvoice/info` tells the
  app whether it is on.

## Where

The same addresses as live sharing, with `/mapvoice/` in place of `/mapshare/`:

| Network | Base address | Who the server takes the device for |
|---|---|---|
| The server's local network | `http://<server>/mapvoice/` (on a Raspberry Pi install: the same) | its address (local addresses only) |
| Outside, through the gateway (router port or NetBird) | `https://<gateway>/mapvoice/`, with the device's paired certificate | its certificate |

Nothing else is needed: no new port, no sign-in. From outside, only paired devices get in (the gateway checks the
certificate when the WebSocket opens). The gateway serves HTTP/1.1 and HTTP/2; a WebSocket needs HTTP/1.1, which
OkHttp uses for WebSockets by itself.

## HTTP

| Request | Answer |
|---|---|
| `GET /mapvoice/info` | `{"version": 1, "enabled": true, "maxTalk": 60, "codecs": ["codec2-3200", "codec2-1600", "codec2-700c"], "keepDays": 7}`, also while off |
| `GET /mapvoice/talk` | the WebSocket (below); `503 {"enabled": false}` while off |
| `GET /mapvoice/clips?for=<uid>[,<uid>...][&since=<seq>]` | the recordings to everybody, to these devices, and from them, after `seq` |
| `GET /mapvoice/clips/<id>` | one recording: `application/octet-stream` (.c2); a `Range` header resumes a broken download (below) |
| `GET /mapvoice/upload/<id>?uid=<uid>` | how much of a talk being uploaded the server has (below) |
| `PUT /mapvoice/upload/<id>?uid=&name=&to=&time=&total=&offset=&codec=` | the next part of a talk recorded on the device (below) |

`/mapvoice/admin` is for the Devices page and is refused from outside.

Errors are JSON, `{"error": "<plain words>"}`, with these statuses: 400 (bad request), 403 (not a local or
paired device), 404, 405, 426 (not a WebSocket request), 429 (too many requests: wait and try again), 503
(switched off, or full).

### Recordings

```json
GET /mapvoice/clips?for=test-phone-0001&since=1764300000
{"seq": 1764300042, "keepDays": 7, "clips": [
  {"seq": 1764300041, "id": "<32 hex>", "from": "test-phone-0002", "name": "Bravo", "to": "*",
   "time": "2026-11-28T17:40:35Z", "ms": 4200, "bytes": 2107, "codec": "codec2-3200"}
]}
```

- `for`: the device's own uid (up to 8 uids, for a device that also relays for others).
- `since`: the `seq` of the last answer. Without it, everything still kept. `seq` only grows; keep the highest
  one seen. A recording that is gone (older than `keepDays`, or the server needed the room) is simply no longer
  listed, and `GET /clips/<id>` answers 404.
- `to` is `"*"` or the uid it was for; `time` is the server's clock (UTC) when it started; `ms` its length.
- The file is Codec 2's own `.c2` file (see "Sound"): the app decodes it itself.
- **Resuming a download.** Every answer has `Accept-Ranges: bytes`. Send `Range: bytes=<N>-` (or `bytes=<N>-<M>`,
  or `bytes=-<last N>`) for the rest: `206` with `Content-Range: bytes <first>-<last>/<size>`. A start at or past
  the end: `416` with `Content-Range: bytes */<size>`. More than one range, or a header the server does not read:
  `200` with the whole file. A recording never changes under its id, so no `If-Range` is needed.

### Uploads: nothing said is lost

On a bad link the server may get less of a live talk than was said, or the device may have no connection at all
when the button is pressed. The device keeps each talk it records and uploads it in parts:

- when the live talk ended with `reason` `silence` or `gone`, or its `ms` is clearly shorter than what was
  recorded, or the connection broke during it: with the `granted` id, and the upload **replaces** the live
  recording (only the device that talked may replace it);
- when it was recorded with no connection: with a new id the app makes (32 hex), as a voice message.

An uploaded talk needs no floor (two may overlap), and lasts at most `maxTalk` seconds.

```
PUT /mapvoice/upload/<id>?uid=<uid>&name=<name>&to=<"*" or uid>&time=<UTC>&total=<bytes>&offset=<N>&codec=<codec>
Content-Type: application/octet-stream
body: bytes N .. N+len-1 of the talk (at most 16 kB a part; the app sends 8 kB)
```

- `codec`: as in `talk` (below); required. One codec for the whole talk; it may differ from the live part it
  replaces.
- The talk: `FMPTT1` (6 bytes), then each packet as a 16-bit big-endian length and its bytes. At most 64 kB
  in all (`total`). Packets are checked as live sound (see "Sound").
- `time`: when the talk started, on the device's clock, as `2026-01-31T12:00:00Z`. Query values are URL-encoded
  (`%20` or `+` for a space).
- Answer: `200 {"have": <bytes the server has>, "done": false}` until the last part, then
  `200 {"have": <total>, "done": true, "clip": {...}}`. Asked again after that (an answer lost on the way), the
  same answer.
- `offset` other than what the server has: `409 {"have": N}`; carry on from N.
- `GET /mapvoice/upload/<id>?uid=<uid>`: `200 {"have": N, "done": false|true}` to resume after a break, or `404`
  when the server has nothing of it (start from 0). A PUT never answers 404 (an unknown id starts a new upload):
  404 or 405 on a PUT means a server from before uploads.
- Refused, drop the talk: `400` (a bad value, or the talk is not one: not `FMPTT1`, cut short, not whole frames of its codec, no codec,
  shorter than 0.3 s, longer than `maxTalk`), `403` (another device's talk), `413` (too large). Try again later:
  `503` (too many uploads at once), `507` (the server's disk is full).
- An upload not finished in 24 hours is forgotten, and so is every upload under way when the service restarts:
  `GET` then answers 404.

When it is done, the devices it concerns get the usual `clip` message (below) with `"uploaded": true`, and a new
`seq`: a device that heard the live part plays it again in full. `GET /clips` lists it as any recording.

## The WebSocket

Open `GET /mapvoice/talk` as a WebSocket (version 13). The server sends a ping every 20 seconds; answer pongs (OkHttp
does that by itself). The server closes a connection it heard nothing from in 65 seconds.

Rules for frames from the app: each message in one frame (no fragments), masked as every client does. Text: at most
1024 bytes. Binary: one Codec 2 packet, at most 400 bytes.

### 1. Say who you are

The first message, within 10 seconds:

```json
{"type": "hello", "version": 1, "uid": "test-phone-0001", "name": "Alpha", "silence": 8, "ahead": 8}
```

`uid` and `name` follow the same rules as for live sharing and messages (uid: 8 to 64 letters, digits or hyphens;
name: 1 to 24 characters, one line).

`silence` and `ahead` are optional, for a slow link (poor mobile data, satellite) where sound arrives in bursts:
seconds, numbers. `silence`: how long without a packet ends this device's transmission; `ahead`: how much sound
this device may send ahead of the clock after a stall. Each is 2 seconds by default and at most 10: a value under 2
counts as 2, over 10 as 10, and anything that is not a number as 2. They apply to this device's own transmissions.
The server answers:

```json
{"type": "welcome", "version": 1, "maxTalk": 60, "keepDays": 7, "silence": 8, "ahead": 8,
 "codecs": ["codec2-3200", "codec2-1600", "codec2-700c"],
 "people": [{"uid": "test-phone-0001", "name": "Alpha"}, {"uid": "test-phone-0002", "name": "Bravo"}]}
```

`silence` and `ahead` in `welcome` are the values in use for this connection. A server from before they existed
sends neither: then both are 2.

`people` is everybody connected now, the device itself included. Whenever it changes, every device gets:

```json
{"type": "people", "people": [...]}
```

A second connection with the same uid replaces the first (the old one is closed with code 4001): after a network
change, simply connect again.

### 2. Talk

When the user presses the button:

```json
{"type": "talk", "to": "*", "codec": "codec2-3200"}
{"type": "talk", "to": "test-phone-0002", "codec": "codec2-1600"}
```

`codec`: what the sound of this transmission is in, one of `codecs` in `welcome`: `codec2-3200`,
`codec2-1600` or `codec2-700c` (see "Sound"); required. The sender picks it, for each transmission.

The answer is one of:

```json
{"type": "granted", "id": "<32 hex>", "to": "*", "maxTalk": 60, "codec": "codec2-3200"}
{"type": "denied", "to": "*", "reason": "busy", "by": {"uid": "test-phone-0002", "name": "Bravo"}, "text": "Bravo is talking."}
```

`reason` is one of `busy` (somebody has the floor: `by`), `codec` (no codec, or one the server does not take), `offline` (that person is not connected), `talking` (this
device already holds a floor: release it first), `often` (more than about one a second: wait), `bad` (the
recipient is not a uid). `text` is plain words the app may show as they are.

Who has the floor:

- `"*"`: one device at a time.
- One person: free unless that person is talking (to anybody) or somebody else is talking to them.
- A talk to one person may go on while somebody talks to everybody. A device may therefore hear two transmissions at
  once (see "Listen").

After `granted`, send the sound: one binary message per packet, as they come from the encoder, in real time.
When the user lets go:

```json
{"type": "release"}
```

The server answers when the transmission has ended, for whatever reason:

```json
{"type": "ended", "id": "<32 hex>", "ms": 4200, "reason": "released", "kept": true, "codec": "codec2-3200"}
```

`reason`: `released`; `time` (`maxTalk` seconds reached: the app should tell the user and stop sending); `silence`
(no packet for `silence` seconds, 2 by default: a stalled network); `gone` (the person it was for left, or the connection was replaced).
`kept`: whether it was recorded (shorter than 0.3 s, or the server's disk was full: not).

Packets sent without the floor, packets that are not whole frames of the talk's codec, and sound sent faster than real time (more than `ahead`
seconds ahead of the clock, 2 by default) are dropped without a word.

### 3. Listen

When somebody starts talking to this device or to everybody:

```json
{"type": "start", "stream": 7, "id": "<32 hex>", "from": "test-phone-0002", "name": "Bravo", "to": "*", "time": "2026-11-28T17:40:35Z", "codec": "codec2-1600"}
```

Then binary messages: the first byte is the `stream` number (1 to 255), the rest one packet. Then:

```json
{"type": "end", "stream": 7, "id": "<32 hex>", "ms": 4200, "reason": "released", "codec": "codec2-1600"}
```

A device that connects while somebody talks to everybody gets `start` at once and hears the rest.

Two streams at once (one to everybody, one to this device alone): play the one to this device and mute the other,
which stays in the recordings. A stream whose `end` never comes (the connection broke) is over when the connection
is.

When a transmission was kept, the devices it concerns (everybody, or the two people) get:

```json
{"type": "clip", "clip": {"seq": 1764300041, "id": "<32 hex>", "from": "test-phone-0002", "name": "Bravo", "to": "*", "time": "2026-11-28T17:40:35Z", "ms": 4200, "bytes": 2107, "codec": "codec2-3200"}}
```

the same entry `GET /clips` lists.

### Other messages

- `{"type": "ping"}` is answered with `{"type": "pong"}`, for an app that wants to measure the round trip.
- Messages of a type the server does not know are ignored, both ways: an app must ignore unknown types and fields
  too, so that either side can be newer.

### Close codes

| Code | Meaning | What the app does |
|---|---|---|
| 1000, 1001 | normal close, or the server is going down | connect again after a few seconds |
| 1002, 1003, 1007, 1008, 1009 | the app broke a rule (a fragment, not JSON, no hello first, too large, too slow to read) | log it; connect again after a while |
| 1013 | the server is full, or this device has too many connections | try again in a minute |
| 4001 | replaced by a newer connection of the same uid | nothing |
| 4002 | the device check is due (from outside, after 10 minutes, only when nobody talks) | connect again at once |
| 4003 | push-to-talk was switched off | stop; ask `GET /mapvoice/info` from time to time |
| 4004 | another protocol version | tell the user that the app or the server needs an update |

## Sound

Each transmission is in one codec, named in `talk` and given to listeners in `start` (also `granted`, `end`,
`ended`, and each recording's `codec`).

**Codec 2** (codec2.org, 8 kHz mono): each packet is a whole number of frames, at most 1 s of them, as `c2enc`
packs them:

| `codec` | Frame | Bytes a frame | Frames a packet | `.c2` mode |
|---|---|---|---|---|
| `codec2-3200` | 20 ms | 8 | 1 to 50 | `00` |
| `codec2-1600` | 40 ms | 8 | 1 to 25 | `02` |
| `codec2-700c` | 40 ms | 4 (28 bits) | 1 to 25 | `08` |

The app sends 480 ms a packet (fewer frames in the last one of a talk). Anything else is dropped. Its length is
the frames times the frame's length. Its recordings are Codec 2's own `.c2` file, as `c2enc` writes it and `c2dec`
reads it: `C0 DE C2`, version `01 02`, the mode, flags `00`, then the frames; `application/octet-stream`. Android has no player for it: the app
decodes it itself. The server never converts one codec into the other. Opus is no longer taken: recordings in Opus from before are
deleted when the service starts.

## The map in a browser (listen only)

The server's map (`/map/`, Comms) takes part as a device that only listens (`print/src/voice.js`, `print/src/ptt.js`).
It uses what is described above and nothing else, on the page's own address (no new port or path):

- `GET /mapvoice/info` decides whether the Push-to-Talk part of Comms is shown (`enabled` is true, `version` is 1).
- Pressing **Listen** opens `/mapvoice/talk` (`ws:` on http, `wss:` on https) and sends the `hello` with the browser's
  own `uid` (`web-` and 16 hex digits, kept in the browser) and its Display Name. It never sends `talk`, `release` or
  sound. It shows in `people` like any device.
- `start`, the binary packets and `end` are decoded in the browser (Codec 2, WebAssembly: `print/codec2/README.md`). With
  two streams at once, the one to this browser is played and the one to `"*"` is muted. The browser ignores a stream it
  cannot decode, a packet that is not whole frames or is longer than a second, and every unknown message type.
- `GET /mapvoice/clips?for=<uid>` and `GET /mapvoice/clips/<id>` list and fetch the recordings; a `.c2` file is decoded
  in the browser and played when the person presses **Play**.
- Close codes as the table above: 4001 (another page of the same browser took over) and 4003 and 4004 stop it with a
  message; the others connect again.

## What the server does not do

- No sign-in beyond the gateway's certificate from outside, as for live sharing: anybody on the server's local network
  may connect while push-to-talk is on, and may list and play the recordings. The owner switch and the README say so.
- No end-to-end encryption: the server stores the sound. From outside, the link to the gateway is TLS.
- No mixing, no transcoding (a Codec 2 talk stays Codec 2), no sound over the mesh radios (LoRa cannot carry it).
- A device removed from the list of paired devices, or remote access switched off, can keep a connection that is
  already open until the next device check (code 4002: at most 10 minutes, at the first moment nobody talks on it).

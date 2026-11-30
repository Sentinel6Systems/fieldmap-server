#!/usr/bin/env python3
"""fieldmap-server: push-to-talk voice for the Fieldmap Android app.

A device holds its talk button and speaks; the others hear it at once, like a radio. Two ways
to talk: to everybody on this server ("*"), or to one person (a device's uid), as with
messages. One person talks at a time on each: whoever asks while somebody else talks is told
who has the floor. Each transmission is also kept on the disk for a week, so a device that was
away can play what it missed.

The server never decodes the sound. The app encodes it as Codec 2 (3200, 1600 or 700C bit/s: the
user's Voice Quality), or as Opus (mono), and sends the packets over one WebSocket; the server checks each
packet's length and duration, passes it on to the devices that are listening, and writes it into
a file: Ogg Opus (a standard file that Android's MediaPlayer plays), or Codec 2's own .c2 (the app
plays that itself). The sender picks the codec, per transmission. docs/push-to-talk.md is the
app's side of all this.

Off until the owner switches it on, on the Devices page. While off, nobody can connect, the
recordings cannot be listened to, and the open connections are closed.

What it answers (the web server and the gateway put /mapvoice/ in front):
  GET    /info                  {"version", "enabled", "maxTalk", "codec", "codecs", "keepDays"}, also while off
  GET    /talk                  the WebSocket (see "The conversation" below)
  GET    /clips?for=<uid>[,<uid>...][&since=<seq>]
                                the recordings to everybody, to these devices, and from them
  GET    /clips/<id>            one recording (audio/ogg); one byte range of it with a Range header
  GET    /upload/<id>?uid=<uid> how much of a talk being uploaded the server has: {"have"}
  PUT    /upload/<id>?uid=&name=&to=&time=&total=&offset=
                                the next part of a talk the device recorded (see "Uploads" below)
  GET    /admin                 for the Devices page: the switch, who is connected, the recordings
  POST   /admin                 {"on": true|false}: the switch; {"deleteClips": true}: every recording goes

Who may ask, as for live sharing (tools/share-server.py):
  * through the box's web server, which puts the caller's address in X-Real-IP: callers on
    the local network, for everything;
  * through the gateway, which puts the device's certificate in X-Fieldmap-Fingerprint after
    checking it: everything but /admin;
  * with neither header: programs on the box itself.

The gateway checks a device's certificate when the WebSocket opens, not for each packet. So a
connection from outside is closed after CHECK_AGAIN seconds, at the first moment nobody talks
on it, and the app connects again: a device removed from the list (or remote access switched
off) is out within that time.

This service is on its own: it takes what devices send, also from outside, so it gets to read
and write its own folder (data/voice/) and nothing else of the box's (systemd/fieldmap-voice.service).

Python's standard library and the `ip` command only.

  voice-server.py serve [--port 8094] [--host 127.0.0.1]     also always on data/voice/run/voice.sock
  voice-server.py status

Settings in the environment (scripts/remote.sh reads them from .env):
  REMOTE_PIN         the box's code: the Devices page's switch then asks for it
  VOICE_MAX_MB       the most the recordings may take on the disk together (default 256);
                     the oldest go first
"""
import argparse
import base64
import hashlib
import ipaddress
import json
import os
import queue
import re
import secrets
import signal
import socket
import socketserver
import struct
import sys
import threading
import time
import traceback
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote_plus, urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import portmap  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VOICE = os.path.abspath(os.environ.get("VOICE_DIR") or os.path.join(ROOT, "data", "voice"))
RUN = os.path.join(VOICE, "run")
SOCKET = os.path.join(RUN, "voice.sock")
SETTINGS = os.path.join(VOICE, "settings.json")     # the Devices page's switch
CLIPS = os.path.join(VOICE, "clips")                # the recordings: <id>.opus or <id>.c2
INDEX = os.path.join(VOICE, "clips.json")           # what they are: who, to whom, when, how long

VERSION = 1
CODEC = {"name": "opus", "channels": 1, "sampleRate": 16000, "bitrate": 8000, "frameMs": 120}   # what the app sends; told, not enforced
# The codecs a transmission may be in: Opus, or Codec 2 (codec2.org) in one of three modes, each a
# frame of a fixed length in a fixed number of bytes (c2enc's packing): bytes, milliseconds, and its
# number in a .c2 file's header.
CODEC2 = {"codec2-3200": (8, 20, 0), "codec2-1600": (8, 40, 2), "codec2-700c": (4, 40, 8)}
CODECS = ["opus", *CODEC2]
C2_MAGIC = b"\xc0\xde\xc2"
MAX_C2_MS = 1000                # milliseconds of sound in one Codec 2 packet
CLIP_KEYS = ("seq", "id", "from", "name", "to", "time", "ms", "bytes", "codec")
MAX_TALK = 60                   # seconds one transmission may last, like a radio's time-out timer
SILENCE = 2.0                   # seconds without a packet that end a transmission (a device that went quiet)
MOST_WAIT = 10.0                # the most a device may ask for, in its hello, as its SILENCE and AHEAD (a slow link)
MIN_KEEP = 0.3                  # seconds: a shorter transmission (a button touched by mistake) is not kept
KEEP_DAYS = 7                   # a recording is kept this long at most
HELLO_WITHIN = 10               # seconds a new connection has to say who it is
PING_EVERY = 20                 # seconds between the server's pings
DEAD_AFTER = 65                 # seconds without anything from a device that close its connection
CHECK_AGAIN = 600               # seconds after which a connection from outside is closed when idle (see above)
MAX_CONNECTIONS = 100           # devices connected at once
MAX_PER_PHONE = 4               # ...of which with one paired device's certificate (one is normal)
MAX_PER_ADDRESS = 25            # ...and from one address on the home network
MAX_PACKET = 1275               # bytes of one Opus packet (Opus's own limit)
MAX_PACKET_MS = 120             # milliseconds of sound in one packet (Opus's own limit)
AHEAD = 2.0                     # seconds of sound a device may send ahead of the clock (a burst after a stall)
MAX_TEXT_FRAME = 1024           # bytes of a JSON message on the WebSocket
OUT_QUEUE = 256                 # messages waiting for one slow device; more and its sound is dropped
MAX_CLIPS = 20000
MAX_FOR = 8                     # devices one GET /clips may ask for
UPLOAD_MAGIC = b"FMPTT1"        # the start of an uploaded talk; then each packet as a u16 (big-endian) length and its bytes
MAX_UPLOAD = 64 << 10           # bytes of one uploaded talk (60 s at 8 kbit/s, with its framing, is about 60 kB)
MAX_PART = 16 << 10             # bytes of one PUT (the app sends 8 kB)
MAX_UPLOADS = 200               # uploads under way, or finished and remembered, at once
UPLOAD_DAYS = 1                 # an unfinished upload is forgotten after this; a finished one is remembered as long
ADMIN_BYTES = 1024
MAX_BUSY = 32                   # plain requests answered at the same time (WebSockets are counted apart)
PRE_SKIP = 312                  # Ogg Opus pre-skip in 48 kHz samples: what Opus encoders add at the start

# Per caller, as (a second, burst): every request; transmissions asked for; the switch (the
# box's code must not be guessable by trying).
RATE_ALL = (10, 60)
RATE_TALK = (1, 10)
RATE_SWITCH = (1 / 6, 10)

ID = re.compile(r"[A-Za-z0-9-]{8,64}")
CLIP_ID = re.compile(r"[0-9a-f]{32}")
TIME = re.compile(r"20[0-9]{2}-[01][0-9]-[0-3][0-9]T[0-2][0-9]:[0-5][0-9]:[0-6][0-9]Z")
FINGERPRINT = re.compile(r"[0-9a-f]{40}")
# Marks that turn the direction of the text around them: a name could hide what it says.
TURNING = set("‪‫‬‭‮⁦⁧⁨⁩")
WS_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"   # RFC 6455's fixed key suffix, the same in every WebSocket server  s6-allow

lock = threading.RLock()
# Writing to the disk (an SD card may take a second) is done holding `disk`, never `lock`, which
# every live sound packet needs. `disk` keeps the recordings' files and clips.json in order; it is
# taken before `lock`, never inside it.
disk = threading.Lock()
on = False                      # the switch; read from SETTINGS when the service starts
devices = {}                    # uid -> Connection, the devices connected now
talks = {}                      # talk id -> Talk, the transmissions going on now
clips = {"seq": 0, "list": []}  # read from INDEX; see "Recordings"
buckets = {}                    # (what, caller) -> [tokens, clock()]
streams = [0]                   # the last stream number given out (1 to 255, then round again)


class Refused(Exception):
    """An answer other than 200: Refused(status, plain words)."""

    def __init__(self, status, text):
        super().__init__(text)
        self.status, self.text = status, text


def clock():
    """Seconds that only go forward: a box without a clock chip sets its time after it starts."""
    return time.monotonic()


def setting(name, default=""):
    return os.environ.get(name) or default


def now_text():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def write_private(path, data):
    """Writes a file only its owner can read, all at once, and waits until it is on the disk:
    boxes get unplugged."""
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def bad_text(text):
    """True for text with control characters, line breaks or direction marks in it."""
    return any(unicodedata.category(c) in ("Cc", "Cs", "Zl", "Zp") or c in TURNING for c in text)


def clean_id(value, what="uid"):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError(f"The {what} must be 8 to 64 letters, digits or hyphens.")
    return value


def clean_name(value):
    if not isinstance(value, str) or bad_text(value) or not 1 <= len(value.strip()) <= 24:
        raise ValueError("The name must have 1 to 24 characters.")
    return value.strip()


# ---------- the switch ----------

def load_settings():
    """Reads the switch: off unless the file says on."""
    global on
    try:
        with open(SETTINGS) as f:
            data = json.load(f)
        on = isinstance(data, dict) and data.get("enabled") is True
    except (OSError, ValueError):
        on = False
    return on


def set_enabled(value):
    """Off: every connection is closed at once (and every transmission ends). The recordings
    stay on the disk."""
    global on
    with disk:
        write_private(SETTINGS, json.dumps({"enabled": bool(value)}).encode())
    with lock:
        on = bool(value)
        gone = [] if on else list(devices.values())
    for c in gone:
        c.close(4003, "disabled")


# ---------- Opus packets ----------

# The first byte of an Opus packet (RFC 6716, 3.1) says how long each of its frames is and how
# many there are. That is all the server reads of the sound.
SILK_MS = (10, 20, 40, 60)
HYBRID_MS = (10, 20)
CELT_MS = (2.5, 5, 10, 20)


def opus_samples(packet):
    """The packet's length in 48 kHz samples; ValueError for one that is not mono Opus within
    Opus's limits."""
    if not 1 <= len(packet) <= MAX_PACKET:
        raise ValueError("An Opus packet has 1 to 1275 bytes.")
    toc = packet[0]
    config, stereo, code = toc >> 3, toc & 4, toc & 3
    if stereo:
        raise ValueError("Send mono sound.")
    frame = SILK_MS[config % 4] if config < 12 else HYBRID_MS[config % 2] if config < 16 else CELT_MS[config % 4]
    if code == 0:
        count = 1
    elif code in (1, 2):
        count = 2
    else:
        if len(packet) < 2:
            raise ValueError("The Opus packet is cut short.")
        count = packet[1] & 0x3F
        if count == 0:
            raise ValueError("The Opus packet has no frames.")
    if frame * count > MAX_PACKET_MS:
        raise ValueError("An Opus packet holds at most 120 ms of sound.")
    return int(frame * count * 48)


def packet_samples(codec, packet):
    """A packet's length in 48 kHz samples, in its codec; ValueError for one that does not fit it."""
    if codec == "opus":
        return opus_samples(packet)
    size, ms, _ = CODEC2[codec]
    most = MAX_C2_MS // ms
    if not packet or len(packet) % size or len(packet) // size > most:
        raise ValueError(f"A {codec} packet is 1 to {most} frames of {size} bytes.")
    return len(packet) // size * ms * 48


def clip_data(codec, packets):
    """A recording's file: Ogg Opus, or Codec 2's .c2 (c2enc's 7-byte header: magic, version 1.2,
    mode, flags; then the frames)."""
    if codec == "opus":
        return ogg_opus(packets)
    return C2_MAGIC + bytes([1, 2, CODEC2[codec][2], 0]) + b"".join(p for p, _ in packets)


def clip_path(clip_id, codec):
    return os.path.join(CLIPS, clip_id + (".opus" if codec == "opus" else ".c2"))


# ---------- Ogg Opus files ----------

# RFC 3533 (Ogg) and RFC 7845 (Opus in Ogg): pages of up to 255 segments, each with a
# checksum of its own (CRC-32, polynomial 0x04C11DB7, not reflected: not zlib's).
def _crc_table():
    table = []
    for i in range(256):
        r = i << 24
        for _ in range(8):
            r = ((r << 1) ^ 0x04C11DB7) if r & 0x80000000 else r << 1
        table.append(r & 0xFFFFFFFF)
    return table


CRC_TABLE = _crc_table()


def ogg_crc(data):
    crc = 0
    for b in data:
        crc = ((crc << 8) & 0xFFFFFFFF) ^ CRC_TABLE[((crc >> 24) ^ b) & 0xFF]
    return crc


def ogg_page(serial, sequence, granule, packets, flags=0):
    """One page holding whole packets (the caller keeps it under 255 segments)."""
    lacing = b""
    for p in packets:
        lacing += b"\xff" * (len(p) // 255) + bytes([len(p) % 255])
    header = struct.pack("<4sBBqIIIB", b"OggS", 0, flags, granule, serial, sequence, 0, len(lacing)) + lacing
    body = b"".join(packets)
    crc = ogg_crc(header + body)
    return header[:22] + struct.pack("<I", crc) + header[26:] + body


def ogg_opus(packets, rate=CODEC["sampleRate"]):
    """An Ogg Opus file of these packets, each given as (bytes, samples at 48 kHz)."""
    serial = secrets.randbits(32)
    head = b"OpusHead" + struct.pack("<BBHIhB", 1, 1, PRE_SKIP, rate, 0, 0)
    vendor = b"fieldmap-server"
    tags = b"OpusTags" + struct.pack("<I", len(vendor)) + vendor + struct.pack("<I", 0)
    out = [ogg_page(serial, 0, 0, [head], flags=2), ogg_page(serial, 1, 0, [tags])]
    sequence, granule, page, segments = 2, 0, [], 0
    for i, (data, samples) in enumerate(packets):
        need = len(data) // 255 + 1
        if page and (segments + need > 255 or len(page) >= 50):
            out.append(ogg_page(serial, sequence, granule, page))
            sequence, page, segments = sequence + 1, [], 0
        page.append(data)
        segments += need
        granule += samples
    out.append(ogg_page(serial, sequence, granule, page, flags=4))     # the last page: end of stream
    return b"".join(out)


# ---------- recordings: on the disk, for a week at most ----------

# Every transmission is kept as an Ogg Opus file in data/voice/clips/, with a line in
# clips.json: who spoke, to whom, when, how long. A device asks for those to everybody, to
# itself and from itself (by its uid), as with messages; like messages, they are for the
# people of this server: anybody who may connect here may listen to them. Older than a week,
# or more than VOICE_MAX_MB together, and the oldest go.

def max_bytes():
    try:
        return max(1, int(setting("VOICE_MAX_MB", "256"))) << 20
    except ValueError:
        return 256 << 20


def clean_clip(entry):
    """A line of clips.json, checked as when it was written; ValueError otherwise."""
    if not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or not CLIP_ID.fullmatch(entry["id"]):
        raise ValueError("not a recording")
    if entry.get("to") != "*":
        clean_id(entry.get("to"))
    return {"seq": int(entry["seq"]), "id": entry["id"], "from": clean_id(entry.get("from")), "name": clean_name(entry.get("name")),
            "to": entry["to"], "time": str(entry["time"])[:40], "at": float(entry["at"]), "ms": int(entry["ms"]), "bytes": int(entry["bytes"]),
            "codec": entry.get("codec", "opus") if entry.get("codec", "opus") in CODECS else "opus"}


def load_clips():
    """Reads clips.json. With none (or one that cannot be read, which is put aside), there are no
    recordings, and seq starts from the clock: a device that knew this server before never holds
    a seq that it will come to again. Files without a line, and lines without a file, go."""
    global clips
    with lock:
        os.makedirs(CLIPS, exist_ok=True)
        try:
            with open(INDEX) as f:
                data = json.load(f)
            kept = []
            for entry in data["list"]:
                try:
                    kept.append(clean_clip(entry))
                except (ValueError, KeyError, TypeError):
                    pass
            clips = {"seq": int(data["seq"]), "list": kept}
        except FileNotFoundError:
            clips = {"seq": int(time.time()), "list": []}
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            print("The list of recordings cannot be read (%s): put aside as clips.json.bad, starting empty." % e, flush=True)
            try:
                os.replace(INDEX, INDEX + ".bad")
            except OSError:
                pass
            clips = {"seq": int(time.time()), "list": []}
        files = set(os.listdir(CLIPS))
        clips["list"] = [c for c in clips["list"] if os.path.basename(clip_path(c["id"], c["codec"])) in files]
        listed = {os.path.basename(clip_path(c["id"], c["codec"])) for c in clips["list"]}
        for name in files - listed:
            stem, ext = os.path.splitext(name)
            if ext in (".opus", ".c2") and CLIP_ID.fullmatch(stem):
                os.unlink(os.path.join(CLIPS, name))
        for i in tidy():
            remove_file(i)
        return clips


def remove_file(clip_id):
    for ext in (".opus", ".c2"):
        try:
            os.unlink(os.path.join(CLIPS, clip_id + ext))
        except OSError:
            pass


def save_index():
    """Writes clips.json as the list is now. Called holding `disk`, not `lock`."""
    with lock:
        data = json.dumps(clips).encode()
    write_private(INDEX, data)


def tidy(room=0):
    """Takes what is older than a week, and the oldest until `room` more bytes fit, off the list
    (holding `lock`); the ids that went, whose files the caller removes (holding `disk`)."""
    limit, most = time.time() - KEEP_DAYS * 86400, max_bytes()
    gone = [c for c in clips["list"] if c["at"] < limit]
    kept = [c for c in clips["list"] if c["at"] >= limit]
    total = sum(c["bytes"] for c in kept)
    while kept and (total + room > most or len(kept) >= MAX_CLIPS):
        total -= kept[0]["bytes"]
        gone.append(kept.pop(0))
    clips["list"] = kept
    return [c["id"] for c in gone]


def add_clip(clip_id, data, line, replace=False):
    """Writes a recording and its line in clips.json, holding `lock` only to change the list;
    the line, or None when the disk is full. `replace`: one of the same id goes first."""
    with disk:
        with lock:
            if not clips["seq"]:
                load_clips()
            if len(data) > max_bytes():
                return None
            gone = [clip_id] if replace else []     # the live part, perhaps in the other codec
            clips["list"] = [c for c in clips["list"] if c["id"] not in gone]
            gone += tidy(len(data))
        for i in gone:
            remove_file(i)
        try:
            write_private(clip_path(clip_id, line["codec"]), data)
            with lock:
                entry = {"seq": clips["seq"] + 1, "id": clip_id, **line, "at": time.time(), "bytes": len(data)}
                clips["list"].append(entry)
                clips["seq"] += 1
            save_index()
            return entry
        except OSError as e:
            with lock:
                clips["list"] = [c for c in clips["list"] if c["id"] != clip_id]
            remove_file(clip_id)
            try:
                save_index()
            except OSError:
                pass
            print("A recording could not be written: %s" % e, flush=True)
            return None


def keep_clip(talk):
    """Writes a transmission that has ended to the disk; its line in clips.json, or None when the
    disk is full."""
    return add_clip(talk.id, clip_data(talk.codec, talk.packets),
                    {"from": talk.by.uid, "name": talk.by.name, "to": talk.to, "time": talk.time, "ms": talk.ms(), "codec": talk.codec})


# ---------- uploads ----------

# A device on a bad link keeps each talk it records. When the server got less of a live talk than
# was said (it ended on "silence" or "gone", or the connection broke), or the talk was recorded with
# no connection at all, the device uploads it in parts: it then replaces the live recording of the
# same id, or is kept as a new one (a voice message). Uploaded talks need no floor and may overlap;
# each is at most MAX_TALK seconds. The parts are kept in memory: after a restart the device starts
# again from 0.
uploads = {}                    # id -> {"uid", "name", "to", "time", "total", "codec", "data", "at", "clip"}


def forget_uploads():
    limit = clock() - UPLOAD_DAYS * 86400
    for i in [i for i, u in uploads.items() if u["at"] < limit]:
        del uploads[i]


def read_talk(data, codec="opus"):
    """The packets of an uploaded talk, as (packet, samples); ValueError in plain words otherwise."""
    if data[:len(UPLOAD_MAGIC)] != UPLOAD_MAGIC:
        raise ValueError("This is not a recorded talk (FMPTT1).")
    packets, at, samples = [], len(UPLOAD_MAGIC), 0
    while at < len(data):
        if at + 2 > len(data):
            raise ValueError("The recorded talk is cut short.")
        n = struct.unpack("!H", data[at:at + 2])[0]
        packet = data[at + 2:at + 2 + n]
        if len(packet) != n:
            raise ValueError("The recorded talk is cut short.")
        count = packet_samples(codec, packet)
        samples += count
        if samples > MAX_TALK * 48000:
            raise ValueError(f"A talk lasts at most {MAX_TALK} seconds.")
        packets.append((packet, count))
        at += 2 + n
    if samples < MIN_KEEP * 48000:
        raise ValueError("The recorded talk is too short to keep.")
    return packets


def store_upload(clip_id, u, packets):
    """Keeps a finished upload as a recording, in place of one with the same id (it gets a new seq);
    its line in clips.json, or None when the disk is full."""
    return add_clip(clip_id, clip_data(u["codec"], packets),
                    {"from": u["uid"], "name": u["name"], "to": u["to"], "time": u["time"], "ms": sum(n for _, n in packets) // 48,
                     "codec": u["codec"]}, replace=True)


def tell_clip(entry, uploaded=False):
    """A new recording: the devices it concerns are told."""
    clip = {k: entry[k] for k in CLIP_KEYS}
    if uploaded:
        clip["uploaded"] = True
    for d in list(devices.values()):
        if entry["to"] == "*" or d.uid in (entry["to"], entry["from"]):
            d.send_json({"type": "clip", "clip": clip})


def upload_state(clip_id, uid):
    with lock:
        forget_uploads()
        u = uploads.get(clip_id)
        if u is None:
            raise Refused(404, "The server has nothing of this talk.")
        if u["uid"] != uid:
            raise Refused(403, "This talk is another device's.")
        return 200, {"have": u["total"] if u["clip"] else len(u["data"]), "done": bool(u["clip"])}


def upload_part(clip_id, q, part):
    """One PUT of an upload: (status, answer)."""
    try:
        uid, name = clean_id(q.get("uid")), clean_name(q.get("name"))
        to = q.get("to")
        if to != "*":
            clean_id(to, "recipient")
        codec = q.get("codec") or "opus"
        if codec not in CODECS:
            raise ValueError("The codec must be one of " + ", ".join(CODECS) + ".")
        if not TIME.fullmatch(q.get("time") or ""):
            raise ValueError("The time must look like 2026-01-31T12:00:00Z.")
        total, offset = int(q.get("total") or ""), int(q.get("offset") or "")
    except (TypeError, ValueError) as e:
        raise Refused(400, str(e) if str(e) and not str(e).startswith("invalid literal") else "Give uid, name, to, time, total and offset.")
    if not len(UPLOAD_MAGIC) < total <= MAX_UPLOAD:
        raise Refused(413, f"A recorded talk is at most {MAX_UPLOAD // 1024} kB.")
    with lock:
        forget_uploads()
        u = uploads.get(clip_id)
        if u is None:
            # A live talk of this id is only the talker's to replace.
            old = next((c for c in clips["list"] if c["id"] == clip_id), None) if clips["seq"] else None
            if (old and old["from"] != uid) or any(t.id == clip_id and t.by.uid != uid for t in talks.values()):
                raise Refused(403, "This talk is another device's.")
            if len(uploads) >= MAX_UPLOADS:
                raise Refused(503, "The server is busy with other uploads. Try again later.")
            u = uploads[clip_id] = {"uid": uid, "name": name, "to": to, "time": q["time"], "total": total, "codec": codec,
                                    "data": bytearray(), "at": clock(), "clip": None}
        if u["uid"] != uid:
            raise Refused(403, "This talk is another device's.")
        if u["clip"]:
            return 200, {"have": u["total"], "done": True, "clip": u["clip"]}
        if total != u["total"] or codec != u["codec"]:
            raise Refused(400, "The talk's size or codec changed during its upload.")
        if offset != len(u["data"]):
            return 409, {"have": len(u["data"])}
        if not part or offset + len(part) > total:
            raise Refused(400, "The part does not fit the talk's size.")
        u["data"] += part
        u["at"] = clock()
        if len(u["data"]) < total:
            return 200, {"have": len(u["data"]), "done": False}
        data = bytes(u["data"])
    try:
        packets = read_talk(data, u["codec"])
    except ValueError as e:
        with lock:
            uploads.pop(clip_id, None)
        raise Refused(400, str(e))
    entry = store_upload(clip_id, u, packets)
    if entry is None:
        with lock:
            uploads.pop(clip_id, None)
        raise Refused(507, "The server could not keep the talk. Its disk may be full.")
    clip = {k: entry[k] for k in CLIP_KEYS}
    with lock:
        u["clip"], u["data"] = clip, bytearray()
    tell_clip(entry, uploaded=True)
    return 200, {"have": total, "done": True, "clip": clip}


def clips_for(uids, since=None):
    """The recordings to everybody, to these devices and from them, after `since`."""
    with lock:
        if not clips["seq"]:
            load_clips()
        stale = any(c["at"] < time.time() - KEEP_DAYS * 86400 for c in clips["list"])
    if stale:                           # older than a week: gone from the list and the disk first
        with disk:
            with lock:
                gone = tidy()
            for i in gone:
                remove_file(i)
            if gone:
                save_index()
    with lock:
        wanted = set(uids)
        found = [{k: c[k] for k in CLIP_KEYS} for c in clips["list"]
                 if (c["to"] == "*" or c["to"] in wanted or c["from"] in wanted) and (since is None or c["seq"] > since)]
        return {"seq": clips["seq"], "keepDays": KEEP_DAYS, "clips": found}


def clip_file(clip_id):
    """A recording's bytes and its type."""
    with lock:
        if not clips["seq"]:
            load_clips()
        entry = next((c for c in clips["list"] if c["id"] == clip_id), None)
        if entry is None:
            raise Refused(404, "This recording is not on the server (it may be older than a week).")
    try:
        with open(clip_path(clip_id, entry["codec"]), "rb") as f:
            return f.read(), "audio/ogg" if entry["codec"] == "opus" else "application/octet-stream"
    except OSError:
        raise Refused(404, "This recording is not on the server (it may be older than a week).")


def delete_clips():
    with disk:
        with lock:
            gone = [c["id"] for c in clips["list"]]
            clips["list"] = []
        for i in gone:
            remove_file(i)
        save_index()


# ---------- who is asking, and how often ----------

# The addresses of home and office networks, and of the box itself; the forwarding headers a
# proxy or tunnel on the way would add. The same rule as caller() in tools/share-server.py and
# lan() in tools/remote-server.py (the tests hold them together).
LOCAL_NETWORKS = [ipaddress.ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "127.0.0.0/8",
    "fc00::/7", "fe80::/10", "::1/128")]

FORWARDED = ("X-Forwarded-For", "Forwarded", "X-Forwarded-Host", "CF-Connecting-IP", "True-Client-IP", "Tailscale-Funnel-Request")

own_networks = [0.0, []]        # when asked last, and the answer


def own_prefixes():
    """The IPv6 networks this machine is on: devices at home have global addresses in them.
    Asked again at most once a minute."""
    if clock() - own_networks[0] > 60 or not own_networks[0]:
        found = []
        for address in portmap.global_ipv6():
            try:
                found.append(ipaddress.ip_network(address + "/64", strict=False))
            except ValueError:
                pass
        own_networks[:] = [clock(), found]
    return own_networks[1]


def caller(headers):
    """Who sent a request: ("home", address) through the box's web server from the local
    network, ("outside", certificate) through the gateway, ("box", "") a program on the box
    itself, or None: somebody who gets no answer. See caller() in tools/share-server.py."""
    real = headers.get("X-Real-IP")
    if real is None:
        fingerprint = headers.get("X-Fieldmap-Fingerprint")
        if fingerprint is None:
            return ("box", "")
        fingerprint = fingerprint.strip().lower()
        return ("outside", fingerprint) if FINGERPRINT.fullmatch(fingerprint) else None
    if any(headers.get(h) for h in FORWARDED):
        return None
    try:
        address = ipaddress.ip_address(real.strip())
    except ValueError:
        return None
    if getattr(address, "ipv4_mapped", None):
        address = address.ipv4_mapped
    if any(address in network for network in LOCAL_NETWORKS) or any(address in network for network in own_prefixes()):
        return ("home", str(address))
    return None


def allow(what, who, rate):
    """False when `who` has asked for `what` more often than `rate` (a second, burst) lets."""
    a_second, burst = rate
    with lock:
        now = clock()
        if len(buckets) > 5000:         # forget whoever has been quiet long enough to be full again
            for key in [k for k, (tokens, then) in buckets.items() if now - then > 600]:
                del buckets[key]
            if len(buckets) > 5000:
                buckets.clear()
        tokens, then = buckets.get((what, who), (burst, now))
        tokens = min(burst, tokens + (now - then) * a_second)
        if tokens < 1:
            buckets[(what, who)] = [tokens, now]
            return False
        buckets[(what, who)] = [tokens - 1, now]
        return True


# ---------- the WebSocket (RFC 6455), the server's side ----------

def ws_accept(key):
    return base64.b64encode(hashlib.sha1(key.encode() + WS_GUID).digest()).decode()


def ws_frame(opcode, payload=b""):
    """A frame from the server: whole (FIN), never masked."""
    n = len(payload)
    if n < 126:
        head = struct.pack("!BB", 0x80 | opcode, n)
    elif n < 65536:
        head = struct.pack("!BBH", 0x80 | opcode, 126, n)
    else:
        head = struct.pack("!BBQ", 0x80 | opcode, 127, n)
    return head + payload


class Closed(Exception):
    """The connection is over: Closed(code, reason) to say to the device, if it is still there."""

    def __init__(self, code=1000, reason=""):
        super().__init__(reason)
        self.code, self.reason = code, reason


def read_exactly(rfile, n):
    data = rfile.read(n)
    if data is None or len(data) < n:
        raise Closed(1006, "")
    return data


def ws_read(rfile):
    """One frame from a device: (opcode, payload). A device's frames must be masked and whole
    (this service's messages are small; nothing is sent in pieces)."""
    b1, b2 = read_exactly(rfile, 2)
    fin, opcode, masked, n = b1 & 0x80, b1 & 0x0F, b2 & 0x80, b2 & 0x7F
    if b1 & 0x70:
        raise Closed(1002, "reserved bits")
    if not masked:
        raise Closed(1002, "frames from a client are masked")
    if n == 126:
        n = struct.unpack("!H", read_exactly(rfile, 2))[0]
    elif n == 127:
        n = struct.unpack("!Q", read_exactly(rfile, 8))[0]
    if opcode >= 8 and (n > 125 or not fin):
        raise Closed(1002, "control frame")
    if opcode not in (1, 2, 8, 9, 10):
        raise Closed(1002 if opcode else 1003, "send each message in one frame" if not opcode else "unknown frame")
    if not fin:
        raise Closed(1003, "send each message in one frame")
    if n > (MAX_PACKET if opcode == 2 else MAX_TEXT_FRAME if opcode == 1 else 125):
        raise Closed(1009, "too large")
    mask = read_exactly(rfile, 4)
    data = bytearray(read_exactly(rfile, n))
    for i in range(n):
        data[i] ^= mask[i & 3]
    return opcode, bytes(data)


# ---------- the conversation ----------

class Talk:
    """One transmission: who speaks, to whom ("*" or a uid), the stream number its listeners
    know it by, and its packets so far."""

    def __init__(self, by, to, codec="opus"):
        self.id = secrets.token_hex(16)
        self.by, self.to, self.codec = by, to, codec
        self.time = now_text()
        self.started = self.last = clock()
        self.samples = 0
        self.packets = []
        self.listeners = []
        streams[0] = streams[0] % 255 + 1
        self.stream = streams[0]

    def ms(self):
        return self.samples // 48


class Connection:
    """A device connected over the WebSocket. Everything it is sent goes through its own queue and
    thread, so that a slow device never holds up the one that talks."""

    def __init__(self, sock, who):
        self.sock, self.who = sock, who
        self.uid = self.name = None
        self.since = clock()
        self.heard = clock()
        self.talk = None                # the Talk it holds
        self.silence, self.ahead = SILENCE, AHEAD   # its own, as asked for in its hello
        self.out = queue.Queue(OUT_QUEUE)
        self.closed = threading.Event()
        self.dropped = 0

    def outside(self):
        return self.who[0] == "outside"

    def send_json(self, message):
        self.put(ws_frame(1, json.dumps(message, separators=(",", ":")).encode()), must=True)

    def send_sound(self, stream, packet):
        self.put(ws_frame(2, bytes([stream]) + packet))

    def put(self, frame, must=False):
        if self.closed.is_set():
            return
        try:
            self.out.put_nowait(frame)
        except queue.Full:
            if must:                    # a device that cannot keep up with what it must know
                self.close(1008, "too slow", now=True)
            else:
                self.dropped += 1

    def close(self, code=1000, reason="", now=False):
        """Ends the connection: the writer says why (a close frame) after what is queued, and
        hangs up. `now`: hangs up at once, for a device that does not take what it is sent."""
        if self.closed.is_set():
            return
        self.final = ws_frame(8, struct.pack("!H", code) + reason.encode()[:120])
        self.closed.set()
        if now:
            self.hang_up()
            return
        try:
            self.out.put_nowait(None)   # wakes the writer
        except queue.Full:
            self.hang_up()

    def hang_up(self):
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def writer(self):
        """Sends what is queued, and a ping when nothing was sent for PING_EVERY seconds. Only this
        thread writes to the device, so frames never mix."""
        try:
            while not self.closed.is_set():
                try:
                    frame = self.out.get(timeout=PING_EVERY)
                except queue.Empty:
                    frame = ws_frame(9, b"fm")
                if frame is not None:
                    self.sock.sendall(frame)
            while True:                 # what was queued before the close, then the close frame
                frame = self.out.get_nowait()
                if frame is not None:
                    self.sock.sendall(frame)
        except queue.Empty:
            try:
                self.sock.sendall(getattr(self, "final", b""))
            except OSError:
                pass
        except OSError:
            self.closed.set()
        self.hang_up()


def people():
    """Who is connected: uid and name, sorted by name."""
    return sorted(({"uid": c.uid, "name": c.name} for c in devices.values()), key=lambda p: (p["name"].lower(), p["uid"]))


def tell_everybody(message, but=None):
    for c in list(devices.values()):
        if c is not but:
            c.send_json(message)


def busy_with(talk_to, me):
    """Who has the floor that `me` asks for: the one talking to everybody, or, for one person,
    whoever talks to them or the person themself talking. None when it is free."""
    for t in talks.values():
        if talk_to == "*" and t.to == "*":
            return t.by
        if talk_to != "*" and (t.by.uid == talk_to or (t.to == talk_to and t.by is not me)):
            return t.by
    return None


def begin(c, message):
    """A device asks for the floor: the answer is "granted" (send the sound now) or "denied"."""
    to, codec = message.get("to"), message.get("codec", "opus")
    if codec not in CODECS:
        return c.send_json({"type": "denied", "to": to if isinstance(to, str) else None, "reason": "codec",
                            "text": "This server takes sound in " + ", ".join(CODECS) + "."})
    if to != "*":
        try:
            clean_id(to, "recipient")
        except ValueError as e:
            return c.send_json({"type": "denied", "to": to if isinstance(to, str) else None, "reason": "bad", "text": str(e)})
    if not allow("talk", c.who, RATE_TALK):
        return c.send_json({"type": "denied", "to": to, "reason": "often", "text": "Too many transmissions. Wait a few seconds."})
    with lock:
        if c.talk:
            return c.send_json({"type": "denied", "to": to, "reason": "talking", "text": "Release the button first."})
        if to != "*" and (to not in devices or to == c.uid):
            return c.send_json({"type": "denied", "to": to, "reason": "offline", "text": "This person is not connected."})
        other = busy_with(to, c)
        if other:
            return c.send_json({"type": "denied", "to": to, "reason": "busy", "by": {"uid": other.uid, "name": other.name},
                                "text": f"{other.name} is talking."})
        talk = Talk(c, to, codec)
        talk.listeners = [d for d in devices.values() if d is not c] if to == "*" else [devices[to]]
        talks[talk.id] = c.talk = talk
        c.send_json({"type": "granted", "id": talk.id, "to": to, "maxTalk": MAX_TALK, "codec": codec})
        start = {"type": "start", "stream": talk.stream, "id": talk.id, "from": c.uid, "name": c.name, "to": to, "time": talk.time,
                 "codec": codec}
        for d in talk.listeners:
            d.send_json(start)


def sound(c, packet):
    """A packet of the transmission `c` holds: passed on, and kept. Packets without the floor,
    and those that are not mono Opus, are dropped; a device that sends faster than it speaks loses
    what is ahead of the clock."""
    with lock:
        talk = c.talk
        if not talk:
            return
        try:
            samples = packet_samples(talk.codec, packet)
        except ValueError:
            return
        now = clock()
        if (talk.samples + samples) / 48000 > now - talk.started + c.ahead:
            return
        talk.samples += samples
        talk.last = now
        talk.packets.append((packet, samples))
        listeners = list(talk.listeners)
    for d in listeners:
        d.send_sound(talk.stream, packet)


def finish(c, reason):
    """Ends the transmission `c` holds: its listeners hear the end, and it is kept on the disk."""
    with lock:
        talk = c.talk
        if not talk:
            return
        c.talk = None
        talks.pop(talk.id, None)
    end = {"type": "end", "stream": talk.stream, "id": talk.id, "ms": talk.ms(), "reason": reason, "codec": talk.codec}
    for d in talk.listeners:
        d.send_json(end)
    with lock:
        uploaded = bool(uploads.get(talk.id, {}).get("clip"))  # the whole talk came already, uploaded: that one stays
    kept = keep_clip(talk) if talk.ms() >= MIN_KEEP * 1000 and not uploaded else None
    c.send_json({"type": "ended", "id": talk.id, "ms": talk.ms(), "reason": reason, "kept": kept is not None, "codec": talk.codec})
    if kept:
        tell_clip(kept)


def tick():
    """Ends transmissions that went quiet or ran out of time, and closes idle connections from
    outside that are due for another device check."""
    now = clock()
    with lock:
        due = [(t.by, "silence" if now - t.last > t.by.silence else "time") for t in talks.values()
               if now - t.last > t.by.silence or now - t.started > MAX_TALK]
        listening = {d for t in talks.values() for d in t.listeners}
        recheck = [c for c in devices.values() if c.outside() and now - c.since > CHECK_AGAIN and not c.talk and c not in listening]
    for c, reason in due:
        finish(c, reason)
    for c in recheck:
        c.close(4002, "check again")


def watch():
    while True:
        time.sleep(0.25)
        try:
            tick()
        except Exception:
            traceback.print_exc()


def wait_time(value, default):
    """A SILENCE or AHEAD a device asks for: seconds, from the default up to MOST_WAIT; the default
    for anything else."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        return default
    return min(max(float(value), default), MOST_WAIT)


def hello(c, message):
    """The first thing a device says: who it is. The same device connected before (a connection
    that broke, and the device has not noticed yet) is replaced."""
    if not isinstance(message, dict) or message.get("type") != "hello":
        raise Closed(1008, "say hello first")
    if message.get("version") != VERSION:
        raise Closed(4004, "version")
    try:
        uid, name = clean_id(message.get("uid")), clean_name(message.get("name"))
    except ValueError as e:
        raise Closed(1008, str(e))
    with lock:
        if not on:
            raise Closed(4003, "disabled")
        old = devices.get(uid)
        if old is None:
            if len(devices) >= MAX_CONNECTIONS:
                raise Closed(1013, "full")
            mine = sum(1 for d in devices.values() if d.who == c.who)
            if c.who[0] != "box" and mine >= (MAX_PER_PHONE if c.outside() else MAX_PER_ADDRESS):
                raise Closed(1013, "too many from this device")
        c.uid, c.name = uid, name
        # A device on a slow link (satellite, poor cellular) may ask for longer: its sound comes in bursts.
        c.silence, c.ahead = wait_time(message.get("silence"), SILENCE), wait_time(message.get("ahead"), AHEAD)
        devices[uid] = c
        c.send_json({"type": "welcome", "version": VERSION, "codec": CODEC, "codecs": CODECS, "maxTalk": MAX_TALK, "keepDays": KEEP_DAYS,
                     "silence": c.silence, "ahead": c.ahead, "people": people()})
        # A transmission to everybody that is going on: heard from here on.
        for t in talks.values():
            if t.to == "*" and t.by is not old:
                t.listeners.append(c)
                c.send_json({"type": "start", "stream": t.stream, "id": t.id, "from": t.by.uid, "name": t.by.name, "to": "*", "time": t.time,
                            "codec": t.codec})
        tell_everybody({"type": "people", "people": people()}, but=c)
    if old is not None:
        finish(old, "gone")
        old.close(4001, "replaced")


def converse(c, rfile):
    """The conversation with one device, until it ends."""
    first = True
    try:
        while not c.closed.is_set():
            opcode, data = ws_read(rfile)
            c.heard = clock()
            if opcode == 8:
                raise Closed(1000, "")
            if opcode == 9:
                c.put(ws_frame(10, data), must=True)
                continue
            if opcode == 10:
                continue
            if opcode == 2:
                if not first:
                    sound(c, data)
                continue
            try:
                message = json.loads(data)
            except ValueError:
                raise Closed(1007, "not JSON")
            if first:
                hello(c, message)
                first = False
                c.sock.settimeout(DEAD_AFTER)
                continue
            kind = message.get("type") if isinstance(message, dict) else None
            if kind == "talk":
                begin(c, message)
            elif kind == "release":
                finish(c, "released")
            elif kind == "ping":
                c.send_json({"type": "pong"})
            # Anything else (a newer app's message) is left alone.
    except Closed as e:
        c.close(e.code, e.reason)
    except (OSError, socket.timeout):
        c.close(1001, "")
    finally:
        with lock:
            mine = c.uid is not None and devices.get(c.uid) is c
            if mine:
                del devices[c.uid]
            for t in talks.values():
                if c in t.listeners:
                    t.listeners.remove(c)
            alone = [t.by for t in talks.values() if t.to != "*" and not t.listeners]
        finish(c, "gone")
        for talker in alone:
            finish(talker, "gone")
        c.close(1001, "")
        if mine:
            tell_everybody({"type": "people", "people": people()})


# ---------- the service ----------

ROUTES = {"/info": ("GET",), "/talk": ("GET",), "/clips": ("GET",), "/admin": ("GET", "POST")}
CLIP_PATH = re.compile(r"/clips/([0-9a-f]{32})")
UPLOAD_PATH = re.compile(r"/upload/([0-9a-f]{32})")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "fieldmap-voice"
    timeout = 15                    # a request that does not arrive in this time is dropped

    def version_string(self):
        return self.server_version      # and not what runs it

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    def log_request(self, code="-", size="-"):
        # Only what went wrong, and never what was sent: names stay out of the log.
        if isinstance(code, int) and code >= 400 and code != 503:
            sys.stderr.write("%s %s %s %s\n" % (self.log_date_time_string(), code, self.command, urlsplit(self.path).path[:80]))

    def send(self, status, body=None, kind="application/json", headers=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode() if body is not None else b""
        if getattr(self, "unread", False):
            self.close_connection = True
        self.send_response(status)
        if data:
            self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if data:
            self.wfile.write(data)

    def body(self, limit):
        try:
            length = int(self.headers.get("Content-Length") or "")
        except ValueError:
            raise Refused(400, "The request has no content.")
        if length > limit:
            raise Refused(413, "The request is too large.")
        if length <= 0:
            raise Refused(400, "The request has no content.")
        # Only JSON: a page on another site can send a form or text/plain without asking first, but
        # application/json makes the browser ask (a preflight), which this service never answers.
        if self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
            raise Refused(415, "Send JSON (Content-Type: application/json).")
        data = self.rfile.read(length)
        self.unread = False
        def no_constant(name):          # NaN and Infinity are not JSON
            raise ValueError(name)
        try:
            return json.loads(data, parse_constant=no_constant)
        except (ValueError, RecursionError):
            raise Refused(400, "The request is not JSON.")

    def answer(self):
        self.unread = (self.headers.get("Content-Length") or "0").strip() != "0" or bool(self.headers.get("Transfer-Encoding"))
        try:
            result = self.route()
            if result is not None:
                self.send(*result)
        except Refused as e:
            self.send(e.status, {"error": e.text})
        except ValueError as e:
            self.send(400, {"error": str(e)})
        except (ConnectionError, TimeoutError):
            raise
        except Exception:
            traceback.print_exc()
            self.send(500, {"error": "An error occurred on the server."})

    do_GET = do_POST = do_PUT = do_DELETE = answer

    def route(self):
        """Answers one request: (status, body[, type]), or None when it became a WebSocket."""
        url = urlsplit(self.path)
        who = caller(self.headers)
        if who is None:
            raise Refused(403, "Push-to-talk is available to local and paired devices only.")
        if not allow("all", who, RATE_ALL):
            raise Refused(429, "Too many requests. Try again in a few seconds.")
        clip, upload = CLIP_PATH.fullmatch(url.path), UPLOAD_PATH.fullmatch(url.path)
        methods = ("GET",) if clip else ("GET", "PUT") if upload else ROUTES.get(url.path)
        if methods is None or len(self.path) > 700:
            raise Refused(404, "Not found.")
        if self.command not in methods:
            raise Refused(405, "This method is not permitted for this address.")
        if url.query and url.path != "/clips" and not upload:
            raise Refused(400, "This address takes nothing after a question mark.")
        if url.path == "/admin":
            return self.admin(who)
        if url.path == "/info":
            return 200, {"version": VERSION, "enabled": on, "maxTalk": MAX_TALK, "codec": CODEC, "codecs": CODECS, "keepDays": KEEP_DAYS}
        if not on:
            return 503, {"enabled": False}
        if url.path == "/talk":
            return self.websocket(who)
        if clip:
            return self.ranged(*clip_file(clip.group(1)))
        if upload:
            return self.upload(upload.group(1), url.query)
        query = re.fullmatch(r"for=([A-Za-z0-9,-]{8,600})(&since=([0-9]{1,18}))?", url.query)
        uids = query.group(1).split(",") if query else []
        if not query or not 1 <= len(uids) <= MAX_FOR or not all(ID.fullmatch(u) for u in uids):
            raise Refused(400, f"Ask with for=<uid> (up to {MAX_FOR}, separated by commas) and since=<seq>.")
        return 200, clips_for(uids, int(query.group(3)) if query.group(3) else None)

    def upload(self, clip_id, query):
        """GET: how much of an upload the server has; PUT: its next part."""
        q = {}
        for pair in query.split("&") if query else []:
            key, _, value = pair.partition("=")
            q[key] = unquote_plus(value)
        if self.command == "GET":
            try:
                return upload_state(clip_id, clean_id(q.get("uid")))
            except ValueError as e:
                raise Refused(400, str(e))
        try:
            length = int(self.headers.get("Content-Length") or "")
        except ValueError:
            raise Refused(400, "The request has no content.")
        if not 0 < length <= MAX_PART:
            raise Refused(413 if length > MAX_PART else 400, f"Send parts of 1 to {MAX_PART // 1024} kB.")
        part = self.rfile.read(length)
        self.unread = False
        return upload_part(clip_id, q, part)

    def ranged(self, data, kind):
        """A recording, or the part of it a Range header asks for (a download that broke goes on
        from where it stopped): one range only, else all of it."""
        size, whole = len(data), {"Accept-Ranges": "bytes"}
        m = re.fullmatch(r"bytes=([0-9]{0,15})-([0-9]{0,15})", (self.headers.get("Range") or "").strip())
        if not m or not (m.group(1) or m.group(2)):
            return 200, data, kind, whole
        if m.group(1):
            first, last = int(m.group(1)), min(int(m.group(2)), size - 1) if m.group(2) else size - 1
        else:
            first, last = max(size - int(m.group(2)), 0), size - 1
        if first >= size or last < first:
            if m.group(1) and first >= size:
                return 416, b"", kind, {**whole, "Content-Range": f"bytes */{size}"}
            return 200, data, kind, whole
        return 206, data[first:last + 1], kind, {**whole, "Content-Range": f"bytes {first}-{last}/{size}"}

    def websocket(self, who):
        """Turns this request into the WebSocket, and holds the conversation on it."""
        key = self.headers.get("Sec-WebSocket-Key", "")
        if ("websocket" not in self.headers.get("Upgrade", "").lower() or "upgrade" not in self.headers.get("Connection", "").lower()
                or self.headers.get("Sec-WebSocket-Version") != "13"):
            raise Refused(426, "Connect with a WebSocket (version 13).")
        try:
            if len(base64.b64decode(key, validate=True)) != 16:
                raise ValueError
        except ValueError:
            raise Refused(400, "The WebSocket key is not valid.")
        with lock:
            if len(devices) >= MAX_CONNECTIONS:
                raise Refused(503, "The server cannot accept more push-to-talk devices. Try again later.")
        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", ws_accept(key))
        self.end_headers()
        self.wfile.flush()
        self.close_connection = True
        self.server.long_lived()        # no longer one of the MAX_BUSY plain requests
        self.connection.settimeout(HELLO_WITHIN)
        c = Connection(self.connection, who)
        writer = threading.Thread(target=c.writer, daemon=True)
        writer.start()
        converse(c, self.rfile)
        writer.join(5)                  # the close frame goes out before the socket is closed
        return None

    def admin(self, who):
        """The Devices page: the switch, who is connected, the recordings. Never from outside."""
        if who[0] == "outside":
            raise Refused(403, "Available on the local network only.")
        if self.command == "POST":
            body = self.body(ADMIN_BYTES)
            wipe = isinstance(body, dict) and body.get("deleteClips") is True
            if not isinstance(body, dict) or not (wipe or isinstance(body.get("on"), bool)):
                raise Refused(400, "on must be true or false.")
            if not allow("switch", who, RATE_SWITCH):
                raise Refused(429, "Too many requests. Try again in 1 minute.")
            pin = setting("REMOTE_PIN")
            if pin and not secrets.compare_digest(str(body.get("pin", "")).strip().encode(), pin.encode()):
                return 403, {"error": "Incorrect access code.", "pin": True}
            if wipe:
                delete_clips()
                print("Every push-to-talk recording was deleted.", flush=True)
            else:
                set_enabled(body["on"])
                print("Push-to-talk " + ("enabled." if on else "disabled."), flush=True)
        with lock:
            if not clips["seq"]:
                load_clips()
            talking = {t.by.uid for t in talks.values()}
            return 200, {"service": "fieldmap-voice", "version": VERSION, "enabled": on, "pin": bool(setting("REMOTE_PIN")),
                         "people": [{"name": c.name, "outside": c.outside(), "talking": c.uid in talking}
                                    for c in sorted(devices.values(), key=lambda d: d.name.lower())],
                         "clips": len(clips["list"]), "bytes": sum(c["bytes"] for c in clips["list"]),
                         "maxBytes": max_bytes(), "keepDays": KEEP_DAYS}


class Server(ThreadingHTTPServer):
    """Answers at most MAX_BUSY plain requests at the same time; whoever comes on top is hung up
    on. A WebSocket leaves that count once it is open (MAX_CONNECTIONS holds those)."""
    daemon_threads = True
    busy = threading.BoundedSemaphore(MAX_BUSY)
    mine = threading.local()

    def process_request(self, request, client_address):
        if not self.busy.acquire(blocking=False):
            return self.shutdown_request(request)
        if request.family != socket.AF_UNIX:
            # Sound goes out in small frames, each as soon as it comes: never held back to fill a packet.
            request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        super().process_request(request, client_address)

    def long_lived(self):
        if not getattr(self.mine, "released", False):
            self.mine.released = True
            self.busy.release()

    def process_request_thread(self, request, client_address):
        self.mine.released = False
        try:
            super().process_request_thread(request, client_address)
        finally:
            if not self.mine.released:
                self.busy.release()

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)


class SocketServer(Server):
    """The same server on a Unix socket (a file) instead of a network port."""
    address_family = socket.AF_UNIX

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "localhost", 0


def serve(host, port):
    os.makedirs(RUN, exist_ok=True)
    os.chmod(VOICE, 0o700)
    os.chmod(RUN, 0o755)                # the web server and the gateway reach the socket in it
    load_settings()
    load_clips()
    try:
        os.unlink(SOCKET)
    except FileNotFoundError:
        pass
    os.chdir(RUN)                       # bound by its name: a socket's full path is short
    by_socket = SocketServer(os.path.basename(SOCKET), Handler)
    os.chmod(SOCKET, 0o666)             # the web server and the gateway run as other users
    print(f"Push-to-talk service on {SOCKET}", flush=True)
    if port:
        by_port = Server((host, port), Handler)
        threading.Thread(target=by_port.serve_forever, daemon=True).start()
        print(f"...and on http://{host}:{port}/", flush=True)
    threading.Thread(target=watch, daemon=True).start()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    print("Push-to-talk is " + ("enabled." if on else "disabled (enable it on the Devices page).") + f" Recordings: {len(clips['list'])}.", flush=True)
    try:
        by_socket.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            os.unlink(SOCKET)
        except OSError:
            pass


def main():
    parser = argparse.ArgumentParser(description="Push-to-talk voice for the Fieldmap Android app.")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("serve", help="answer the app and the Devices page")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=0, help="also listen on this port (the socket is always there)")
    sub.add_parser("status", help="say whether push-to-talk is on, and how many recordings are kept")
    args = parser.parse_args()

    if args.command == "serve":
        serve(args.host, args.port)
    elif args.command == "status":
        try:
            with open(INDEX) as f:
                count = len(json.load(f)["list"])
        except (OSError, ValueError, KeyError, TypeError):
            count = 0
        print("Push-to-Talk:               " + ("Enabled" if load_settings() else "Disabled (Admin > Services)") + f"; recordings: {count}")


if __name__ == "__main__":
    main()

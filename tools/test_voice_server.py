#!/usr/bin/env python3
"""Tests for tools/voice-server.py. Run: python3 -m unittest tools/test_voice_server.py

The service runs in this process on a port of 127.0.0.1, with its folder in a temporary one;
the devices are small WebSocket clients written here."""
import http.client
import importlib.util
import json
import os
import socket
import struct
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))


def load(folder, name="voice-server.py", variable="VOICE_DIR"):
    """A service as a module, keeping its files in `folder` (as in test_share_server.py)."""
    os.environ[variable] = folder
    spec = importlib.util.spec_from_file_location(name.replace("-", "_")[:-3], os.path.join(HERE, name))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

HOME = {"X-Real-IP": "192.168.1.20"}
OTHER = {"X-Real-IP": "192.168.1.21"}
OUTSIDE = {"X-Fieldmap-Fingerprint": "ab" * 20}
A, B, C = "test-phone-0001", "test-phone-0002", "test-phone-0003"
# RFC 6455 section 1.3's own example: the key a client sends, and the only right answer to it.
# Every device here checks the answer, as real WebSocket clients (OkHttp in the app) do.
RFC_KEY, RFC_ACCEPT = "dGhlIHNhbXBsZSBub25jZQ==", "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="
# An Opus packet: SILK wideband, one frame of 20 ms (TOC 0x48), and some bytes after it.
PACKET = b"\x48" + bytes(range(40))


class Device:
    """A device on the WebSocket: says hello, then sends and reads frames."""

    def __init__(self, port, uid=None, name="Blue", headers=HOME, hello=True, asks=None):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        key = RFC_KEY
        extra = "".join(f"{k}: {v}\r\n" for k, v in headers.items())
        self.sock.sendall((f"GET /talk HTTP/1.1\r\nHost: box\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                           f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n{extra}\r\n").encode())
        self.file = self.sock.makefile("rb")
        self.status = int(self.file.readline().split()[1])
        self.accept = None
        while (line := self.file.readline()) not in (b"\r\n", b""):
            field, _, value = line.decode().partition(":")
            if field.strip().lower() == "sec-websocket-accept":
                self.accept = value.strip()
        if self.status == 101 and self.accept != RFC_ACCEPT:
            raise AssertionError(f"wrong Sec-WebSocket-Accept: {self.accept}")
        self.uid = uid
        if hello and uid:
            self.send({"type": "hello", "version": 1, "uid": uid, "name": name, **(asks or {})})
            self.welcome = self.expect("welcome")

    def frame(self, opcode, payload, fin=True):
        mask = os.urandom(4)
        n = len(payload)
        head = bytes([(0x80 if fin else 0) | opcode]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack("!H", n))
        self.sock.sendall(head + mask + bytes(b ^ mask[i & 3] for i, b in enumerate(payload)))

    def send(self, message):
        self.frame(1, json.dumps(message).encode())

    def sound(self, packet=PACKET):
        self.frame(2, packet)

    def read(self):
        """The next frame that is not a ping: ("json", {...}), ("sound", (stream, packet)) or ("close", (code, reason))."""
        while True:
            b1, b2 = self.file.read(2)
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self.file.read(2))[0]
            data = self.file.read(n)
            opcode = b1 & 0x0F
            if opcode == 1:
                return "json", json.loads(data)
            if opcode == 2:
                return "sound", (data[0], data[1:])
            if opcode == 8:
                return "close", (struct.unpack("!H", data[:2])[0] if len(data) >= 2 else None, data[2:].decode())

    def expect(self, kind):
        """The next JSON message of this type (others are skipped)."""
        while True:
            what, data = self.read()
            if what == "json" and data["type"] == kind:
                return data
            if what == "close":
                raise AssertionError(f"closed while waiting for {kind}: {data}")

    def closed(self):
        """The close frame's code, skipping what came before it."""
        while True:
            try:
                what, data = self.read()
            except (ValueError, OSError):
                return None
            if what == "close":
                return data[0]

    def gone(self):
        self.sock.close()


class VoiceServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.vs = load(self.tmp.name)
        self.vs.load_settings()
        self.vs.load_clips()
        self.server = self.vs.Server(("127.0.0.1", 0), self.vs.Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.devices = []

    def tearDown(self):
        for d in self.devices:
            d.gone()
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def device(self, uid, name="Blue", headers=HOME, asks=None):
        d = Device(self.port, uid, name, headers, asks=asks)
        self.devices.append(d)
        return d

    def ask(self, method, path, headers=HOME, body=None, full=False):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(method, path, body=json.dumps(body) if body is not None else None,
                     headers={**headers, **({"Content-Type": "application/json"} if body is not None else {})})
        r = conn.getresponse()
        data = r.read()
        conn.close()
        data = json.loads(data) if r.getheader("Content-Type") == "application/json" else data
        return (r.status, data, r) if full else (r.status, data)

    def switch(self, value):
        self.assertEqual(self.ask("POST", "/admin", body={"on": value})[0], 200)

    def wait_until(self, test):
        for _ in range(100):
            if test():
                return
            time.sleep(0.02)
        self.fail("never happened")

    # ---------- Opus and Ogg ----------

    def test_opus_lengths(self):
        samples = self.vs.opus_samples
        self.assertEqual(samples(b"\x48"), 960)             # SILK, 20 ms
        self.assertEqual(samples(bytes([(11 << 3)])), 2880)  # SILK, 60 ms
        self.assertEqual(samples(bytes([(31 << 3) | 1])), 1920)   # CELT 20 ms, two frames
        self.assertEqual(samples(bytes([(16 << 3) | 3, 4])), 480)  # CELT 2.5 ms, four frames
        # What the app sends on a slow link: six 20 ms SILK wideband frames in one packet (code 3),
        # with VBR and padding (RFC 6716 3.2.5); the frames' lengths and the padding are not read.
        self.assertEqual(samples(bytes([(9 << 3) | 3, 0x80 | 0x40 | 6, 2]) + bytes(60)), 5760)
        for bad in (b"", bytes([0x48 | 4]), bytes([(11 << 3) | 3, 3]), bytes([(16 << 3) | 3]), bytes([(16 << 3) | 3, 0]), b"\x48" * 1276,
                    bytes([(9 << 3) | 3, 0xC0 | 7]) + bytes(60)):          # seven of them: 140 ms
            with self.assertRaises(ValueError, msg=bad[:3]):
                samples(bad)

    def test_ogg_pages_check_out(self):
        packets = [(bytes([0x48]) + bytes([i]) * 300, 960) for i in range(120)]
        data = self.vs.ogg_opus(packets)
        pages, at, granule = [], 0, None
        while at < len(data):
            self.assertEqual(data[at:at + 4], b"OggS")
            flags, granule, serial, sequence, crc, count = struct.unpack("<BqIIIB", data[at + 5:at + 27])
            lacing = data[at + 27:at + 27 + count]
            end = at + 27 + count + sum(lacing)
            page = data[at:at + 22] + b"\0\0\0\0" + data[at + 26:end]
            self.assertEqual(self.vs.ogg_crc(page), crc)
            pages.append((flags, sequence))
            at = end
        self.assertEqual(pages[0], (2, 0))                  # beginning of the stream
        self.assertEqual(pages[-1][0], 4)                   # its end
        self.assertEqual([s for _, s in pages], list(range(len(pages))))
        self.assertEqual(granule, 120 * 960)
        self.assertIn(b"OpusHead", data[:100])

    # ---------- the switch, and who may ask ----------

    def test_off_by_default(self):
        self.assertEqual(self.ask("GET", "/info")[1]["enabled"], False)
        self.assertEqual(self.ask("GET", "/clips?for=" + A)[0], 503)
        d = Device(self.port, A, hello=False)
        self.assertEqual(d.status, 503)
        d.gone()

    def test_admin_only_at_home(self):
        self.assertEqual(self.ask("GET", "/admin", OUTSIDE)[0], 403)
        self.assertEqual(self.ask("POST", "/admin", OUTSIDE, {"on": True})[0], 403)
        self.assertEqual(self.ask("GET", "/admin")[1]["service"], "fieldmap-voice")

    def test_only_json_so_another_site_cannot_send_without_asking(self):
        self.switch(True)
        for kind in ("text/plain", "application/x-www-form-urlencoded", ""):
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            conn.request("POST", "/admin", body=json.dumps({"deleteClips": True}), headers={**HOME, "Content-Type": kind})
            self.assertEqual(conn.getresponse().status, 415, kind)
            conn.close()
        self.assertTrue(self.ask("GET", "/admin")[1]["enabled"])

    def test_strangers_refused(self):
        self.switch(True)
        for headers in ({"X-Real-IP": "203.0.113.5"}, {**HOME, "X-Forwarded-For": "203.0.113.5"}, {"X-Fieldmap-Fingerprint": "nope"}):
            self.assertEqual(self.ask("GET", "/info", headers)[0], 403, headers)
            d = Device(self.port, A, headers=headers, hello=False)
            self.assertEqual(d.status, 403)
            d.gone()

    def test_pin(self):
        with mock.patch.dict(os.environ, {"REMOTE_PIN": "4321"}):
            self.assertEqual(self.ask("POST", "/admin", body={"on": True})[0], 403)
            self.assertEqual(self.ask("POST", "/admin", body={"on": True, "pin": "4321"})[0], 200)
        self.assertTrue(self.vs.on)

    def test_same_rule_as_sharing(self):
        ss = load(self.tmp.name, "share-server.py", "SHARE_DIR")
        self.assertEqual(self.vs.LOCAL_NETWORKS, ss.LOCAL_NETWORKS)
        self.assertEqual(self.vs.FORWARDED, ss.FORWARDED)
        for headers in (HOME, OUTSIDE, {}, {"X-Real-IP": "203.0.113.5"}, {**HOME, "Forwarded": "x"}, {"X-Real-IP": "::ffff:10.1.2.3"}):
            self.assertEqual(self.vs.caller(headers), ss.caller(headers), headers)

    def test_handshake_answer(self):
        self.assertEqual(self.vs.ws_accept(RFC_KEY), RFC_ACCEPT)

    def test_websocket_needs_its_headers(self):
        self.switch(True)
        self.assertEqual(self.ask("GET", "/talk")[0], 426)

    # ---------- talking ----------

    def test_talk_to_everybody(self):
        self.switch(True)
        a = self.device(A, "Alpha")
        b = self.device(B, "Bravo", OTHER)
        self.assertEqual([p["uid"] for p in a.expect("people")["people"]], [A, B])
        a.send({"type": "talk", "to": "*"})
        granted = a.expect("granted")
        start = b.expect("start")
        self.assertEqual((start["from"], start["name"], start["to"], start["id"]), (A, "Alpha", "*", granted["id"]))
        for _ in range(20):                                 # 400 ms
            a.sound()
        for _ in range(20):
            self.assertEqual(b.read(), ("sound", (start["stream"], PACKET)))
        a.send({"type": "release"})
        self.assertEqual(b.expect("end")["ms"], 400)
        ended = a.expect("ended")
        self.assertEqual((ended["reason"], ended["kept"]), ("released", True))
        clip = b.expect("clip")["clip"]
        self.assertEqual((clip["id"], clip["from"], clip["to"], clip["ms"]), (granted["id"], A, "*", 400))
        status, listed = self.ask("GET", f"/clips?for={B}")
        self.assertEqual([c["id"] for c in listed["clips"]], [granted["id"]])
        self.assertEqual(self.ask("GET", f"/clips?for={B}&since={listed['seq']}")[1]["clips"], [])
        status, data = self.ask("GET", "/clips/" + granted["id"], OUTSIDE)
        self.assertEqual((status, data[:4]), (200, b"OggS"))
        self.assertEqual(self.ask("GET", "/admin")[1]["clips"], 1)

    def test_one_at_a_time(self):
        self.switch(True)
        a, b = self.device(A, "Alpha"), self.device(B, "Bravo", OTHER)
        a.send({"type": "talk", "to": "*"})
        a.expect("granted")
        b.send({"type": "talk", "to": "*"})
        denied = b.expect("denied")
        self.assertEqual((denied["reason"], denied["by"]["name"]), ("busy", "Alpha"))
        a.send({"type": "talk", "to": "*"})
        self.assertEqual(a.expect("denied")["reason"], "talking")
        # One person: free while the others talk to everybody, but not while they talk themselves.
        b.send({"type": "talk", "to": A})
        self.assertEqual(b.expect("denied")["reason"], "busy")

    def test_to_one_person(self):
        self.switch(True)
        a, b, c = self.device(A, "Alpha"), self.device(B, "Bravo", OTHER), self.device(C, "Charlie", OTHER)
        a.send({"type": "talk", "to": B})
        a.expect("granted")
        self.assertEqual(b.expect("start")["to"], B)
        a.sound()
        self.assertEqual(b.read()[0], "sound")
        c.send({"type": "talk", "to": B})                   # Bravo is taken
        self.assertEqual(c.expect("denied")["reason"], "busy")
        c.send({"type": "talk", "to": "*"})                 # everybody is free
        c.expect("granted")
        a.send({"type": "release"})
        a.expect("ended")
        status, listed = self.ask("GET", f"/clips?for={C}")
        self.assertEqual(listed["clips"], [])               # too short to keep, and not Charlie's anyway
        c.send({"type": "talk", "to": "test-phone-9999"})
        self.assertEqual(c.expect("denied")["reason"], "talking")
        c.send({"type": "release"})
        c.expect("ended")
        c.send({"type": "talk", "to": "test-phone-9999"})
        self.assertEqual(c.expect("denied")["reason"], "offline")

    def test_late_listener_and_silence(self):
        self.switch(True)
        a = self.device(A, "Alpha")
        a.send({"type": "talk", "to": "*"})
        talk_id = a.expect("granted")["id"]
        b = self.device(B, "Bravo", OTHER)
        self.assertEqual(b.expect("start")["id"], talk_id)
        a.sound()
        self.assertEqual(b.read()[0], "sound")
        with self.vs.lock:
            self.vs.talks[talk_id].last -= self.vs.SILENCE + 1
        self.vs.tick()
        self.assertEqual(b.expect("end")["reason"], "silence")
        self.assertEqual(a.expect("ended")["reason"], "silence")

    def test_slow_link_asks_for_longer(self):
        self.switch(True)
        a = self.device(A, "Alpha")
        self.assertEqual((a.welcome["silence"], a.welcome["ahead"]), (2, 2), "the defaults, also when not asked")
        for asks, wanted in (({"silence": 8, "ahead": 30}, (8, 10)), ({"silence": 0.5, "ahead": "9"}, (2, 2)),
                             ({"silence": True, "ahead": 6.5}, (2, 6.5))):
            d = self.device(C, "Charlie", OTHER, asks)
            self.assertEqual((d.welcome["silence"], d.welcome["ahead"]), wanted, asks)   # the next one replaces it
        # Its talk goes on through a gap longer than the default's, and ends after its own.
        b = self.device(B, "Bravo", OTHER, {"silence": 8, "ahead": 8})
        b.send({"type": "talk", "to": "*"})
        talk_id = b.expect("granted")["id"]
        with self.vs.lock:
            self.vs.talks[talk_id].last -= 5
        self.vs.tick()
        self.assertIn(talk_id, self.vs.talks)
        with self.vs.lock:
            self.vs.talks[talk_id].last -= 4
        self.vs.tick()
        self.assertEqual(b.expect("ended")["reason"], "silence")
        # A burst after a stall: up to its own AHEAD of sound at once.
        b.send({"type": "talk", "to": "*"})
        b.expect("granted")
        for _ in range(300):                                # 6 s of sound at once
            b.sound()
        b.send({"type": "release"})
        self.assertGreaterEqual(b.expect("ended")["ms"], 6000)

    def test_time_out(self):
        self.switch(True)
        a = self.device(A)
        a.send({"type": "talk", "to": "*"})
        talk_id = a.expect("granted")["id"]
        with self.vs.lock:
            self.vs.talks[talk_id].started -= self.vs.MAX_TALK + 1
        self.vs.tick()
        self.assertEqual(a.expect("ended")["reason"], "time")

    def test_not_faster_than_speech(self):
        self.switch(True)
        a, b = self.device(A), self.device(B, "Bravo", OTHER)
        a.send({"type": "talk", "to": "*"})
        talk_id = a.expect("granted")["id"]
        for _ in range(300):                                # 6 s of sound at once
            a.sound()
        a.send({"type": "release"})
        ms = a.expect("ended")["ms"]
        self.assertLessEqual(ms, (self.vs.AHEAD + 1) * 1000)
        self.assertGreaterEqual(ms, self.vs.AHEAD * 1000)
        self.assertEqual(b.expect("end")["id"], talk_id)

    def test_bad_sound_dropped(self):
        self.switch(True)
        a, b = self.device(A), self.device(B, "Bravo", OTHER)
        a.sound()                                           # without the floor
        a.send({"type": "talk", "to": "*"})
        a.expect("granted")
        a.sound(bytes([0x48 | 4]) + b"stereo")
        a.sound()
        stream = b.expect("start")["stream"]
        self.assertEqual(b.read(), ("sound", (stream, PACKET)))     # the stereo one never came

    def test_switch_off_closes(self):
        self.switch(True)
        a = self.device(A)
        self.switch(False)
        self.assertEqual(a.closed(), 4003)
        self.wait_until(lambda: not self.vs.devices)

    def test_same_device_again(self):
        self.switch(True)
        old = self.device(A)
        new = self.device(A, "Blue again")
        self.assertEqual(old.closed(), 4001)
        self.assertEqual([p["name"] for p in new.welcome["people"]], ["Blue again"])

    def test_hello_first(self):
        self.switch(True)
        d = Device(self.port, hello=False)
        self.devices.append(d)
        d.send({"type": "talk", "to": "*"})
        self.assertEqual(d.closed(), 1008)
        d2 = Device(self.port, hello=False)
        self.devices.append(d2)
        d2.send({"type": "hello", "version": 99, "uid": A, "name": "x"})
        self.assertEqual(d2.closed(), 4004)
        d3 = Device(self.port, hello=False)
        self.devices.append(d3)
        d3.frame(1, b'{"type":', fin=False)
        self.assertEqual(d3.closed(), 1003)

    def test_too_many_from_one_paired_device(self):
        self.switch(True)
        for i in range(self.vs.MAX_PER_PHONE):
            self.device(f"test-phone-01{i:02d}", headers=OUTSIDE)
        d = Device(self.port, "test-phone-0199", headers=OUTSIDE, hello=False)
        self.devices.append(d)
        d.send({"type": "hello", "version": 1, "uid": "test-phone-0199", "name": "x"})
        self.assertEqual(d.closed(), 1013)

    def test_outside_checked_again(self):
        self.switch(True)
        out, home = self.device(A, headers=OUTSIDE), self.device(B, "Bravo", OTHER)
        with self.vs.lock:
            for c in self.vs.devices.values():
                c.since -= self.vs.CHECK_AGAIN + 1
        self.vs.tick()
        self.assertEqual(out.closed(), 4002)
        home.send({"type": "ping"})
        home.expect("pong")

    # ---------- recordings ----------

    def test_recordings_kept_and_tidied(self):
        self.switch(True)
        a = self.device(A)
        ids = []
        for _ in range(3):
            a.send({"type": "talk", "to": "*"})
            ids.append(a.expect("granted")["id"])
            for _ in range(20):
                a.sound()
            a.send({"type": "release"})
            self.assertTrue(a.expect("ended")["kept"])
            time.sleep(0.1)
        files = sorted(os.listdir(os.path.join(self.tmp.name, "clips")))
        self.assertEqual(files, sorted(i + ".opus" for i in ids))
        # Older than a week: gone at the next look.
        with self.vs.lock:
            self.vs.clips["list"][0]["at"] -= 8 * 86400
        listed = self.ask("GET", f"/clips?for={A}")[1]["clips"]
        self.assertEqual([c["id"] for c in listed], ids[1:])
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "clips", ids[0] + ".opus")))
        # Read back as the service starts: the same list.
        self.vs.load_clips()
        self.assertEqual([c["id"] for c in self.vs.clips["list"]], ids[1:])
        # Over the size limit: the oldest go first.
        size = self.vs.clips["list"][0]["bytes"]
        with mock.patch.object(self.vs, "max_bytes", return_value=size + 10):
            for i in self.vs.tidy():
                self.vs.remove_file(i)
        self.assertEqual([c["id"] for c in self.vs.clips["list"]], ids[2:])
        self.assertEqual(self.ask("POST", "/admin", body={"deleteClips": True})[1]["clips"], 0)
        self.assertEqual(os.listdir(os.path.join(self.tmp.name, "clips")), [])
        self.assertEqual(self.ask("GET", "/clips/" + ids[2])[0], 404)

    def test_live_sound_never_waits_for_the_disk(self):
        # A slow SD card: while a recording is written, the lock every sound packet needs is free.
        self.vs.load_clips()
        writing, done = threading.Event(), threading.Event()
        real = self.vs.write_private

        def slow(path, data):
            writing.set()
            done.wait(5)
            real(path, data)

        line = {"from": A, "name": "Blue", "to": "*", "time": "2026-01-31T12:00:00Z", "ms": 1000, "codec": "codec2-1600"}
        with mock.patch.object(self.vs, "write_private", side_effect=slow):
            keeper = threading.Thread(target=self.vs.add_clip, args=("ab" * 16, b"\xc0\xde\xc2\x01\x02\x02\x00" + bytes(200), line))
            keeper.start()
            self.assertTrue(writing.wait(5))
            free = self.vs.lock.acquire(timeout=1)
            self.assertTrue(free, "the lock was held during the write")
            self.vs.lock.release()
            done.set()
            keeper.join(5)
        self.assertEqual([c["id"] for c in self.vs.clips["list"]], ["ab" * 16])

    def test_recording_in_parts(self):
        self.switch(True)
        a = self.device(A)
        a.send({"type": "talk", "to": "*"})
        clip_id = a.expect("granted")["id"]
        for _ in range(20):
            a.sound()
        a.send({"type": "release"})
        a.expect("ended")
        status, whole, r = self.ask("GET", "/clips/" + clip_id, full=True)
        self.assertEqual((status, r.getheader("Accept-Ranges")), (200, "bytes"))
        size = len(whole)
        for asked, part, where in ((f"bytes=100-", whole[100:], f"100-{size - 1}"), ("bytes=10-19", whole[10:20], "10-19"),
                                   ("bytes=-50", whole[-50:], f"{size - 50}-{size - 1}"), (f"bytes=5-{size + 99}", whole[5:], f"5-{size - 1}")):
            status, data, r = self.ask("GET", "/clips/" + clip_id, {**HOME, "Range": asked}, full=True)
            self.assertEqual((status, data, r.getheader("Content-Range")), (206, part, f"bytes {where}/{size}"), asked)
        status, data, r = self.ask("GET", "/clips/" + clip_id, {**HOME, "Range": f"bytes={size}-"}, full=True)
        self.assertEqual((status, r.getheader("Content-Range")), (416, f"bytes */{size}"))
        for asked in ("bytes=0-9,20-29", "bytes=9-3", "items=0-9", "bytes=-"):     # all of it
            self.assertEqual(self.ask("GET", "/clips/" + clip_id, {**HOME, "Range": asked})[:2], (200, whole), asked)

    # ---------- uploads ----------

    def put(self, clip_id, data, offset, total=None, uid=A, name="Alpha", to="*", headers=HOME, codec=None):
        q = f"uid={uid}&name={name.replace(' ', '%20')}&to={to}&time=2026-01-31T12:00:00Z&total={len(data) if total is None else total}&offset={offset}"
        q += f"&codec={codec}" if codec else ""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("PUT", f"/upload/{clip_id}?{q}", body=data[offset:offset + 500] if total is None else data, headers=headers)
        r = conn.getresponse()
        body = json.loads(r.read())
        conn.close()
        return r.status, body

    def test_voice_message_uploaded(self):
        self.switch(True)
        b = self.device(B, "Bravo", OTHER)
        talk = self.vs.UPLOAD_MAGIC + b"".join(struct.pack("!H", len(PACKET)) + PACKET for _ in range(30))   # 0.6 s
        clip_id = "ab" * 16
        self.assertEqual(self.ask("GET", f"/upload/{clip_id}?uid={A}")[0], 404, "nothing of it yet")
        self.assertEqual(self.put(clip_id, talk, 0), (200, {"have": 500, "done": False}))
        self.assertEqual(self.put(clip_id, talk, 0), (409, {"have": 500}), "a part again")
        self.assertEqual(self.ask("GET", f"/upload/{clip_id}?uid={A}")[1], {"have": 500, "done": False})
        self.assertEqual(self.ask("GET", f"/upload/{clip_id}?uid={B}")[0], 403)
        self.assertEqual(self.put(clip_id, talk, 500, uid=B, name="Bravo")[0], 403, "another device's")
        self.assertEqual(self.put(clip_id, talk, 500)[1]["have"], 1000)
        status, done = self.put(clip_id, talk, 1000)
        self.assertEqual((status, done["have"], done["done"], done["clip"]["ms"], done["clip"]["name"]), (200, len(talk), True, 600, "Alpha"))
        heard = b.expect("clip")["clip"]
        self.assertEqual((heard["id"], heard["uploaded"], heard["time"]), (clip_id, True, "2026-01-31T12:00:00Z"))
        self.assertEqual(self.ask("GET", "/clips/" + clip_id)[1][:4], b"OggS")
        # Asked again (the answer was lost on the way): the same, once.
        self.assertEqual(self.put(clip_id, talk, 1000), (200, done))
        self.assertEqual(self.ask("GET", f"/upload/{clip_id}?uid={A}")[1], {"have": len(talk), "done": True})
        self.assertEqual([c["id"] for c in self.ask("GET", f"/clips?for={B}")[1]["clips"]], [clip_id])

    def test_upload_replaces_the_live_part(self):
        self.switch(True)
        a, b = self.device(A, "Alpha"), self.device(B, "Bravo", OTHER)
        a.send({"type": "talk", "to": "*"})
        clip_id = a.expect("granted")["id"]
        for _ in range(20):
            a.sound()
        a.send({"type": "release"})
        live = b.expect("clip")["clip"]
        talk = self.vs.UPLOAD_MAGIC + b"".join(struct.pack("!H", len(PACKET)) + PACKET for _ in range(50))
        self.assertEqual(self.put(clip_id, talk, 0, uid=B, name="Bravo", total=len(talk))[0], 403, "only the talker replaces it")
        offset = 0
        while offset < len(talk):
            status, answer = self.put(clip_id, talk, offset)
            self.assertEqual(status, 200)
            offset = answer["have"]
        whole = b.expect("clip")["clip"]
        self.assertEqual((whole["id"], whole["ms"], whole.get("uploaded")), (clip_id, 1000, True))
        self.assertGreater(whole["seq"], live["seq"])
        self.assertEqual([(c["id"], c["ms"]) for c in self.ask("GET", f"/clips?for={B}")[1]["clips"]], [(clip_id, 1000)])

    def test_upload_refused(self):
        self.switch(True)
        good = self.vs.UPLOAD_MAGIC + b"".join(struct.pack("!H", len(PACKET)) + PACKET for _ in range(30))
        for i, (data, why) in enumerate(((b"NOTPTT" + good[6:], "not a talk"), (good[:-3], "cut short"),
                                         (self.vs.UPLOAD_MAGIC + struct.pack("!H", 1) + b"\x48", "too short"),
                                         (self.vs.UPLOAD_MAGIC + (struct.pack("!H", 2) + bytes([(11 << 3) | 3, 2])) * 600, "longer than 60 s"))):
            clip_id = f"{i:032x}"
            if len(data) > 500:
                offset = 0
                while offset + 500 < len(data):
                    offset = self.put(clip_id, data, offset)[1]["have"]
                status = self.put(clip_id, data, offset)[0]
            else:
                status = self.put(clip_id, data, 0)[0]
            self.assertEqual(status, 400, why)
            self.assertEqual(self.ask("GET", f"/upload/{clip_id}?uid={A}")[0], 404, "forgotten: " + why)
        self.assertEqual(self.put("ef" * 16, b"x", 0, total=self.vs.MAX_UPLOAD + 1)[0], 413)
        self.assertEqual(self.put("ef" * 16, bytes(self.vs.MAX_PART + 1), 0, total=self.vs.MAX_PART + 2)[0], 413)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("PUT", "/upload/" + "ef" * 16 + "?uid=" + A, body=b"x", headers=HOME)
        self.assertEqual(conn.getresponse().status, 400, "no name, to, time, total, offset")
        conn.close()
        self.assertEqual(self.ask("PUT", "/clips/" + "ef" * 16)[0], 405)

    # ---------- Codec 2 ----------

    def test_codec2_packets(self):
        samples = self.vs.packet_samples
        self.assertEqual(samples("codec2-1600", bytes(8)), 1920)          # one frame: 40 ms
        self.assertEqual(samples("codec2-1600", bytes(96)), 12 * 1920)    # what the app sends: 480 ms
        self.assertEqual(samples("codec2-700c", bytes(100)), 25 * 1920)   # the most: 1 s
        self.assertEqual(samples("codec2-3200", bytes(8)), 960)           # 3200: frames of 20 ms
        self.assertEqual(samples("codec2-3200", bytes(400)), 50 * 960)    # the most: 1 s
        for codec, bad in (("codec2-1600", b""), ("codec2-1600", bytes(7)), ("codec2-1600", bytes(208)), ("codec2-700c", bytes(6)),
                           ("codec2-700c", bytes(104)), ("codec2-3200", bytes(408)), ("codec2-3200", bytes(12))):
            with self.assertRaises(ValueError, msg=(codec, len(bad))):
                samples(codec, bad)
        self.assertEqual(samples("opus", PACKET), 960)

    def test_codec2_talk_relayed_and_kept(self):
        self.switch(True)
        a, b = self.device(A, "Alpha"), self.device(B, "Bravo", OTHER)
        self.assertEqual(a.welcome["codecs"], ["opus", "codec2-3200", "codec2-1600", "codec2-700c"])
        self.assertEqual(self.ask("GET", "/info")[1]["codecs"], ["opus", "codec2-3200", "codec2-1600", "codec2-700c"])
        a.send({"type": "talk", "to": "*", "codec": "speex"})
        self.assertEqual(a.expect("denied")["reason"], "codec")
        a.send({"type": "talk", "to": "*", "codec": "codec2-700c"})
        granted = a.expect("granted")
        self.assertEqual(granted["codec"], "codec2-700c")
        self.assertEqual(b.expect("start")["codec"], "codec2-700c")
        frames = bytes(range(48))                           # 12 frames of 4 bytes: 480 ms
        a.sound(frames)
        self.assertEqual(b.read(), ("sound", (self.vs.talks[granted["id"]].stream, frames)))
        a.sound(PACKET)                                     # Opus in a Codec 2 talk: dropped
        a.sound(frames)
        a.send({"type": "release"})
        ended = a.expect("ended")
        self.assertEqual((ended["ms"], ended["codec"], ended["kept"]), (960, "codec2-700c", True))
        clip = b.expect("clip")["clip"]
        self.assertEqual((clip["codec"], clip["ms"], clip["bytes"]), ("codec2-700c", 960, 7 + 96))
        status, data, r = self.ask("GET", "/clips/" + granted["id"], full=True)
        self.assertEqual((status, r.getheader("Content-Type")), (200, "application/octet-stream"))
        self.assertEqual(data, b"\xc0\xde\xc2\x01\x02\x08\x00" + frames + frames, "c2enc's header, mode 8 (700C), then the frames")
        self.assertEqual(self.ask("GET", "/clips/" + granted["id"], {**HOME, "Range": "bytes=7-"})[1], frames + frames)
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "clips", granted["id"] + ".c2")))
        # Read back as the service starts: the codec stays; a stray file goes.
        open(os.path.join(self.tmp.name, "clips", "cd" * 16 + ".c2"), "wb").close()
        self.vs.load_clips()
        self.assertEqual([c["codec"] for c in self.vs.clips["list"]], ["codec2-700c"])
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "clips", "cd" * 16 + ".c2")))
        # An Opus talk, by default, says so.
        a.send({"type": "talk", "to": "*"})
        self.assertEqual(a.expect("granted")["codec"], "opus")
        self.assertEqual(b.expect("start")["codec"], "opus")

    def test_codec2_upload_replaces_opus_part(self):
        self.switch(True)
        a = self.device(A, "Alpha")
        a.send({"type": "talk", "to": "*"})
        clip_id = a.expect("granted")["id"]
        for _ in range(20):
            a.sound()
        a.send({"type": "release"})
        a.expect("ended")
        talk = self.vs.UPLOAD_MAGIC + b"".join(struct.pack("!H", 96) + bytes([i]) * 96 for i in range(3))   # 1.44 s of 1600
        self.assertEqual(self.put(clip_id, talk, 0, total=len(talk), codec="speex")[0], 400)
        self.assertEqual(self.put(clip_id, self.vs.UPLOAD_MAGIC + struct.pack("!H", 9) + bytes(9), 0, total=17, codec="codec2-1600")[0], 400,
                         "not whole frames")
        status, done = self.put(clip_id, talk, 0, total=len(talk), codec="codec2-1600")
        self.assertEqual((status, done["clip"]["codec"], done["clip"]["ms"]), (200, "codec2-1600", 1440))
        names = os.listdir(os.path.join(self.tmp.name, "clips"))
        self.assertEqual(names, [clip_id + ".c2"], "the Opus part is gone")
        data = self.ask("GET", "/clips/" + clip_id)[1]
        self.assertEqual(data[:7], b"\xc0\xde\xc2\x01\x02\x02\x00")
        self.assertEqual(len(data), 7 + 3 * 96)

    def test_codec2_3200_kept(self):
        self.switch(True)
        a = self.device(A, "Alpha")
        a.send({"type": "talk", "to": "*", "codec": "codec2-3200"})
        clip_id = a.expect("granted")["id"]
        a.sound(bytes(192))                                 # 24 frames of 20 ms: 480 ms
        a.sound(bytes(56))                                  # the last packet of a talk: fewer
        a.send({"type": "release"})
        ended = a.expect("ended")
        self.assertEqual((ended["ms"], ended["codec"]), (620, "codec2-3200"))
        self.assertEqual(self.ask("GET", "/clips/" + clip_id)[1][:7], b"\xc0\xde\xc2\x01\x02\x00\x00", "mode 0: 3200")

    def test_no_delay(self):
        self.switch(True)
        a = self.device(A)
        with self.vs.lock:
            server_side = self.vs.devices[A].sock
        self.assertEqual(server_side.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY), 1)
        self.assertEqual(self.ask("GET", "/info")[1]["codec"]["frameMs"], 120)
        a.gone()

    def test_bad_index_put_aside(self):
        with open(os.path.join(self.tmp.name, "clips.json"), "w") as f:
            f.write("{nope")
        open(os.path.join(self.tmp.name, "clips", "0" * 32 + ".opus"), "wb").close()
        self.vs.load_clips()
        self.assertEqual(self.vs.clips["list"], [])
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "clips.json.bad")))
        self.assertEqual(os.listdir(os.path.join(self.tmp.name, "clips")), [])

    def test_queries(self):
        self.switch(True)
        for path in ("/clips", "/clips?for=x", "/clips?for=" + ",".join([A] * 9), "/clips?for=" + A + "&since=x"):
            self.assertEqual(self.ask("GET", path)[0], 400, path)
        self.assertEqual(self.ask("GET", "/info?x=1")[0], 400)
        self.assertEqual(self.ask("GET", "/clips/" + "0" * 32)[0], 404)
        self.assertEqual(self.ask("GET", "/nothing")[0], 404)
        self.assertEqual(self.ask("POST", "/info", body={})[0], 405)


if __name__ == "__main__":
    unittest.main()

"""fieldmap-server: what the services that devices talk to have in common.

tools/share-server.py (live sharing), tools/voice-server.py (push-to-talk) and
tools/remote-server.py (remote access, the Devices page) import it, as they import portmap.py:
from the same folder. Who is local, what a request may carry, files written so that an unplugged
box keeps them, rate limits, and the plumbing of a small JSON service on a Unix socket.

What holds state (the rate limits, the box's own IPv6 networks) is an object each service makes
for itself, with its own lock and clock, so that one service never sees another's callers.

Python's standard library and the `ip` command (through portmap.py) only.
"""
import ipaddress
import json
import os
import re
import socket
import socketserver
import sys
import time
import traceback
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import portmap  # noqa: E402

ID = re.compile(r"[A-Za-z0-9-]{8,64}")
FINGERPRINT = re.compile(r"[0-9a-f]{40}")
# Marks that turn the direction of the text around them: a name could hide what it says.
TURNING = set("‪‫‬‭‮⁦⁧⁨⁩")

# The addresses of home and office networks, and of the box itself. Named one by one: Python's
# "is_private" also covers ranges that are not local networks.
LOCAL_NETWORKS = [ipaddress.ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "127.0.0.0/8",
    "fc00::/7", "fe80::/10", "::1/128")]

# The headers a proxy or tunnel on the way would add.
FORWARDED = ("X-Forwarded-For", "Forwarded", "X-Forwarded-Host", "CF-Connecting-IP", "True-Client-IP", "Tailscale-Funnel-Request")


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


def read_settings(path):
    """A service's settings file as a dict: empty when there is none, or it cannot be read."""
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def bad_text(text):
    """True for text with control characters, line breaks or direction marks in it."""
    return any(unicodedata.category(c) in ("Cc", "Cs", "Zl", "Zp") or c in TURNING for c in text)


def clean_id(value, what="uid"):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError(f"The {what} must be 8 to 64 letters, digits or hyphens.")
    return value


# ---------- who is asking, and how often ----------

class OwnPrefixes:
    """The IPv6 networks this machine is on: devices at home have global addresses in them.
    Called, it answers; the machine is asked again at most once a minute. `cache` is [when asked
    last, the answer]."""

    def __init__(self, clock):
        self.clock = clock
        self.cache = [0.0, []]

    def __call__(self):
        if self.clock() - self.cache[0] > 60 or not self.cache[0]:
            found = []
            for address in portmap.global_ipv6():
                try:
                    found.append(ipaddress.ip_network(address + "/64", strict=False))
                except ValueError:
                    pass
            self.cache[:] = [self.clock(), found]
        return self.cache[1]


def local_address(real, own_prefixes):
    """The address in X-Real-IP when it is on the local network (the usual ranges, or one of this
    machine's own IPv6 networks); None otherwise."""
    try:
        address = ipaddress.ip_address(real.strip())
    except ValueError:
        return None
    if getattr(address, "ipv4_mapped", None):
        address = address.ipv4_mapped
    # The box's own prefixes are asked for (the `ip` command) only when the usual ranges do not hold it.
    if any(address in network for network in LOCAL_NETWORKS) or any(address in network for network in own_prefixes()):
        return address
    return None


def caller(headers, own_prefixes):
    """Who sent a request: ("home", address) through the box's web server from the local
    network, ("outside", certificate) through the gateway, ("box", "") a program on the box
    itself, or None: somebody who gets no answer.

    The web server always puts the caller's address in X-Real-IP, and it must be a local one. A
    request that carries a forwarding header came through some proxy or tunnel on the way and
    is refused: a box whose web port is published to the internet through one would otherwise
    hand everybody's position to the world. The gateway sends no X-Real-IP, and the
    certificate it has checked instead.
    """
    real = headers.get("X-Real-IP")
    if real is None:
        fingerprint = headers.get("X-Fieldmap-Fingerprint")
        if fingerprint is None:
            return ("box", "")
        fingerprint = fingerprint.strip().lower()
        return ("outside", fingerprint) if FINGERPRINT.fullmatch(fingerprint) else None
    if any(headers.get(h) for h in FORWARDED):
        return None
    address = local_address(real, own_prefixes)
    return ("home", str(address)) if address is not None else None


class Limits:
    """Rate limits per caller: token buckets. `buckets` is (what, caller) -> [tokens, clock()]."""

    def __init__(self, lock, clock):
        self.lock, self.clock = lock, clock
        self.buckets = {}

    def allow(self, what, who, rate):
        """False when `who` has asked for `what` more often than `rate` (a second, burst) lets."""
        a_second, burst = rate
        buckets = self.buckets
        with self.lock:
            now = self.clock()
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


# ---------- the service ----------

class Handler(BaseHTTPRequestHandler):
    """A small JSON service. A service with routes defines route() -> (status, body) or None
    (it answered itself), and sets do_GET = do_POST = ... = answer."""
    protocol_version = "HTTP/1.1"

    def version_string(self):
        return self.server_version      # and not what runs it

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    def log_request(self, code="-", size="-"):
        # Only what went wrong, and never what was sent: names and places stay out of the log.
        if isinstance(code, int) and code >= 400 and code != 503:
            sys.stderr.write("%s %s %s %s\n" % (self.log_date_time_string(), code, self.command, urlsplit(self.path).path[:80]))

    def send(self, status, body=None, kind="application/json", headers=None):
        """An answer: `body` as JSON, or bytes of type `kind` as they are."""
        data = body if isinstance(body, bytes) else json.dumps(body).encode() if body is not None else b""
        # Something sent that was not read: the connection cannot be used for another request.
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
        if data:                        # an answer without one is complete, and its reader may be gone
            self.wfile.write(data)

    def body(self, limit):
        """What was sent, as JSON; Refused when it is too large, not sent as JSON, or not JSON at all."""
        try:
            length = int(self.headers.get("Content-Length") or "")
        except ValueError:
            raise Refused(400, "The request has no content.")
        if length > limit:
            raise Refused(413, "The request is too large.")
        if length <= 0:
            raise Refused(400, "The request has no content.")
        # Only JSON: a page on another site can send a form or text/plain without asking first, but
        # application/json makes the browser ask (a preflight), which these services never answer.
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
        except (ConnectionError, TimeoutError):     # the caller is gone: nobody to answer
            raise
        except Exception:                           # a fault of the box's: say so, and stay up
            traceback.print_exc()
            self.send(500, {"error": "An error occurred on the server."})


class Server(ThreadingHTTPServer):
    """Answers at most as many requests at the same time as `busy` (a BoundedSemaphore each
    service sets on its own Server) lets; whoever comes on top is hung up on."""
    daemon_threads = True
    busy = None

    def process_request(self, request, client_address):
        if not self.busy.acquire(blocking=False):
            return self.shutdown_request(request)
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.busy.release()

    def handle_error(self, request, client_address):
        # A caller that hung up before its answer was written: nothing to say.
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)


class UnixSocket:
    """Mixed in before a server class: the same server on a Unix socket (a file) instead of a
    network port."""
    address_family = socket.AF_UNIX

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "localhost", 0

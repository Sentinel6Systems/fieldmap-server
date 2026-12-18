#!/usr/bin/env python3
"""fieldmap-server: the Fieldmap Android app, kept on the box.

Devices on the box's network download the app from the Devices page (phones/, at /phones/),
and install it from there: no app store, no account. This tool puts the app file in place:
the newest published release, or a file of your own. tools/remote-server.py serves it.

  app-file.py fetch                 the newest release published on GitHub, when it differs from the app on the server
  app-file.py check                 the same, once a day by fieldmap-app-check.timer: it never fails the run
  app-file.py add <file.apk> [version]   a file of your own instead
  app-file.py status                which app the box offers
  app-file.py remove                offer none

It keeps data/app/fieldmap.apk and data/app/app.json (version, SHA-256, size, where from).
A file added by hand stays until it is removed: "fetch" leaves it alone.
It never uses GitHub's API (which answers only 60 requests an hour for all devices behind one public address, so a
home network can be refused). It reads the web page github.com/<APP_REPO>/releases/latest, which answers with a
redirect to the release's tag, and downloads fieldmap-android-<tag>.apk and the fieldmap-android-<tag>.apk.sha256
beside it from the release. The checksum in the .sha256 file is the one the download must match.
It also keeps data/app/check.json, which the Devices page reads: when GitHub was last asked and answered ("checked"),
when it was last tried and whether that worked ("tried", "ok"), and whether the download is on ("auto").

Settings in the environment (scripts/app.sh reads them from .env):
  APP_REPO    <owner>/<repo> on GitHub whose latest release carries the app (.apk)
  APP_FETCH   "off": the app is never downloaded (the default is on)
"""
import datetime
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.environ.get("APP_DIR") or os.path.join(ROOT, "data", "app")
APK = os.path.join(APP, "fieldmap.apk")
INFO = os.path.join(APP, "app.json")
CHECK = os.path.join(APP, "check.json")
AUTO = os.environ.get("APP_FETCH", "on") != "off"
REPO = os.environ.get("APP_REPO") or "Sentinel6Systems/fieldmap-android"
MAX_BYTES = 300 << 20           # an app file is a few tens of MB
TIMEOUT = 60


def current():
    """What the box offers now: app.json, or None when there is no app file."""
    try:
        with open(INFO) as f:
            info = json.load(f)
        if os.path.getsize(APK) != info.get("size"):
            return None
        return info
    except (OSError, ValueError):
        return None


def clean_version(text):
    text = re.sub(r"[^A-Za-z0-9._+-]", "", str(text or ""))[:32]
    return text or datetime.date.today().isoformat()


def check_apk(path):
    """ValueError in plain words unless the file is an Android app."""
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
    except (OSError, zipfile.BadZipFile):
        raise ValueError("That file is not an Android app (.apk).")
    if "AndroidManifest.xml" not in names or not any(n.startswith("classes") and n.endswith(".dex") for n in names):
        raise ValueError("That file is not an Android app (.apk).")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def put(path, version, source):
    """Puts a checked app file in place, all at once."""
    os.makedirs(APP, exist_ok=True)
    info = {"version": clean_version(version), "sha256": sha256(path), "size": os.path.getsize(path), "source": source,
            "added": datetime.date.today().isoformat()}
    tmp = APK + ".tmp"
    shutil.copyfile(path, tmp)
    os.chmod(tmp, 0o644)
    os.replace(tmp, APK)
    with open(INFO + ".tmp", "w") as f:
        json.dump(info, f)
    os.replace(INFO + ".tmp", INFO)
    return info


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_check():
    """The record of the last check (check.json), or {} when there is none or it is not one."""
    try:
        with open(CHECK) as f:
            record = json.load(f)
        return record if isinstance(record, dict) else {}
    except (OSError, ValueError):
        return {}


def write_check(**changes):
    """Adds to the record, all at once. A record that cannot be written is no reason to fail: the app is what matters."""
    try:
        os.makedirs(APP, exist_ok=True)
        record = {**read_check(), **changes}
        with open(CHECK + ".tmp", "w") as f:
            json.dump(record, f)
        os.chmod(CHECK + ".tmp", 0o644)
        os.replace(CHECK + ".tmp", CHECK)
    except OSError:
        pass


def get(url, accept="application/octet-stream"):
    request = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "fieldmap-server"})
    return urllib.request.urlopen(request, timeout=TIMEOUT)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Reads a redirect instead of following it: the answer is the address, not the page behind it."""
    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(NoRedirect)
TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,31}")


def latest_tag(url=None):
    """The tag of the newest release, read from where github.com/<repo>/releases/latest redirects to
    (/<repo>/releases/tag/<tag>). None when no release is published. ValueError, in plain words, for anything else."""
    url = url or "https://github.com/%s/releases/latest" % REPO
    request = urllib.request.Request(url, headers={"User-Agent": "fieldmap-server"})
    try:
        answer = OPENER.open(request, timeout=TIMEOUT)
    except urllib.error.HTTPError as e:
        e.close()
        if e.code == 404:
            return None
        if e.code not in (301, 302, 303, 307, 308):
            raise ValueError("GitHub answered %s." % e.code)
        location = e.headers.get("Location") or ""
    except OSError as e:
        raise ValueError("Could not ask GitHub for the newest app: %s" % e)
    else:
        answer.close()
        location = ""
    where = urllib.parse.urlparse(urllib.parse.urljoin(url, location)) if location else None
    if where is None or where.scheme != "https" or where.hostname != "github.com" or where.port:
        raise ValueError("GitHub did not say which app release is the newest, so nothing was checked.")
    parts = urllib.parse.unquote(where.path).strip("/").split("/")
    if len(parts) == 3 and parts[2] == "releases" and "/".join(parts[:2]).lower() == REPO.lower():
        return None                         # the repository has no release yet
    if len(parts) != 5 or parts[2:4] != ["releases", "tag"] or "/".join(parts[:2]).lower() != REPO.lower() or not TAG.fullmatch(parts[4]):
        raise ValueError("GitHub sent the request to an address the server does not know, so nothing was checked.")
    return parts[4]


def fetch():
    """The newest published release, when it differs from what the box has. Returns a line to print. Writes check.json:
    "checked" when GitHub answered (not for an app added by hand, which is never compared), "tried" and "ok" for every
    try. ValueError, in plain words, when it did not work."""
    try:
        line, asked = fetch_release()
    except ValueError:
        write_check(tried=now(), ok=False, auto=AUTO)
        raise
    if asked:
        write_check(checked=now(), tried=now(), ok=True, auto=AUTO)
    else:
        write_check(auto=AUTO)
    return line


def check():
    """fetch() as a timer runs it: whatever happens, the line is only said, never an error (a server that is offline has
    no failed unit to show for it). Nothing at all when the download is off."""
    if not AUTO:
        write_check(auto=False)
        return "The app is not downloaded (APP_FETCH=off)."
    try:
        return fetch()
    except ValueError as e:
        return "%s Trying again tomorrow. The app on this server stays as it is." % e
    except Exception as e:                  # a timer's run must not pile up as failed
        write_check(tried=now(), ok=False, auto=AUTO)
        return "The app could not be checked (%s: %s). Trying again tomorrow." % (type(e).__name__, e)


def read_sha256(tag, name):
    """The checksum from <name>.sha256 in the release. ValueError, in plain words, when there is none."""
    url = "https://github.com/%s/releases/download/%s/%s.sha256" % (REPO, urllib.parse.quote(tag), urllib.parse.quote(name))
    try:
        with get(url, "text/plain") as r:
            text = r.read(4096).decode("ascii", "replace")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise ValueError("The release %s has no checksum file (%s.sha256), so its app is not installed. Nothing was changed." % (tag, name))
        raise ValueError("GitHub answered %s." % e.code)
    except OSError as e:
        raise ValueError("Could not download the checksum of the app: %s" % e)
    found = re.match(r"\s*([0-9A-Fa-f]{64})(\s|$)", text)
    if not found:
        raise ValueError("The checksum file of the release %s cannot be read, so its app is not installed. Nothing was changed." % tag)
    return found.group(1).lower()


def fetch_release():
    """(a line, whether GitHub was asked and answered)."""
    have = current()
    if have and have.get("source") == "by hand":
        return "The app on this server was added manually (%s). The server keeps it. To use the published app, type ./scripts/app.sh remove, then ./scripts/app.sh fetch." % have["version"], False
    tag = latest_tag()
    if tag is None:
        return "No release of the Fieldmap app is published yet (%s). To add an app file, type ./scripts/app.sh add <file.apk>." % REPO, True
    version = re.sub(r"^[vV]", "", tag)
    if have and re.sub(r"^[vV]", "", str(have.get("version"))) == version:
        return "The app on this server is up to date: %s." % have["version"], True
    name = "fieldmap-android-%s.apk" % tag
    want = read_sha256(tag, name)
    os.makedirs(APP, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=APP, suffix=".download", delete=False) as tmp:
        try:
            try:
                r = get("https://github.com/%s/releases/download/%s/%s" % (REPO, urllib.parse.quote(tag), urllib.parse.quote(name)))
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    raise ValueError("The newest release (%s) has no app file in it." % tag)
                raise ValueError("GitHub answered %s." % e.code)
            with r:
                if int(r.headers.get("Content-Length") or 0) > MAX_BYTES:
                    raise ValueError("The app file in the release is not a size an app can be.")
                got = 0
                for block in iter(lambda: r.read(1 << 20), b""):
                    got += len(block)
                    if got > MAX_BYTES:
                        raise ValueError("The app file is larger than it said.")
                    tmp.write(block)
            tmp.close()
            if sha256(tmp.name) != want:
                raise ValueError("The downloaded app file is not the one the release lists (its SHA-256 differs). Nothing was changed.")
            check_apk(tmp.name)
            info = put(tmp.name, version, "github")
        except (OSError, urllib.error.URLError) as e:
            raise ValueError("Could not download the app: %s" % e)
        finally:
            try:
                os.unlink(tmp.name)
            except OSError:
                pass
    return "The app on this server is now %s (%d MB)." % (info["version"], round(info["size"] / 1e6)), True


def main():
    args = sys.argv[1:]
    try:
        if args[:1] == ["fetch"]:
            print(fetch())
        elif args == ["check"]:
            print(check())
        elif args == ["auto"]:
            write_check(auto=AUTO)
        elif args[:1] == ["add"] and len(args) in (2, 3):
            check_apk(args[1])
            version = args[2] if len(args) == 3 else re.sub(r"\.apk$", "", os.path.basename(args[1]))
            info = put(args[1], version, "by hand")
            print("The app on this server is now %s (%d MB, added manually)." % (info["version"], round(info["size"] / 1e6)))
        elif args == ["remove"]:
            for path in (APK, INFO):
                try:
                    os.unlink(path)
                except FileNotFoundError:
                    pass
            print("The server offers no app now.")
        elif args == ["status"]:
            info = current()
            print("App:            " + ("%s, %d MB, %s, SHA-256 %s" % (info["version"], round(info["size"] / 1e6),
                                                                      "added by hand" if info["source"] == "by hand" else "published release",
                                                                      info["sha256"]) if info else "none (./scripts/app.sh fetch, or add <file.apk>)"))
        else:
            sys.exit(__doc__.split("\n\n")[2])
    except ValueError as e:
        sys.exit("Error: %s" % e)


if __name__ == "__main__":
    main()

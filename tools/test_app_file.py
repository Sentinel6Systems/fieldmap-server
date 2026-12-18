#!/usr/bin/env python3
"""Tests for tools/app-file.py. Run: python3 -m unittest tools/test_app_file.py"""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
import urllib.error
import zipfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))


def load(folder, fetch="on"):
    os.environ["APP_DIR"] = folder
    os.environ["APP_FETCH"] = fetch
    spec = importlib.util.spec_from_file_location("app_file", os.path.join(HERE, "app-file.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def slurp(path):
    with open(path, "rb") as f:
        return f.read()


def apk_bytes(filler=b"x"):
    """Something with the inside of an Android app."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("AndroidManifest.xml", b"manifest")
        z.writestr("classes.dex", filler * 1000)
    return out.getvalue()


class Answer(io.BytesIO):
    headers = {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class AppFileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = os.path.join(self.tmp.name, "app")
        self.af = load(self.folder)
        self.apk = apk_bytes()

    def tearDown(self):
        self.tmp.cleanup()
        os.environ.pop("APP_DIR", None)
        os.environ.pop("APP_FETCH", None)

    REPO = "Sentinel6Systems/fieldmap-android"

    def release(self, data=None, tag="v1.2.0", sha="", location=None):
        """A pretend GitHub, never reached. /releases/latest redirects to the tag (location says where to, instead); the
        checksum file says the right sum (sha: its text, or None for a release with no such file); then the app file."""
        data = self.apk if data is None else data
        name = "fieldmap-android-%s.apk" % tag
        base = "https://github.com/%s/releases/download/%s/" % (self.REPO, tag)
        sums = ("%s  %s\n" % (hashlib.sha256(data).hexdigest(), name)) if sha == "" else sha
        self.asked = []
        where = "https://github.com/%s/releases/tag/%s" % (self.REPO, tag) if location is None else location

        class Opener:
            def open(opener, request, timeout=None):
                self.asked.append(request.full_url)
                if request.full_url != "https://github.com/%s/releases/latest" % self.REPO:
                    raise AssertionError("asked for " + request.full_url)
                if not where:
                    return Answer(b"<html>a page</html>")
                raise urllib.error.HTTPError(request.full_url, 302, "Found", {"Location": where}, None)

        def urlopen(request, timeout=None):
            self.asked.append(request.full_url)
            if request.full_url == base + name + ".sha256":
                if sums is None:
                    raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)
                return Answer(sums.encode())
            if request.full_url == base + name:
                return Answer(data)
            raise AssertionError("asked for " + request.full_url)
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(self.af, "OPENER", Opener()))
        stack.enter_context(mock.patch.object(self.af.urllib.request, "urlopen", side_effect=urlopen))
        return stack

    def offline(self, error):
        """GitHub cannot be asked: every try raises this."""
        class Opener:
            def open(opener, request, timeout=None):
                raise error
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(self.af, "OPENER", Opener()))
        stack.enter_context(mock.patch.object(self.af.urllib.request, "urlopen", side_effect=error))
        return stack

    def nothing_but_the_page(self, status=404, location=None):
        """/releases/latest answers with this and nothing else."""
        class Opener:
            def open(opener, request, timeout=None):
                raise urllib.error.HTTPError(request.full_url, status, "x", {"Location": location} if location else {}, None)
        return mock.patch.object(self.af, "OPENER", Opener())

    def test_nothing_published_yet_changes_nothing(self):
        with self.nothing_but_the_page(404):
            self.assertIn("No release of the Fieldmap app is published yet", self.af.fetch())
        with self.nothing_but_the_page(302, "https://github.com/%s/releases" % self.REPO):
            self.assertIn("No release of the Fieldmap app is published yet", self.af.fetch())
        self.assertIsNone(self.af.current())
        self.assertFalse(os.path.exists(self.af.APK))

    def test_the_newest_release_is_put_in_place_once(self):
        with self.release():
            self.assertIn("now 1.2.0", self.af.fetch())
        info = self.af.current()
        self.assertEqual(("1.2.0", "github", len(self.apk)), (info["version"], info["source"], info["size"]), "the tag without its v")
        with open(self.af.APK, "rb") as f:
            self.assertEqual(self.apk, f.read())
        self.assertEqual(["https://github.com/%s/releases/latest" % self.REPO,
                          "https://github.com/%s/releases/download/v1.2.0/fieldmap-android-v1.2.0.apk.sha256" % self.REPO,
                          "https://github.com/%s/releases/download/v1.2.0/fieldmap-android-v1.2.0.apk" % self.REPO], self.asked,
                         "github.com only, never its API")
        with self.release():
            self.assertIn("is up to date: 1.2.0", self.af.fetch())
        self.assertEqual(["https://github.com/%s/releases/latest" % self.REPO], self.asked, "the same version is not downloaded again")
        newer = apk_bytes(b"y")
        with self.release(newer, tag="v1.3.0"):
            self.assertIn("now 1.3.0", self.af.fetch())
        self.assertEqual("1.3.0", self.af.current()["version"])
        self.assertEqual([], [n for n in os.listdir(self.folder) if n not in ("fieldmap.apk", "app.json", "check.json")], "nothing left lying about")

    def test_a_file_that_is_not_the_published_one_is_refused(self):
        with self.release(sha="0" * 64 + "  fieldmap-android-v1.2.0.apk\n"), self.assertRaisesRegex(ValueError, "SHA-256 differs"):
            self.af.fetch()
        with self.release(data=b"not an app at all"), self.assertRaisesRegex(ValueError, "not an Android app"):
            self.af.fetch()
        self.assertIsNone(self.af.current())
        self.assertEqual(["check.json"], os.listdir(self.folder), "nothing left lying about, only the record of the try")

    def test_a_file_added_by_hand_is_left_alone_by_fetch(self):
        path = os.path.join(self.tmp.name, "my-build.apk")
        with open(path, "wb") as f:
            f.write(self.apk)
        with contextlib.redirect_stdout(io.StringIO()):
            with mock.patch.object(self.af.sys, "argv", ["app-file.py", "add", path]):
                self.af.main()
        info = self.af.current()
        self.assertEqual(("my-build", "by hand"), (info["version"], info["source"]))
        with self.release():
            self.assertIn("added manually", self.af.fetch())
        self.assertEqual([], self.asked, "GitHub is not even asked")
        self.assertEqual("by hand", self.af.current()["source"])

    def test_only_an_android_app_can_be_added(self):
        path = os.path.join(self.tmp.name, "notes.apk")
        with open(path, "wb") as f:
            f.write(b"text")
        with mock.patch.object(self.af.sys, "argv", ["app-file.py", "add", path]), self.assertRaises(SystemExit) as stop:
            self.af.main()
        self.assertIn("not an Android app", str(stop.exception))
        self.assertIsNone(self.af.current())

    # ---- the daily check (fieldmap-app-check.timer runs "check"): the record of it, and offline ----

    def record(self):
        with open(self.af.CHECK) as f:
            return json.load(f)

    def test_a_check_leaves_a_record_for_the_devices_page(self):
        self.assertEqual({}, self.af.read_check(), "nothing yet")
        with self.release():
            self.af.fetch()
        r = self.record()
        self.assertRegex(r["checked"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual((r["checked"], True, True), (r["tried"], r["ok"], r["auto"]))
        with self.release():
            self.af.fetch()
        self.assertTrue(self.record()["ok"], "up to date is a check too")
        self.assertEqual(0o644, os.stat(self.af.CHECK).st_mode & 0o777)

    def test_offline_the_check_ends_quietly_and_the_app_stays(self):
        with self.release():
            self.af.fetch()
        before = self.record()
        down = urllib.error.URLError("Temporary failure in name resolution")
        with self.offline(down):
            line = self.af.check()
        self.assertIn("Could not ask GitHub", line)
        self.assertIn("Trying again tomorrow", line)
        self.assertEqual("1.2.0", self.af.current()["version"], "the current app stays offered")
        after = self.record()
        self.assertEqual(before["checked"], after["checked"], "the last time GitHub answered is kept")
        self.assertFalse(after["ok"])
        with self.offline(down), self.assertRaisesRegex(ValueError, "Could not ask GitHub"):
            self.af.fetch()
        self.assertFalse(self.record()["ok"], "a try by hand is recorded too, and still says it failed")
        with self.release():
            self.af.check()
        self.assertTrue(self.record()["ok"], "the next try that works says so")

    def test_a_timeout_and_an_error_of_github_are_quiet_too(self):
        for error in (TimeoutError("timed out"), urllib.error.HTTPError("u", 503, "Unavailable", {}, None), ConnectionResetError("reset"), RuntimeError("odd")):
            with self.offline(error):
                self.assertIn("Trying again tomorrow", self.af.check(), repr(error))
            self.assertFalse(self.record()["ok"])

    def test_a_download_that_breaks_leaves_no_half_file_and_the_old_app_stays(self):
        with self.release():
            self.af.fetch()
        before = slurp(self.af.APK)
        newer = apk_bytes(b"y")

        class Breaks(Answer):
            def read(self, n=-1):
                if self.tell() > 100:
                    raise ConnectionResetError("reset")
                return super().read(min(n, 100) if n and n > 0 else 100)

        with self.release(newer, tag="v1.3.0") as stack:
            real = self.af.urllib.request.urlopen

            def urlopen(request, timeout=None):
                answer = real(request, timeout)
                return Breaks(answer.getvalue()) if request.full_url.endswith(".apk") else answer
            with mock.patch.object(self.af.urllib.request, "urlopen", side_effect=urlopen):
                self.assertIn("Trying again tomorrow", self.af.check())
        self.assertEqual(before, slurp(self.af.APK))
        self.assertEqual("1.2.0", self.af.current()["version"])
        self.assertEqual(["app.json", "check.json", "fieldmap.apk"], sorted(os.listdir(self.folder)), "no .download file left")

    def test_a_newer_release_is_offered_only_once_whole(self):
        with self.release():
            self.af.fetch()
        seen = []
        orig = self.af.put

        def watching(path, version, source):
            seen.append((version, os.path.getsize(path), slurp(self.af.APK) == self.apk))
            return orig(path, version, source)
        newer = apk_bytes(b"z")
        with self.release(newer, tag="v1.4.0"), mock.patch.object(self.af, "put", side_effect=watching):
            self.af.check()
        self.assertEqual([("1.4.0", len(newer), True)], seen, "the old app was still the offered one until the whole new file had passed")
        self.assertEqual("1.4.0", self.af.current()["version"])

    def test_an_app_added_by_hand_is_not_checked_and_not_recorded_as_checked(self):
        path = os.path.join(self.tmp.name, "mine.apk")
        with open(path, "wb") as f:
            f.write(self.apk)
        self.af.put(path, "mine", "by hand")
        with self.release():
            self.assertIn("added manually", self.af.check())
        self.assertEqual([], self.asked)
        self.assertNotIn("checked", self.af.read_check())

    def test_with_the_download_off_nothing_is_asked_and_the_record_says_so(self):
        off = load(os.path.join(self.tmp.name, "off"), "off")
        with mock.patch.object(off, "OPENER", mock.Mock(open=mock.Mock(side_effect=AssertionError("asked")))), \
                mock.patch.object(off.urllib.request, "urlopen", side_effect=AssertionError("asked")):
            self.assertIn("APP_FETCH=off", off.check())
            with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(off.sys, "argv", ["app-file.py", "auto"]):
                off.main()
        self.assertEqual({"auto": False}, off.read_check())

    def test_a_record_that_is_not_one_is_ignored(self):
        os.makedirs(self.folder)
        for text in ("not json", "[1, 2]", "", '"x"'):
            with open(self.af.CHECK, "w") as f:
                f.write(text)
            self.assertEqual({}, self.af.read_check(), text)
        with open(self.af.CHECK, "w") as f:
            f.write("not json")
        with self.release():
            self.af.fetch()
        self.assertTrue(self.record()["ok"], "and written again")

    def test_a_record_that_cannot_be_written_does_not_fail_the_check(self):
        real = os.replace

        def replace(src, dst):
            if dst.endswith("check.json"):
                raise OSError("read-only")
            return real(src, dst)
        with self.release(), mock.patch.object(self.af.os, "replace", side_effect=replace):
            self.assertIn("now 1.2.0", self.af.check())
        self.assertEqual("1.2.0", self.af.current()["version"])

    def test_check_from_the_command_line_always_ends_well(self):
        down = urllib.error.URLError("no route")
        out = io.StringIO()
        with self.offline(down), contextlib.redirect_stdout(out), \
                mock.patch.object(self.af.sys, "argv", ["app-file.py", "check"]):
            self.af.main()
        self.assertIn("Trying again tomorrow", out.getvalue())

    # ---- no GitHub API: the newest release is read from the redirect of /releases/latest ----

    def test_the_tag_comes_from_the_redirect_and_nowhere_else(self):
        tag = "https://github.com/%s/releases/tag/" % self.REPO
        with self.release(tag="v2.0.1"):
            self.assertEqual("v2.0.1", self.af.latest_tag())
        with self.release(tag="v2.0.1", location="/%s/releases/tag/v2.0.1" % self.REPO):
            self.assertEqual("v2.0.1", self.af.latest_tag(), "an address without the host is read too")
        with self.release(tag="v2.0.1", location=tag.replace("Sentinel6Systems", "sentinel6systems") + "v2.0.1"):
            self.assertEqual("v2.0.1", self.af.latest_tag(), "GitHub does not tell upper from lower case in a name")
        for odd in ("https://example.com/%s/releases/tag/v2.0.1" % self.REPO,        # another host
                    "https://github.com.example.com/%s/releases/tag/v2.0.1" % self.REPO,
                    "http://github.com/%s/releases/tag/v2.0.1" % self.REPO,          # not encrypted
                    "https://github.com:8443/%s/releases/tag/v2.0.1" % self.REPO,
                    "https://github.com/other/repo/releases/tag/v2.0.1",             # another repository
                    "https://github.com/%s/releases/tag/" % self.REPO,               # no tag
                    tag + "v1/../../x", tag + "v1%2F..%2Fx", tag + "-v1", tag + "v" * 40,
                    "https://github.com/login?return_to=x"):
            with self.release(location=odd), self.assertRaisesRegex(ValueError, "nothing was checked"):
                self.af.latest_tag()
        with self.release(location=""), self.assertRaisesRegex(ValueError, "nothing was checked"):
            self.af.latest_tag()                               # a page instead of a redirect
        with self.nothing_but_the_page(302, None), self.assertRaisesRegex(ValueError, "nothing was checked"):
            self.af.latest_tag()                               # a redirect that says nowhere
        with self.nothing_but_the_page(429), self.assertRaisesRegex(ValueError, "GitHub answered 429"):
            self.af.latest_tag()

    def test_an_odd_redirect_replaces_nothing_and_says_so(self):
        with self.release():
            self.af.fetch()
        before = slurp(self.af.APK)
        with self.release(location="https://example.com/x"):
            line = self.af.check()
        self.assertIn("nothing was checked", line)
        self.assertIn("Trying again tomorrow", line)
        self.assertEqual(["https://github.com/%s/releases/latest" % self.REPO], self.asked, "nothing else was asked for")
        self.assertEqual(before, slurp(self.af.APK))
        self.assertFalse(self.record()["ok"])

    def test_no_redirect_is_followed_when_asking_for_the_newest(self):
        import http.server
        import threading

        class Page(http.server.BaseHTTPRequestHandler):
            asked = []

            def do_GET(page):
                Page.asked.append(page.path)
                if page.path == "/latest":
                    page.send_response(302)
                    page.send_header("Location", "/%s/releases/tag/v3.1.0" % self.REPO)
                else:
                    page.send_response(200)
                page.send_header("Content-Length", "0")
                page.end_headers()

            def log_message(page, *args):
                pass
        server = http.server.HTTPServer(("127.0.0.1", 0), Page)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"}):
            where = "http://127.0.0.1:%d/latest" % server.server_address[1]
            request = self.af.urllib.request.Request(where)
            with self.assertRaises(urllib.error.HTTPError) as stop:
                self.af.OPENER.open(request, timeout=5)
        self.assertEqual((302, "/%s/releases/tag/v3.1.0" % self.REPO), (stop.exception.code, stop.exception.headers["Location"]))
        self.assertEqual(["/latest"], Page.asked, "the page behind the redirect was not asked for")
        stop.exception.close()

    def test_a_release_without_a_checksum_file_is_not_installed(self):
        with self.release():
            self.af.fetch()
        before = slurp(self.af.APK)
        newer = apk_bytes(b"n")
        with self.release(newer, tag="v1.3.0", sha=None), self.assertRaisesRegex(ValueError, "no checksum file.*Nothing was changed"):
            self.af.fetch()
        self.assertFalse([u for u in self.asked if u.endswith("v1.3.0.apk")], "and the app itself is not downloaded")
        with self.release(newer, tag="v1.3.0", sha=None):
            self.assertIn("Trying again tomorrow", self.af.check())
        for text in ("\n", "nothing useful here", "abc123  fieldmap-android-v1.3.0.apk", "z" * 64):
            with self.release(newer, tag="v1.3.0", sha=text), self.assertRaisesRegex(ValueError, "cannot be read"):
                self.af.fetch()
        self.assertEqual(before, slurp(self.af.APK))
        self.assertEqual("1.2.0", self.af.current()["version"])
        self.assertEqual(["app.json", "check.json", "fieldmap.apk"], sorted(os.listdir(self.folder)))

    def test_the_checksum_may_be_written_in_the_usual_ways(self):
        newer = apk_bytes(b"u")
        sums = hashlib.sha256(newer).hexdigest()
        for text in (sums, sums.upper() + "\n", "%s *fieldmap-android-v1.3.0.apk\r\n" % sums):
            with self.release(newer, tag="v1.3.0", sha=text):
                self.af.fetch()
            self.assertEqual("1.3.0", self.af.current()["version"], text)
            os.remove(self.af.INFO)

    def test_the_same_version_is_not_downloaded_again(self):
        with self.release(tag="v1.2.0"):
            self.af.fetch()
        with self.release(apk_bytes(b"other"), tag="v1.2.0"):
            self.assertIn("is up to date", self.af.fetch())
        self.assertEqual(["https://github.com/%s/releases/latest" % self.REPO], self.asked)
        self.assertEqual(self.apk, slurp(self.af.APK))
        self.assertTrue(self.record()["ok"], "up to date is a check")
        info = self.af.current()                     # an app put in place by the older server code kept the v
        info["version"] = "v1.2.0"
        with open(self.af.INFO, "w") as f:
            json.dump(info, f)
        with self.release(tag="v1.2.0"):
            self.assertIn("is up to date: v1.2.0", self.af.fetch())
        self.assertEqual(["https://github.com/%s/releases/latest" % self.REPO], self.asked)

    def test_a_release_with_no_app_file_or_too_big_a_one_is_not_installed(self):
        with self.release() as stack:
            real = self.af.urllib.request.urlopen

            def urlopen(request, timeout=None):
                if request.full_url.endswith(".apk"):
                    raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)
                return real(request, timeout)
            with mock.patch.object(self.af.urllib.request, "urlopen", side_effect=urlopen), self.assertRaisesRegex(ValueError, "no app file in it"):
                self.af.fetch()
            with mock.patch.object(self.af, "MAX_BYTES", 100), self.assertRaisesRegex(ValueError, "larger than it said"):
                self.af.fetch()
        self.assertIsNone(self.af.current())
        self.assertEqual(["check.json"], os.listdir(self.folder))

    def test_the_code_never_names_the_github_api(self):
        with open(os.path.join(HERE, "app-file.py")) as f:
            source = f.read()
        self.assertNotIn("api.github.com", source, "no call of the REST API")

    def test_versions_are_plain(self):
        self.assertEqual("v1.2.0", self.af.clean_version("v1.2.0"))
        self.assertEqual("v1.2.0scriptx", self.af.clean_version('v1.2.0"<script>x'))
        self.assertRegex(self.af.clean_version(""), r"^\d{4}-\d{2}-\d{2}$")


if __name__ == "__main__":
    unittest.main()

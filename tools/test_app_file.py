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

    def release(self, data=None, digest=None, name="fieldmap-1.2.0.apk", tag="v1.2.0"):
        """A pretend GitHub: the release listing, then the file."""
        data = self.apk if data is None else data
        digest = "sha256:" + hashlib.sha256(data).hexdigest() if digest is None else digest
        listing = {"tag_name": tag, "assets": [{"name": "fieldmap-debug.apk", "size": 5, "browser_download_url": "https://example.com/debug"},
                                               {"name": name, "size": len(data), "digest": digest, "browser_download_url": "https://example.com/apk"}]}
        self.asked = []

        def urlopen(request, timeout=None):
            self.asked.append(request.full_url)
            if "api.github.com" in request.full_url:
                return Answer(json.dumps(listing).encode())
            if request.full_url == "https://example.com/apk":
                return Answer(data)
            raise AssertionError("asked for " + request.full_url)
        return mock.patch.object(self.af.urllib.request, "urlopen", side_effect=urlopen)

    def test_nothing_published_yet_changes_nothing(self):
        gone = urllib.error.HTTPError("u", 404, "Not Found", {}, None)
        with mock.patch.object(self.af.urllib.request, "urlopen", side_effect=gone):
            self.assertIn("No release of the Fieldmap app is published yet", self.af.fetch())
        self.assertIsNone(self.af.current())
        self.assertFalse(os.path.exists(self.af.APK))

    def test_the_newest_release_is_put_in_place_once(self):
        with self.release():
            self.assertIn("now v1.2.0", self.af.fetch())
        info = self.af.current()
        self.assertEqual(("v1.2.0", "github", len(self.apk)), (info["version"], info["source"], info["size"]))
        with open(self.af.APK, "rb") as f:
            self.assertEqual(self.apk, f.read())
        self.assertNotIn("https://example.com/debug", self.asked, "never a debug build")
        with self.release():
            self.assertIn("is up to date", self.af.fetch())
        self.assertEqual(["https://api.github.com/repos/Sentinel6Systems/fieldmap-android/releases/latest"], self.asked,
                         "the same file is not downloaded again")
        newer = apk_bytes(b"y")
        with self.release(newer, tag="v1.3.0"):
            self.assertIn("now v1.3.0", self.af.fetch())
        self.assertEqual("v1.3.0", self.af.current()["version"])
        self.assertEqual([], [n for n in os.listdir(self.folder) if n not in ("fieldmap.apk", "app.json", "check.json")], "nothing left lying about")

    def test_a_file_that_is_not_the_published_one_is_refused(self):
        with self.release(digest="sha256:" + "0" * 64), self.assertRaisesRegex(ValueError, "SHA-256 differs"):
            self.af.fetch()
        with self.release(data=b"not an app at all", digest=""), self.assertRaisesRegex(ValueError, "not an Android app"):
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
        with mock.patch.object(self.af.urllib.request, "urlopen", side_effect=down):
            line = self.af.check()
        self.assertIn("Could not ask GitHub", line)
        self.assertIn("Trying again tomorrow", line)
        self.assertEqual("v1.2.0", self.af.current()["version"], "the current app stays offered")
        after = self.record()
        self.assertEqual(before["checked"], after["checked"], "the last time GitHub answered is kept")
        self.assertFalse(after["ok"])
        with mock.patch.object(self.af.urllib.request, "urlopen", side_effect=down), self.assertRaisesRegex(ValueError, "Could not ask GitHub"):
            self.af.fetch()
        self.assertFalse(self.record()["ok"], "a try by hand is recorded too, and still says it failed")
        with self.release():
            self.af.check()
        self.assertTrue(self.record()["ok"], "the next try that works says so")

    def test_a_timeout_and_an_error_of_github_are_quiet_too(self):
        for error in (TimeoutError("timed out"), urllib.error.HTTPError("u", 503, "Unavailable", {}, None), ConnectionResetError("reset"), RuntimeError("odd")):
            with mock.patch.object(self.af.urllib.request, "urlopen", side_effect=error):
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

        def urlopen(request, timeout=None):
            if "api.github.com" in request.full_url:
                return Answer(json.dumps({"tag_name": "v1.3.0", "assets": [{"name": "fieldmap.apk", "size": len(newer),
                              "digest": "sha256:" + hashlib.sha256(newer).hexdigest(), "browser_download_url": "https://example.com/apk"}]}).encode())
            return Breaks(newer)
        with mock.patch.object(self.af.urllib.request, "urlopen", side_effect=urlopen):
            self.assertIn("Trying again tomorrow", self.af.check())
        self.assertEqual(before, slurp(self.af.APK))
        self.assertEqual("v1.2.0", self.af.current()["version"])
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
        self.assertEqual([("v1.4.0", len(newer), True)], seen, "the old app was still the offered one until the whole new file had passed")
        self.assertEqual("v1.4.0", self.af.current()["version"])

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
        with mock.patch.object(off.urllib.request, "urlopen", side_effect=AssertionError("asked")):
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
            self.assertIn("now v1.2.0", self.af.check())
        self.assertEqual("v1.2.0", self.af.current()["version"])

    def test_check_from_the_command_line_always_ends_well(self):
        down = urllib.error.URLError("no route")
        out = io.StringIO()
        with mock.patch.object(self.af.urllib.request, "urlopen", side_effect=down), contextlib.redirect_stdout(out), \
                mock.patch.object(self.af.sys, "argv", ["app-file.py", "check"]):
            self.af.main()
        self.assertIn("Trying again tomorrow", out.getvalue())

    def test_versions_are_plain(self):
        self.assertEqual("v1.2.0", self.af.clean_version("v1.2.0"))
        self.assertEqual("v1.2.0scriptx", self.af.clean_version('v1.2.0"<script>x'))
        self.assertRegex(self.af.clean_version(""), r"^\d{4}-\d{2}-\d{2}$")


if __name__ == "__main__":
    unittest.main()

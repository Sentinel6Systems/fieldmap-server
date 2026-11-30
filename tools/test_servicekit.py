"""Tests for tools/servicekit.py, what the sharing, push-to-talk and remote access services share.
The services' own tests cover it at work (tools/test_share_server.py, test_voice_server.py,
test_remote_server.py). Run: python3 -m unittest tools/test_servicekit.py"""
import os
import stat
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import servicekit  # noqa: E402


class ServiceKitTest(unittest.TestCase):
    def test_files_are_private_and_whole(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "settings.json")
            self.assertEqual({}, servicekit.read_settings(path), "none yet")
            with mock.patch.object(servicekit.os, "fsync", wraps=os.fsync) as synced:
                servicekit.write_private(path, b'{"enabled": true}')
            self.assertEqual(1, synced.call_count, "on the disk before it counts")
            self.assertEqual(0o600, stat.S_IMODE(os.stat(path).st_mode))
            self.assertEqual({"enabled": True}, servicekit.read_settings(path))
            self.assertEqual(["settings.json"], os.listdir(folder), "no .tmp left")
            for text in ("[1]", "{half"):
                servicekit.write_private(path, text.encode())
                self.assertEqual({}, servicekit.read_settings(path), text)

    def test_limits_are_per_service_and_refill(self):
        now = [100.0]
        one, two = (servicekit.Limits(threading.Lock(), lambda: now[0]) for _ in range(2))
        self.assertEqual([True, True, False], [one.allow("switch", "a", (1, 2)) for _ in range(3)])
        self.assertTrue(two.allow("switch", "a", (1, 2)), "another service's callers are its own")
        self.assertTrue(one.allow("switch", "b", (1, 2)), "and so is another caller")
        now[0] += 1
        self.assertTrue(one.allow("switch", "a", (1, 2)))

    def test_own_prefixes_asked_once_a_minute(self):
        now = [1000.0]
        prefixes = servicekit.OwnPrefixes(lambda: now[0])
        with mock.patch.object(servicekit.portmap, "global_ipv6", return_value=["2001:db8:77::10", "nonsense"]) as asked:
            for _ in range(3):
                self.assertEqual([servicekit.ipaddress.ip_network("2001:db8:77::/64")], prefixes())
            now[0] += 61
            prefixes()
        self.assertEqual(2, asked.call_count)

    def test_who_is_asking(self):
        none = lambda: []  # noqa: E731
        self.assertEqual(("home", "192.168.1.20"), servicekit.caller({"X-Real-IP": "::ffff:192.168.1.20"}, none))
        self.assertEqual(("outside", "ab" * 20), servicekit.caller({"X-Fieldmap-Fingerprint": "AB" * 20}, none))
        self.assertEqual(("box", ""), servicekit.caller({}, none))
        for headers in ({"X-Real-IP": "203.0.113.5"}, {"X-Real-IP": "192.168.1.20", "Forwarded": "for=x"},
                        {"X-Fieldmap-Fingerprint": "nope"}, {"X-Real-IP": "x"}):
            self.assertIsNone(servicekit.caller(headers, none), headers)

    def test_names_and_ids(self):
        self.assertTrue(servicekit.bad_text("a‮b"))
        self.assertTrue(servicekit.bad_text("a\nb"))
        self.assertFalse(servicekit.bad_text("Alpha 1"))
        self.assertEqual("test-phone-0001", servicekit.clean_id("test-phone-0001"))
        with self.assertRaises(ValueError):
            servicekit.clean_id("short")


if __name__ == "__main__":
    unittest.main()

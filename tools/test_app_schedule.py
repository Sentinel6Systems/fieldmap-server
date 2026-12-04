#!/usr/bin/env python3
"""Tests for the daily check for a newer app: scripts/app.sh schedule (the timer and its service, put in place and taken
away) and scripts/app.sh check (what the timer runs). The units go to a folder of the test, systemctl and sudo are
stand-ins that only write down what they were asked, and GitHub is never reached (a proxy that is not there stands in
for "offline"). Run: python3 -m unittest tools/test_app_schedule.py"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SYSTEMD = os.path.isdir("/run/systemd/system")


@unittest.skipUnless(SYSTEMD and shutil.which("bash"), "app.sh schedule is left out on a machine without systemd")
class ScheduleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = self.tmp.name
        self.clone = os.path.join(root, "clone")
        for name in ("scripts/app.sh", "scripts/common.sh", "tools/app-file.py", "systemd/fieldmap-app-check.service", "systemd/fieldmap-app-check.timer"):
            os.makedirs(os.path.dirname(os.path.join(self.clone, name)), exist_ok=True)
            shutil.copy(os.path.join(REPO, name), os.path.join(self.clone, name))
        self.units = os.path.join(root, "units")
        os.makedirs(self.units)
        self.bin = os.path.join(root, "bin")
        os.makedirs(self.bin)
        self.log = os.path.join(root, "calls")
        self.changes = os.path.join(root, "changes")
        for name, body in (("systemctl", 'echo "systemctl $*" >> "$CALLS"\n'), ("sudo", 'echo "sudo $*" >> "$CALLS"\nexec "$@"\n')):
            path = os.path.join(self.bin, name)
            with open(path, "w") as f:
                f.write("#!/bin/sh\n" + body)
            os.chmod(path, 0o755)

    def tearDown(self):
        self.tmp.cleanup()

    def env(self, **more):
        env = {**os.environ, "PATH": self.bin + ":" + os.environ["PATH"], "FIELDMAP_UNIT_DIR": self.units, "CALLS": self.log,
               "FIELDMAP_CHANGES": self.changes, "https_proxy": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9"}
        env.pop("APP_FETCH", None)
        env.update(more)
        return env

    def app(self, *args, **env):
        return subprocess.run([os.path.join(self.clone, "scripts", "app.sh"), *args], cwd=self.clone, env=self.env(**env), capture_output=True, text=True, timeout=120)

    def dotenv(self, text):
        with open(os.path.join(self.clone, ".env"), "w") as f:
            f.write(text)

    def changed(self):
        try:
            with open(self.changes) as f:
                return f.read().splitlines()
        except OSError:
            return []

    def calls(self):
        try:
            with open(self.log) as f:
                return f.read().splitlines()
        except OSError:
            return []

    def unit(self, name):
        with open(os.path.join(self.units, name)) as f:
            return f.read()

    def record(self):
        with open(os.path.join(self.clone, "data", "app", "check.json")) as f:
            return json.load(f)

    def test_schedule_puts_the_timer_and_its_service_in_place_for_the_owner_of_the_clone(self):
        done = self.app("schedule")
        self.assertEqual(0, done.returncode, done.stderr)
        me = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
        service, timer = self.unit("fieldmap-app-check.service"), self.unit("fieldmap-app-check.timer")
        self.assertIn(f"User={me}\n", service, "not root")
        self.assertIn(f"WorkingDirectory={self.clone}\n", service)
        self.assertIn(f"ExecStart={self.clone}/scripts/app.sh check\n", service)
        self.assertIn(f"ReadWritePaths={self.clone}/data/app\n", service, "it may write nowhere but the app's folder")
        self.assertIn("ProtectSystem=strict", service)
        self.assertIn("NoNewPrivileges=yes", service)
        self.assertNotIn("/opt/fieldmap-server", service + timer)
        for line in ("OnCalendar=daily", "RandomizedDelaySec=6h", "Persistent=true"):
            self.assertIn(line + "\n", timer)
        self.assertIn("systemctl enable -q --now fieldmap-app-check.timer", self.calls(), "the timer, not the service")
        self.assertTrue(os.path.isdir(os.path.join(self.clone, "data", "app")), "the folder the unit may write in is there")
        self.assertTrue(self.record()["auto"])
        self.assertEqual(2, sum(1 for c in self.changed() if c.startswith(self.units)))

    def test_a_second_run_changes_nothing_and_the_data_folder_can_be_elsewhere(self):
        elsewhere = os.path.join(self.tmp.name, "elsewhere")
        self.dotenv(f"FIELDMAP_DATA={elsewhere}\n")
        self.assertEqual(0, self.app("schedule").returncode)
        self.assertIn(f"ReadWritePaths={elsewhere}/app\n", self.unit("fieldmap-app-check.service"))
        self.assertIn(f"RequiresMountsFor={elsewhere}\n", self.unit("fieldmap-app-check.service"))
        open(self.changes, "w").close()
        open(self.log, "w").close()
        done = self.app("schedule")
        self.assertEqual(0, done.returncode)
        self.assertEqual([], self.changed(), "nothing written again")
        self.assertNotIn("daemon-reload", " ".join(self.calls()))

    def test_with_the_download_off_the_timer_goes_and_the_record_says_so(self):
        self.assertEqual(0, self.app("schedule").returncode)
        self.dotenv("APP_FETCH=off\n")
        done = self.app("schedule")
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertEqual([], os.listdir(self.units), "both units removed")
        calls = " ".join(self.calls())
        self.assertIn("disable -q --now fieldmap-app-check.timer", calls)
        self.assertIn("daemon-reload", calls)
        self.assertFalse(self.record()["auto"])
        # And once it is off, nothing is installed again, and nothing is asked of GitHub.
        open(self.log, "w").close()
        self.assertEqual(0, self.app("schedule").returncode)
        self.assertEqual([], os.listdir(self.units))
        self.assertEqual([], self.calls())
        done = self.app("check")
        self.assertEqual(0, done.returncode)
        self.assertIn("APP_FETCH=off", done.stdout)

    def test_schedule_remove_is_for_a_server_without_remote_access(self):
        self.assertEqual(0, self.app("schedule").returncode)
        self.assertEqual(0, self.app("schedule", "remove").returncode)
        self.assertEqual([], os.listdir(self.units))
        self.assertEqual(0, self.app("schedule", "remove").returncode, "and again, with nothing to remove")

    def test_offline_the_check_ends_well_and_says_so_in_a_line(self):
        done = self.app("check")
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertEqual("", done.stderr, "no error in the journal")
        self.assertEqual(1, len(done.stdout.strip().splitlines()))
        self.assertIn("Trying again tomorrow", done.stdout)
        record = self.record()
        self.assertEqual((False, True), (record["ok"], record["auto"]))
        self.assertNotIn("checked", record)
        # The same try by hand (the installers) still reports that it did not work.
        self.assertNotEqual(0, self.app("fetch").returncode)


if __name__ == "__main__":
    unittest.main()

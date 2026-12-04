#!/usr/bin/env python3
"""Tests that what the installers compare between runs does not depend on the environment they were
started in: by hand in a shell with a locale such as en_US.UTF-8, or by Software Update, whose unit has a
fixed environment (LC_ALL=C). Sums that differ send a run down the "changed" path: the map is rebuilt and
the tile server restarted for nothing. Run: python3 -m unittest tools/test_install_env.py"""
import os
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
UTF8 = "en_US.UTF-8"


def has_locale(name):
    done = subprocess.run(["locale", "-a"], capture_output=True, text=True)
    return name.lower().replace("-", "") in done.stdout.lower().replace("-", "")


def tree(root):
    """A small clone: the files the sums read, named so that the locales order them differently."""
    os.makedirs(os.path.join(root, "scripts"))
    shutil.copy(os.path.join(REPO, "scripts", "common.sh"), os.path.join(root, "scripts", "common.sh"))
    files = ["config.json", "ui/maps.tmpl", "styles/topo.json", "styles/topo-print.json", "sprites/usgs.json", "sprites/usgs-dark.json",
             "sprites/usgs-dark@2x.json", "data/basemap.mbtiles", "data/hillshade.mbtiles", "data/hillshade-detail.mbtiles",
             "print/package.json", "print/package-lock.json", "print/src/utm.js", "print/src/utm-x.js", "print/build.mjs"]
    for name in files:
        path = os.path.join(root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(f"content of {name}\n")
        os.utime(path, (1_700_000_000, 1_700_000_000))


def bash(root, script, locale, *names):
    """The output of `script` after sourcing the clone's common.sh, with the shell started in `locale`."""
    env = {"PATH": os.environ["PATH"], "LC_ALL": locale, "LANG": locale}
    done = subprocess.run(["bash", "-c", f'cd "{root}" && . scripts/common.sh && {script}'], env=env, capture_output=True, text=True)
    return done.stdout.strip(), done.stderr.strip()


@unittest.skipUnless(has_locale(UTF8), f"the {UTF8} locale is not installed here")
class EnvironmentTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        tree(self.root)

    def test_the_premise_the_two_locales_do_order_these_names_differently(self):
        listing = "ls -1d print/package*.json sprites/usgs*.json"
        os.chdir(self.root)
        self.addCleanup(os.chdir, HERE)
        a = subprocess.run(["bash", "-c", listing], env={"PATH": os.environ["PATH"], "LC_ALL": "C"}, capture_output=True, text=True).stdout
        b = subprocess.run(["bash", "-c", listing], env={"PATH": os.environ["PATH"], "LC_ALL": UTF8}, capture_output=True, text=True).stdout
        self.assertNotEqual(a, b, "otherwise these tests prove nothing")

    def test_sum_of_is_the_same_in_a_utf8_shell_and_in_the_updates_environment(self):
        script = "sum_of print/package.json print/package-lock.json print/build.mjs print/src"
        by_hand, err = bash(self.root, script, UTF8)
        update, _ = bash(self.root, script, "C")
        self.assertEqual("", err)
        self.assertEqual(64, len(by_hand))
        self.assertEqual(by_hand, update)

    def test_the_tile_server_sum_is_the_same_too(self):
        by_hand, err = bash(self.root, "tileserver_sum data", UTF8)
        update, _ = bash(self.root, "tileserver_sum data", "C")
        self.assertEqual("", err)
        self.assertEqual(64, len(by_hand))
        self.assertEqual(by_hand, update)
        full, _ = bash(self.root, f'tileserver_sum "{self.root}/data"', UTF8)
        self.assertEqual(full, bash(self.root, f'tileserver_sum "{self.root}/data"', "C")[0])

    def test_the_sums_still_change_when_something_does(self):
        before = bash(self.root, "tileserver_sum data; sum_of print/src", UTF8)[0]
        with open(os.path.join(self.root, "styles", "topo.json"), "a") as f:
            f.write("changed\n")
        self.assertNotEqual(before, bash(self.root, "tileserver_sum data; sum_of print/src", UTF8)[0])

    def test_sourcing_sets_the_c_locale_for_the_whole_script(self):
        out, _ = bash(self.root, 'echo "$LC_ALL"', UTF8)
        self.assertEqual("C", out)


class InstallersUseTheSharedSumsTest(unittest.TestCase):
    def text(self, name):
        with open(os.path.join(REPO, "scripts", name)) as f:
            return f.read()

    def test_the_installers_name_no_sum_of_their_own_for_the_tile_server(self):
        self.assertIn('tileserver_sum data', self.text("install.sh"))
        self.assertIn('tileserver_sum "$DATA"', self.text("install-nginx.sh"))
        for name in ("install.sh", "install-nginx.sh"):
            self.assertNotIn("ls -l --time-style", self.text(name), name)

    def test_the_scripts_that_keep_sums_source_common_sh_which_fixes_the_locale(self):
        for name in ("install.sh", "install-nginx.sh", "remote.sh", "app.sh", "firewall.sh", "pause-setup.sh", "update-setup.sh"):
            self.assertIn("scripts/common.sh", self.text(name), name)
        self.assertIn("export LC_ALL=C", self.text("common.sh"))


if __name__ == "__main__":
    unittest.main()

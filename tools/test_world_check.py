"""Tests for tools/world-check.py and what scripts/lib.sh does with it: a build stops before the
region is built when the world layer it would reuse is not a whole one, the merge never creates
a world layer file, and Planetiler's working data goes into the heap only when the heap has room.
Run: python3 -m unittest tools/test_world_check.py"""
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
CHECK = os.path.join(HERE, "world-check.py")


def mbtiles(path, zooms=(0, 1, 8), maxzoom="8", compact=True, metadata=True):
    """A small MBTiles file, in Planetiler's layout (tiles_shallow, tiles_data and a view) or plain."""
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE metadata (name text, value text)")
    if compact:
        db.executescript("""
            CREATE TABLE tiles_shallow (zoom_level integer, tile_column integer, tile_row integer, tile_data_id integer,
                                        primary key (zoom_level, tile_column, tile_row)) WITHOUT ROWID;
            CREATE TABLE tiles_data (tile_data_id integer primary key, tile_data blob);
            CREATE VIEW tiles AS SELECT s.zoom_level AS zoom_level, s.tile_column AS tile_column, s.tile_row AS tile_row,
                                        d.tile_data AS tile_data
                                 FROM tiles_shallow s JOIN tiles_data d ON s.tile_data_id = d.tile_data_id;""")
        for i, z in enumerate(zooms):
            db.execute("INSERT INTO tiles_data VALUES (?, ?)", (i + 1, b"tile%d" % z))
            db.execute("INSERT INTO tiles_shallow VALUES (?, 0, 0, ?)", (z, i + 1))
    else:
        db.execute("CREATE TABLE tiles (zoom_level integer, tile_column integer, tile_row integer, tile_data blob)")
        for z in zooms:
            db.execute("INSERT INTO tiles VALUES (?, 0, 0, ?)", (z, b"tile%d" % z))
    if metadata:
        db.execute("INSERT INTO metadata VALUES ('name', 'OpenMapTiles')")
        if maxzoom:
            db.execute("INSERT INTO metadata VALUES ('maxzoom', ?)", (maxzoom,))
    db.commit()
    db.close()


def empty_database(path):
    """A valid SQLite file with no tables, 4096 bytes: what the user's world layer was."""
    db = sqlite3.connect(path)
    db.execute("PRAGMA user_version = 1")           # writes the header: one page, no tables
    db.close()
    assert os.path.getsize(path) == 4096


def check(path):
    done = subprocess.run([sys.executable, CHECK, path], capture_output=True, text=True)
    return done.returncode, done.stderr.strip()


def bash(script, **env):
    full = {**os.environ, "REPO_DIR": REPO, "FIELDMAP_BUILD_LOCKED": "1", "IN_TOOLS": "1", **env}
    for name in ("BUILD_MEMORY", "PI_MODE", "PLANETILER_STORAGE"):
        if name not in env:
            full.pop(name, None)
    return subprocess.run(["bash", "-c", "set -euo pipefail; source " + os.path.join(REPO, "scripts/lib.sh") + "; " + script],
                          capture_output=True, text=True, env=full, cwd=REPO)


class WorldCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def path(self, name="world-z0-8-en.mbtiles"):
        return os.path.join(self.dir, name)

    def test_a_whole_world_layer_passes_in_both_layouts(self):
        for compact in (True, False):
            mbtiles(self.path(), compact=compact)
            self.assertEqual((0, ""), check(self.path()), compact)
            os.remove(self.path())

    def test_what_the_user_had_an_empty_database_of_4096_bytes_is_found(self):
        empty_database(self.path())
        code, why = check(self.path())
        self.assertEqual(1, code)
        self.assertIn("no tables", why)

    def test_other_files_that_are_not_whole_are_found_with_their_reason(self):
        with open(self.path(), "wb"):
            pass
        self.assertEqual((1, "the file is empty"), check(self.path()))
        self.assertEqual((1, "the file is not there"), check(self.path("nothing.mbtiles")))
        with open(self.path("text.mbtiles"), "w") as f:
            f.write("this is not a database " * 40)
        self.assertIn("cannot be read as a database", check(self.path("text.mbtiles"))[1])
        db = sqlite3.connect(self.path("other.mbtiles"))
        db.execute("CREATE TABLE something (x)")
        db.close()
        self.assertIn("not an MBTiles file (it has no metadata or tiles)", check(self.path("other.mbtiles"))[1])
        mbtiles(self.path("unfinished.mbtiles"), maxzoom=None)         # Planetiler writes maxzoom when it has finished
        self.assertIn("did not finish", check(self.path("unfinished.mbtiles"))[1])
        mbtiles(self.path("low.mbtiles"), maxzoom="6", zooms=(0, 1, 6))
        self.assertIn("goes up to zoom 6 only", check(self.path("low.mbtiles"))[1])
        mbtiles(self.path("no0.mbtiles"), zooms=(1, 8))
        self.assertIn("no tiles at zoom 0", check(self.path("no0.mbtiles"))[1])
        mbtiles(self.path("no8.mbtiles"), zooms=(0, 1))
        self.assertIn("no tiles at zoom 8", check(self.path("no8.mbtiles"))[1])

    def test_checking_changes_nothing(self):
        for name in ("nothing.mbtiles",):
            check(self.path(name))
            self.assertFalse(os.path.exists(self.path(name)), "not made by looking")
        mbtiles(self.path())
        before = (os.path.getsize(self.path()), os.path.getmtime(self.path()))
        check(self.path())
        self.assertEqual(before, (os.path.getsize(self.path()), os.path.getmtime(self.path())))
        self.assertEqual(["world-z0-8-en.mbtiles"], os.listdir(self.dir), "no journal or temporary file left")

    # ---------- scripts/lib.sh ----------

    def test_a_build_stops_before_the_region_when_the_world_layer_is_not_whole(self):
        empty_database(self.path())
        done = bash('check_world_layer world-z0-8-en.mbtiles; echo went on', FIELDMAP_DATA=self.dir)
        self.assertEqual(1, done.returncode)
        self.assertNotIn("went on", done.stdout)
        self.assertIn("cannot be used", done.stderr)
        self.assertIn("no tables", done.stderr)
        self.assertIn("delete data/world-z0-8-en.mbtiles", done.stderr)
        self.assertEqual(4096, os.path.getsize(self.path()), "the file is left as it was")

    def test_a_whole_world_layer_lets_the_build_go_on(self):
        mbtiles(self.path())
        done = bash('check_world_layer world-z0-8-en.mbtiles; echo went on', FIELDMAP_DATA=self.dir)
        self.assertEqual((0, "went on\n"), (done.returncode, done.stdout))

    def test_the_merge_reads_the_world_layer_and_never_makes_one(self):
        world, region, out = self.path(), self.path("region.mbtiles"), self.path("basemap.mbtiles")
        mbtiles(world, zooms=(0, 1, 8))
        mbtiles(region, zooms=(9, 10), maxzoom="10")
        done = bash(f'merge_world_tiles "{world}" "{region}" "{out}"', FIELDMAP_DATA=self.dir)
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertIn("3 world tiles added", done.stdout)
        db = sqlite3.connect(out)
        self.assertEqual([0, 1, 8, 9, 10], sorted(r[0] for r in db.execute("SELECT zoom_level FROM tiles")))
        self.assertEqual("0", dict(db.execute("SELECT name, value FROM metadata"))["minzoom"])
        # No world layer: an error, and no empty file made in its place (a plain ATTACH made one).
        missing = self.path("world-z0-8-fr.mbtiles")
        done = bash(f'merge_world_tiles "{missing}" "{region}" "{self.path("again.mbtiles")}"', FIELDMAP_DATA=self.dir)
        self.assertNotEqual(0, done.returncode)
        self.assertFalse(os.path.exists(missing))
        self.assertFalse(os.path.exists(self.path("again.mbtiles")), "no half-made output either")

    # ---------- Planetiler's working data ----------

    def storage(self, memory, size_mb, name="admin-test.osm.pbf", **env):
        os.makedirs(os.path.join(self.dir, "sources"), exist_ok=True)
        with open(os.path.join(self.dir, "sources", name), "wb") as f:
            f.truncate(size_mb << 20)
        done = bash(f'planetiler_storage {memory} --force --osm-path=/data/sources/{name}', FIELDMAP_DATA=self.dir, **env)
        self.assertEqual(0, done.returncode, done.stderr)
        return done.stdout.strip()

    def test_working_data_goes_into_the_heap_only_when_the_heap_has_room(self):
        # The user's 12 states: a 3 GB extract, a 14 GB heap. 3 GB x 1.4 + 1 GB = 5.2 GB; twice that fits.
        self.assertEqual("ram", self.storage("14g", 3072))
        self.assertEqual("disk", self.storage("8g", 3072), "8 GB would be less than twice what it needs")
        self.assertEqual("ram", self.storage("4g", 300), "a small extract in a small heap")
        self.assertEqual("disk", self.storage("14g", 3072, "planet-z0-8.osm.pbf"), "the world layer is far too large")

    def test_the_setting_and_pi_mode_have_the_last_word(self):
        self.assertEqual("disk", self.storage("14g", 3072, PLANETILER_STORAGE="disk"))
        self.assertEqual("ram", self.storage("2g", 3072, PLANETILER_STORAGE="ram"))
        self.assertEqual("disk", self.storage("14g", 3072, BUILD_MEMORY="3072m"), "Pi mode keeps it on the drive")
        done = bash('planetiler_storage 8g --x', FIELDMAP_DATA=self.dir, PLANETILER_STORAGE="sometimes")
        self.assertEqual(1, done.returncode)
        self.assertIn("must be auto, ram or disk", done.stderr)


if __name__ == "__main__":
    unittest.main()

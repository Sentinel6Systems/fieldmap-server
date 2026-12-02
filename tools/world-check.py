#!/usr/bin/env python3
"""Say whether a world layer file (data/world-z0-8*.mbtiles) is whole, before a build reuses it.

    python3 tools/world-check.py <file>

Exit 0 when it is; else 1, with the reason in plain words on stderr. The file is only opened
for reading: nothing is created or changed.

A build reuses any world layer that is there and not empty (scripts/lib.sh), and a region build
takes the best part of an hour before it merges the world layer in. A file that is not a world
layer (an empty database, which SQLite makes when a program opens a file that is not there; a
build that was stopped half way; a copy that did not finish) must be found before that, not at
the merge. A whole one has the tables of an MBTiles file, the metadata that Planetiler writes
only when it has finished (maxzoom), and tiles at zoom 0 and at zoom 8.
"""
import os
import sqlite3
import sys
import urllib.parse


def problem(path):
    """Why the file is not a whole world layer, in plain words; None when it is."""
    if not os.path.exists(path):
        return "the file is not there"
    if os.path.getsize(path) == 0:
        return "the file is empty"
    try:
        db = sqlite3.connect("file:" + urllib.parse.quote(os.path.abspath(path)) + "?mode=ro", uri=True)
        try:
            names = {r[0] for r in db.execute("SELECT name FROM sqlite_master")}
            if not names:
                return "the file holds no tables (an empty database)"
            if not {"metadata", "tiles"} <= names:
                return "the file is not an MBTiles file (it has no %s)" % " or ".join(sorted({"metadata", "tiles"} - names))
            meta = dict(db.execute("SELECT name, value FROM metadata"))
            if not meta.get("maxzoom"):
                return "the file has no maxzoom in its metadata: the build that made it did not finish"
            if not meta["maxzoom"].isdigit() or int(meta["maxzoom"]) < 8:
                return "the file goes up to zoom %s only, not 8" % meta["maxzoom"]
            for zoom in (0, 8):
                if db.execute("SELECT 1 FROM tiles WHERE zoom_level = ? LIMIT 1", (zoom,)).fetchone() is None:
                    return "the file has no tiles at zoom %d" % zoom
        finally:
            db.close()
    except sqlite3.DatabaseError as e:
        return "the file cannot be read as a database (%s)" % e
    return None


def main():
    if len(sys.argv) != 2:
        sys.exit("Usage: world-check.py <file.mbtiles>")
    why = problem(sys.argv[1])
    if why:
        print(why, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

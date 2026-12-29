"""Building outlines and streets, from a file on this machine.

The app used to ask a volunteer server (Overpass) for the outlines round
every new address. It answers in four seconds on a good day, twenty or more
on a bad one, and sometimes not at all. The same OpenStreetMap data comes as
one download, which the route planner already needs, so this keeps the
buildings and streets out of it in an indexed file and answers in
milliseconds with no signal.

Build it once, from the roads file `twin.routes` downloads (or it fetches
that file itself):

    pip install osmium                      # only needed for this step
    python -m twin.outlines build
    python -m twin.outlines build --fresh   # download newer data first

Birmingham and the near Black Country: about half a minute. For another
area give --pbf a RECTANGULAR OpenStreetMap extract. Outside the area, and
for a house mapped since the download, the app still asks Overpass.
"""
from __future__ import annotations

import argparse
import array
import json
import os
import sqlite3
import sys

HOW_TO = "Run: python -m twin.outlines build"
SCALE = 1e7                      # OpenStreetMap's own precision, 1 cm
EDGE = 0.001                     # degrees; the last street may be cut short
STREETS = frozenset((
    "residential", "unclassified", "tertiary", "secondary", "primary",
    "trunk", "living_street", "pedestrian"))
TAGS = ("building", "name", "addr:housenumber", "addr:street",
        "addr:postcode", "building:levels", "height", "roof:shape",
        "roof:levels", "building:material", "building:colour",
        "building:color", "roof:material", "roof:colour", "roof:color")

_facts = {}


def path():
    return os.environ.get("TWIN_OUTLINES", os.path.join(
        os.path.expanduser("~"), ".twin", "outlines.sqlite"))


def _connect(p):
    return sqlite3.connect(f"file:{p}?mode=ro", uri=True)


def facts():
    """{bounds: (w, s, e, n), as_of} of the installed file, or None."""
    p = path()
    try:
        stamp = (p, os.path.getmtime(p))
    except OSError:
        return None
    if stamp not in _facts:
        try:
            con = _connect(p)
            try:
                got = dict(con.execute("SELECT k, v FROM about"))
            finally:
                con.close()
            _facts.clear()
            _facts[stamp] = {"bounds": tuple(json.loads(got["bounds"])),
                             "as_of": got.get("as_of") or None}
        except (sqlite3.Error, KeyError, ValueError):
            return None
    return _facts[stamp]


def covers(west, south, east, north):
    f = facts()
    if not f:
        return False
    w, s, e, n = f["bounds"]
    return (west >= w + EDGE and south >= s + EDGE
            and east <= e - EDGE and north <= n - EDGE)


# ------------------------------------------------------------ geometry store
def pack(parts):
    """[[(lon, lat), ...], ...] as whole numbers: how many parts, how many
    points in each, then the points."""
    a = array.array("i", [len(parts)] + [len(p) for p in parts])
    for part in parts:
        for lon, lat in part:
            a.append(round(lon * SCALE))
            a.append(round(lat * SCALE))
    if sys.byteorder == "big":
        a.byteswap()
    return a.tobytes()


def unpack(blob):
    a = array.array("i")
    a.frombytes(blob)
    if sys.byteorder == "big":
        a.byteswap()
    at, out = 1 + a[0], []
    for n in a[1:1 + a[0]]:
        out.append([(a[i] / SCALE, a[i + 1] / SCALE)
                    for i in range(at, at + 2 * n, 2)])
        at += 2 * n
    return out


def _enters(part, w, s, e, n):
    """Does this line come into the box? Being near it is not enough: a long
    road's own bounding box covers streets it never goes down."""
    if any(w <= x <= e and s <= y <= n for x, y in part):
        return True
    for (x0, y0), (x1, y1) in zip(part, part[1:]):
        lo, hi = 0.0, 1.0                      # Liang-Barsky clipping
        for d, q0, q1 in ((x1 - x0, w - x0, e - x0), (y1 - y0, s - y0, n - y0)):
            if d == 0:
                if q0 > 0 or q1 < 0:
                    lo, hi = 1.0, 0.0
                continue
            a, b = sorted((q0 / d, q1 / d))
            lo, hi = max(lo, a), min(hi, b)
        if lo <= hi:
            return True
    return False


def elements(what, south, west, north, east):
    """What is in the box, in the shape Overpass answers in, so one reader
    serves both. `what` is any of "building" and "highway"."""
    con = _connect(path())
    try:
        rows = con.execute(
            "SELECT o.rel, o.osm, o.tags, o.geom FROM area a "
            "JOIN thing o ON o.id = a.id "
            "WHERE a.e >= ? AND a.w <= ? AND a.n >= ? AND a.s <= ? "
            "ORDER BY o.rel, o.osm", (west, east, south, north)).fetchall()
    finally:
        con.close()
    out = []
    for rel, osm, tags, geom in rows:
        tags = json.loads(tags)
        if not any(k in tags for k in what):
            continue
        parts = unpack(geom)
        if not any(_enters(p, west, south, east, north) for p in parts):
            continue
        lines = [[{"lon": x, "lat": y} for x, y in p] for p in parts]
        out.append(
            {"type": "relation", "id": osm, "tags": tags, "members": [
                {"type": "way", "role": "outer", "geometry": g}
                for g in lines]} if rel else
            {"type": "way", "id": osm, "tags": tags, "geometry": lines[0]})
    return out


# ------------------------------------------------------------------- building
def _points(way):
    return [(n.lon, n.lat) for n in way.nodes if n.location.valid()]


def _read(pbf, log):
    """(about, [(rel, osm, tags, parts)]) out of an OpenStreetMap file."""
    import osmium
    from osmium.filter import EntityFilter, IdFilter, KeyFilter
    from osmium.osm import RELATION, WAY
    reader = osmium.io.Reader(pbf)
    head = reader.header()
    reader.close()
    if not head.box().valid():
        raise RuntimeError("this file does not say what area it covers")
    lo, hi = head.box().bottom_left, head.box().top_right
    about = {"bounds": json.dumps([lo.lon, lo.lat, hi.lon, hi.lat]),
             "as_of": (head.get("osmosis_replication_timestamp")
                       or head.get("timestamp") or "")[:10]}

    def keep(tags):
        t = {k: tags[k] for k in TAGS if k in tags}
        return t

    log("reading buildings made of several pieces")
    pieces, wanted = {}, set()
    for r in osmium.FileProcessor(pbf, RELATION).with_filter(
            KeyFilter("building")):
        if r.tags.get("type") != "multipolygon":
            continue
        outer = [m.ref for m in r.members if m.type == "w" and m.role == "outer"]
        if outer:
            pieces[r.id] = (keep(r.tags), outer)
            wanted.update(outer)
    lines = {}
    if wanted:
        for w in osmium.FileProcessor(pbf).with_locations().with_filter(
                EntityFilter(WAY)).with_filter(IdFilter(wanted)):
            lines[w.id] = _points(w)

    log("reading buildings and streets")
    out = []
    for w in osmium.FileProcessor(pbf).with_locations().with_filter(
            EntityFilter(WAY)).with_filter(KeyFilter("building", "highway")):
        tags = keep(w.tags)
        road = w.tags.get("highway")
        if road in STREETS:
            tags["highway"] = road
        if "building" not in tags and "highway" not in tags:
            continue
        part = _points(w)
        if len(part) > 1:
            out.append((0, w.id, tags, [part]))
    for osm, (tags, outer) in pieces.items():
        parts = [lines[i] for i in outer if len(lines.get(i, ())) > 1]
        if parts:
            out.append((1, osm, tags, parts))
    return about, out


def build(pbf, out_path=None, log=print, read=_read):
    """Index one OpenStreetMap file. Written beside the target and moved
    into place, so a build that stops early leaves the old one working."""
    out_path = out_path or path()
    about, things = read(pbf, log)
    if not things:
        raise RuntimeError("no buildings or streets in this file")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    tmp = out_path + ".part"
    if os.path.exists(tmp):
        os.unlink(tmp)
    con = sqlite3.connect(tmp)
    try:
        con.execute("PRAGMA journal_mode=OFF")
        con.execute("PRAGMA synchronous=OFF")
        con.execute("CREATE TABLE about (k TEXT PRIMARY KEY, v TEXT)")
        con.execute("CREATE TABLE thing (id INTEGER PRIMARY KEY, rel INTEGER, "
                    "osm INTEGER, tags TEXT, geom BLOB)")
        con.execute("CREATE VIRTUAL TABLE area USING rtree(id, w, e, s, n)")
        con.executemany("INSERT INTO about VALUES (?,?)", about.items())
        for i, (rel, osm, tags, parts) in enumerate(things, 1):
            xs = [p[0] for part in parts for p in part]
            ys = [p[1] for part in parts for p in part]
            con.execute("INSERT INTO thing VALUES (?,?,?,?,?)", (
                i, rel, osm, json.dumps(tags, ensure_ascii=False,
                                        separators=(",", ":")), pack(parts)))
            con.execute("INSERT INTO area VALUES (?,?,?,?,?)",
                        (i, min(xs), max(xs), min(ys), max(ys)))
        con.commit()
    finally:
        con.close()
    os.replace(tmp, out_path)
    roads = sum("highway" in t[2] for t in things)
    log(f"{len(things) - roads:,} buildings and {roads:,} streets in "
        f"{out_path}, as of {about['as_of']}")
    return len(things)


def get(pbf=None, fresh=False, log=print):
    from . import routes
    try:
        import osmium                                              # noqa: F401
    except ImportError:
        raise RuntimeError("needs the free 'osmium' reader: pip install osmium")
    if not pbf:
        pbf = routes.roads_file(fresh, log)
    return build(pbf, log=log)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="index the buildings and streets")
    b.add_argument("--pbf", help="an .osm.pbf already on disk")
    b.add_argument("--fresh", action="store_true",
                   help="download newer data first")
    a = ap.parse_args(argv)
    get(a.pbf, a.fresh)
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Property number -> point on the map, from a file on this machine.

Every address in Great Britain has a UPRN, and Ordnance Survey gives the
position of every one of them away under the Open Government Licence as
OS Open UPRN. The file holds numbers and coordinates and NO addresses,
which is exactly why it is open. The EPC register supplies the other half
(address -> UPRN, see providers/epc.py); together they turn "9 Fairway
Avenue, B69 1SU" into the one building that is number 9.

It is a local index rather than an API on purpose: there is no key, no
rate limit, and it keeps working with the network unplugged.

Build it once:

    python -m twin.uprn build --download                    # all of GB
    python -m twin.uprn build --download --near 52.48,-1.90 --km 40

The download is about 620 MB. A 40 km radius round the West Midlands is
2.9 million properties: a minute to index, 170 MB on disk.
"""
from __future__ import annotations

import argparse
import csv
import io
import math
import os
import sqlite3
import sys
import zipfile
from typing import Optional

DB_PATH = os.environ.get(
    "TWIN_UPRN_DB", os.path.join(os.path.expanduser("~"), ".twin",
                                 "uprn.sqlite"))
URL = ("https://api.os.uk/downloads/v1/products/OpenUPRN/downloads"
       "?area=GB&format=CSV&redirect")
LICENCE = "ogl-3.0"
HOW_TO = ("run `python -m twin.uprn build --download` once to install the "
          "free Ordnance Survey property-number index")


def available(path: Optional[str] = None) -> bool:
    return os.path.exists(path or DB_PATH)


def _connect(path):
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def locate(uprn, path: Optional[str] = None):
    """(lat, lon) for a UPRN, or None if it is not in the index."""
    path = path or DB_PATH
    if not available(path):
        return None
    con = _connect(path)
    try:
        row = con.execute("SELECT lat, lon FROM uprn WHERE uprn = ?",
                          (int(uprn),)).fetchone()
    finally:
        con.close()
    return tuple(row) if row else None


def within(west, south, east, north, path: Optional[str] = None):
    """[(uprn, lat, lon)] inside a box."""
    path = path or DB_PATH
    if not available(path):
        return []
    con = _connect(path)
    try:
        return con.execute(
            "SELECT uprn, lat, lon FROM uprn WHERE lat BETWEEN ? AND ? "
            "AND lon BETWEEN ? AND ?", (south, north, west, east)).fetchall()
    finally:
        con.close()


def build(zip_path, out_path=None, near=None, km=None, log=print) -> int:
    """Index the OS CSV. Written beside the target and moved into place,
    so an interrupted build never leaves a half-index that answers "no
    such property" for houses it simply had not reached."""
    out_path = out_path or DB_PATH
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    tmp = out_path + ".part"
    if os.path.exists(tmp):
        os.unlink(tmp)
    box = None
    if near:
        lat, lon = near
        dlat = (km or 40.0) / 111.32
        dlon = dlat / max(0.1, math.cos(math.radians(lat)))
        box = (lat - dlat, lat + dlat, lon - dlon, lon + dlon)

    con = sqlite3.connect(tmp)
    con.execute("PRAGMA journal_mode=OFF")
    con.execute("PRAGMA synchronous=OFF")
    con.execute("CREATE TABLE uprn (uprn INTEGER PRIMARY KEY, "
                "lat REAL NOT NULL, lon REAL NOT NULL)")
    kept = 0

    def rows():
        nonlocal kept
        with zipfile.ZipFile(zip_path) as zf:
            name = next(n for n in zf.namelist() if n.lower().endswith(".csv"))
            with zf.open(name) as raw:
                reader = csv.reader(io.TextIOWrapper(raw, "utf-8-sig"))
                head = [h.strip().upper() for h in next(reader)]
                iu, ila, ilo = (head.index(h) for h in
                                ("UPRN", "LATITUDE", "LONGITUDE"))
                for i, r in enumerate(reader, 1):
                    if i % 10_000_000 == 0:
                        log(f"  read {i / 1e6:.0f} million, kept {kept:,}")
                    la, lo = float(r[ila]), float(r[ilo])
                    if box and not (box[0] <= la <= box[1]
                                    and box[2] <= lo <= box[3]):
                        continue
                    kept += 1
                    yield int(r[iu]), la, lo

    con.executemany("INSERT OR REPLACE INTO uprn VALUES (?,?,?)", rows())
    con.execute("CREATE INDEX by_lat ON uprn (lat, lon)")
    con.commit()
    con.close()
    os.replace(tmp, out_path)
    log(f"indexed {kept:,} properties into {out_path}")
    return kept


def download(dest, log=print):
    import requests
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    log("downloading OS Open UPRN (about 620 MB)")
    with requests.get(URL, stream=True, timeout=60) as r:
        r.raise_for_status()
        with open(dest + ".part", "wb") as fh:
            for chunk in r.iter_content(1 << 20):
                fh.write(chunk)
    os.replace(dest + ".part", dest)
    return dest


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="build the local index")
    b.add_argument("--zip", help="an OS Open UPRN CSV zip already on disk")
    b.add_argument("--download", action="store_true")
    b.add_argument("--near", help="lat,lon to index around")
    b.add_argument("--km", type=float, default=40.0)
    b.add_argument("--out", default=DB_PATH)
    a = ap.parse_args(argv)
    src = a.zip
    if not src:
        if not a.download:
            ap.error("give --zip PATH or --download")
        src = download(os.path.join(os.path.dirname(os.path.abspath(a.out)),
                                    "osopenuprn_csv.zip"))
    near = tuple(float(v) for v in a.near.split(",")) if a.near else None
    build(src, a.out, near=near, km=a.km)
    return 0


if __name__ == "__main__":
    sys.exit(main())

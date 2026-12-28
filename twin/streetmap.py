"""The street map under everything, from free tools and no key.

Two sources, one picture:

  the file on this machine   A cut of the Protomaps daily OpenStreetMap
                             build, one .pmtiles file. No signal needed,
                             and nobody is told which street is looked at.
  OpenFreeMap, over the net  Everywhere the file does not reach. Asked for
                             tile by tile through this server, never stored
                             here, no key and no account.

MapLibre GL JS draws both in the browser, from web/vendor. It is a backdrop
and nothing else: which building was tapped is still decided by our own
engine (web/engine.js), and no measurement is ever read off this picture.

Get the file once:

    python -m twin.streetmap get                             # West Midlands
    python -m twin.streetmap get --near 51.51,-0.13 --km 25  # somewhere else

40 km round Birmingham is about 130 MB and takes well under a minute.
"""
from __future__ import annotations

import argparse
import copy
import gzip
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import threading
import time

from . import licences

BUILDS = "https://build-metadata.protomaps.dev/builds.json"
BUILD = "https://build.protomaps.com/{}"
TOOL = "github.com/protomaps/go-pmtiles@v1.31.2"
ONLINE = "https://tiles.openfreemap.org"
HERE = "/api/streetmap/online"

LOCAL_CREDIT = licences.get("protomaps-build").attribution
ONLINE_CREDIT = licences.get("openfreemap").attribution


def home():
    return os.environ.get("TWIN_MAPS", os.path.join(
        os.path.expanduser("~"), ".twin", "maps"))


def box(near, km):
    """(west, south, east, north) round a point."""
    lat, lon = near
    dlat = km / 111.32
    dlon = dlat / max(0.1, math.cos(math.radians(lat)))
    return (lon - dlon, lat - dlat, lon + dlon, lat + dlat)


# ------------------------------------------------- the file on this machine
def read_header(path):
    """What area a .pmtiles file covers, or None if it is not one we can
    draw. The layout is the PMTiles v3 specification's 127-byte header."""
    try:
        with open(path, "rb") as f:
            h = f.read(127)
            if len(h) < 127 or h[:7] != b"PMTiles" or h[7] != 3 or h[99] != 1:
                return None
            z0, z1, w, s, e, n = struct.unpack_from("<BBiiii", h, 100)
            at, size = struct.unpack_from("<QQ", h, 24)
            f.seek(at)
            meta = f.read(min(size, 1 << 20))
    except OSError:
        return None
    try:
        meta = json.loads(gzip.decompress(meta) if h[97] == 2 else meta)
        as_of = str(meta.get("planetiler:osm:osmosisreplicationtime") or "")[:10]
    except (OSError, EOFError, ValueError, AttributeError):
        as_of = ""
    return {"bounds": [w / 1e7, s / 1e7, e / 1e7, n / 1e7],
            "min_zoom": z0, "max_zoom": z1, "as_of": as_of or None}


def local():
    """The newest usable map file here, or None."""
    try:
        files = [os.path.join(home(), f) for f in os.listdir(home())
                 if re.fullmatch(r"[\w-]+\.pmtiles", f)]
    except OSError:
        return None
    for path in sorted(files, key=os.path.getmtime, reverse=True):
        head = read_header(path)
        if head:
            return dict(head, name=os.path.basename(path), path=path)
    return None


def _tool(log):
    """The pmtiles program that cuts an area out of the world file."""
    ours = os.path.join(os.path.dirname(home()), "tools")
    for name in ("pmtiles", "go-pmtiles"):
        found = shutil.which(name) or shutil.which(name, path=ours)
        if found:
            return found
    if not shutil.which("go"):
        raise RuntimeError(
            "needs the free 'pmtiles' program: "
            "https://github.com/protomaps/go-pmtiles/releases")
    log("building the pmtiles program (once)")
    os.makedirs(ours, exist_ok=True)
    subprocess.run(["go", "install", TOOL], check=True,
                   env=dict(os.environ, GOBIN=ours))
    return os.path.join(ours, "go-pmtiles")


def get_area(near, km, log=print):
    """Cut one area out of today's world map. Written beside the target and
    moved into place, so a broken download never replaces a good map."""
    import requests
    r = requests.get(BUILDS, timeout=30)
    r.raise_for_status()
    newest = max(b["key"] for b in r.json()
                 if re.fullmatch(r"\d{8}\.pmtiles", b["key"]))
    tool = _tool(log)
    os.makedirs(home(), exist_ok=True)
    out = os.path.join(home(), "area.pmtiles")
    part = os.path.join(home(), "area.part")
    log(f"cutting {km:g} km round {near[0]:g},{near[1]:g} "
        f"from the {newest[:8]} world map")
    try:
        subprocess.run([tool, "extract", BUILD.format(newest), part,
                        "--bbox=" + ",".join(f"{v:.5f}" for v in box(near, km)),
                        "--download-threads=4"],
                       check=True, stdout=subprocess.DEVNULL)
        head = read_header(part)
        if not head:
            raise RuntimeError("the download is not a usable map file")
        os.replace(part, out)
    finally:
        if os.path.exists(part):
            os.unlink(part)
    log(f"{os.path.getsize(out) / 1e6:.0f} MB in {out}, "
        f"streets as of {head['as_of']}")
    return out


# ------------------------------------------------------ OpenFreeMap, online
_lock = threading.Lock()
_memo = {}
_http = threading.local()


def _fetch(url):
    import requests
    if not hasattr(_http, "s"):
        _http.s = requests.Session()
    r = _http.s.get(url, timeout=20)
    r.raise_for_status()
    return r


def _upstream(fresh=False):
    """OpenFreeMap's style and where this week's tiles live, kept a day."""
    with _lock:
        got = _memo.get("up")
        if got and not fresh and time.time() - got["at"] < 86400:
            return got
        style = _fetch(ONLINE + "/styles/liberty").json()
        tiles = _fetch(ONLINE + "/planet").json()
        _memo["up"] = got = {
            "at": time.time(), "style": style, "tiles": tiles["tiles"][0],
            "min": tiles.get("minzoom", 0), "max": tiles.get("maxzoom", 14)}
        return got


def online_style():
    """OpenFreeMap's own style, with every address in it pointing back here.

    The page may talk to nobody but this server (see the security policy in
    api.py), so an address left pointing outside would be a map that silently
    does not load. Its lettering is dropped: MapLibre then letters the map
    with the device's own fonts, which also works without a signal.
    """
    up = _upstream()
    style = copy.deepcopy(up["style"])
    style.pop("glyphs", None)
    style["sprite"] = HERE + "/sprite"
    sources = {}
    for name, src in style["sources"].items():
        if src.get("type") == "vector":
            sources[name] = {"type": "vector", "minzoom": up["min"],
                             "maxzoom": up["max"],
                             "tiles": [HERE + "/tiles/{z}/{x}/{y}"]}
        elif src.get("type") == "raster":
            sources[name] = {"type": "raster", "tileSize": 256,
                             "maxzoom": min(6, src.get("maxzoom", 6)),
                             "tiles": [HERE + "/relief/{z}/{x}/{y}"]}
    style["sources"] = sources
    style["layers"] = [l for l in style["layers"]
                       if l.get("source") in sources or "source" not in l]
    return style


def online_tile(kind, z, x, y):
    """(bytes, content type) for one square, by number and never by address:
    this must not become a way to make the server fetch things."""
    top = {"tiles": 14, "relief": 6}.get(kind)
    if top is None or not (0 <= z <= top and 0 <= x < 2 ** z
                           and 0 <= y < 2 ** z):
        raise ValueError(f"no such map square {kind}/{z}/{x}/{y}")
    if kind == "relief":
        return (_fetch(f"{ONLINE}/natural_earth/ne2sr/{z}/{x}/{y}.png").content,
                "image/png")

    def one(up):
        url = up["tiles"].format(z=z, x=x, y=y)
        if not url.startswith(ONLINE + "/"):
            raise ValueError("the map service pointed somewhere else")
        return _fetch(url).content
    import requests
    try:
        got = one(_upstream())
    except requests.HTTPError:
        got = one(_upstream(fresh=True))      # last week's tiles are gone
    return got, "application/x-protobuf"


def online_sprite(suffix):
    if suffix not in (".json", ".png", "@2x.json", "@2x.png"):
        raise ValueError("no such picture sheet")
    url = _upstream()["style"]["sprite"]
    if not url.startswith(ONLINE + "/"):
        raise ValueError("the map service pointed somewhere else")
    return (_fetch(url + suffix).content,
            "application/json" if suffix.endswith("json") else "image/png")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("get", help="download the map for an area")
    g.add_argument("--near", default="52.48,-1.90", help="lat,lon")
    g.add_argument("--km", type=float, default=40.0)
    a = ap.parse_args(argv)
    get_area(tuple(float(v) for v in a.near.split(",")), a.km)
    return 0


if __name__ == "__main__":
    sys.exit(main())

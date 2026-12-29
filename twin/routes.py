"""How to drive to the job, worked out on this machine.

GraphHopper plans the route over OpenStreetMap's roads. It runs here, as a
second program this one starts when it is first needed, so nobody else is
told which houses are being visited. It knows roads, speed limits and banned
turns. It knows nothing about today's traffic, and every answer says so.

Get it once (47 MB of program, 58 MB of roads, needs Java 17 or newer):

    python -m twin.routes get                      # Birmingham
    python -m twin.routes get --roads my-area.osm.pbf
    python -m twin.routes get --jar graphhopper-web-11.0.jar   # already saved
"""
from __future__ import annotations

import argparse
import atexit
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time

from . import licences
from .provenance import Missing

JAR = ("https://repo1.maven.org/maven2/com/graphhopper/graphhopper-web/11.0/"
       "graphhopper-web-11.0.jar")
JAR_SHA256 = ("b59c024afe172ec6ec85b6327006c313"
              "8ec58c7d0bcd26253d0e42853f613def")
ROADS = "https://download.bbbike.org/osm/bbbike/Birmingham/Birmingham.osm.pbf"
CREDIT = licences.get("graphhopper-osm").attribution
NO_TRAFFIC = "Clear-road time. It does not know about today's traffic."

_lock = threading.Lock()
_running = {}


def home():
    return os.environ.get("TWIN_ROUTES", os.path.join(
        os.path.expanduser("~"), ".twin", "routes"))


def _at(name):
    return os.path.join(home(), name)


def installed():
    """None when ready, or the reason it is not."""
    if not shutil.which("java"):
        return "Java is not installed on this machine"
    if not (os.path.exists(_at("graphhopper.jar"))
            and os.path.exists(_at("graph/properties"))):
        return "the route planner has not been downloaded yet"
    return None


def config(roads, port):
    """GraphHopper's settings. JSON, which is also valid YAML, so a folder
    name with a space or a colon in it cannot break the file."""
    def door(p):
        return [{"type": "http", "port": p, "bind_host": "127.0.0.1"}]
    return json.dumps({
        "graphhopper": {
            "datareader.file": roads,
            "graph.location": _at("graph"),
            "profiles": [{
                "name": "car",
                "turn_costs": {"vehicle_types": ["motorcar", "motor_vehicle"]},
                "custom_model_files": ["car.json"]}],
            "profiles_ch": [{"profile": "car"}],
            "graph.encoded_values":
                "car_access, car_average_speed, road_access, road_class, "
                "road_environment, max_speed",
            "import.osm.ignored_highways":
                "footway,construction,cycleway,path,steps,pedestrian,bridleway",
            "routing.snap_preventions_default": "tunnel, bridge, ferry"},
        "server": {"application_connectors": door(port),
                   "admin_connectors": door(0),
                   "request_log": {"appenders": []}}}, indent=1)


def _write_config(roads, port):
    with open(_at("config.yml"), "w") as f:
        f.write(config(roads, port))
    return _at("config.yml")


def _checked(part, dest, sha256, log):
    """Move a finished download into place, if it is what it should be."""
    if sha256:
        with open(part, "rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != sha256:
                os.unlink(part)
                raise RuntimeError("that is not the GraphHopper 11.0 program")
    os.replace(part, dest)
    log(f"{os.path.getsize(dest) / 1e6:.0f} MB in {dest}")


def _download(url, dest, sha256=None, log=print):
    import requests
    for wait in (3, 10, 20, None):
        with requests.get(url, stream=True, timeout=60) as r:
            if r.status_code == 429:
                if wait:
                    time.sleep(wait)          # asked to slow down, so do
                    continue
                raise RuntimeError(f"the download site is busy, try later or "
                                   f"save it yourself: {url}")
            r.raise_for_status()
            with open(dest + ".part", "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
            break
    _checked(dest + ".part", dest, sha256, log)


def roads_file(fresh=False, log=print):
    """The OpenStreetMap file, downloaded if it is not here. outlines.py
    reads the buildings out of the same one."""
    os.makedirs(home(), exist_ok=True)
    if fresh or not os.path.exists(_at("roads.osm.pbf")):
        _download(ROADS, _at("roads.osm.pbf"), log=log)
    return _at("roads.osm.pbf")


def get(roads=None, jar=None, log=print):
    if not shutil.which("java"):
        raise RuntimeError("needs Java 17 or newer: https://adoptium.net")
    os.makedirs(home(), exist_ok=True)
    if jar:
        shutil.copyfile(jar, _at("graphhopper.jar.part"))
        _checked(_at("graphhopper.jar.part"), _at("graphhopper.jar"),
                 JAR_SHA256, log)
    elif not os.path.exists(_at("graphhopper.jar")):
        _download(JAR, _at("graphhopper.jar"), JAR_SHA256, log)
    roads = roads or roads_file(log=log)
    stop()
    shutil.rmtree(_at("graph"), ignore_errors=True)       # ours, rebuilt here
    log("building the road network")
    done = subprocess.run(
        ["java", "-Xmx3g", "-jar", _at("graphhopper.jar"), "import",
         _write_config(os.path.abspath(roads), 0)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if done.returncode or installed():
        raise RuntimeError("the road network did not build:\n"
                           + done.stdout[-1500:])
    log("ready")


def _start():
    """The planner's address, starting it if it is not already running."""
    import requests
    with _lock:
        p = _running.get("p")
        if p and p.poll() is None:
            return _running["url"]
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        p = subprocess.Popen(
            ["java", "-Xmx512m", "-jar", _at("graphhopper.jar"), "server",
             _write_config(_at("roads.osm.pbf"), port)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _running.update(p=p, url=f"http://127.0.0.1:{port}")
        atexit.register(stop)
        for _ in range(120):
            if p.poll() is not None:
                break
            try:
                if requests.get(_running["url"] + "/health", timeout=2).ok:
                    return _running["url"]
            except requests.RequestException:
                time.sleep(0.25)
        stop()
        return None


def stop():
    p = _running.pop("p", None)
    if p and p.poll() is None:
        p.terminate()


def plan(start, end, ask=None):
    """The drive from (lat, lon) to (lat, lon), or Missing with the reason."""
    import requests
    if ask is None:
        why = installed()
        if why:
            return Missing(reason=why, asked=("graphhopper",),
                           detail="Run: python -m twin.routes get")
        url = _start()
        if not url:
            return Missing(reason="the route planner did not start",
                           asked=("graphhopper",))

        def ask(params):
            return requests.get(url + "/route", params=params, timeout=30)
    try:
        r = ask([("point", f"{start[0]:.6f},{start[1]:.6f}"),
                 ("point", f"{end[0]:.6f},{end[1]:.6f}"),
                 ("profile", "car"), ("locale", "en_GB"),
                 ("points_encoded", "false")])
        body = r.json()
    except (requests.RequestException, ValueError):
        return Missing(reason="the route planner did not answer",
                       asked=("graphhopper",))
    if not body.get("paths"):
        said = str(body.get("message") or "")
        return Missing(
            reason="one end is outside the roads downloaded to this machine"
            if "out of bounds" in said else "no road route was found",
            asked=("graphhopper",), detail=said[:200] or None)
    p = body["paths"][0]
    return {"distance_m": round(p["distance"]), "time_s": round(p["time"] / 1e3),
            "geometry": p["points"], "bbox": p["bbox"],
            "steps": [{"text": s["text"], "distance_m": round(s["distance"])}
                      for s in p.get("instructions", [])]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("get", help="download the planner and the roads")
    g.add_argument("--roads", help="an .osm.pbf already on disk")
    g.add_argument("--jar", help="the GraphHopper 11.0 program already on disk")
    a = ap.parse_args(argv)
    get(a.roads, a.jar)
    return 0


if __name__ == "__main__":
    sys.exit(main())

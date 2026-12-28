"""The street map and the drive there. No network, no Java, no map file."""
import gzip
import json
import os
import struct
import tempfile
import unittest
from unittest import mock

import requests

from twin import api, licences, routes, streetmap
from twin.provenance import Missing

BOUNDS = (-2.5, 52.1, -1.3, 52.9)


def map_file(path, bounds=BOUNDS, magic=b"PMTiles", version=3, kind=1):
    """A .pmtiles file with a real header and no map in it."""
    meta = gzip.compress(json.dumps(
        {"planetiler:osm:osmosisreplicationtime": "2026-12-28T04:00:00Z"}
    ).encode())
    h = bytearray(127)
    h[:7], h[7] = magic, version
    struct.pack_into("<QQ", h, 24, 127, len(meta))
    h[97], h[99] = 2, kind
    struct.pack_into("<BBiiii", h, 100, 0, 15,
                     *(round(v * 1e7) for v in bounds))
    with open(path, "wb") as f:
        f.write(bytes(h) + meta + b"tiles" * 50)


class TestTheMapFileOnThisMachine(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name
        p = mock.patch.dict(os.environ, {"TWIN_MAPS": d.name})
        p.start()
        self.addCleanup(p.stop)
        self.c = api.app.test_client()

    def test_no_file_is_an_answer_and_the_online_map_still_stands(self):
        b = self.c.get("/api/streetmap").get_json()
        self.assertIsNone(b["local"])
        self.assertTrue(b["online"]["url"].startswith("/api/"))

    def test_it_says_what_area_it_covers_and_how_old_it_is(self):
        map_file(os.path.join(self.dir, "area.pmtiles"))
        b = self.c.get("/api/streetmap").get_json()["local"]
        for got, want in zip(b["bounds"], BOUNDS):
            self.assertAlmostEqual(got, want, 6)
        self.assertEqual(b["as_of"], "2026-12-28")
        self.assertIn("OpenStreetMap", b["attribution"])

    def test_a_file_that_is_not_a_vector_map_is_passed_over(self):
        at = os.path.join(self.dir, "a.pmtiles")
        for bad in ({"magic": b"NOTAMAP"}, {"version": 2}, {"kind": 2}):
            map_file(at, **bad)
            self.assertIsNone(streetmap.local(), bad)
        with open(at, "wb") as f:
            f.write(b"PMTiles")               # a download that stopped early
        self.assertIsNone(streetmap.local())

    def test_the_browser_can_ask_for_a_slice(self):
        map_file(os.path.join(self.dir, "area.pmtiles"))
        url = self.c.get("/api/streetmap").get_json()["local"]["url"]
        r = self.c.get(url, headers={"Range": "bytes=0-6"})
        self.assertEqual((r.status_code, r.data), (206, b"PMTiles"))
        r.close()

    def test_only_the_map_file_can_be_fetched(self):
        map_file(os.path.join(self.dir, "area.pmtiles"))
        with open(os.path.join(self.dir, "private.txt"), "w") as f:
            f.write("no")
        for name in ("private.txt", "..%2Flooks.json", "other.pmtiles"):
            self.assertIn(self.c.get("/api/streetmap/file/" + name).status_code,
                          (400, 404), name)

    def test_the_area_is_as_wide_as_it_is_tall_on_the_ground(self):
        w, s, e, n = streetmap.box((52.48, -1.90), 40)
        self.assertAlmostEqual((n - s) * 111.32, 80, 1)
        self.assertAlmostEqual((e - w) * 111.32 * 0.609, 80, 0)


STYLE = {"version": 8, "glyphs": "https://tiles.openfreemap.org/fonts/x",
         "sprite": "https://tiles.openfreemap.org/sprites/a/ofm",
         "sources": {
             "openmaptiles": {"type": "vector",
                              "url": "https://tiles.openfreemap.org/planet"},
             "ne2": {"type": "raster", "maxzoom": 6, "tiles": [
                 "https://tiles.openfreemap.org/natural_earth/{z}/{x}/{y}"]},
             "odd": {"type": "geojson", "data": "https://elsewhere.example/x"}},
         "layers": [{"id": "bg", "type": "background"},
                    {"id": "road", "type": "line", "source": "openmaptiles"},
                    {"id": "odd", "type": "line", "source": "odd"}]}


class Reply:
    def __init__(self, body=None, content=b"", status=200):
        self.body, self.content, self.status_code = body, content, status
        self.ok = status < 400

    def json(self):
        return self.body


class TestOpenFreeMap(unittest.TestCase):
    def setUp(self):
        self.asked = []
        self.week = "w1"
        streetmap._memo.clear()
        self.addCleanup(streetmap._memo.clear)
        p = mock.patch.object(streetmap, "_fetch", self.fetch)
        p.start()
        self.addCleanup(p.stop)
        self.c = api.app.test_client()

    def fetch(self, url):
        self.asked.append(url)
        if url.endswith("/styles/liberty"):
            return Reply(STYLE)
        if url.endswith("/planet"):
            return Reply({"maxzoom": 14, "tiles": [
                f"https://tiles.openfreemap.org/planet/{self.week}"
                "/{z}/{x}/{y}.pbf"]})
        if "/planet/w1/" in url and self.week != "w1":
            raise requests.HTTPError("404")
        return Reply(content=b"square")

    def test_no_address_in_the_style_points_outside(self):
        """The page may only talk to this server. One address left pointing
        out is a map that silently fails to load."""
        text = self.c.get("/api/streetmap/online/style.json").get_data(True)
        self.assertNotIn("http", text)
        style = json.loads(text)
        self.assertEqual([l["id"] for l in style["layers"]], ["bg", "road"])
        self.assertNotIn("glyphs", style)

    def test_a_square_comes_through_and_the_browser_may_keep_it(self):
        r = self.c.get("/api/streetmap/online/tiles/14/8107/5395")
        self.assertEqual((r.status_code, r.data), (200, b"square"))
        self.assertIn("max-age", r.headers["Cache-Control"])
        self.assertTrue(self.asked[-1].endswith("/w1/14/8107/5395.pbf"))

    def test_when_the_week_changes_it_finds_the_new_tiles(self):
        self.c.get("/api/streetmap/online/tiles/3/3/2")
        self.week = "w2"
        r = self.c.get("/api/streetmap/online/tiles/3/3/3")
        self.assertEqual(r.status_code, 200)
        self.assertIn("/w2/", self.asked[-1])

    def test_it_cannot_be_made_to_fetch_anything_else(self):
        for what in ("tiles/15/0/0", "tiles/3/9/0", "relief/7/0/0",
                     "fonts/3/1/1", "tiles/1/-1/0", "sprite/../../planet",
                     "spritehttps:evil", "tiles/3/1", "anything"):
            n = len(self.asked)
            r = self.c.get("/api/streetmap/online/" + what)
            self.assertIn(r.status_code, (400, 404), what)
            self.assertLessEqual(len(self.asked) - n, 0, what)

    def test_no_signal_is_a_502_not_a_crash(self):
        def down(url):
            raise requests.ConnectionError("no signal")
        with mock.patch.object(streetmap, "_fetch", down):
            for what in ("style.json", "tiles/3/3/2", "sprite.png"):
                self.assertEqual(
                    self.c.get("/api/streetmap/online/" + what).status_code,
                    502, what)

    def test_the_terms_are_on_record(self):
        for key in ("openfreemap", "protomaps-build", "graphhopper-osm"):
            self.assertEqual(licences.check(
                key, licences.USE_RENDER, licences.USE_COMMERCIAL,
                raises=False), [])
            self.assertIn("OpenStreetMap", licences.get(key).attribution)
        self.assertTrue(licences.check("openfreemap", licences.USE_CACHE,
                                       raises=False))


ROUTE = {"paths": [{
    "distance": 5886.4, "time": 601234, "bbox": [-1.91, 52.48, -1.84, 52.49],
    "points": {"type": "LineString", "coordinates": [[-1.9, 52.48],
                                                     [-1.85, 52.49]]},
    "instructions": [{"text": "Continue", "distance": 5886.4, "sign": 0},
                     {"text": "Arrive at destination", "distance": 0}]}]}


class TestTheDriveThere(unittest.TestCase):
    A, B = (52.48, -1.90), (52.49, -1.85)

    def test_a_route_is_distance_time_line_and_steps(self):
        sent = {}

        def ask(params):
            sent["p"] = params
            return Reply(ROUTE)
        got = routes.plan(self.A, self.B, ask)
        self.assertEqual((got["distance_m"], got["time_s"]), (5886, 601))
        self.assertEqual(len(got["steps"]), 2)
        # Latitude first going in, longitude first coming back.
        self.assertEqual([v for k, v in sent["p"] if k == "point"],
                         ["52.480000,-1.900000", "52.490000,-1.850000"])

    def test_each_failure_says_which_it_was(self):
        for body, words in (
                ({"message": "Point 0 is out of bounds: 51.5,-0.1"}, "outside"),
                ({"message": "Connection between locations not found"},
                 "no road route")):
            got = routes.plan(self.A, self.B, lambda p: Reply(body, status=400))
            self.assertIsInstance(got, Missing)
            self.assertIn(words, got.reason)

        def dead(params):
            raise requests.ConnectionError()
        self.assertIn("did not answer", routes.plan(self.A, self.B, dead).reason)

    def test_not_downloaded_yet_says_how_to_get_it(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(os.environ, {"TWIN_ROUTES": d}), \
                mock.patch.object(routes.shutil, "which", lambda n: "/j"):
            got = routes.plan(self.A, self.B)
        self.assertIn("not been downloaded", got.reason)
        self.assertIn("twin.routes get", got.detail)

    def test_the_planner_listens_to_this_machine_only(self):
        c = json.loads(routes.config("/a b/roads: 1.pbf", 8123))
        doors = (c["server"]["application_connectors"]
                 + c["server"]["admin_connectors"])
        self.assertEqual({d["bind_host"] for d in doors}, {"127.0.0.1"})
        self.assertEqual(c["graphhopper"]["datareader.file"],
                         "/a b/roads: 1.pbf")

    def test_a_program_that_is_not_the_right_one_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            part, dest = os.path.join(d, "x.part"), os.path.join(d, "x.jar")
            with open(part, "wb") as f:
                f.write(b"something else")
            with self.assertRaises(RuntimeError):
                routes._checked(part, dest, routes.JAR_SHA256, print)
            self.assertEqual(os.listdir(d), [])

    def test_the_page_gets_both_ends_and_the_traffic_warning(self):
        c = api.app.test_client()
        with mock.patch.object(routes, "plan", lambda a, b: {
                "distance_m": 1, "time_s": 1, "ends": [a, b]}):
            b = c.get("/api/route?from=52.48,-1.9&to=52.49,-1.85").get_json()
        self.assertEqual(b["value"]["ends"], [[52.48, -1.9], [52.49, -1.85]])
        self.assertIn("traffic", b["note"])
        for bad in ("from=&to=1,1", "from=1,1", "from=91,0&to=1,1"):
            self.assertEqual(c.get("/api/route?" + bad).status_code, 400, bad)

    def test_a_place_nobody_can_find_is_named(self):
        c = api.app.test_client()
        with mock.patch.object(api._registry, "geocode",
                               lambda *a, **k: Missing(reason="x")):
            b = c.get("/api/route?from=Nowhere&to=1,1").get_json()
        self.assertFalse(b["available"])
        self.assertIn("Nowhere", b["reason"])


if __name__ == "__main__":
    unittest.main()

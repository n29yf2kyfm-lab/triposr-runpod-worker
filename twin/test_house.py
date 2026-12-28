"""Address -> the right house, and the house -> an honest picture of it.

No network and no Blender: providers are faked, geometry is arithmetic.
"""
import datetime
import math
import os
import random
import tempfile
import unittest
import zipfile
from unittest import mock

from twin import (address, blender, design, geodesy, house_mesh, model,
                  roofshape, setting, sheets, uprn)
from twin.provenance import CLASS_VERIFIED, Missing, Provenance, Sourced
from twin.providers import epc

LAT, LON = 52.5, -2.0


def sourced(v):
    return Sourced(v, Provenance(source_provider="test", source_dataset="t",
                                 licence="ogl-3.0"), CLASS_VERIFIED)


def feature(x0, y0, x1, y1, fid="way/1", **props):
    f = geodesy.LocalFrame(LAT, LON)
    ring = [list(f.to_lonlat(x, y)) for x, y in
            ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0))]
    return {"type": "Feature", "id": fid, "properties": props,
            "geometry": {"type": "Polygon", "coordinates": [ring]}}


SURVEY = {
    "uprn": 101, "surveyed_on": "2015-01-01", "built_form": "semi-detached",
    "storeys": 2, "measured": "inside", "wall_thickness_m": 0.29,
    "extensions": 0, "white_upvc": True, "walls": "Cavity wall, filled",
    "floors": [{"level": i, "area_m2": 40.18, "height_m": h,
                "party_wall_m": 6.88, "exposed_wall_m": 18.56}
               for i, h in ((0, 2.46), (1, 2.4))]}


def semi(**kw):
    """Left half of a pair whose outline is 13.6 x 7.94 m, street south."""
    args = dict(survey=SURVEY, front_bearing=180.0, attached=[
        feature(6.8, 0, 13.6, 7.94)["geometry"]["coordinates"][0]])
    args.update(kw)
    return model.from_footprint(feature(0, 0, 6.8, 7.94), **args)


class TestTypedAddress(unittest.TestCase):
    def test_number_and_postcode_in_any_order_and_spacing(self):
        for q in ("9 High Street, AB1 2CD", "ab12cd 9", "9 ab1 2cd"):
            pc, rest = address.parse_query(q)
            self.assertEqual("AB1 2CD", pc)
            self.assertEqual("9", epc.house_key(rest))

    def test_a_bare_postcode_or_place_is_not_a_house(self):
        for q in ("AB1 2CD", "Birmingham", "", None):
            self.assertIsNone(address.parse_query(q))

    def test_house_key_does_not_confuse_neighbours(self):
        k = epc.house_key
        self.assertEqual("9", k("9, High Street"))
        self.assertEqual("12A", k("12 A High St"))
        self.assertEqual("12", k("12 Acacia Avenue"))
        self.assertNotEqual(k("1 High Street"), k("11 High Street"))
        self.assertIsNone(k("Flat 3, 12 High Street"))


class FakeSession:
    def __init__(self, rows, cert):
        self.rows, self.cert, self.headers = rows, cert, []

    def get(self, url, params=None, headers=None, timeout=None):
        self.headers.append(headers)
        data = self.rows if url.endswith("search") else self.cert
        return mock.Mock(raise_for_status=lambda: None,
                         json=lambda: {"data": data})


class NoCache:
    def get(self, k):
        return None

    def put(self, *a, **k):
        self.stored = a
        return True


class TestEnergySurvey(unittest.TestCase):
    CERT = {"uprn": 101, "built_form": 2, "measurement_type": 1,
            "total_floor_area": 80, "pvc_window_frames": "true",
            "inspection_date": "2015-05-21",
            "walls": [{"description": {"value": "Solid brick, as built"}}],
            "sap_building_parts": [{
                "identifier": "Main Dwelling", "wall_thickness": 290,
                "construction_age_band": "D", "sap_floor_dimensions": [
                    {"floor": 1, "total_floor_area": {"value": 40.18},
                     "room_height": 2.4, "party_wall_length": "6.88",
                     "heat_loss_perimeter": 18.56},
                    {"floor": 0, "total_floor_area": 40.18,
                     "room_height": {"value": "2.46"},
                     "party_wall_length": 6.88,
                     "heat_loss_perimeter": 18.56}]}]}

    def _ask(self, rows, number="9"):
        cache = NoCache()
        reg = epc.EPCRegister(cache=cache, session=FakeSession(rows, self.CERT))
        with mock.patch.dict(os.environ, {epc.KEY_ENV: "k"}):
            return reg.survey("AB1 2CD", number), cache

    def test_every_schema_year_reads_the_same(self):
        got = epc.parse(self.CERT)
        self.assertEqual(2, got["storeys"])
        self.assertEqual([0, 1], [f["level"] for f in got["floors"]])
        self.assertEqual(2.46, got["floors"][0]["height_m"])
        self.assertEqual("semi-detached", got["built_form"])
        self.assertEqual("1950-1966", got["built"])
        self.assertEqual("inside", got["measured"])
        self.assertIs(True, got["white_upvc"])

    def test_it_picks_the_latest_survey_of_the_right_door(self):
        rows = [{"addressLine1": "19 High St", "uprn": 7,
                 "certificateNumber": "x", "registrationDate": "2024"},
                {"addressLine1": "9, High St", "uprn": 101,
                 "certificateNumber": "old", "registrationDate": "2010"},
                {"addressLine1": "9 High St", "uprn": 101,
                 "certificateNumber": "new", "registrationDate": "2015"}]
        got, cache = self._ask(rows)
        self.assertEqual(101, got.value["uprn"])
        # the address lines are not ours to keep
        self.assertNotIn("High St", str(cache.stored))

    def test_two_homes_on_one_number_are_not_guessed_between(self):
        rows = [{"addressLine1": "9 High St", "uprn": u,
                 "certificateNumber": str(u), "registrationDate": "2015"}
                for u in (1, 2)]
        got, _ = self._ask(rows)
        self.assertFalse(got)
        self.assertIn("more than one home", got.reason)

    def test_no_key_says_what_to_do_instead(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            got = epc.EPCRegister(cache=NoCache()).survey("AB1 2CD", "9")
        self.assertFalse(got)
        self.assertIn("tap the house", got.detail)


class FakeIndex:
    HOW_TO = "build it"

    def __init__(self, points):
        f = geodesy.LocalFrame(LAT, LON)
        self.at = {u: tuple(reversed(f.to_lonlat(x, y)))
                   for u, (x, y) in points.items()}

    def available(self):
        return True

    def locate(self, u):
        return self.at.get(u)

    def within(self, w, s, e, n):
        return [(u, la, lo) for u, (la, lo) in self.at.items()
                if s <= la <= n and w <= lo <= e]


class TestOneHomeOutOfAPair(unittest.TestCase):
    def _find(self, points, outline=(0, 0, 13.6, 7.94), uprn=101, **facts):
        reg = mock.Mock()
        reg.buildings.return_value = sourced(
            {"features": [feature(40, 0, 50, 8, "way/2"), feature(*outline)]})
        register = mock.Mock()
        register.survey.return_value = sourced(dict(SURVEY, uprn=uprn, **facts))
        return address.find("AB1 2CD", "9", reg, register, FakeIndex(points))

    def _width(self, r):
        f = geodesy.LocalFrame(LAT, LON)
        xs = [f.to_m(*p)[0] for p in
              r.value["feature"]["geometry"]["coordinates"][0]]
        return round(min(xs), 1), round(max(xs), 1)

    def test_a_pair_is_cut_at_the_party_wall(self):
        """The defect this module exists for: the map draws two semis as
        one building, and the model took both."""
        r = self._find({101: (3.4, 4.0), 102: (10.2, 4.0)})
        self.assertEqual("way/1", r.value["feature"]["id"])
        self.assertEqual((0.0, 6.8), self._width(r))
        self.assertEqual(2, r.value["homes"])
        self.assertEqual(1, len(r.value["attached"]))

    def test_the_other_door_gets_the_other_half(self):
        r = self._find({101: (3.4, 4.0), 102: (10.2, 4.0)}, uprn=102)
        self.assertEqual((6.8, 13.6), self._width(r))

    def test_unequal_homes_are_cut_between_their_points(self):
        r = self._find({101: (2.0, 4.0), 102: (5.0, 4.0)})
        self.assertEqual((0.0, 3.5), self._width(r))

    def test_a_detached_house_is_never_cut(self):
        r = self._find({101: (3.4, 4.0), 102: (10.2, 4.0)},
                       built_form="detached")
        self.assertEqual((0.0, 13.6), self._width(r))

    def test_a_block_of_flats_is_refused(self):
        r = self._find({100 + i: (0.5 + i * 0.6, 4.0) for i in range(1, 20)})
        self.assertFalse(r)
        self.assertIn("19 homes", r.reason)

    def test_an_address_with_no_building_is_refused(self):
        r = self._find({101: (3.4, 200.0)})
        self.assertFalse(r)


class TestUprnIndex(unittest.TestCase):
    def test_build_and_look_up(self):
        with tempfile.TemporaryDirectory() as d:
            z, db = os.path.join(d, "a.zip"), os.path.join(d, "u.sqlite")
            with zipfile.ZipFile(z, "w") as zf:
                zf.writestr("licence.txt", "OGL")
                zf.writestr("osopenuprn.csv",
                            "\ufeffUPRN,X_COORDINATE,Y_COORDINATE,LATITUDE,"
                            "LONGITUDE\n1,0,0,52.5,-2.0\n2,0,0,57.1,-3.0\n")
            n = uprn.build(z, db, near=(52.5, -2.0), km=5, log=lambda *_: None)
            self.assertEqual(1, n)
            self.assertEqual((52.5, -2.0), uprn.locate(1, db))
            self.assertIsNone(uprn.locate(2, db))
            self.assertEqual(1, len(uprn.within(-2.1, 52.4, -1.9, 52.6, db)))


class TestSurveyedSize(unittest.TestCase):
    def test_three_figures_give_two_walls_and_a_check(self):
        w, d = model.surveyed_rectangle(SURVEY)
        self.assertAlmostEqual(5.84 + 0.29 + model.PARTY_HALF_M, w, places=2)
        self.assertAlmostEqual(6.88 + 0.58, d, places=2)

    def test_a_house_that_is_not_a_rectangle_fails_the_check(self):
        fl = [dict(SURVEY["floors"][0], exposed_wall_m=24.0)]
        self.assertIsNone(model.surveyed_rectangle(dict(SURVEY, floors=fl)))

    def test_a_detached_house(self):
        s = dict(SURVEY, built_form="detached", measured="outside", floors=[
            {"level": 0, "area_m2": 63.0, "exposed_wall_m": 32.0,
             "party_wall_m": 0.0, "height_m": 2.4}])
        self.assertEqual((7.0, 9.0), model.surveyed_rectangle(s))

    def test_the_model_uses_it_and_the_party_wall_stays_put(self):
        b = semi()
        blk = b.existing()
        self.assertAlmostEqual(6.24, blk.width, places=2)
        self.assertAlmostEqual(7.46, blk.depth, places=2)
        self.assertEqual(["right"], b.party_edges)
        f = geodesy.LocalFrame(LAT, LON)
        x, _ = f.to_m(*b.to_lonlat(blk.width, 3.0))
        self.assertAlmostEqual(6.8, x, places=1)
        self.assertEqual(2, blk.storeys)
        self.assertEqual(CLASS_VERIFIED, blk.classification)

    def test_a_survey_of_some_other_shape_does_not_move_the_walls(self):
        b = model.from_footprint(feature(0, 0, 9.0, 12.0), survey=SURVEY)
        self.assertAlmostEqual(9.0, b.existing().width, places=1)

    def test_the_front_is_the_side_facing_the_street(self):
        f = geodesy.LocalFrame(LAT, LON)
        for bearing, a, b in ((180, (-50, -15), (60, -15)),
                              (90, (30, -50), (30, 60))):
            road = [{"line": [list(f.to_lonlat(*a)), list(f.to_lonlat(*b))]}]
            got = model.street_side(feature(0, 0, 6.8, 7.94), road)
            self.assertAlmostEqual(bearing, got, delta=1)
            bld = semi(front_bearing=got)
            self.assertAlmostEqual(bearing, (bld.bearing_deg + 180) % 360,
                                   delta=1)

    def test_floor_area_is_the_inside_and_matches_the_assessor(self):
        """The schedule printed the OUTSIDE area as internal: 93 m2 for
        a home surveyed at 80."""
        b = semi()
        self.assertAlmostEqual(2 * 40.18, b.gia(), delta=0.1)
        w, d = b.existing().width, b.existing().depth
        b.blocks.append(model.Block(id="x", name="ext", x=0.0, y=d, width=w,
                                    depth=4.0, storeys=1))
        # three outer walls of its own; the fourth is the house's
        self.assertAlmostEqual(2 * 40.18 + (w - 0.58) * (4.0 - 0.29),
                               b.gia(), delta=0.1)

    def test_eaves_are_not_reported_as_a_bad_fit(self):
        ask = [a for a in semi().trust()["asks"] if a["what"] == "footprint"][0]
        self.assertIsNone(ask["mismatch_pct"])
        self.assertIn("assessor", ask["source"])
        b = semi()
        b.existing().width += 0.5                 # somebody dragged a wall
        ask = [a for a in b.trust()["asks"] if a["what"] == "footprint"][0]
        self.assertNotIn("assessor", ask["source"])

    def test_a_ridge_crosses_the_party_wall(self):
        self.assertEqual("x", semi().existing().roof["ridge_along"])


class TestMeasuredRoof(unittest.TestCase):
    def _points(self, kind, along, pitch, w=13.6, d=7.9):
        rnd, t = random.Random(1), math.tan(math.radians(pitch))
        out = []
        for i in range(14):
            for j in range(9):
                x, y = i * 0.98, j * 1.0
                rx, ry = min(x, w - x), min(y, d - y)
                h = (min(rx, ry) if kind == "hipped"
                     else ry if along == "x" else rx)
                out.append((x, y, 155.1 + h * t + rnd.gauss(0, 0.12)
                            + (1.2 if rnd.random() < 0.02 else 0)))
        return out

    def test_it_recovers_a_roof_it_was_not_told(self):
        for kind, along, pitch in (("gabled", "x", 35), ("hipped", "x", 40),
                                   ("gabled", "y", 25)):
            got = roofshape.fit((0, 0, 13.6, 7.9),
                                self._points(kind, along, pitch), 150.0)
            self.assertEqual((kind, along), (got["kind"], got["ridge_along"]))
            self.assertAlmostEqual(pitch, got["pitch_deg"], delta=2.0)

    def test_a_tree_is_not_a_roof(self):
        rnd = random.Random(2)
        pts = [(rnd.random() * 13, rnd.random() * 8, 150 + rnd.random() * 9)
               for _ in range(90)]
        self.assertIsNone(roofshape.fit((0, 0, 13, 8), pts, 150.0))

    def test_busy_is_not_reported_as_no_coverage(self):
        from twin.providers import uk
        import roof as roofmod
        with mock.patch.object(roofmod, "fetch_surface", return_value=None), \
                mock.patch.object(roofmod, "last_status", 429, create=True):
            got = uk.UKProvider(cache=NoCache()).elevation(52.5, -2.0)
        self.assertFalse(got)
        self.assertIn("busy", got.reason)
        self.assertNotIn("coverage", got.reason)


class TestOneRoofEverywhere(unittest.TestCase):
    """The schedule, the sections and the picture, from one spec."""

    def test_ridge_height_agrees_for_every_shape(self):
        for kind in ("gabled", "hipped"):
            for w, d in ((6.24, 7.46), (9.0, 6.0)):
                for joined in ([], ["right"], ["left"]):
                    b = semi()
                    blk = b.existing()
                    blk.width, blk.depth = w, d
                    blk.roof = {"kind": kind, "pitch_deg": 35.0,
                                "ridge_along": "x", "overhang": 0.3,
                                "joined": joined}
                    solid = design.massing(b)["solids"][0]
                    top = blender.solid_mesh(solid)["top"]
                    self.assertAlmostEqual(b.ridge_m(), top, places=6)
                    peak = max(sheets.roof_z(blk, i * w / 60, j * d / 60)
                               for i in range(61) for j in range(61))
                    self.assertAlmostEqual(top, peak, delta=0.12)

    def test_the_overhang_reaches_the_renderer(self):
        """massing() dropped it, so no picture ever had eaves."""
        solid = design.massing(semi())["solids"][0]
        self.assertEqual(0.3, solid["roof"]["overhang"])
        ys = [v[1] for v in blender.solid_mesh(solid)["verts"]]
        self.assertLess(min(ys), -0.29)

    def test_the_roof_stops_at_the_party_wall(self):
        solid = design.massing(semi())["solids"][0]
        xs = [v[0] for v in blender.solid_mesh(solid)["verts"]]
        self.assertAlmostEqual(6.24, max(xs), places=2)
        self.assertLess(min(xs), -0.1)


class TestWindowsAreInTheWall(unittest.TestCase):
    def setUp(self):
        self.block = {"id": "b", "x": 0.0, "y": 0.0, "width": 8.0,
                      "depth": 12.0, "storey_height": 2.65}
        self.solid = {"ring": [[0, 0], [8, 0], [8, 12], [0, 12]],
                      "eaves_m": 5.3, "id": "b",
                      "roof": {"kind": "gabled", "pitch_deg": 30.0,
                               "ridge_along": "y", "overhang": 0.3}}

    def _op(self, edge, **kw):
        return dict({"block_id": "b", "edge": edge, "kind": "window",
                     "along_m": 2.0, "width": 1.5, "height": 1.2,
                     "sill": 0.9, "level": 0}, **kw)

    def test_glass_is_behind_the_wall_face_on_every_side(self):
        """The normal was inverted: every window hung 90 mm in FRONT of
        the brickwork, on all four walls."""
        for edge in house_mesh.EDGES:
            quad = blender.opening_quads([self.block], [self._op(edge)])[0]
            for x, y, _ in quad["quad"]:
                self.assertTrue(0 < x < 8 and 0 < y < 12, (edge, x, y))

    def test_the_wall_really_has_a_hole_where_the_window_is(self):
        for edge in house_mesh.EDGES:
            _, holes = house_mesh.details(self.solid, self.block,
                                          [self._op(edge)])
            solid = house_mesh.shell(self.solid)
            cut = house_mesh.shell(self.solid, holes)

            def area(m):
                return sum(self._area([m["verts"][i] for i in f])
                           for k, f in m["faces"] if k == "wall")
            self.assertAlmostEqual(1.5 * 1.2, area(solid) - area(cut),
                                   places=6)
            self.assertAlmostEqual(solid["top"], cut["top"])

    @staticmethod
    def _area(p):
        t = [0.0, 0.0, 0.0]
        for a, b in zip(p, p[1:] + p[:1]):
            t[0] += a[1] * b[2] - a[2] * b[1]
            t[1] += a[2] * b[0] - a[0] * b[2]
            t[2] += a[0] * b[1] - a[1] * b[0]
        return math.sqrt(sum(c * c for c in t)) / 2.0

    def test_a_shared_wall_has_no_windows(self):
        b = semi()
        sc = blender.scene(design.massing(b), b)
        self.assertEqual("derived", sc["opening_source"])
        self.assertNotIn("right", {o["edge"] for o in sc["openings"]})
        self.assertTrue(any(o["kind"] == "door" and o["edge"] == "front"
                            for o in sc["openings"]))

    def test_the_picture_owns_up_to_a_guessed_roof(self):
        b = semi()
        self.assertIn("roof type and pitch", blender.assumed_shape(b))
        self.assertNotIn("ceiling heights", blender.assumed_shape(b))
        b.existing().roof["classification"] = "derived"
        self.assertEqual([], blender.assumed_shape(b))
        self.assertNotIn("pitch", blender.CAPTION + blender.CAPTION_TAGGED)

    def test_the_screen_shows_the_same_house_as_the_picture(self):
        b = semi()
        look = blender.screen_look(design.massing(b), b)
        self.assertEqual(["right"], look["joined"])
        own = {m["mat"] for m in look["meshes"] if m["own"]}
        self.assertLessEqual({"wall", "roof", "glass", "frame", "door",
                              "gutter"}, own)
        self.assertTrue(any(not m["own"] for m in look["meshes"]))
        for m in look["meshes"]:
            self.assertLess(max(m["tris"]), len(m["verts"]) / 3)
        for c in look["colours"].values():
            self.assertTrue(all(0 <= v <= 1 for v in c))

    def test_recorded_openings_beat_invented_ones(self):
        b = semi()
        b.openings = [self._op("front", block_id="existing", along_m=1.0)]
        sc = blender.scene(design.massing(b), b)
        self.assertEqual("model", sc["opening_source"])
        self.assertEqual(1, len(sc["openings"]))

    def test_no_door_part_sits_in_the_same_plane_twice(self):
        """Overlapping coplanar faces came out as black squares."""
        parts, _ = house_mesh.details(self.solid, self.block, [
            self._op("front", kind="door", width=0.95, height=2.08, sill=0)])
        m = next(p for p in parts if p["mat"] == "door")
        front = []
        for f in m["faces"]:
            q = [m["verts"][i] for i in f]
            if len({round(v[1], 4) for v in q}) == 1:
                front.append((q[0][1], min(v[0] for v in q),
                              max(v[0] for v in q), min(v[2] for v in q),
                              max(v[2] for v in q)))
        for i, a in enumerate(front):
            for b in front[i + 1:]:
                if abs(a[0] - b[0]) < 1e-4:
                    over = (min(a[2], b[2]) - max(a[1], b[1]) > 1e-3
                            and min(a[4], b[4]) - max(a[3], b[3]) > 1e-3)
                    self.assertFalse(over, (a, b))


class TestTheSetting(unittest.TestCase):
    def test_the_road_and_neighbours_are_the_mapped_ones(self):
        b = semi()
        f = geodesy.LocalFrame(LAT, LON)
        road = {"name": "A Street", "kind": "residential", "line": [
            list(f.to_lonlat(-60, -14)), list(f.to_lonlat(80, -14))]}
        b.setting = setting.from_map(b, [road], [
            feature(60, 0, 70, 8), feature(-14, 0, -5, 8)])
        near = house_mesh.corners(b.setting["neighbours"][0])
        self.assertLess(near[2], 0)                       # nearest is first
        g = setting.garden((0, 0, 6.24, 7.46), ["right"], b.setting)
        ys = [p[1] for p in g["roads"][0]["carriageway"]]
        self.assertAlmostEqual(-14.2, sum(ys) / 4, delta=0.3)
        self.assertTrue(g["free_left"])

    def test_a_house_with_no_map_round_it_still_renders(self):
        s = blender.specification(design.massing(semi()), out_path="x",
                                  bld=semi())
        self.assertTrue(s["setting"]["roads"])
        self.assertEqual(1, len(s["scene"]["context"]))    # the other half

    def test_the_default_view_shows_the_lit_front(self):
        for faces in (90.0, 180.0, 270.0):
            b = semi(front_bearing=faces)
            s = blender.specification(design.massing(b), out_path="x", bld=b)
            a = math.radians(s["sun_az"])
            # the front looks along -y, so a lit front has the sun at -y
            self.assertLess(math.cos(a), -0.2, faces)
            self.assertGreater(s["sun_alt"], 19.0)

    def test_the_orbit_camera_stands_where_the_viewer_does(self):
        c = setting.orbit_camera([0, 0, 8, 12], 0.7, 0.5, 20.0)
        self.assertAlmostEqual(4 + math.sin(0.7) * math.cos(0.5) * 20,
                               c["pos"][0])
        self.assertAlmostEqual(6 - math.cos(0.7) * math.cos(0.5) * 20,
                               c["pos"][1])

    def test_the_viewer_sun_is_given_the_bearing(self):
        here = os.path.join(os.path.dirname(__file__), "web")
        with open(os.path.join(here, "twin.js")) as fh:
            self.assertIn("setSun(a.lat, a.lon, d, a.bearing_deg)", fh.read())
        with open(os.path.join(here, "render3d.js")) as fh:
            self.assertIn("az - bearingDeg * rad", fh.read())


class TestTheOutlineCheck(unittest.TestCase):
    """A realistic picture is mostly leaves and brick. The check has to
    see the house through them, and still notice when it has moved."""

    def _picture(self, dx=0, dy=0, ridge=0, busy=False):
        import io
        import numpy as np
        from PIL import Image, ImageDraw
        im = Image.new("L", (900, 600), 150)
        dr = ImageDraw.Draw(im)
        dr.rectangle((0, 470, 900, 600), fill=70)
        dr.rectangle((250 + dx, 250 + dy, 650 + dx, 470 + dy), fill=105)
        dr.polygon([(230 + dx, 250 + dy), (450 + dx, 110 + dy - ridge),
                    (670 + dx, 250 + dy)], fill=60)
        a = np.asarray(im, float)
        if busy:
            rng = np.random.default_rng(5)
            a = a + rng.normal(0, 14, a.shape)
            y, x = np.mgrid[0:600, 0:900]
            leaf = (y > 440) | (x < 170) | (x > 740)     # hedges and trees
            a[leaf] = rng.uniform(0, 255, int(leaf.sum()))
            wall = (y > 250 + dy) & (y < 440) & (x > 250 + dx) & (x < 650 + dx)
            a[wall & ((y % 8 == 0) | (x % 23 == 0))] += 45     # joints
        buf = io.BytesIO()
        Image.fromarray(np.clip(a, 0, 255).astype("uint8")).save(buf, "PNG")
        return buf.getvalue()

    def test_leaves_and_brick_do_not_hide_a_faithful_house(self):
        from twin import fidelity
        rep = fidelity.edge_recall(self._picture(), self._picture(busy=True))
        self.assertTrue(rep["passed"], rep)

    def test_and_do_not_excuse_one_that_moved(self):
        from twin import fidelity
        for kw in ({"dx": 18}, {"dy": 18}, {"ridge": 45}, {"dx": -40}):
            rep = fidelity.edge_recall(self._picture(),
                                       self._picture(busy=True, **kw))
            self.assertFalse(rep["passed"], (kw, rep))


class TestTheRenderJob(unittest.TestCase):
    def setUp(self):
        from twin import api, commands
        self.api = api
        self.pj = commands.Project(semi())
        api._projects[self.pj.id] = self.pj
        self.http = api.app.test_client()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        here = mock.patch.object(api, "_render_dir", return_value=tmp.name)
        here.start()
        self.addCleanup(here.stop)
        self.url = f"/api/project/{self.pj.id}/render"
        self.addCleanup(api._projects.pop, self.pj.id, None)
        self.addCleanup(api._renders.pop, self.pj.id, None)

    def _wait(self):
        import time
        for _ in range(200):
            got = self.http.get(self.url).get_json()
            if got["state"] != "running":
                return got
            time.sleep(0.01)
        self.fail("the job never finished")

    def _fake(self, massing, *, out_path, bld, **kw):
        self.kw = kw
        with open(out_path, "wb") as fh:
            fh.write(b"PNG")
        return {"path": out_path, "caption": "c", "assumed": ["x"]}

    def test_press_wait_collect(self):
        with mock.patch.object(blender, "usable", return_value=(True, "")), \
                mock.patch.object(blender, "render", self._fake):
            self.assertEqual("running",
                             self.http.post(self.url, json={}).get_json()["state"])
            got = self._wait()
        self.assertEqual("done", got["state"])
        self.assertNotIn("path", got["report"])
        self.assertNotIn("yaw", self.kw)                 # street view
        with self.http.get(got["image"]) as r:
            self.assertEqual(b"PNG", r.data)

    def test_the_screen_view_uses_the_screen_camera_and_sun(self):
        with mock.patch.object(blender, "usable", return_value=(True, "")), \
                mock.patch.object(blender, "render", self._fake):
            self.http.post(self.url, json={"view": "screen", "yaw": 0.7,
                                           "pitch": 0.5, "dist": 25,
                                           "hour": 12})
            self._wait()
        self.assertEqual((0.7, 0.5, 25.0), (self.kw["yaw"], self.kw["pitch"],
                                            self.kw["dist"]))
        self.assertAlmostEqual(61, self.kw["sun_alt"], delta=2)

    def test_one_at_a_time_and_a_failure_frees_the_next(self):
        def boom(*a, **k):
            raise blender.NotAvailable("Blender failed to render: x")
        with mock.patch.object(blender, "usable", return_value=(True, "")), \
                mock.patch.object(blender, "render", boom):
            self.api._render_lock.acquire()
            try:
                got = self.http.post(self.url, json={}).get_json()
                self.assertTrue(got["busy"])
            finally:
                self.api._render_lock.release()
            for _ in range(2):
                self.http.post(self.url, json={})
                got = self._wait()
                self.assertEqual("failed", got["state"])
                self.assertIn("failed to render", got["reason"])

    def test_bad_requests_and_a_missing_blender_are_explained(self):
        for bad in ({"quality": "4k"}, {"hour": 0},
                    {"view": "screen", "yaw": 0, "pitch": 9, "dist": 20}):
            self.assertEqual(400, self.http.post(self.url, json=bad).status_code)
        with mock.patch.object(blender, "usable",
                               return_value=(False, "Blender is not on PATH")):
            got = self.http.post(self.url, json={}).get_json()
        self.assertFalse(got["available"])
        self.assertIn("Blender", got["reason"])


class TestAddressInTheApp(unittest.TestCase):
    def setUp(self):
        from twin import api
        self.api = api
        api._houses.clear()
        self.http = api.app.test_client()

    def test_a_typed_house_opens_as_that_house(self):
        found = sourced({"feature": feature(0, 0, 6.8, 7.94), "lat": LAT,
                         "lon": LON, "survey": SURVEY, "homes": 2,
                         "attached": [], "notes": [], "neighbours": []})
        none = Missing("off", asked=("test",))
        reg = mock.Mock()
        for m in ("elevation", "roads", "buildings", "surface"):
            getattr(reg, m).return_value = none
        with mock.patch.object(self.api, "_registry", reg), \
                mock.patch.object(self.api.address_mod, "find",
                                  return_value=found) as find:
            hit = self.http.get("/api/search?q=9+High+St+AB1+2CD").get_json()
            self.assertEqual("house", hit["value"][0]["type"])
            got = self.http.post("/api/project", json={
                "postcode": hit["value"][0]["postcode"],
                "number": hit["value"][0]["number"]}).get_json()
        self.assertEqual(1, find.call_count)            # looked up once
        blk = got["building"]["blocks"][0]
        self.assertEqual(2, blk["storeys"])
        self.assertAlmostEqual(7.46, blk["depth"], places=2)

    def test_an_unknown_door_still_shows_the_street(self):
        reg = mock.Mock()
        reg.geocode.return_value = sourced([{"label": "AB1 2CD", "lat": LAT,
                                             "lon": LON, "accuracy_m": 100}])
        with mock.patch.object(self.api, "_registry", reg), \
                mock.patch.object(self.api.address_mod, "find",
                                  return_value=Missing("no certificate",
                                                       asked=("t",))):
            got = self.http.get("/api/search?q=9+High+St+AB1+2CD").get_json()
        self.assertTrue(got["available"])
        self.assertEqual("no certificate", got["house"]["reason"])


if __name__ == "__main__":
    unittest.main()

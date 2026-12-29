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

from twin import (address, blender, design, frontage, geodesy, groundshape,
                  house_mesh, model,
                  roofshape, setting, sheets, uprn)
from twin.provenance import CLASS_VERIFIED, Missing, Provenance, Sourced
from twin.providers import epc

LAT, LON = 52.5, -2.0


OS_PAIRS = [
    (50.2975049, -3.8481684, 268464.62, 45808.26),
    (51.4938592, -0.2014372, 524954.0, 178746.0),
    (52.45034, 1.5811638, 643436.0, 289627.0),
    (53.7522833, -1.3897591, 440336.86, 428605.95),
    (55.9058844, -3.5653207, 302237.0, 669194.0),
    (57.4713561, -4.1689917, 270017.0, 844422.0),
]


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

    def test_a_postcode_that_does_not_exist_is_said_plainly(self):
        """It answered "HTTPError: 400 Client Error" and a web address."""
        import requests
        no = requests.HTTPError("400 Client Error",
                                response=mock.Mock(status_code=400))
        reg = epc.EPCRegister(cache=NoCache())
        with mock.patch.dict(os.environ, {epc.KEY_ENV: "k"}), \
                mock.patch.object(reg, "_get", side_effect=no):
            got = reg.survey("ZZ1 1ZZ", "9")
        self.assertIn("ZZ1 1ZZ is not a postcode", got.reason)
        self.assertNotIn("HTTPError", got.reason + got.detail)

    def test_no_key_says_what_to_do_instead(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            got = epc.EPCRegister(cache=NoCache()).survey("AB1 2CD", "9")
        self.assertFalse(got)
        self.assertIn("tap the house", got.detail)


class TestAskingTheMapServer(unittest.TestCase):
    """Three questions in a row to one slow volunteer server made a new
    address take over a minute."""

    def _provider(self, wait):
        import time
        from twin.providers import overpass
        calls = []
        ring = [{"lat": LAT + a, "lon": LON + b} for a, b in
                ((0, 0), (0, 1e-4), (1e-4, 1e-4), (1e-4, 0), (0, 0))]

        def post(url, data=None, **_):
            calls.append((url, data["data"]))
            delay = wait(len(calls))
            if delay is None:
                raise OSError("reset")
            time.sleep(delay)
            return mock.Mock(raise_for_status=lambda: None, json=lambda: {
                "elements": [
                    {"type": "way", "id": 1, "tags": {"building": "yes"},
                     "geometry": ring},
                    {"type": "way", "id": 2, "geometry": ring[:2],
                     "tags": {"highway": "residential", "name": "A St"}}]})
        self.enterContext(mock.patch.object(overpass, "HEDGE_S", 0.05))
        self.enterContext(mock.patch.object(overpass, "MIN_INTERVAL", 0))
        cache = NoCache()
        cache.throttle = lambda *a: None
        return overpass.OverpassProvider(
            cache=cache, session=mock.Mock(post=post)), calls

    def test_one_question_gets_the_houses_and_the_street(self):
        p, calls = self._provider(lambda n: 0)
        got = p.street(LAT, LON)
        self.assertEqual(1, len(calls))
        self.assertEqual(["way/1"], [x["id"] for x in got.value["features"]])
        self.assertEqual(["A St"], [r["name"] for r in got.value["roads"]])

    def test_the_whole_street_asks_the_same_question(self):
        p, calls = self._provider(lambda n: 0)
        p.street(LAT + 0.0002, LON + 0.0002)
        p.street(LAT + 0.0009, LON - 0.0009)
        self.assertEqual(calls[0][1], calls[1][1])      # so it is cached

    def test_a_slow_server_does_not_hold_everything_up(self):
        import time
        p, calls = self._provider(lambda n: 3 if n == 1 else 0)
        t = time.monotonic()
        self.assertTrue(p.street(LAT, LON))
        self.assertLess(time.monotonic() - t, 1.0)
        self.assertEqual(2, len({u for u, _ in calls}))

    def test_a_dropped_connection_moves_on_at_once(self):
        p, calls = self._provider(lambda n: None if n == 1 else 0)
        self.assertTrue(p.street(LAT, LON))
        self.assertEqual(2, len(calls))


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
        reg.street.return_value = sourced(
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

    def _size(self, m2):
        return {"floors": [dict(SURVEY["floors"][0], area_m2=m2)]}

    def test_the_survey_says_when_homes_are_not_equal(self):
        points = {101: (2.0, 4.0), 102: (5.0, 4.0)}
        r = self._find(points, **self._size(21.7))
        self.assertEqual((0.0, 3.5), self._width(r))

    def test_points_a_few_metres_out_do_not_move_the_party_wall(self):
        """Both numbers sat in one half, so a home surveyed at 51 m2 a floor
        came out at 100 and the one next door at 36."""
        for me, want in ((101, (0.0, 6.8)), (102, (6.8, 13.6))):
            r = self._find({101: (0.4, 4.0), 102: (5.0, 4.0)}, uprn=me)
            self.assertEqual(want, self._width(r))
            self.assertEqual([], r.value["notes"][1:])

    def test_a_point_just_outside_its_own_house_still_counts(self):
        """Searching for the other half of that pair gave both houses."""
        r = self._find({101: (3.4, 4.0), 102: (14.6, 4.0)})
        self.assertEqual((0.0, 6.8), self._width(r))
        self.assertEqual(2, r.value["homes"])

    def test_but_not_one_that_belongs_to_the_building_next_door(self):
        reg = mock.Mock()
        reg.street.return_value = sourced({"features": [
            feature(0, 0, 6.8, 7.94), feature(8, 0, 14.8, 7.94, "way/2")]})
        register = mock.Mock()
        register.survey.return_value = sourced(SURVEY)
        r = address.find("AB1 2CD", "9", reg, register,
                         FakeIndex({101: (3.4, 4.0), 102: (8.5, 4.0)}))
        self.assertEqual(1, r.value["homes"])

    def test_an_outline_of_one_home_is_left_whole(self):
        """Next door's point strayed into an outline that is already the
        right size for the home that was asked for."""
        r = self._find({101: (3.0, 4.0), 102: (6.5, 4.0)}, (0, 0, 6.8, 7.94))
        self.assertEqual((0.0, 6.8), self._width(r))
        self.assertEqual(1, r.value["homes"])

    def test_two_numbers_on_one_spot_are_one_house(self):
        r = self._find({101: (3.4, 4.0), 102: (10.2, 4.0),
                        103: (10.2, 4.0), 104: (3.4, 4.0)})
        self.assertEqual((0.0, 6.8), self._width(r))
        self.assertEqual(2, r.value["homes"])

    def test_a_home_with_an_extension_is_judged_on_its_total(self):
        self.assertEqual(44.0, address.surveyed_m2(
            dict(SURVEY, extensions=1, floor_area_m2=88.0)))
        self.assertEqual(40.18, address.surveyed_m2(SURVEY))
        self.assertIsNone(address.surveyed_m2({}))

    def test_an_outline_that_cannot_be_this_home_is_pointed_out(self):
        r = self._find({101: (3.4, 4.0)}, (0, 0, 13.6, 20.0))
        self.assertIn("Check the size", " ".join(r.value["notes"]))
        r = self._find({101: (3.4, 4.0)}, (0, 0, 6.8, 7.94))
        self.assertEqual([], r.value["notes"])

    def test_a_detached_house_is_never_cut(self):
        r = self._find({101: (3.4, 4.0), 102: (10.2, 4.0)},
                       built_form="detached")
        self.assertEqual((0.0, 13.6), self._width(r))

    def test_a_block_of_flats_is_refused(self):
        r = self._find({100 + i: (0.5 + i * 0.6, 4.0) for i in range(1, 20)})
        self.assertFalse(r)
        self.assertIn("19 homes", r.reason)

    def test_the_registers_address_line_is_not_in_the_survey(self):
        r = self._find({101: (3.4, 4.0)}, address="9, HIGH STREET")
        self.assertEqual("9, HIGH STREET", r.value["line"])
        self.assertNotIn("address", r.value["survey"])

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

    def test_a_near_miss_is_settled_by_the_map(self):
        """A step in the front wall adds a metre of wall and nothing else.
        The floor and party wall still agree with the outline of the roof."""
        fl = [dict(SURVEY["floors"][0], exposed_wall_m=19.5)]
        s = dict(SURVEY, floors=fl)
        self.assertIsNone(model.surveyed_rectangle(s))
        w, d = model.surveyed_rectangle(s, (6.54, 8.06))
        self.assertAlmostEqual(5.84 + 0.29 + model.PARTY_HALF_M, w, places=2)
        self.assertAlmostEqual(6.88 + 0.58, d, places=2)
        self.assertIsNone(model.surveyed_rectangle(s, (6.54, 9.5)))
        b = semi(survey=s)
        self.assertAlmostEqual(6.24, b.existing().width, places=1)
        self.assertTrue(b.walls_from_survey())
        self.assertIn("does not show", " ".join(b.notes))
        self.assertNotIn("does not show", " ".join(semi().notes))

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
            bld = semi(front_bearing=got, attached=[])
            self.assertAlmostEqual(bearing, (bld.bearing_deg + 180) % 360,
                                   delta=1)

    def test_a_shared_wall_is_never_the_front(self):
        """Number 5 opened with its front door in the party wall, because
        the side road was the nearer one."""
        for fb in (90.0, 60.0, 120.0, None):
            b = semi(front_bearing=fb)            # next door is to the east
            self.assertEqual(1, len(b.party_edges))
            self.assertNotIn("front", b.party_edges, fb)

    def test_the_street_you_typed_beats_the_nearer_one(self):
        f = geodesy.LocalFrame(LAT, LON)

        def road(name, a, b):
            return {"name": name, "line": [list(f.to_lonlat(*a)),
                                           list(f.to_lonlat(*b))]}
        roads = [road("Side Road", (12, -50), (12, 60)),
                 road("High Street", (-50, -20), (60, -20))]
        house = feature(0, 0, 6.8, 7.94)
        self.assertAlmostEqual(90, model.street_side(house, roads), delta=1)
        self.assertAlmostEqual(180, model.street_side(
            house, roads, "9 high street"), delta=1)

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
    """The user looked at the real house and it was not the one drawn: the
    roof was assumed gabled and the aircraft had measured it hipped."""

    def _points(self, kind, along, pitch, w=13.6, d=7.9, at=(0, 0),
                mess=False):
        """What the survey sees: roof, garden round it, and rubbish."""
        rnd, t = random.Random(1), math.tan(math.radians(pitch))
        out = []
        for i in range(-3, 18):
            for j in range(-3, 12):
                x, y = i * 0.98 + 0.3, j * 1.0 + 0.2
                rx, ry = min(x, w - x), min(y, d - y)
                h = (min(rx, ry) if kind == "hipped"
                     else ry if along == "x" else rx)
                z = 155.0 + h * t if min(rx, ry) > 0 else 150.0
                if mess and rnd.random() < 0.08:
                    z += rnd.choice((1.2, 2.5, -4.0))   # stack, tree, gap
                out.append((x + at[0], y + at[1], z + rnd.gauss(0, 0.12)))
        return out

    def test_it_recovers_a_roof_it_was_not_told(self):
        for kind, along, pitch in (("gabled", "x", 35), ("hipped", "x", 40),
                                   ("gabled", "y", 25)):
            got = roofshape.fit((0, 0, 13.6, 7.9),
                                self._points(kind, along, pitch), 150.0)
            self.assertEqual((kind, along), (got["kind"], got["ridge_along"]))
            self.assertAlmostEqual(pitch, got["pitch_deg"], delta=2.0)

    def test_the_map_and_the_aircraft_need_not_agree(self):
        """Real outlines are a metre or two out and real roofs have
        chimneys; the first version refused all six houses it was tried
        on because the test roofs had neither."""
        for kind in ("gabled", "hipped"):
            got = roofshape.fit(
                (0, 0, 13.6, 7.9),
                self._points(kind, "x", 36, at=(1.5, -1.0), mess=True), 150.0)
            self.assertEqual(kind, got["kind"])
            self.assertAlmostEqual(36, got["pitch_deg"], delta=3.0)
            self.assertAlmostEqual(1.5, got["moved"][0], delta=0.6)

    def test_a_tree_is_not_a_roof(self):
        rnd = random.Random(2)
        pts = [(rnd.random() * 13, rnd.random() * 8, 150 + rnd.random() * 9)
               for _ in range(90)]
        self.assertIsNone(roofshape.fit((0, 0, 13, 8), pts, 150.0))

    def test_the_ridge_is_drawn_where_it_was_measured(self):
        import osgb
        b = semi()
        pts = self._points("hipped", "x", 34, w=13.6, d=7.94)
        x0 = min(p[0] for p in b.traced_ring)
        y0 = min(p[1] for p in b.traced_ring)

        def grid(points):
            out = []
            for x, y, z in points:
                lon, lat = b.to_lonlat(x + x0, y + y0)
                out.append((*osgb.latlon_to_easting_northing(lat, lon), z))
            return out
        got = roofshape.apply(b, sourced({
            "dsm": grid(pts), "dtm": grid([(x, y, 150.0) for x, y, _ in pts])}))
        roof = b.existing().roof
        self.assertEqual(("hipped", ["right"]), (roof["kind"], roof["joined"]))
        self.assertEqual("derived", roof["classification"])
        self.assertAlmostEqual(got["ridge_m"], b.ridge_m(), delta=0.15)

    def test_busy_is_not_reported_as_no_coverage(self):
        from twin.providers import uk
        import roof as roofmod
        with mock.patch.object(uk.UKProvider, "_open_copy",
                               return_value=(None, None)), \
                mock.patch.object(roofmod, "fetch_surface",
                                  return_value=None), \
                mock.patch.object(roofmod, "last_status", 429, create=True):
            got = uk.UKProvider(cache=NoCache()).elevation(52.5, -2.0)
        self.assertFalse(got)
        self.assertIn("busy", got.reason)
        self.assertNotIn("coverage", got.reason)


class TestTheOpenHeightFiles(unittest.TestCase):
    """A height file is read in pieces, so check the pieces add up."""

    def _file(self, predictor, z):
        """A small tiled GeoTIFF, the way the published ones are made."""
        import struct
        import zlib

        import numpy as np
        tiles = []
        for r in (0, 16):
            for c in (0, 16):
                t = z[r:r + 16, c:c + 16]
                if predictor == 3:
                    b = np.frombuffer(t.astype(">f4").tobytes(), "u1")
                    b = b.reshape(16, 16, 4).transpose(0, 2, 1).reshape(16, 64)
                    d = b.copy()
                    d[:, 1:] = b[:, 1:] - b[:, :-1]
                    tiles.append(zlib.compress(d.tobytes()))
                else:
                    tiles.append(zlib.compress(t.astype("<f4").tobytes()))
        tags = [(256, 3, [32]), (257, 3, [32]), (258, 3, [32]), (259, 3, [8]),
                (277, 3, [1]), (317, 3, [predictor]), (322, 3, [16]),
                (323, 3, [16]), (324, 4, None),
                (325, 4, [len(t) for t in tiles]), (339, 3, [3]),
                (33550, 12, [1.0, 1.0, 0.0]),
                (33922, 12, [0, 0, 0, 395000.0, 290000.0, 0])]
        fmt = {3: "H", 4: "I", 12: "d"}
        extra_at = 8 + 2 + 12 * len(tags) + 4
        size = sum(struct.calcsize(fmt[k]) * len(v or tiles)
                   for _, k, v in tags)
        data_at, offs = extra_at + size, []
        for t in tiles:
            offs.append(data_at + sum(map(len, tiles[:len(offs)])))
        body, extra = b"", b""
        for tag, kind, v in tags:
            v = v or offs
            raw = struct.pack(f"<{len(v)}{fmt[kind]}", *v)
            if len(raw) <= 4:
                slot = raw.ljust(4, b"\0")
            else:
                slot = struct.pack("<I", extra_at + len(extra))
                extra += raw
            body += struct.pack("<HHI", tag, kind, len(v)) + slot
        return (b"II*\0" + struct.pack("<IH", 8, len(tags)) + body
                + bytes(4) + extra.ljust(size, b"\0") + b"".join(tiles))

    def test_every_height_lands_on_its_own_square_metre(self):
        import numpy as np

        from twin.providers import openheights as oh
        z = (np.arange(32 * 32).reshape(32, 32) / 7.0 + 100).astype("f4")
        for predictor in (1, 3):
            raw = self._file(predictor, z)
            cog = oh.Cog(lambda at, size, raw=raw: raw[at:at + size])
            got = cog.points(395010, 289980, 395020, 289990)
            self.assertEqual(100, len(got))
            for e, n, v in got:                  # across all four tiles
                self.assertAlmostEqual(
                    float(z[int(290000 - n), int(e - 395000)]), v, places=4)

    def test_sheet_names(self):
        from twin.providers import openheights as oh
        self.assertEqual("SO98ne", oh.square(396471, 289881))
        self.assertEqual("TQ38sw", oh.square(530000, 180000))
        self.assertEqual("NZ26sw", oh.square(424500, 564500))

    def test_no_file_is_not_a_crash(self):
        from twin.providers import openheights as oh
        gone = mock.Mock(get=lambda *a, **k: mock.Mock(status_code=404))
        with self.assertRaises(oh.NotThere):
            oh.heights("dsm", (396400, 289800, 396500, 289900), gone)


class TestCoordinates(unittest.TestCase):
    def test_we_agree_with_ordnance_survey(self):
        """The conversion was 1.7 m out here, so roofs were read beside
        the roof. Pairs published by OS in Open UPRN."""
        import osgb
        for lat, lon, e, n in OS_PAIRS:
            got = osgb.latlon_to_easting_northing(lat, lon)
            self.assertLess(math.hypot(got[0] - e, got[1] - n), 0.5)
            back = osgb.easting_northing_to_latlon(*got)
            self.assertAlmostEqual(lat, back[0], places=7)
            self.assertAlmostEqual(lon, back[1], places=7)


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
        # and to level ground, until somebody has surveyed it
        self.assertEqual(["level ground"], blender.assumed_shape(b))
        b.terrain = {"x0": 0, "y0": 0, "step": 1, "z": [[0, 0], [0, 0]]}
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


class TestMakingItMatch(unittest.TestCase):
    """The owner can see the house and we cannot."""

    def _set(self, **kw):
        from twin import commands
        pj = commands.Project(semi())
        pj.apply(commands.make("set_look", **kw))
        return pj

    def test_what_they_say_is_what_is_drawn(self):
        b = self._set(wall_material="render", roof_kind="hipped",
                      pitch_deg=40, door_side="right", chimney="no",
                      door_colour="white", roof_material="slate").current()
        self.assertEqual(("hipped", 40, ["right"]), (
            b.existing().roof["kind"], b.existing().roof["pitch_deg"],
            b.existing().roof["joined"]))
        pal = blender.palette(b)
        self.assertFalse(pal["wall_is_masonry"])
        self.assertEqual([], pal["assumed"])
        self.assertGreater(min(pal["door_rgb"]), 0.7)
        sc = blender.scene(design.massing(b), b)
        self.assertNotIn("pot", {p["mat"] for h in sc["blocks"]
                                 for p in h["parts"]})
        door = next(o for o in sc["openings"] if o["kind"] == "door")
        xs = [q[0] for q in door["quad"]]
        self.assertGreater(sum(xs) / 4, b.existing().width / 2)

    def test_it_stops_being_called_a_guess(self):
        self.assertIn("roof type and pitch", blender.assumed_shape(semi()))
        self.assertEqual(["level ground"], blender.assumed_shape(
            self._set(roof_kind="hipped").current()))

    def test_a_roof_set_over_http_is_the_roof_that_was_asked_for(self):
        from twin import api, commands
        pj = commands.Project(semi())
        api._projects[pj.id] = pj
        self.addCleanup(api._projects.pop, pj.id, None)
        got = api.app.test_client().post(
            f"/api/project/{pj.id}/command",
            json={"kind": "set_roof", "block_id": "existing",
                  "roof_kind": "hipped", "pitch_deg": 35}).get_json()
        self.assertEqual("hipped", got["building"]["blocks"][0]["roof"]["kind"])

    def test_it_can_be_undone(self):
        pj = self._set(wall_material="render")
        pj.undo()
        self.assertNotIn("wall_material", pj.current().materials)

    def _mats(self, **kw):
        b = self._set(**kw).current()
        sc = blender.scene(design.massing(b), b)
        near = blender.context(design.massing(b), b, sc)[0]
        return tuple({m: [v for p in h["parts"] if p["mat"] == m
                          for v in p["verts"]]
                      for m in {p["mat"] for p in h["parts"]}}
                     for h in (sc["blocks"][0], near))

    def test_two_chimneys_is_one_each_and_neither_on_the_line(self):
        ours, theirs = self._mats(chimney="ends", roof_kind="hipped")
        line = semi().existing().width
        self.assertLess(max(v[0] for v in ours["pot"]), line - 0.2)
        self.assertGreater(min(v[0] for v in theirs["pot"]), line + 0.2)
        shared, none = self._mats(chimney="yes", roof_kind="hipped")
        xs = [v[0] for v in shared["pot"]]
        self.assertAlmostEqual(line, (min(xs) + max(xs)) / 2, places=2)
        self.assertNotIn("pot", none)

    def test_what_is_done_to_our_front_is_not_done_to_next_doors(self):
        ours, theirs = self._mats(porch="surround", curtains="nets",
                                  chimney="ends", chimney_brick="weathered")
        for mat in ("white", "net", "sooty"):
            self.assertIn(mat, ours)
            self.assertNotIn(mat, theirs)

    def test_the_drainpipe_is_on_our_own_corner(self):
        ours, _ = self._mats(roof_kind="hipped")
        line = semi().existing().width
        low = [v for v in ours["gutter"] if v[2] < 1.0]
        self.assertTrue(low)
        self.assertLess(max(v[0] for v in low), line - 1.0)

    def test_nonsense_is_refused_with_the_choices(self):
        from twin import commands
        for bad in ({}, {"wall_material": "cheese"}, {"windows": "9"},
                    {"side_steps": "99"}):
            with self.assertRaises(commands.CommandError):
                self._set(**bad)


def on_a_hill(fall=0.15, across=0.10):
    """Ground that drops towards the street and away to the left."""
    from twin.providers import uk  # noqa: F401  (puts osgb on the path)
    import osgb
    b = semi()
    f = geodesy.LocalFrame(LAT, LON)
    b.setting = setting.from_map(b, [
        {"name": "A Street", "kind": "residential", "line": [
            list(f.to_lonlat(-60, -14)), list(f.to_lonlat(80, -14))]}],
        [feature(-22, 0, -14, 8)])
    pts = []
    for i in range(-60, 61):
        for j in range(-60, 61):
            lon, lat = b.to_lonlat(i, j)
            e, n = osgb.latlon_to_easting_northing(lat, lon)
            pts.append((e, n))
    e0, n0 = min(p[0] for p in pts) + 12, min(p[1] for p in pts) + 12
    dtm = []
    for i in range(98):
        for j in range(98):
            e, n = round(e0) + i + 0.5, round(n0) + j + 0.5
            la, lo = osgb.easting_northing_to_latlon(e, n)[:2]
            x, y = b.from_lonlat(lo, la)
            dtm.append((e, n, 150.0 + fall * y + across * x))
    assert groundshape.apply(b, sourced({"dsm": dtm, "dtm": dtm})) is not None
    return b


class TestTheGround(unittest.TestCase):
    """"The drive is on a slope," said the user, looking at a picture of
    their house standing on a bowling green."""

    def test_the_slope_is_measured_and_said(self):
        b = on_a_hill()
        w = b.existing().width
        self.assertAlmostEqual(0, groundshape.at(b.terrain, w / 2, -0.7),
                               delta=0.03)
        self.assertAlmostEqual(-1.2, groundshape.at(b.terrain, w / 2, -8.7),
                               delta=0.05)
        got = groundshape.slope_to_street(b)
        self.assertAlmostEqual(1 / 0.15, got["one_in"], delta=0.8)
        self.assertTrue(any("ground falls" in n and "1 in" in n
                            for n in b.notes), b.notes)

    def test_level_ground_is_not_called_a_slope(self):
        b = on_a_hill(fall=0.005, across=0.0)
        self.assertFalse([n for n in b.notes if "ground falls" in n])

    def test_the_house_stands_on_it_and_is_not_buried_by_it(self):
        b = on_a_hill()
        s = blender.specification(design.massing(b), out_path="x", bld=b)
        g = s["setting"]["ground"]
        blk = b.existing()
        for x in (0.3, blk.width / 2, blk.width - 0.3):
            for y in (-0.6, blk.depth + 0.6):        # behind, it is uphill
                self.assertLessEqual(groundshape.at(g, x, y), 0.0)
        # four metres out the ground is the survey's again
        self.assertAlmostEqual(groundshape.at(b.terrain, 3, blk.depth + 5),
                               groundshape.at(g, 3, blk.depth + 5), places=2)
        # brickwork carries on down past the ground on the low side
        low = min(v[2] for p in s["scene"]["blocks"][0]["parts"]
                  if p["mat"] == "wall" for v in p["verts"])
        self.assertLess(low, groundshape.at(g, -0.1, -0.1))
        # the camera is a person on the street, not one floating above it
        cx, cy, cz = s["camera"]["pos"]
        self.assertAlmostEqual(1.65, cz - groundshape.at(g, cx, cy),
                               delta=0.02)

    def test_next_door_is_at_its_own_level(self):
        b = on_a_hill()
        s = blender.specification(design.massing(b), out_path="x", bld=b)
        other = min(s["scene"]["context"],
                    key=lambda h: min(p[0] for p in h["ring"]))
        self.assertLess(other["floor"], -0.8)

    def test_steps_reach_the_ground(self):
        g = {"x0": -10, "y0": -10, "step": 1.0,
             "z": [[-0.9] * 21 for _ in range(21)]}
        steps = groundshape.door_steps(1.0, 0.0, g)
        self.assertGreaterEqual(len(steps), 4)
        self.assertLess(steps[-1][5] + 0.9, 0.2)      # last riser is a step
        for a, c in zip(steps, steps[1:]):
            self.assertLessEqual(a[5] - c[5], 0.2)    # none is a climb
        self.assertEqual([], groundshape.door_steps(1.0, 0.0, None))

    def test_the_screen_gets_the_same_ground(self):
        b = on_a_hill()
        look = blender.screen_look(design.massing(b), b)
        self.assertAlmostEqual(
            groundshape.at(b.terrain, 3, -9),
            groundshape.at(look["ground"], 3, -9), delta=0.02)
        self.assertIn("drive", {m["mat"] for m in look["meshes"]})
        flat = semi()
        self.assertIsNone(blender.screen_look(
            design.massing(flat), flat)["ground"])


class TestAPavedFront(unittest.TestCase):
    """Slabs from wall to kerb, with steps down the side of them."""

    def _paved(self, b, **kw):
        b.materials = dict(b.materials or {}, front="slabs", **kw)
        s = blender.specification(design.massing(b), out_path="x", bld=b)
        parts = {}
        for p in s["scene"]["blocks"][0]["parts"]:
            parts.setdefault(p["mat"], []).append(p)
        return s, parts

    def test_grass_never_grows_through_it(self):
        for fall, across in ((0.15, 0.10), (0.15, -0.1), (0.02, 0.0),
                             (-0.12, 0.05)):        # the last: road is higher
            b = on_a_hill(fall, across)
            s, parts = self._paved(b, side_steps="yes")
            g = s["setting"]["ground"]
            under = [(round(z - groundshape.at(g, x, y), 3), (x, y, z))
                     for p in parts["joint"] for x, y, z in p["verts"] + [
                         tuple(sum(p["verts"][i][k] for i in f) / 4
                               for k in range(3)) for f in p["faces"]]]
            self.assertGreater(min(under)[0], -0.001, (fall, across))
            wide = b.existing().width             # next door keeps theirs
            self.assertFalse([q for q in s["setting"]["drive"]
                              if min(x for x, _ in q) < wide])

    def test_it_is_the_number_of_steps_they_counted(self):
        for n in ("4", "8"):
            b = on_a_hill()
            top, rise = -0.03, frontage.RISER
            _, parts = self._paved(b, side_steps=n)
            zs = {round(v[2], 3) for p in parts["slab"] for v in p["verts"]
                  if v[0] < -0.05 and v[1] < -0.5}
            treads = [k for k in range(1, 14)
                      if round(top - rise * k, 3) in zs]
            self.assertEqual(list(range(1, int(n))), treads)

    def test_level_ground_gets_slabs_on_top_of_it_and_no_steps(self):
        b = semi()
        f = geodesy.LocalFrame(LAT, LON)
        b.setting = setting.from_map(b, [
            {"name": "A Street", "kind": "residential", "line": [
                list(f.to_lonlat(-60, -14)), list(f.to_lonlat(80, -14))]}],
            [])
        s, parts = self._paved(b, side_steps="8", planters="yes")
        self.assertIsNone(s["setting"]["ground"])
        self.assertGreaterEqual(
            min(v[2] for p in parts["joint"] for v in p["verts"]), 0.0)
        self.assertNotIn("timber", parts)
        self.assertIn("planter", parts)

    def test_its_sizes_are_still_owned_up_to(self):
        b = on_a_hill()
        self.assertFalse(setting.garden(
            (0, 0, 6, 7), ["right"], b.setting)["slabs"])


class TestNextDoorOnItsOwnOutline(unittest.TestCase):
    """The map sometimes draws each half of a pair by itself. Read alone,
    a semi came out detached, with windows in the party wall."""

    def _find(self, others, homes, **facts):
        reg = mock.Mock()
        reg.street.return_value = sourced(
            {"features": [feature(0, 0, 6.8, 7.94), *others]})
        register = mock.Mock()
        register.survey.return_value = sourced(dict(SURVEY, **facts))
        return address.find("AB1 2CD", "9", reg, register, FakeIndex(
            {101: (3.4, 4.0), **homes}))

    def test_it_is_found_and_not_drawn_twice(self):
        r = self._find([feature(6.8, 0, 13.6, 7.94, "way/3"),
                        feature(20, 0, 27, 8, "way/4")],
                       {102: (10.2, 4.0), 103: (23.0, 4.0)})
        self.assertEqual(1, len(r.value["attached"]))
        self.assertEqual(["way/3"], r.value["touching"])
        self.assertEqual(["way/4"], [f["id"] for f in r.value["neighbours"]])
        b = model.from_footprint(r.value["feature"], survey=SURVEY,
                                 front_bearing=180.0,
                                 attached=r.value["attached"])
        self.assertEqual(["right"], b.party_edges)

    def test_a_garage_against_the_wall_is_not_next_door(self):
        r = self._find([feature(6.8, 0, 9.6, 5.5, "way/3")], {})
        self.assertEqual([], r.value["attached"])

    def test_touching_at_a_corner_is_not_a_shared_wall(self):
        r = self._find([feature(6.8, 7, 13.6, 15, "way/3")],
                       {102: (10.2, 11.0)})
        self.assertEqual([], r.value["attached"])

    def test_a_detached_house_has_nobody_attached(self):
        r = self._find([feature(6.8, 0, 13.6, 7.94, "way/3")],
                       {102: (10.2, 4.0)}, built_form="detached")
        self.assertEqual([], r.value["attached"])


def heights(b, top):
    """A 1 m height survey of top(x, y), in the grid it really comes in."""
    from twin.providers import uk  # noqa: F401  (puts osgb on the path)
    import osgb
    lat, lon = b.to_lonlat(3.0, 4.0)[::-1]
    e0, n0 = osgb.latlon_to_easting_northing(lat, lon)
    rnd, dsm, dtm = random.Random(4), [], []
    for i in range(-24, 25):
        for j in range(-24, 25):
            e, n = round(e0) + i + 0.5, round(n0) + j + 0.5
            la, lo = osgb.easting_northing_to_latlon(e, n)[:2]
            x, y = b.from_lonlat(lo, la)
            dsm.append((e, n, 100.0 + top(x, y) + rnd.gauss(0, 0.06)))
            dtm.append((e, n, 100.0))
    return sourced({"dsm": dsm, "dtm": dtm})


class TestAHouseInParts(unittest.TestCase):
    """One outline held a two-storey half of a pair, a flat-roofed side
    extension and a kitchen across the back; all of it was drawn two
    storeys high under one roof nobody had measured."""

    def _house(self):
        return model.from_footprint(
            feature(0, 0, 7.6, 11.0), front_bearing=180.0,
            survey=dict(SURVEY, extensions=1, floor_area_m2=88.0, floors=[
                {"level": i, "area_m2": 31.0, "height_m": 2.45,
                 "party_wall_m": 6.9, "exposed_wall_m": 15.9}
                for i in (0, 1)]),
            attached=[feature(-7.6, 0, 0, 11.0, "way/2")
                      ["geometry"]["coordinates"][0]])

    @staticmethod
    def _top(x, y):
        if -5.3 < x < 5.3 and -0.05 < y < 7.8:
            return 5.0 + 0.62 * min(5.3 - abs(x), y + 0.05, 7.8 - y)
        if 5.3 <= x < 7.6 and 0 < y < 4.0:
            return 5.1
        return 2.6 if abs(x) < 7.6 and 0 < y < 11.0 else 0.0

    def _read(self):
        from twin import parts
        b = self._house()
        self.assertEqual(["left"], b.party_edges)
        s = heights(b, self._top)
        roofshape.apply(b, s, parts.apply(b, s))
        return b

    def test_each_part_is_its_own_size_and_height(self):
        b = self._read()
        main, rest = b.existing(), b.blocks[1:]
        self.assertEqual("hipped", main.roof["kind"])
        self.assertAlmostEqual(5.0, main.width, delta=0.6)
        self.assertAlmostEqual(7.3, main.depth, delta=0.6)
        self.assertAlmostEqual(7.4, b.ridge_m(), delta=0.35)
        up = [k for k in rest if k.storeys == 2]
        self.assertEqual(1, len(up))
        self.assertAlmostEqual(5.1, up[0].storey_height * 2, delta=0.2)
        self.assertAlmostEqual(4.0, up[0].depth, delta=0.8)
        self.assertAlmostEqual(main.width, up[0].x, delta=0.05)
        low = [k for k in rest if k.storeys == 1]
        self.assertTrue(low)
        for k in low:
            self.assertAlmostEqual(2.6, k.storey_height, delta=0.3)
        self.assertEqual({"derived"}, {k.classification for k in rest})
        self.assertTrue(any("parts from the heights" in n for n in b.notes))

    def test_the_question_is_about_all_of_it(self):
        ask = next(a for a in self._read().trust()["asks"]
                   if a["what"] == "footprint")
        self.assertIn("two-storey side part", ask["question"])
        self.assertLess(ask["mismatch_pct"], 15.0)

    def test_no_part_stands_in_another(self):
        ks = self._read().blocks
        for i, a in enumerate(ks):
            for c in ks[i + 1:]:
                wide = min(a.x + a.width, c.x + c.width) - max(a.x, c.x)
                deep = min(a.y + a.depth, c.y + c.depth) - max(a.y, c.y)
                self.assertFalse(wide > 0.02 and deep > 0.02, (a, c))

    def test_a_plain_house_stays_one_block(self):
        from twin import parts
        b = semi()

        def top(x, y):
            if 0 < x < 13.6 and 0 < y < 7.94:
                return 5.0 + 0.6 * min(y, 7.94 - y)
            return 0.0
        x0, y0 = b.traced_ring[0]
        self.assertIsNone(parts.apply(
            b, heights(b, lambda x, y: top(x - x0, y - y0))))
        self.assertEqual(1, len(b.blocks))

    def test_no_survey_changes_nothing(self):
        from twin import parts
        b = self._house()
        self.assertIsNone(parts.apply(b, None))
        self.assertEqual(1, len(b.blocks))

    def test_a_gutter_does_not_run_into_the_extension(self):
        b = self._read()
        sc = blender.scene(design.massing(b), b)
        side = next(k for k in b.blocks[1:] if k.storeys == 2)
        for p in sc["blocks"][0]["parts"]:
            if p["mat"] == "gutter":
                self.assertFalse([v for v in p["verts"] if
                                  side.x + 0.2 < v[0] < side.x + side.width
                                  and 0.3 < v[1] < side.depth - 0.3])


class TestTheFrontTheyDescribe(unittest.TestCase):
    """A bay, a porch and garage under a lean-to, render over brick."""
    LOOK = dict(bay="two_storey", porch="enclosed", garage="yes",
                upper_walls="render_front", window_surround="quoins",
                window_style="top_lights", door_style="fanlight",
                chimney="slopes", roof_kind="hipped")

    def _set(self, b=None, **kw):
        from twin import commands
        pj = commands.Project(b or semi())
        pj.apply(commands.make("set_look", **kw))
        return pj.current()

    def _wide(self):
        """A pair wide enough for a garage as well."""
        return model.from_footprint(
            feature(0, 0, 8.6, 7.94, levels=2),
            front_bearing=180.0, attached=[
                feature(8.6, 0, 17.2, 7.94)["geometry"]["coordinates"][0]])

    def test_the_door_moves_out_to_the_porch(self):
        b = self._set(self._wide(), **self.LOOK)
        sc = blender.scene(design.massing(b), b)
        doors = [o for o in sc["openings"] if o["kind"] == "door"]
        self.assertEqual(1, len(doors))
        self.assertLess(max(p[1] for p in doors[0]["quad"]), -0.5)
        # nothing is left on the wall behind the bay or the porch
        self.assertFalse([o for o in sc["openings"] if o["edge"] == "front"
                          and o["kind"] == "window"
                          and o["quad"][0][2] < 2.0])

    def test_it_reaches_the_picture_and_the_screen(self):
        b = self._set(self._wide(), **self.LOOK)
        got = {m["mat"] for m in blender.screen_look(
            design.massing(b), b)["meshes"] if m["own"]}
        self.assertLessEqual({"upper", "dressing", "leanroof", "obscure"}, got)

    def test_render_is_upstairs_at_the_front_and_nowhere_else(self):
        b = self._set(upper_walls="render_front")
        sh = blender.scene(design.massing(b), b)["blocks"][0]["shell"]
        up = [sh["verts"][i] for k, f in sh["faces"] if k == "upper"
              for i in f]
        self.assertTrue(up)
        self.assertEqual({0.0}, {round(v[1], 3) for v in up})
        self.assertGreater(min(v[2] for v in up), 2.0)

    def test_describing_it_never_changes_a_measurement(self):
        b = self._wide()
        before = b.as_dict()["measurements"]
        after = self._set(b, **{k: v for k, v in self.LOOK.items()
                                if k != "roof_kind"}).as_dict()
        self.assertEqual(before, after["measurements"])

    def test_a_house_with_no_room_for_it_still_renders(self):
        small = model.from_footprint(feature(0, 0, 4.0, 7.0),
                                     front_bearing=180.0)
        b = self._set(small, **self.LOOK)
        sc = blender.scene(design.massing(b), b)
        self.assertEqual(1, len([o for o in sc["openings"]
                                 if o["kind"] == "door"]))

    def test_every_choice_the_app_offers_is_one_it_accepts(self):
        import re
        from twin import commands
        with open(os.path.join(os.path.dirname(blender.__file__), "web",
                               "twin.js"), encoding="utf-8") as fh:
            js = fh.read()
        table = js[js.index("const LOOK = ["):]
        table = table[:table.index("\n];")]
        for key, vals in commands.SetLook.CHOICES.items():
            row = re.search(rf"\['{key}', '[^']*', (.*?)\n  (?=\[)",
                            table + "\n  [", re.S)
            self.assertIsNotNone(row, key)
            for v in re.findall(r"\['(\w+)', '", row.group(1)):
                self.assertIn(v, vals, key)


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
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.looks = os.path.join(tmp.name, "sub", "looks.json")
        env = mock.patch.dict(os.environ, TWIN_LOOKS=self.looks)
        env.start()
        self.addCleanup(env.stop)

    def _open(self, uprn=101, line=None):
        """The app, restarted, and the same address typed again."""
        self.api._houses.clear()
        self.api._projects.clear()
        found = sourced({"feature": feature(0, 0, 6.8, 7.94), "lat": LAT,
                         "lon": LON, "survey": dict(SURVEY, uprn=uprn),
                         "homes": 2, "attached": [], "notes": [],
                         "neighbours": [], "line": line})
        none = Missing("off", asked=("test",))
        reg = mock.Mock()
        for m in ("elevation", "street", "surface"):
            getattr(reg, m).return_value = none
        with mock.patch.object(self.api, "_registry", reg), \
                mock.patch.object(self.api.address_mod, "find",
                                  return_value=found):
            got = self.http.post("/api/project", json={
                "postcode": "AB1 2CD", "number": "9"}).get_json()
        return got["project_id"], got["building"]

    def test_a_number_on_its_own_still_faces_its_own_road(self):
        """The side road is nearer, but the register says High Street."""
        f = geodesy.LocalFrame(LAT, LON)
        roads = [{"name": n, "kind": "residential", "line": [
            list(f.to_lonlat(*a)), list(f.to_lonlat(*b))]} for n, a, b in (
                ("Side Road", (10, -50), (10, 60)),
                ("High Street", (-50, -15), (60, -15)))]
        with mock.patch.object(self.api, "_surroundings",
                               return_value=(roads, [])):
            self.assertAlmostEqual(
                270, self._open()[1]["anchor"]["bearing_deg"] % 360, delta=1)
            _, b = self._open(line="9, HIGH STREET")
        self.assertAlmostEqual(
            0, (b["anchor"]["bearing_deg"] + 1) % 360 - 1, delta=1)
        self.assertNotIn("HIGH STREET", str(b))         # used, not kept

    def test_what_they_told_us_is_there_next_time(self):
        pid, b = self._open()
        self.assertNotIn("door_colour", b.get("materials") or {})
        for body in ({"door_colour": "oak", "front": "slabs"},
                     {"roof_kind": "hipped", "pitch_deg": 37},
                     {"door_colour": "red"}):
            self.assertEqual(200, self.http.post(
                f"/api/project/{pid}/command",
                json=dict(body, kind="set_look")).status_code)
        pid, b = self._open()
        self.assertEqual(("red", "slabs"), (
            b["materials"]["door_colour"], b["materials"]["front"]))
        self.assertEqual(("hipped", 37), (
            b["blocks"][0]["roof"]["kind"], b["blocks"][0]["roof"]["pitch_deg"]))
        # the other half of the pair is another house
        self.assertNotIn("door_colour", self._open(102)[1].get("materials")
                         or {})
        with open(self.looks) as f:
            self.assertNotIn("101", f.read().replace("\n", " ").split('"'))
        # and it can be taken back
        pid, _ = self._open()
        self.http.post(f"/api/project/{pid}/undo")
        self.assertNotIn("door_colour", self._open()[1].get("materials") or {})

    def test_a_broken_memory_is_a_house_with_no_memory(self):
        os.makedirs(os.path.dirname(self.looks))
        for text in ("{not json", "[1]"):
            with open(self.looks, "w") as f:
                f.write(text)
            self.assertTrue(self._open()[1]["blocks"])

    def test_a_typed_house_opens_as_that_house(self):
        found = sourced({"feature": feature(0, 0, 6.8, 7.94), "lat": LAT,
                         "lon": LON, "survey": SURVEY, "homes": 2,
                         "attached": [], "notes": [], "neighbours": []})
        none = Missing("off", asked=("test",))
        reg = mock.Mock()
        for m in ("elevation", "street", "surface"):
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

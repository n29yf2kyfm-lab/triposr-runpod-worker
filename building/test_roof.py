"""Tests for Roof Mode — no GPU, no network, pure geometry.

Run: python building/test_roof.py
"""
import os
import sys
import math

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import osgb  # noqa: E402
import roof_geometry as rg  # noqa: E402
import roof  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(
        name if cond else f"{name}{' — ' + detail if detail else ''}")


# ==========================================================================
# OSGB — the National Grid conversion every UK elevation dataset needs
# ==========================================================================

# The worked example from OS 'A Guide to Coordinate Systems in Great Britain':
# Caister Water Tower, OSGB36 52°39'27.2531"N 1°43'4.5177"E
# -> E 651409.903, N 313177.270
_real_shift = osgb.wgs84_to_osgb36
osgb.wgs84_to_osgb36 = lambda a, b, h=0.0: (math.radians(a), math.radians(b), 0.0)
e, n = osgb.latlon_to_easting_northing(52 + 39 / 60 + 27.2531 / 3600,
                                       1 + 43 / 60 + 4.5177 / 3600)
err_mm = math.hypot(e - 651409.903, n - 313177.270) * 1000
check("1a transverse Mercator matches the OS worked example",
      err_mm < 10, f"{err_mm:.1f}mm off")
osgb.wgs84_to_osgb36 = _real_shift

# Grid squares across Great Britain.
for name, lat, lon, want in [
    ("Trafalgar Square", 51.50780, -0.12800, "TQ"),
    ("Caister", 52.65800, 1.71800, "TG"),
    ("Edinburgh", 55.95330, -3.18830, "NT"),
    ("Cardiff", 51.48160, -3.17910, "ST"),
    ("Newcastle", 54.97830, -1.61780, "NZ"),
    ("Penzance", 50.11860, -5.53730, "SW"),
]:
    ee, nn = osgb.latlon_to_easting_northing(lat, lon)
    got = osgb.grid_square(ee, nn)
    check(f"1b grid square {name}", got == want, f"got {got}, want {want}")

# The datum shift must actually do something — WGS84 and OSGB36 differ by
# roughly 50-120m across GB, and skipping it silently would put a property
# in the wrong LIDAR tile.
lat_w, lon_w = 51.5078, -0.1280
lat_o, lon_o, _ = osgb.wgs84_to_osgb36(lat_w, lon_w)
shift_m = math.hypot((math.degrees(lat_o) - lat_w) * 111_320,
                     (math.degrees(lon_o) - lon_w) * 111_320
                     * math.cos(math.radians(lat_w)))
check("1c datum shift is applied and plausible", 30 < shift_m < 200,
      f"{shift_m:.0f}m")

# Tile naming — what makes tile URLs derivable without a formal API.
e, n = osgb.latlon_to_easting_northing(51.50780, -0.12800)
check("1d 5km tile name", osgb.lidar_tile_name(e, n) == "TQ38sw",
      osgb.lidar_tile_name(e, n))
check("1e 10km tile name", osgb.lidar_tile_name(e, n, 10) == "TQ38",
      osgb.lidar_tile_name(e, n, 10))
check("1f grid ref format", osgb.grid_ref(e, n).startswith("TQ"),
      osgb.grid_ref(e, n))

try:
    osgb.grid_square(-50000, 50)
    check("1g off-grid rejected", False)
except ValueError as ex:
    check("1g off-grid rejected", "Great Britain" in str(ex))

bb = osgb.bbox_around(500000, 200000, 60)
check("1h bbox spans 2x radius", bb == (499940, 199940, 500060, 200060), str(bb))

# GOING BACK THE OTHER WAY. A DSM arrives on the National Grid, and every
# cell has to become a lat/lon before imagery can be draped on it or it
# can be handed to anything geographic. Solved by iterating the FORWARD
# projection — the one checked against the OS worked example above — so
# the inverse inherits that check instead of introducing a second set of
# coefficients to get wrong.
for _nm, _la, _lo in [("Caister", 52.658, 1.718),
                      ("Trafalgar Square", 51.5078, -0.1280),
                      ("Alum Rock", 52.4855909, -1.8474998),
                      ("Edinburgh", 55.9533, -3.1883),
                      ("Penzance", 50.1186, -5.5373)]:
    _e, _n = osgb.latlon_to_easting_northing(_la, _lo)
    _bla, _blo = osgb.easting_northing_to_latlon(_e, _n)
    _err_mm = math.hypot((_bla - _la) * 111320,
                         (_blo - _lo) * 111320 * math.cos(math.radians(_la))) * 1000
    check(f"1l {_nm} round-trips through the grid to under a millimetre",
          _err_mm < 1.0, f"{_err_mm:.3f} mm")

# A point that is not on the grid at all must not come back a plausible
# lat/lon — a silent near-miss puts a building metres from where it is.
try:
    osgb.easting_northing_to_latlon(-9e6, -9e6)
    check("1m an off-grid reference is refused, not approximated", False)
except ValueError as _ex:
    check("1m an off-grid reference is refused, not approximated",
          "Great Britain" in str(_ex), str(_ex)[:80])

# THE REAL ERROR, MEASURED, NOT ASSUMED. The OS guide's own control pair pins
# it: the Caister tower's ETRS89 position 52°39'28.8282"N 1°42'57.8663"E
# corresponds to OSGB36 E 651409.903 N 313177.270 through the full OSTN
# transformation. A bare Helmert shift was 3.58m out here; with the residual
# table taken off it is about a quarter of a metre, and the table was not
# made from this point.
_e_h, _n_h = osgb.latlon_to_easting_northing(52 + 39 / 60 + 28.8282 / 3600,
                                             1 + 42 / 60 + 57.8663 / 3600)
_grid_err_m = math.hypot(_e_h - 651409.903, _n_h - 313177.270)
check("1i the OS control point lands within half a metre",
      _grid_err_m < 0.5, f"{_grid_err_m:.2f}m")
_table = osgb._left_over
osgb._left_over = lambda a, b: (0.0, 0.0)
_e_b, _n_b = osgb.latlon_to_easting_northing(52 + 39 / 60 + 28.8282 / 3600,
                                             1 + 42 / 60 + 57.8663 / 3600)
osgb._left_over = _table
_bare_err_m = math.hypot(_e_b - 651409.903, _n_b - 313177.270)
check("1j and it is the residual table that does it",
      _bare_err_m > 3.0, f"{_bare_err_m:.2f}m without the table")
# The pin is the APPEND CALL on a code line, not the constant's name
# anywhere in the source — a comment mentioning the constant satisfied
# the old check even with the append deleted.
_run_code_lines = [ln.split("#", 1)[0] for ln in
                   __import__("inspect").getsource(roof.run).splitlines()]
check("1k the clipped result carries that disclosure",
      "traced" in roof.FOOTPRINT_DATUM_NOTE
      and "metre or so" in roof.FOOTPRINT_DATUM_NOTE
      and any("notes.append(FOOTPRINT_DATUM_NOTE)" in ln
              for ln in _run_code_lines),
      roof.FOOTPRINT_DATUM_NOTE)


# ==========================================================================
# Roof geometry
# ==========================================================================
CELL = 0.5
PITCH = math.radians(35)
SLOPE = math.tan(PITCH)


def grid(fn, w=10, d=8, cell=CELL):
    return [(i * cell, j * cell, fn(i * cell, j * cell))
            for i in range(int(w / cell)) for j in range(int(d / cell))]


GABLE = grid(lambda x, y: 3 + (y * SLOPE if y <= 4 else (8 - y) * SLOPE))
VALLEY = grid(lambda x, y: 3 + ((4 - y) * SLOPE if y < 4 else (y - 4) * SLOPE))
HIPPED = grid(lambda x, y: 3 + min(x, 10 - x, y, 8 - y) * SLOPE)
MONO = grid(lambda x, y: 3 + y * SLOPE)
FLAT = grid(lambda x, y: 3.0)

# --- plane fitting --------------------------------------------------------
p = rg.fit_plane([(0, 0, 0), (1, 0, 1), (0, 1, 2)])
check("2a fits a plane", p is not None)
check("2b coefficients correct", abs(p.a - 1) < 1e-9 and abs(p.b - 2) < 1e-9)
check("2c too few points -> None", rg.fit_plane([(0, 0, 0), (1, 1, 1)]) is None)
# Collinear-in-plan points are degenerate and must not yield a bogus plane.
check("2d degenerate -> None",
      rg.fit_plane([(0, 0, 0), (1, 0, 1), (2, 0, 2)]) is None)

# --- numerical conditioning ----------------------------------------------
# THE bug that real data found and synthetic data hid. Inputs arrive in
# British National Grid coordinates (E~413000, N~289000), which makes the
# normal equations' sums-of-squares ~1.7e11 per point. Without centring, the
# fit loses all precision and collapses to horizontal — turning every pitched
# roof in the country flat while origin-centred tests pass happily.
NG_E, NG_N = 413218.0, 289299.0
near_origin = grid(lambda x, y: 3 + y * SLOPE)
at_grid = [(x + NG_E, y + NG_N, z) for x, y, z in near_origin]

p_origin = rg.fit_plane(near_origin)
p_grid = rg.fit_plane(at_grid)
check("2e-1 plane fit survives National Grid magnitudes",
      abs(p_grid.pitch_deg - 35) < 0.01, f"{p_grid.pitch_deg:.4f} deg")
check("2e-2 grid and origin fits agree on pitch",
      abs(p_grid.pitch_deg - p_origin.pitch_deg) < 1e-6)
check("2e-3 grid and origin fits agree on aspect",
      abs(p_grid.aspect_deg - p_origin.aspect_deg) < 1e-6)
# The plane must still evaluate correctly in the ORIGINAL coordinates —
# centring is undone via the constant term, and the seam test depends on it.
check("2e-4 z_at correct at grid coordinates",
      abs(p_grid.z_at(NG_E + 2.0, NG_N + 4.0)
          - (3 + 4.0 * SLOPE)) < 1e-6,
      f"{p_grid.z_at(NG_E + 2.0, NG_N + 4.0):.6f}")

gable_at_grid = [(x + NG_E, y + NG_N, z) for x, y, z in GABLE]
pl_grid = rg.segment_planes(gable_at_grid, inlier_m=0.05, min_points=20)
check("2e-5 segmentation works at grid magnitudes",
      len(pl_grid) == 2 and all(abs(pl.pitch_deg - 35) < 0.5
                                for pl in pl_grid),
      str([round(pl.pitch_deg, 1) for pl in pl_grid]))
ed_grid = rg.find_edges(pl_grid, CELL)
check("2e-6 edges classify at grid magnitudes",
      [e.kind for e in ed_grid] == ["ridge"], str([e.kind for e in ed_grid]))

# --- pitch, aspect, area --------------------------------------------------
p = rg.fit_plane([(0, 0, 0), (1, 0, 0), (0, 1, SLOPE)])
check("2e pitch matches construction", abs(p.pitch_deg - 35) < 0.01,
      f"{p.pitch_deg:.3f}")
check("2f slope factor is 1/cos(pitch)",
      abs(p.slope_factor - 1 / math.cos(PITCH)) < 1e-9)
check("2g flat plane detected", rg.fit_plane(
    [(0, 0, 5), (1, 0, 5), (0, 1, 5)]).is_flat)
check("2h flat plane has no aspect", rg.fit_plane(
    [(0, 0, 5), (1, 0, 5), (0, 1, 5)]).aspect_deg is None)
# A plane rising to the north faces south (downslope points south = 180).
check("2i aspect points downslope", abs(p.aspect_deg - 180) < 0.01,
      f"{p.aspect_deg}")

# --- segmentation ---------------------------------------------------------
planes = rg.segment_planes(GABLE, inlier_m=0.05, min_points=20)
check("3a gable -> 2 planes", len(planes) == 2, str(len(planes)))
check("3b both at 35 degrees",
      all(abs(pl.pitch_deg - 35) < 0.5 for pl in planes),
      str([round(pl.pitch_deg, 1) for pl in planes]))
check("3c mono -> 1 plane",
      len(rg.segment_planes(MONO, inlier_m=0.05, min_points=20)) == 1)
check("3d hipped -> 4 planes",
      len(rg.segment_planes(HIPPED, inlier_m=0.05, min_points=15)) == 4,
      str(len(rg.segment_planes(HIPPED, inlier_m=0.05, min_points=15))))

# Determinism: a quote that changes between runs on identical input is
# not a quote anyone can rely on.
a = rg.segment_planes(GABLE, inlier_m=0.05, min_points=20)
b = rg.segment_planes(GABLE, inlier_m=0.05, min_points=20)
check("3e segmentation is deterministic",
      [round(x.pitch_deg, 6) for x in a] == [round(x.pitch_deg, 6) for x in b])

# --- edge classification --------------------------------------------------
def edges_of(pts, mp=20):
    pl = rg.segment_planes(pts, inlier_m=0.05, min_points=mp)
    return pl, rg.find_edges(pl, CELL)


pl, ed = edges_of(GABLE)
check("4a gable -> one ridge", [e.kind for e in ed] == ["ridge"],
      str([e.kind for e in ed]))
check("4b ridge length ~10m", abs(ed[0].length_m - 10) < 1.0,
      f"{ed[0].length_m:.1f}")
check("4c ridge is horizontal", ed[0].slope_deg < 1.0)

pl, ed = edges_of(VALLEY)
check("4d valley detected", [e.kind for e in ed] == ["valley"],
      str([e.kind for e in ed]))

pl, ed = edges_of(HIPPED, mp=15)
kinds = sorted(e.kind for e in ed)
check("4e hipped roof yields 4 hips", kinds.count("hip") == 4, str(kinds))
check("4f hipped roof yields its ridge", kinds.count("ridge") == 1, str(kinds))

pl, ed = edges_of(MONO)
check("4g single plane -> no edges", ed == [])
pl, ed = edges_of(FLAT)
check("4h flat roof -> no edges", ed == [])

# Phantom-edge guard: without a seam-adjacency test, ANY two planes appear
# to meet, and a hipped roof's opposite slopes invent a junction the length
# of the whole building.
pl = rg.segment_planes(HIPPED, inlier_m=0.05, min_points=15)
opposite = [(i, j) for i in range(len(pl)) for j in range(i + 1, len(pl))]
check("4i no edge exceeds the building's longest dimension",
      all(e.length_m <= 14 for e in rg.find_edges(pl, CELL)),
      str([round(e.length_m, 1) for e in rg.find_edges(pl, CELL)]))

# --- quantities -----------------------------------------------------------
pl, ed = edges_of(GABLE)
q = rg.quantities(pl, ed, CELL * CELL, CELL, eaves_length_m=20.0)
check("5a plan area correct", abs(q["plan_area_m2"] - 80) < 1.0,
      str(q["plan_area_m2"]))
# THE number that stops the classic under-order.
check("5b sloped area is plan/cos(pitch)",
      abs(q["sloped_area_m2"] - 80 / math.cos(PITCH)) < 1.5,
      f'{q["sloped_area_m2"]} vs {80 / math.cos(PITCH):.1f}')
check("5c slope uplift reported", abs(q["slope_uplift_pct"] - 22.1) < 1.0,
      str(q["slope_uplift_pct"]))
check("5d sloped area exceeds plan area",
      q["sloped_area_m2"] > q["plan_area_m2"])
check("5e predominant pitch", q["predominant_pitch_deg"] == 35,
      str(q["predominant_pitch_deg"]))
check("5f ridge length carried through", abs(q["ridge_m"] - 10) < 1.0)
check("5g eaves becomes guttering",
      q["materials"]["guttering_m"] == 20.0)
check("5h tiles derive from sloped not plan area",
      q["materials"]["covering_units"] > 80 * 10,
      str(q["materials"]["covering_units"]))
check("5i waste factor applied", q["materials"]["waste_factor"] == 1.10)
check("5j membrane includes laps",
      q["materials"]["membrane_m2"] > q["sloped_area_m2"])

try:
    rg.quantities(pl, ed, CELL * CELL, CELL, materials={"covering": "thatch"})
    check("5k unknown covering rejected", False)
except ValueError as ex:
    check("5k unknown covering rejected", "thatch" in str(ex))

# Alternative coverings change the count, not the area.
q2 = rg.quantities(pl, ed, CELL * CELL, CELL,
                   materials={"covering": "plain_tile"})
check("5l plain tile needs ~6x the units",
      q2["materials"]["covering_units"] > 5 * q["materials"]["covering_units"])
check("5m area unchanged by covering",
      q2["sloped_area_m2"] == q["sloped_area_m2"])

# TILES DO NOT GO ON FLAT ROOFS. A pitched plane and a flat one in the same
# footprint (house + flat-roofed extension) must not be tiled together.
# Hand-worked with cell_area = 1: 40 pitched samples at 35 degrees give
# sloped 40/cos(35) = 48.83 m2, 12 flat samples give 12.00 m2.
#   covering_units = ceil(48.83 * 10.5 * 1.1) = 564   (was over both)
#   battens_m      = 48.83 * 2.9 * 1.1       = 155.8  (was over both)
#   membrane_m2    = 48.83 * 1.15            = 56.2   (was 70.0)
_pit = rg.Plane(math.tan(PITCH), 0.0, 3.0,
                points=[(i, 0, 0) for i in range(40)])
_flt = rg.Plane(0.0, 0.0, 3.0, points=[(i, 5, 0) for i in range(12)])
q3 = rg.quantities([_pit, _flt], [], 1.0, 1.0)
_ps = 40.0 / math.cos(PITCH)
check("5n tiles cover the pitched planes only",
      q3["materials"]["covering_units"] == math.ceil(_ps * 10.5 * 1.1),
      f'{q3["materials"]["covering_units"]} vs {math.ceil(_ps * 11.0)}')
check("5o battens too",
      abs(q3["materials"]["battens_m"] - round(_ps * 2.9 * 1.1, 1)) < 0.05,
      str(q3["materials"]["battens_m"]))
check("5p and tile underlay",
      abs(q3["materials"]["membrane_m2"] - round(_ps * 1.15, 1)) < 0.05,
      str(q3["materials"]["membrane_m2"]))
check("5q the flat area is split out for its own covering, not priced as "
      "tiles",
      q3["materials"]["flat_roof_m2"] == 12.0
      and q3["flat_area_m2"] == 12.0,
      str(q3["materials"]["flat_roof_m2"]))
check("5r and the basis says so",
      "pitched planes only" in q3["materials"]["covering_basis"],
      q3["materials"]["covering_basis"])
# The total sloped area still reports the whole roof — only the tile
# figures narrow to the pitched part.
check("5s sloped_area_m2 still covers the whole roof",
      abs(q3["sloped_area_m2"] - (_ps + 12.0)) < 0.05,
      str(q3["sloped_area_m2"]))
# A pure gable is unchanged by the split.
check("5t a roof with no flat plane bills exactly as before",
      abs(q["materials"]["covering_units"]
          - q["sloped_area_m2"] * 10.5 * 1.1) < 1.5
      and q["materials"]["flat_roof_m2"] == 0.0,
      str(q["materials"]))

# --- uncertainty ----------------------------------------------------------
check("6a pitch uncertainty over 4m run",
      3 < rg.pitch_uncertainty_deg(0.15, 4.0) < 6,
      str(rg.pitch_uncertainty_deg(0.15, 4.0)))
check("6b shorter run is less certain",
      rg.pitch_uncertainty_deg(0.15, 2.0)
      > rg.pitch_uncertainty_deg(0.15, 8.0))
check("6c zero run -> None", rg.pitch_uncertainty_deg(0.15, 0) is None)


# ==========================================================================
# roof.py helpers (pure parts — no network)
# ==========================================================================
square = [(0, 0), (10, 0), (10, 8), (0, 8)]
check("7a point inside footprint", roof.point_in_polygon(5, 4, square))
check("7b point outside footprint", not roof.point_in_polygon(15, 4, square))
check("7c point outside in y", not roof.point_in_polygon(5, 20, square))
check("7d perimeter correct",
      abs(roof.polygon_perimeter(square) - 36) < 1e-6,
      str(roof.polygon_perimeter(square)))

# normalise: DSM minus DTM keeps only what stands above ground.
dsm = [(0, 0, 10.0), (1, 0, 10.0), (2, 0, 3.2)]
dtm = [(0, 0, 3.0), (1, 0, 3.0), (2, 0, 3.0)]
kept = roof.normalise(dsm, dtm, min_height_m=2.0)
check("7e keeps the building", len(kept) == 2, str(kept))
check("7f drops low clutter", all(p[2] > 5 for p in kept))
check("7g no DTM -> passthrough", roof.normalise(dsm, None) == dsm)

# Shoelace area — the authoritative plan area, better than counting cells.
check("7d-1 polygon area", abs(roof.polygon_area(square) - 80) < 1e-6,
      str(roof.polygon_area(square)))
check("7d-2 area is orientation-independent",
      abs(roof.polygon_area(list(reversed(square))) - 80) < 1e-6)

# Boundary distance — what keeps mixed roof/ground cells out of the fit.
check("7d-3 centre is furthest from boundary",
      abs(roof.distance_to_boundary(5, 4, square) - 4) < 1e-6,
      str(roof.distance_to_boundary(5, 4, square)))
check("7d-4 near an edge", abs(roof.distance_to_boundary(0.5, 4, square)
                               - 0.5) < 1e-6)
check("7d-5 on a corner", roof.distance_to_boundary(0, 0, square) < 1e-6)

# Rescaling to the footprint polygon. Samples near the wall are dropped
# before fitting, so the surviving count covers less than the real roof —
# quantities must come from the polygon, not the sample count.
pl, ed = edges_of(GABLE)
q_cells = rg.quantities(pl, ed, CELL * CELL, CELL)
q_poly = rg.quantities(pl, ed, CELL * CELL, CELL, footprint_area_m2=160.0)
check("7d-6 polygon area overrides sampled area",
      q_poly["plan_area_m2"] == 160.0, str(q_poly["plan_area_m2"]))
check("7d-7 sampled area still reported",
      abs(q_poly["sampled_plan_area_m2"] - 80) < 1.0,
      str(q_poly["sampled_plan_area_m2"]))
check("7d-8 source is labelled",
      q_poly["plan_area_source"] == "footprint_polygon"
      and q_cells["plan_area_source"] == "sampled_cells")
# Doubling the plan area doubles the sloped area — the slope factor is
# preserved, which is what keeps the tile count honest.
check("7d-9 sloped area scales with plan area",
      abs(q_poly["sloped_area_m2"] - 2 * q_cells["sloped_area_m2"]) < 0.1,
      f'{q_poly["sloped_area_m2"]} vs {q_cells["sloped_area_m2"]}')
check("7d-10 slope uplift unchanged by rescaling",
      abs(q_poly["slope_uplift_pct"] - q_cells["slope_uplift_pct"]) < 0.1)

pts = roof.load_points([(1, 2, 3), (4, 5, 6)])
check("7h loads supplied point list", pts == [(1.0, 2.0, 3.0), (4.0, 5.0, 6.0)])

# Location resolution must accept explicit GPS without any network call.
loc = roof.resolve_location({"gps": {"lat": 51.5078, "lon": -0.1280}})
check("7i resolves gps to grid", loc["lidar_tile"] == "TQ38sw",
      str(loc))
check("7j carries a grid reference", loc["grid_ref"].startswith("TQ"))

try:
    roof.resolve_location({})
    check("7k missing location rejected", False)
except ValueError as ex:
    check("7k missing location rejected", "gps or address" in str(ex))


# ==========================================================================
# Google Solar cross-check (pure parsing — no network, no key)
# ==========================================================================
import solar  # noqa: E402

check("8a absent key means unavailable",
      not solar.available() or bool(solar.api_key()))
check("8b no payload -> no segments", solar.parse_segments(None) is None)
check("8c empty payload -> no segments", solar.parse_segments({}) is None)

# Shape mirrors a real buildingInsights response.
payload = {
    "imageryQuality": "HIGH",
    "imageryDate": {"year": 2022, "month": 5, "day": 14},
    "solarPotential": {
        "buildingStats": {"areaMeters2": 116.609955},
        "wholeRoofStats": {"areaMeters2": 93.58868},
        # The six segments a real response returned for a two-storey semi.
        "roofSegmentStats": [
            {"pitchDegrees": 34.9, "azimuthDegrees": 41.7,
             "stats": {"areaMeters2": 28.7}},
            {"pitchDegrees": 35.8, "azimuthDegrees": 222.0,
             "stats": {"areaMeters2": 22.8}},
            {"pitchDegrees": 36.6, "azimuthDegrees": 314.1,
             "stats": {"areaMeters2": 13.7}},
            {"pitchDegrees": 8.9, "azimuthDegrees": 336.7,
             "stats": {"areaMeters2": 10.2}},
            {"pitchDegrees": 21.6, "azimuthDegrees": 33.6,
             "stats": {"areaMeters2": 9.8}},
            {"pitchDegrees": 18.2, "azimuthDegrees": 51.3,
             "stats": {"areaMeters2": 8.5}},
        ],
    },
}
parsed = solar.parse_segments(payload)
check("8d parses segments", len(parsed["planes"]) == 6)
check("8e carries quality and date",
      parsed["quality"] == "HIGH" and parsed["imagery_date"] == "2022-05-14")
# Solar reports SLOPED area per segment; plan area is that foreshortened.
# Getting this backwards would inflate every downstream quantity.
seg = parsed["planes"][0]
check("8f plan area is foreshortened from sloped",
      seg["plan_area_m2"] < seg["sloped_area_m2"], str(seg))
check("8g foreshortening uses the pitch",
      abs(seg["plan_area_m2"] - 28.7 * math.cos(math.radians(34.9))) < 0.02)
# PITCH IS AREA-WEIGHTED, NOT THE LARGEST PLANE. This assertion used to
# demand the largest segment's pitch, which is the same thing the bug did —
# a test can enforce a fault as easily as it can catch one. On the reference building that
# rule picked a 57.8-degree dormer cheek for a 34-degree roof. Here the
# weighted median lands on the same 34.9 anyway, because these six segments
# genuinely are one roof; that agreement is the point, not the number.
check("8h pitch is the area-weighted median, not the biggest plane",
      parsed["predominant_pitch_deg"] == 34.9,
      str(parsed["predominant_pitch_deg"]))
check("8h-2 and the mean is reported alongside it",
      parsed["mean_pitch_deg"] is not None
      and abs(parsed["mean_pitch_deg"] - 29.6) < 1.0,
      str(parsed["mean_pitch_deg"]))
check("8h-3 a six-plane roof spanning 28 degrees is flagged complex",
      parsed["complex"] is True, str(parsed["pitch_spread_deg"]))
check("8i no segment here is flat",
      not any(p["flat"] for p in parsed["planes"]),
      str([p["pitch_deg"] for p in parsed["planes"]]))

# BOTH SOLAR AREAS ARE SURFACES, and one is a subset of the other:
# wholeRoofStats is the part broken into planes, buildingStats is the whole
# building's roof. 93.6 being smaller than 116.6 is a subset being smaller
# than its superset — not, as this test previously asserted, something
# "physically impossible" that needed working around. A real roof shows the
# identical relationship at 277.81 against 308.01.
#
# So the comparison basis is buildingStats: measured, and whole.
cmp = solar.compare({"predominant_pitch_deg": 32.0, "plan_area_m2": 121.09,
                     "sloped_area_m2": 138.82}, parsed)
check("8j the basis is Solar's measured whole roof",
      abs(cmp["sloped_area_m2"]["solar_measured"] - 116.61) < 0.05,
      str(cmp["sloped_area_m2"]))
check("8k it is not derived from a pitch",
      "solar_implied" not in cmp["sloped_area_m2"]
      and "measured" in cmp["sloped_area_m2"]["basis"])
check("8l the segmented subset is still reported for transparency",
      abs(cmp["sloped_area_m2"]["solar_segmented"] - 93.59) < 0.05,
      str(cmp["sloped_area_m2"]["solar_segmented"]))
check("8l-2 and it is smaller than the whole, as a subset must be",
      cmp["sloped_area_m2"]["solar_segmented"]
      < cmp["sloped_area_m2"]["solar_measured"])
# This mock predates the fixture and carries no groundAreaMeters2, so there
# is no footprint to compare — which must be handled by omitting the
# comparison, not by substituting a surface area for it.
check("8l-3 with no groundAreaMeters2 there is no footprint comparison",
      "plan_area_m2" not in cmp, str(cmp.get("plan_area_m2")))
check("8m pitch disagreement is flagged",
      any("disagree" in n for n in cmp["notes"]), str(cmp["notes"]))
check("8n a 19% area gap IS reported rather than smoothed away",
      any("Sloped area" in n for n in cmp["notes"]), str(cmp["notes"]))
check("8o no solar result -> no comparison", solar.compare({}, None) is None)


# ---- 9. two independent footprint sources ---------------------------------
# Overpass was live-confirmed serving this query happily from one host while
# refusing it from a RunPod worker three times running — the signature of a
# datacentre IP range being rate-limited. More Overpass mirrors do not help,
# because they share that policy. A different OPERATOR does.
check("9a there is more than one source", len(roof.FOOTPRINT_SOURCES) >= 2)
check("9b they are different operators",
      len({n for n, _ in roof.FOOTPRINT_SOURCES}) == len(roof.FOOTPRINT_SOURCES),
      str([n for n, _ in roof.FOOTPRINT_SOURCES]))
check("9c the non-Overpass source is tried FIRST",
      roof.FOOTPRINT_SOURCES[0][0] != "overpass",
      str(roof.FOOTPRINT_SOURCES[0][0]))

_SQUARE = [{"lat": 52.5014 + dy, "lon": -1.8067 + dx}
           for dy, dx in ((0, 0), (0, 0.0001), (0.0001, 0.0001), (0.0001, 0))]

_calls = []


def _dead(lat, lon, r):
    _calls.append("dead")
    return None                      # service unreachable


def _empty(lat, lon, r):
    _calls.append("empty")
    return []                        # reached it; nothing mapped here


def _works(lat, lon, r):
    _calls.append("works")
    return [_SQUARE]


_saved_sources = roof.FOOTPRINT_SOURCES
_saved_cache = roof.FOOTPRINT_CACHE_DIR
roof.FOOTPRINT_CACHE_DIR = os.path.join(
    __import__("tempfile").gettempdir(), "fp-test-9")
try:
    import shutil as _sh
    # A dead first source must fall through to the second.
    _sh.rmtree(roof.FOOTPRINT_CACHE_DIR, ignore_errors=True)
    _calls.clear()
    roof.FOOTPRINT_SOURCES = (("a", _dead), ("b", _works))
    got = roof.fetch_footprint(52.5014, -1.8067)
    check("9d a dead source falls through to the next", got is not None)
    check("9e and both were tried in order", _calls == ["dead", "works"],
          str(_calls))

    # But an EMPTY answer is information, not a failure: the service was
    # reached and there is genuinely no building here. Asking another copy of
    # the same map will not invent one.
    _sh.rmtree(roof.FOOTPRINT_CACHE_DIR, ignore_errors=True)
    _calls.clear()
    roof.FOOTPRINT_SOURCES = (("a", _empty), ("b", _works))
    got = roof.fetch_footprint(52.5014, -1.8067)
    check("9f an empty answer stops the search", got is None, str(got))
    check("9g so the second source is not called", _calls == ["empty"],
          str(_calls))

    # Everything down is still a refusal, never a guess.
    _sh.rmtree(roof.FOOTPRINT_CACHE_DIR, ignore_errors=True)
    roof.FOOTPRINT_SOURCES = (("a", _dead), ("b", _dead))
    check("9h all sources down means no footprint, not a fabricated one",
          roof.fetch_footprint(52.5014, -1.8067) is None)

    # The cache short-circuits every source.
    _sh.rmtree(roof.FOOTPRINT_CACHE_DIR, ignore_errors=True)
    roof.FOOTPRINT_SOURCES = (("b", _works),)
    roof.fetch_footprint(52.5014, -1.8067)
    _calls.clear()
    roof.FOOTPRINT_SOURCES = (("a", _dead),)
    cached = roof.fetch_footprint(52.5014, -1.8067)
    check("9i a cached footprint needs no network at all",
          cached is not None and _calls == [], str(_calls))

    # THE CACHE MUST CARRY THE CHOICE DIAGNOSTICS TOO. The hit path used to
    # return before _LAST_CHOICE was touched, so a warm worker's second job
    # reported the FIRST property's candidate count and ambiguity flag as
    # its own, and a cold-start hit reported none — silencing the "a
    # postcode is not a building" warning. Poison the module global with a
    # stale record and prove a cache hit replaces it with this property's.
    roof._LAST_CHOICE.clear()
    roof._LAST_CHOICE.update({"candidates": 99, "stale_marker": True})
    roof.fetch_footprint(52.5014, -1.8067)
    check("9j a cache hit restores THIS property's choice diagnostics",
          roof._LAST_CHOICE.get("candidates") == 1
          and "stale_marker" not in roof._LAST_CHOICE,
          str(dict(roof._LAST_CHOICE)))

    # An old-format cache file (a bare point list, from before the choice
    # was stored) carries no diagnostics: report none rather than the
    # previous job's.
    import json as _json
    _old = os.listdir(roof.FOOTPRINT_CACHE_DIR)[0]
    with open(os.path.join(roof.FOOTPRINT_CACHE_DIR, _old), "w") as _f:
        _json.dump([[413200.0, 289290.0], [413210.0, 289290.0],
                    [413210.0, 289300.0], [413200.0, 289300.0]], _f)
    roof._LAST_CHOICE.clear()
    roof._LAST_CHOICE.update({"candidates": 99, "stale_marker": True})
    _old_poly = roof.fetch_footprint(52.5014, -1.8067)
    check("9k an old-format cache still returns its polygon",
          _old_poly is not None and len(_old_poly) == 4, str(_old_poly))
    check("9l but reports no diagnostics rather than the previous job's",
          dict(roof._LAST_CHOICE) == {}, str(dict(roof._LAST_CHOICE)))
finally:
    roof.FOOTPRINT_SOURCES = _saved_sources
    roof.FOOTPRINT_CACHE_DIR = _saved_cache


# ==========================================================================
# ---- 20. a postcode is not a building -------------------------------------
# Roof Mode takes a postcode, geocodes it to a CENTROID, and measures the
# building nearest that point. A UK postcode averages about fifteen
# addresses; B36 8AR has fourteen mapped buildings within 30m — five houses
# of 102-122 m2 and three garage blocks. The choice was made silently, so a
# builder could be handed the neighbour's roof with nothing in the output to
# say a choice had been made at all.

def _sq(clat, clon, half=0.00004):
    """A small square building centred on a point."""
    return [{"lat": clat - half, "lon": clon - half},
            {"lat": clat - half, "lon": clon + half},
            {"lat": clat + half, "lon": clon + half},
            {"lat": clat + half, "lon": clon - half}]


_LAT, _LON = 52.5, -1.9
_near = _sq(_LAT + 0.00002, _LON)
_far = _sq(_LAT + 0.00050, _LON)
_best, _info = roof._choose_building([_far, _near], _LAT, _LON)
check("20a the nearest building is chosen", _best is _near)
check("20b the alternatives are reported, not hidden",
      _info["candidates"] == 2, str(_info))
check("20c the offset from the query point is in METRES",
      _info["chosen_offset_m"] < 5.0, str(_info["chosen_offset_m"]))
check("20d the other areas come back so a builder can sanity-check",
      len(_info["other_areas_m2"]) == 1, str(_info))

# THE COS(LATITUDE) BUG. The old metric was (dlat**2 + dlon**2) on RAW
# DEGREES. At 52.5N a degree of longitude is 61% of a degree of latitude, so
# east-west separation was over-penalised about 2.7x and the choice tipped
# toward whichever building was offset north-south.
#
# This case is built to expose exactly that: an EAST building genuinely
# closer in metres than a NORTH one, but further in raw degrees. bbox_around
# in the same module already scales longitude by cos(latitude); the
# selection never did.
_M_LAT = 1.0 / 111_320.0
_M_LON = _M_LAT / math.cos(math.radians(_LAT))
_east = _sq(_LAT, _LON + 10.0 * _M_LON)      # 10 m east
_north = _sq(_LAT + 12.0 * _M_LAT, _LON)     # 12 m north — further away
_best, _info = roof._choose_building([_north, _east], _LAT, _LON)
check("20e the closer building in METRES wins, not in degrees",
      _best is _east,
      f"picked the 12m-north building over the 10m-east one: {_info}")
check("20f and its measured offset is about 10m, not 16m",
      abs(_info["chosen_offset_m"] - 10.0) < 1.0,
      str(_info["chosen_offset_m"]))
# Proof the old metric really would have got it wrong, so this test is
# guarding a live fault rather than restating the implementation.
_dn = ((_LAT + 12.0 * _M_LAT) - _LAT) ** 2
_de = ((_LON + 10.0 * _M_LON) - _LON) ** 2
check("20g (the degree metric genuinely preferred the further building)",
      _dn < _de, f"north {_dn:.3e} vs east {_de:.3e}")

# A semi-detached pair sits about 8m centre to centre, which a postcode
# centroid cannot separate. That has to be called ambiguous rather than
# quietly resolved.
_a = _sq(_LAT + 2.0 * _M_LAT, _LON)
_b = _sq(_LAT + 6.0 * _M_LAT, _LON)
_best, _info = roof._choose_building([_a, _b], _LAT, _LON)
check("20h two buildings a few metres apart are flagged ambiguous",
      _info["ambiguous"] is True, str(_info))
# A clear winner is not.
_best, _info = roof._choose_building([_a, _sq(_LAT + 40.0 * _M_LAT, _LON)],
                                     _LAT, _LON)
check("20i a clear winner is not flagged", _info["ambiguous"] is False,
      str(_info))
# One building is not a choice at all.
_best, _info = roof._choose_building([_a], _LAT, _LON)
check("20j a single candidate is never ambiguous",
      _info["candidates"] == 1 and _info["ambiguous"] is False, str(_info))
check("20k no candidates yields no building rather than a crash",
      roof._choose_building([], _LAT, _LON) == (None, {"candidates": 0}))
check("20l an empty geometry is skipped, not divided by zero",
      roof._choose_building([[], _a], _LAT, _LON)[0] is _a)


print()
for f in FAILED:
    print(f"FAIL  {f}")
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)

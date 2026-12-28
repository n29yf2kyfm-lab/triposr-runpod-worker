"""The real roof, read out of the national 1 m height survey.

Until now every roof was assumed: gabled, 30 degrees. The aircraft
actually measured it, about one height per square metre, so a semi's roof
has a hundred readings on it. Each roof type predicts how height rises
with distance from the eaves; the type whose prediction fits those
readings best is the roof, and the slope of the fit is its pitch.

The whole building is fitted, not one home, because a pair of semis has
one roof. It is refused rather than forced when nothing fits: trees over
the roof, dormers, or an L-shaped plan leave the roof marked as assumed.
"""
from __future__ import annotations

import math

from .provenance import CLASS_DERIVED

MIN_POINTS = 18
MAX_RMSE_M = 0.42
EDGE_M = 0.7              # a 1 m cell on the edge averages roof and garden


def _fit(hs, zs):
    """Least squares z = a + b*h, dropping the worst tenth once: a
    chimney or an aerial is a real height that is not the roof."""
    idx = list(range(len(hs)))
    for last in (False, True):
        n = len(idx)
        mh = sum(hs[i] for i in idx) / n
        mz = sum(zs[i] for i in idx) / n
        sxx = sum((hs[i] - mh) ** 2 for i in idx)
        b = (sum((hs[i] - mh) * (zs[i] - mz) for i in idx) / sxx
             if sxx > 1e-9 else 0.0)
        a = mz - b * mh
        res = sorted((abs(zs[i] - a - b * hs[i]), i) for i in idx)
        if last:
            return a, b, math.sqrt(sum(r * r for r, _ in res) / n)
        idx = [i for _, i in res[:max(MIN_POINTS, int(n * 0.9))]]


def fit(rect, points, ground):
    """Best roof over `rect` (x0, y0, x1, y1, the roof's own outline).

    points: [(x, y, z above datum)]. Returns {kind, ridge_along,
    pitch_deg, eaves_m, ridge_m, rmse_m, points} or None.
    """
    x0, y0, x1, y1 = rect
    pts = [p for p in points if x0 + EDGE_M < p[0] < x1 - EDGE_M
           and y0 + EDGE_M < p[1] < y1 - EDGE_M and p[2] - ground > 1.8]
    if len(pts) < MIN_POINTS:
        return None
    zs = [p[2] - ground for p in pts]
    run_x = [min(p[0] - x0, x1 - p[0]) for p in pts]
    run_y = [min(p[1] - y0, y1 - p[1]) for p in pts]
    w, d = x1 - x0, y1 - y0
    tries = [("gabled", "x", run_y, d / 2.0), ("gabled", "y", run_x, w / 2.0),
             ("hipped", "x" if w >= d else "y",
              [min(a, b) for a, b in zip(run_x, run_y)], min(w, d) / 2.0)]
    best = None
    for kind, along, hs, run in tries:
        a, b, rmse = _fit(hs, zs)
        if not 0.21 < b < 1.75:            # 12 to 60 degrees
            continue
        if best is None or rmse < best["rmse_m"]:
            best = {"kind": kind, "ridge_along": along,
                    "pitch_deg": math.degrees(math.atan(b)), "eaves_m": a,
                    "ridge_m": a + b * run, "rmse_m": rmse}
    mean = sum(zs) / len(zs)
    flat = math.sqrt(sum((z - mean) ** 2 for z in zs) / len(zs))
    if flat < 0.25 and (best is None or flat < best["rmse_m"] * 1.1):
        best = {"kind": "flat", "ridge_along": None, "pitch_deg": 0.0,
                "eaves_m": mean, "ridge_m": mean, "rmse_m": flat}
    if best is None or best["rmse_m"] > MAX_RMSE_M:
        return None
    return dict(best, points=len(pts))


def apply(bld, surface):
    """Put the measured roof on a freshly built model. Returns the fit.

    `surface` is the sourced {dsm, dtm} raster round the building.
    """
    blk = bld.existing()
    if blk is None or not surface:
        return None
    from . import geodesy
    import osgb
    rings = [bld.traced_ring] + list(bld.attached)
    xs = [p[0] for r in rings for p in r]
    ys = [p[1] for r in rings for p in r]
    rect = (min(xs), min(ys), max(xs), max(ys))
    outline = [{"type": "Polygon", "coordinates": [r]} for r in rings]

    def local(points, pad):
        out = []
        for e, n, z in points:
            lat, lon = osgb.easting_northing_to_latlon(e, n)[:2]
            x, y = bld.from_lonlat(lon, lat)
            if (rect[0] - pad < x < rect[2] + pad
                    and rect[1] - pad < y < rect[3] + pad):
                out.append((x, y, z))
        return out
    ground = sorted(p[2] for p in local(surface.value["dtm"], 2.0))
    if not ground:
        return None
    ground = ground[len(ground) // 2]
    pts = [p for p in local(surface.value["dsm"], 0.0)
           if any(geodesy.point_in_polygon(p[0], p[1], o) for o in outline)]
    got = fit(rect, pts, ground)
    if not got:
        bld.notes.append(
            "The height survey does not show a simple roof shape here, so "
            "the roof is still assumed: set its type and pitch by eye.")
        return None
    blk.roof.update(kind=got["kind"], classification=CLASS_DERIVED,
                    pitch_deg=round(got["pitch_deg"], 1))
    if got["ridge_along"]:
        blk.roof["ridge_along"] = got["ridge_along"]
    bld.notes.append(
        f"Roof read from {got['points']} aircraft height readings: "
        f"{got['kind']}, {got['pitch_deg']:.0f} degrees, ridge "
        f"{got['ridge_m']:.1f} m above ground (this model draws it at "
        f"{bld.ridge_m():.1f} m).")
    return got

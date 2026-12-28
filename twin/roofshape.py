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

import numpy as np

from .provenance import CLASS_DERIVED

MIN_POINTS = 18
MIN_AGREE = 0.66          # of the cells inside the outline
AGREE_M = 0.38            # a cell this close to the shape belongs to it
LOW_M = 1.8               # below this it is not a house roof
SLIDE_M = 2.0             # how far a traced outline may be out
EDGE_M = 0.7              # a 1 m cell on the edge averages roof and garden


def _robust(run, z):
    """(eaves, slope, how many cells agree) of z = eaves + slope * run,
    letting go of chimneys, trees and gutters as it settles."""
    use = z > LOW_M
    a = b = 0.0
    for keep in (1.2, 0.8, 0.55, 0.45, 0.45):
        if use.sum() < 8:
            return 0.0, 0.0, 0, 9.9
        r, h = run[use], z[use]
        vr = r - r.mean()
        ss = float((vr * vr).sum())
        if ss < 1e-6:
            return 0.0, 0.0, 0, 9.9
        b = float((vr * (h - h.mean())).sum() / ss)
        a = float(h.mean() - b * r.mean())
        use = np.abs(z - a - b * run) < keep
    off = np.abs(z - a - b * run)
    near = off < AGREE_M
    return a, b, int(near.sum()), float(
        np.sqrt((off[near] ** 2).mean())) if near.any() else 9.9


def fit(rect, points, ground):
    """Best roof near `rect` (x0, y0, x1, y1, the roof's own outline).

    points: [(x, y, z above datum)], including a margin round the outline.
    A traced outline and an aircraft survey disagree by a metre or two, so
    the outline is slid about until the most cells agree with one plain
    roof shape; cells of garden caught inside it count against it.

    Returns {kind, ridge_along, pitch_deg, eaves_m, ridge_m, rmse_m,
    agree, moved, points} or None.
    """
    p = np.asarray(points, float)
    if len(p) < MIN_POINTS:
        return None
    z = p[:, 2] - ground
    x0, y0, x1, y1 = rect
    w, d = x1 - x0, y1 - y0
    long_way = "x" if w >= d else "y"
    best = None
    steps = np.arange(-SLIDE_M, SLIDE_M + 0.01, 0.5)
    for dx in steps:
        for dy in steps:
            rx = np.minimum(p[:, 0] - x0 - dx, x1 + dx - p[:, 0])
            ry = np.minimum(p[:, 1] - y0 - dy, y1 + dy - p[:, 1])
            on = (rx > EDGE_M) & (ry > EDGE_M)
            n = int(on.sum())
            if n < MIN_POINTS:
                continue
            rx, ry, h = rx[on], ry[on], z[on]
            tries = [("gabled", "x", ry, d / 2.0), ("gabled", "y", rx, w / 2.0),
                     ("hipped", long_way, np.minimum(rx, ry), min(w, d) / 2.0)]
            for kind, along, run, half in tries:
                a, b, agree, rmse = _robust(run, h)
                if not 0.21 < b < 1.75:                # 12 to 60 degrees
                    continue
                score = agree / n - 0.012 * math.hypot(dx, dy)
                if best is None or score > best["score"]:
                    best = {"kind": kind, "ridge_along": along,
                            "pitch_deg": math.degrees(math.atan(b)),
                            "eaves_m": a, "ridge_m": a + b * half,
                            "rmse_m": rmse, "agree": agree / n, "points": n,
                            "moved": (float(dx), float(dy)), "score": score}
            top = h[h > LOW_M]
            if len(top) >= MIN_POINTS:
                m = float(np.median(top))
                near = np.abs(h - m) < 0.25
                score = near.mean() - 0.012 * math.hypot(dx, dy)
                # A shallow pitch is nearly flat; only call it flat when
                # flat explains it better than any slope does.
                if best is None or score > best["score"] + 0.02:
                    best = {"kind": "flat", "ridge_along": None,
                            "pitch_deg": 0.0, "eaves_m": m, "ridge_m": m,
                            "rmse_m": float(h[near].std()),
                            "agree": float(near.mean()), "points": n,
                            "moved": (float(dx), float(dy)), "score": score}
    if best is None or best["agree"] < MIN_AGREE:
        return None
    return best


def apply(bld, surface, got=None):
    """Put the measured roof on a freshly built model. Returns the fit.

    `surface` is the sourced {dsm, dtm} raster round the building. `got`
    is the main roof when parts.py has already found it.
    """
    blk = bld.existing()
    if blk is None or not surface:
        return None
    import osgb

    from . import groundshape
    rings = [bld.traced_ring] + list(bld.attached)
    xs = [p[0] for r in rings for p in r]
    ys = [p[1] for r in rings for p in r]
    rect = (min(xs), min(ys), max(xs), max(ys))

    def local(points, pad):
        out = []
        for e, n, z in points:
            lat, lon = osgb.easting_northing_to_latlon(e, n)[:2]
            x, y = bld.from_lonlat(lon, lat)
            if (rect[0] - pad < x < rect[2] + pad
                    and rect[1] - pad < y < rect[3] + pad):
                out.append((x, y, z))
        return out
    # From the level the ground floor is drawn at. The middle of the plot
    # is another level altogether when the plot is on a hill.
    ground = groundshape.front_level(bld, surface)
    if ground is None:
        return None
    got = got or fit(rect, local(surface.value["dsm"], SLIDE_M), ground)
    if not got:
        bld.notes.append(
            "The height survey does not show a simple roof shape here, so "
            "the roof is still assumed: set its type and pitch by eye.")
        return None
    blk.roof.update(kind=got["kind"], classification=CLASS_DERIVED,
                    pitch_deg=round(got["pitch_deg"], 1))
    if got["ridge_along"]:
        blk.roof["ridge_along"] = got["ridge_along"]
    _meet_the_ridge(bld, blk, got)
    bld.notes.append(
        f"Roof read from {got['points']} aircraft height readings: "
        f"{got['kind']}, {blk.roof['pitch_deg']:.0f} degrees, ridge measured "
        f"{got['ridge_m']:.1f} m above the ground at the front and drawn at "
        f"{bld.ridge_m():.1f} m.")
    return got


def _meet_the_ridge(bld, blk, got):
    """Put the top of the roof at the height it was measured.

    The ridge is the best measured height of the three. The eaves come
    from room heights plus assumed floor and step thicknesses, so they
    give first, within what those rooms allow; then the pitch, within
    what a fit to 1 m cells can be out by."""
    rise = bld.ridge_m() - blk.storeys * blk.storey_height
    run = (rise / math.tan(math.radians(blk.roof["pitch_deg"]))
           if rise > 0 else 0.0)
    rooms = [f.get("height_m") for f in
             (bld.survey or {}).get("floors") or []]
    n = blk.storeys
    if len(rooms) == n and all(rooms):
        low = sum(rooms) + 0.2 * (n - 1)
        high = low + 0.45
    else:
        low, high = 2.35 * n, 3.3 * n
    eaves = min(max(got["ridge_m"] - rise, low), high)
    blk.storey_height = round(eaves / n, 3)
    if run > 0:
        pitch = math.degrees(math.atan((got["ridge_m"] - eaves) / run))
        blk.roof["pitch_deg"] = round(min(max(
            pitch, got["pitch_deg"] - 3.0), got["pitch_deg"] + 3.0), 1)

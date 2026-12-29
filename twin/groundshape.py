"""The real lie of the land round the house, from the same height survey.

The picture used to stand every house on a bowling green. The user looked
at it and said their drive is on a slope, and the survey had measured it
all along: bare-earth heights every metre, good to about 15 cm.

HEIGHT ZERO IS THE GROUND AT THE FRONT WALL, which is where the ground
floor is drawn. Everything here is metres above or below that, in the
building's own frame, and the roof is measured from the same level.
"""
from __future__ import annotations

import math

import numpy as np

HALF_M = 45.0             # how much land round the house is kept
STEP_M = 1.0
STEEP_WORTH_SAYING_M = 0.3


def _grid(points):
    """The survey's cells as a filled array: (e0, n0, heights[n][e])."""
    p = np.asarray(points, float)
    e0, n0 = p[:, 0].min(), p[:, 1].min()
    c = np.rint(p[:, 0] - e0).astype(int)
    r = np.rint(p[:, 1] - n0).astype(int)
    z = np.full((r.max() + 1, c.max() + 1), np.nan)
    z[r, c] = p[:, 2]
    for _ in range(max(z.shape)):              # fill gaps from the edges in
        hole = np.isnan(z)
        if not hole.any():
            break
        q = np.pad(z, 1, constant_values=np.nan)
        near = np.stack([q[:-2, 1:-1], q[2:, 1:-1], q[1:-1, :-2],
                         q[1:-1, 2:]])
        n = (~np.isnan(near)).sum(0)
        mean = np.nansum(near, 0) / np.maximum(n, 1)
        z = np.where(hole & (n > 0), mean, z)
    return e0, n0, z


def _sample(z, x, y):
    """Bilinear, with the edge carried on outwards."""
    x = np.clip(np.asarray(x, float), 0, z.shape[1] - 1.000001)
    y = np.clip(np.asarray(y, float), 0, z.shape[0] - 1.000001)
    i, j = x.astype(int), y.astype(int)
    f, g = x - i, y - j
    return (z[j, i] * (1 - f) * (1 - g) + z[j, i + 1] * f * (1 - g)
            + z[j + 1, i] * (1 - f) * g + z[j + 1, i + 1] * f * g)


def _heights(bld, surface, xs, ys):
    """Bare-earth height above datum at points in the building's frame."""
    import osgb
    e0, n0, z = _grid(surface.value["dtm"])
    en = [osgb.latlon_to_easting_northing(*reversed(bld.to_lonlat(x, y)))
          for x, y in zip(xs, ys)]
    return _sample(z, [e - e0 for e, _ in en], [n - n0 for _, n in en])


def front_level(bld, surface):
    """Height above datum of the ground along the front wall, or None."""
    blk = bld.existing()
    if blk is None or not surface or not surface.value.get("dtm"):
        return None
    xs = np.linspace(blk.x + 0.3, blk.x + blk.width - 0.3, 9)
    ys = np.concatenate([np.full(9, blk.y - 0.4), np.full(9, blk.y - 1.0)])
    return float(np.median(_heights(bld, surface, np.tile(xs, 2), ys)))


def apply(bld, surface):
    """Keep the ground with the building, and say so when it slopes."""
    level = front_level(bld, surface)
    if level is None:
        return None
    blk = bld.existing()
    n = int(2 * HALF_M / STEP_M) + 1
    x0 = blk.x + blk.width / 2.0 - HALF_M
    y0 = blk.y + blk.depth / 2.0 - HALF_M
    gx, gy = np.meshgrid(x0 + np.arange(n) * STEP_M,
                         y0 + np.arange(n) * STEP_M)
    z = _heights(bld, surface, gx.ravel(), gy.ravel()).reshape(n, n) - level
    bld.terrain = {"x0": round(x0, 3), "y0": round(y0, 3), "step": STEP_M,
                   "level_m_aod": round(level, 2),
                   "z": [[round(float(v), 3) for v in row] for row in z]}
    got = slope_to_street(bld)
    if got and abs(got["fall_m"]) >= STEEP_WORTH_SAYING_M:
        way = "falls" if got["fall_m"] > 0 else "rises"
        bld.notes.append(
            f"The ground {way} {abs(got['fall_m']):.1f} m from the front "
            f"wall to the kerb, {got['run_m']:.0f} m away: about 1 in "
            f"{got['one_in']:.0f}. Read from the national height survey, "
            f"so take a level before setting out a drive or drains.")
    return bld.terrain


def at(terrain, x, y):
    """Height of the ground at (x, y); flat at 0 when it is not known."""
    if not terrain:
        return np.zeros(np.shape(x)) if np.ndim(x) else 0.0
    s = terrain["step"]
    v = _sample(np.asarray(terrain["z"], float),
                (np.asarray(x, float) - terrain["x0"]) / s,
                (np.asarray(y, float) - terrain["y0"]) / s)
    return v if np.ndim(x) else float(v)


def slope_to_street(bld):
    """{fall_m, run_m, one_in} straight out from the front, or None."""
    from . import setting
    blk = bld.existing()
    road = setting.front_road(
        (blk.x, blk.y, blk.x + blk.width, blk.y + blk.depth),
        getattr(bld, "setting", None))
    if not road or not getattr(bld, "terrain", None):
        return None
    (_, foot, _), info = road
    half = setting.CARRIAGEWAY_HALF.get(info.get("kind"), 3.0)
    mx = blk.x + blk.width / 2.0
    run = blk.y - foot[1] - half
    if not 2.0 < run < 40.0:
        return None
    fall = at(bld.terrain, mx, blk.y - 0.5) - at(bld.terrain, mx, blk.y - run)
    return {"fall_m": round(fall, 2), "run_m": round(run, 1),
            "one_in": round(run / max(abs(fall), 0.01), 1)}


def for_picture(terrain, pads, step=0.5):
    """The ground a picture stands on: finer, and cut back at the walls.

    pads: [(x0, y0, x1, y1, floor)]. Bare earth under a house is filled in
    from its surroundings, so on a slope it runs through the ground floor.
    Every house is dug in instead: no ground above its floor within a
    metre of the wall, easing back to the survey by three."""
    if not terrain:
        return None
    n = int(round((len(terrain["z"]) - 1) * terrain["step"] / step)) + 1
    gx, gy = np.meshgrid(terrain["x0"] + np.arange(n) * step,
                         terrain["y0"] + np.arange(n) * step)
    z = at(terrain, gx, gy)
    for x0, y0, x1, y1, floor in pads:
        d = np.hypot(np.maximum(np.maximum(x0 - gx, gx - x1), 0),
                     np.maximum(np.maximum(y0 - gy, gy - y1), 0))
        t = np.clip((d - 1.0) / 2.0, 0, 1)
        t = t * t * (3 - 2 * t)
        cut = np.minimum(z, floor - 0.04)
        z = cut * (1 - t) + z * t
    return {"x0": terrain["x0"], "y0": terrain["y0"], "step": step,
            "z": [[round(float(v), 3) for v in row] for row in z]}


def skirt(ring, floor, ground):
    """Brickwork from the floor down to the ground, where it falls away."""
    if not ground:
        return None
    pts = []
    for (ax, ay), (bx, by) in zip(ring, ring[1:] + ring[:1]):
        k = max(1, int(math.hypot(bx - ax, by - ay)))
        pts += [(ax + (bx - ax) * i / k, ay + (by - ay) * i / k)
                for i in range(k)]
    low = float(np.min(at(ground, [p[0] for p in pts], [p[1] for p in pts])))
    if low > floor - 0.05:
        return None
    n, low = len(ring), low - 0.3
    verts = [(x, y, low) for x, y in ring] + [(x, y, floor) for x, y in ring]
    return verts, [(i, (i + 1) % n, n + (i + 1) % n, n + i) for i in range(n)]


def door_steps(x_mid, wall_y, ground, width=1.25):
    """Steps from a front door down to the ground: [(x0,y0,x1,y1,z0,z1)]."""
    out, z, y, tread = [], -0.03, wall_y, 0.95
    for _ in range(10):
        g = at(ground, x_mid, y - tread / 2.0)
        if z - g < 0.10:
            break
        out.append((x_mid - width / 2.0, y - tread, x_mid + width / 2.0, y,
                    g - 0.6, z))
        y, z, tread = y - tread, z - 0.17, 0.30
    return out


def drape(quad, ground, lift, step=0.8):
    """A four-cornered patch laid over the ground: (verts, faces, uvs)."""
    a, b, c, d = (np.asarray(p[:2], float) for p in quad)
    nu = max(1, math.ceil(max(np.linalg.norm(b - a),
                              np.linalg.norm(c - d)) / step))
    nv = max(1, math.ceil(max(np.linalg.norm(d - a),
                              np.linalg.norm(c - b)) / step))
    u, v = np.meshgrid(np.linspace(0, 1, nu + 1), np.linspace(0, 1, nv + 1))
    u, v = u.ravel()[:, None], v.ravel()[:, None]
    p = (a * (1 - u) + b * u) * (1 - v) + (d * (1 - u) + c * u) * v
    z = at(ground, p[:, 0], p[:, 1]) + lift
    w = nu + 1
    faces = [(j * w + i, j * w + i + 1, (j + 1) * w + i + 1, (j + 1) * w + i)
             for j in range(nv) for i in range(nu)]
    return [(round(float(q[0]), 3), round(float(q[1]), 3), round(float(h), 3))
            for q, h in zip(p, z)], faces

"""A paved front: slabs on the slope, a landing, steps and a handrail.

The levels are the surveyed ones. The layout is not: it is what somebody
who can see the house said is there ("all slabs", "steps at the side"),
drawn at ordinary British sizes. Everything comes back as plain meshes, so
the picture and the live 3D show the same thing.
"""
from __future__ import annotations

import math

import numpy as np

from . import groundshape

LANDING_M = 0.95
SLAB_M = 0.76
STEPS_W = 1.15
RISER, GOING = 0.165, 0.29


def _box(x0, y0, x1, y1, z0, z1):
    v = [(x, y, z) for z in (z0, z1)
         for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    return v, [(4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6),
               (3, 0, 4, 7)]


class _Parts:
    def __init__(self):
        self.by = {}

    def add(self, mat, mesh):
        got = self.by.setdefault(mat, {"verts": [], "faces": []})
        k = len(got["verts"])
        got["verts"] += [tuple(round(float(c), 4) for c in v)
                         for v in mesh[0]]
        got["faces"] += [tuple(i + k for i in f) for f in mesh[1]]

    def out(self):
        return [dict(m, mat=k) for k, m in self.by.items()]


def _rail(a, b, r=0.024, sides=8):
    """A round rail between two points."""
    from .house_mesh import tube
    return tube([a, b], r, sides)


def paved(rect, joined, edge_y, ground, steps=0, planters=()):
    """(parts, ground) for a front that is slabbed from wall to kerb.

    edge_y(x) is the back of the pavement. `ground` comes back lowered
    under the slabs, so grass never grows through them. `steps` is how many
    go down the open side, or -1 for as many as the ground needs."""
    x0, y0, x1, _ = rect
    left = "left" not in joined                   # which side is open
    side = -1.0 if left else 1.0
    corner = x0 if left else x1                   # open corner of the house
    party = bool({"left", "right"} & set(joined))
    out = _Parts()
    top = -0.03 if ground else 0.05
    steps = steps if ground else 0             # nothing to go down to
    front = y0 - LANDING_M
    flat = ground or {"x0": x0 - 45, "y0": y0 - 45, "step": 45.0,
                      "z": [[0.0] * 3 for _ in range(3)]}

    # the slab is one plane: what the survey reads across the middle of it,
    # because a metre from the edge it is already averaging in next door
    w = x1 - x0
    xs, ys = np.meshgrid(np.linspace(x0 + 0.25 * w, x1 - 0.1 * w, 9),
                         np.linspace(max(edge_y(x0), edge_y(x1)) + 0.5,
                                     front - 0.3, 12))
    xs, ys = xs.ravel(), ys.ravel()
    A = np.column_stack([np.ones(xs.size), xs, ys])
    c = np.linalg.lstsq(A, groundshape.at(flat, xs, ys), rcond=None)[0]

    def deck(x, y):
        """Top of the slabs, running out to the pavement at the bottom.
        Always below the landing; where the road is higher than the house
        it climbs to it from a metre out, no steeper than 1 in 4."""
        if not ground:
            return 0.03
        z = min(c[0] + c[1] * x + c[2] * y,
                top - 0.10 + 0.25 * max(0.0, front - 1.0 - y))
        t = min(max((y - edge_y(x)) / 1.6, 0.0), 1.0)
        return z * t + groundshape.at(flat, x, y) * (1 - t) + 0.03 * (1 - t)

    # slabs, each a hair out of true, with open joints
    a, b = x0, x1
    nx = max(1, round((b - a) / SLAB_M))
    sx, k = (b - a) / nx, 0
    for i in range(nx):
        y, xa, xb = front, a + i * sx + 0.011, a + (i + 1) * sx - 0.011
        while y > edge_y((xa + xb) / 2.0) + 0.05:
            k += 1
            ya = y - 0.011
            low = max(edge_y(xa), edge_y(xb)) if y - SLAB_M < max(
                edge_y(xa), edge_y(xb)) else y - SLAB_M
            yb = low + 0.011
            if ya - yb < 0.08:
                break
            tilt = 0.003 * math.sin(k * 12.9898)
            q = [(xa, yb), (xb, yb), (xb, ya), (xa, ya)]
            v = [(x, yy, deck(x, yy) + tilt * (1 if j in (0, 1) else -0.4))
                 for j, (x, yy) in enumerate(q)]
            v = [(x, yy, z - 0.05) for x, yy, z in v] + v
            out.add("slab", (v, _box(0, 0, 1, 1, 0, 1)[1]))
            # what shows in the joints: a bed under each slab, sagging where
            # it sags, so it cannot come up through the middle
            out.add("joint", ([
                (x, yy, deck(x, yy) - 0.026) for x, yy in (
                    (xa - 0.011, yb - 0.011), (xb + 0.011, yb - 0.011),
                    (xb + 0.011, ya + 0.011), (xa - 0.011, ya + 0.011))],
                [(0, 1, 2, 3)]))
            y -= SLAB_M
    # a level landing along the front, where the doors open
    open_x = corner + side * (STEPS_W + 0.1 if steps else 0.0)
    la, lb = min(open_x, x0 if left else x1), max(x1 if left else x0, open_x)
    dig = (min(deck(corner, front), -0.2) - 0.8) if ground else -0.1
    out.add("slab", _box(la, front, lb, y0,
                         dig, top))

    # kerb holding the open edge up where the ground is lower beyond it
    m = 12 if ground else 0
    for i in range(m):
        ya = front + (edge_y(corner) - front) * i / m
        yb = front + (edge_y(corner) - front) * (i + 1) / m
        za, zb = deck(corner, ya) + 0.05, deck(corner, yb) + 0.05
        xa, xb = sorted((corner, corner + side * 0.10))
        v = [(xa, yb, zb - 1.4), (xb, yb, zb - 1.4), (xb, ya, za - 1.4),
             (xa, ya, za - 1.4), (xa, yb, zb), (xb, yb, zb), (xb, ya, za),
             (xa, ya, za)]
        out.add("slab", (v, _box(0, 0, 1, 1, 0, 1)[1]))

    foot = None
    if steps:
        # down to the lower ground beside, not to the slope they hold back
        beyond = corner + side * 2.0
        xa, xb = sorted((corner + side * 0.10, open_x))
        rail_x = open_x + side * 0.04
        y, z, rail = front, top - RISER, [(front + 0.75, top), (front, top)]
        # one riser is the drop off the last tread, so N steps, N - 1 treads
        for _ in range(14 if steps < 0 else steps - 1):
            if steps < 0 and z < groundshape.at(flat, beyond,
                                                y - GOING) + 0.05:
                break
            out.add("slab", _box(xa, y - GOING, xb, y, z - 0.9, z))
            rail.append((y - GOING, z))
            y, z = y - GOING, z - RISER
        foot, low = y, z
        if len(rail) > 3:
            (ya, za), (yb, zb) = rail[1], rail[-1]
            for h in (0.92, 0.80):
                out.add("white", _rail((rail_x, front + 0.7, top + h),
                                       (rail_x, ya, za + h)))
                out.add("white", _rail((rail_x, ya, za + h),
                                       (rail_x, yb, zb + h)))
            for t in (0.0, 0.5, 1.0):
                py, pz = ya + (yb - ya) * t, za + (zb - za) * t
                out.add("timber", _box(rail_x - 0.045, py - 0.045,
                                       rail_x + 0.045, py + 0.045,
                                       pz - 1.0, pz + 0.90))
            # brick wall holding up the outside of the flight
            for i in range(4):
                p = ya + (yb - ya) * i / 4.0
                q = ya + (yb - ya) * (i + 1) / 4.0
                h = za + (zb - za) * i / 4.0
                wa, wb = sorted((open_x, open_x + side * 0.11))
                out.add("wall", _box(wa + side * 0.10, q, wb + side * 0.10, p,
                                     h - 1.8, h + 0.12))
        # a boarded gate beside the house, on the landing
        ga, gb = sorted((corner + side * 0.03, open_x))
        boards = max(6, round((gb - ga) / 0.115))
        for i in range(boards):
            p = ga + (gb - ga) * i / boards
            q = ga + (gb - ga) * (i + 1) / boards - 0.006
            out.add("timber", _box(p, y0 - 0.03 + 0.006 * (i % 2), q,
                                   y0 + 0.02, top, top + 1.92))

    if party:
        # the wall between the two fronts, stepping down with the slope
        line = x1 if left else x0
        reach = front + 0.35
        end = edge_y(line) + 0.25
        n = max(2, round((reach - end) / 1.35))
        for i in range(n):
            ya, yb = (reach + (end - reach) * j / n for j in (i, i + 1))
            mid = (ya + yb) / 2.0
            h = max(deck(line, mid), groundshape.at(flat, line, mid)) + 0.62
            wa, wb = line - 0.11, line + 0.11
            out.add("wall", _box(wa, yb, wb, ya, h - 1.9, h))
            out.add("soldier", _box(wa - 0.012, yb - 0.012, wb + 0.012, ya,
                                    h, h + 0.10))

    for q in planters:                      # three to a big window
        xs = sorted((q[0][0], q[1][0]))
        for t in (0.05, 0.5, 0.95) if xs[1] - xs[0] > 1.5 else (0.5,):
            x, y, v = xs[0] + (xs[1] - xs[0]) * t, y0 - 0.32, []
            for r, z in ((0.15, top), (0.21, top + 0.42), (0.18, top + 0.42),
                         (0.17, top + 0.36)):
                v += [(x - r, y - r, z), (x + r, y - r, z),
                      (x + r, y + r, z), (x - r, y + r, z)]
            out.add("planter", (v, [
                (4 * k + i, 4 * k + (i + 1) % 4, 4 * k + 4 + (i + 1) % 4,
                 4 * k + 4 + i) for k in range(3) for i in range(4)]))
            out.add("joint", (v[12:16], [(0, 1, 2, 3)]))

    if ground:
        s = ground["step"]
        z = np.array(ground["z"], float)
        gx, gy = np.meshgrid(ground["x0"] + np.arange(z.shape[1]) * s,
                             ground["y0"] + np.arange(z.shape[0]) * s)
        e = np.vectorize(edge_y)(gx)
        on = (gx > a - s) & (gx < b + 0.3 * s) & (gy < y0) & (gy > e)
        for j, i in zip(*np.nonzero(on)):
            x = min(max(gx[j, i], a), b)
            z[j, i] = min(z[j, i], deck(x, min(gy[j, i], front)) - 0.16)
        if steps:
            xa, xb = sorted((corner, open_x + side * 0.2))
            on = (gx > xa - 0.3 * s) & (gx < xb + 0.3 * s) & (gy < y0) \
                & (gy > e)
            z = np.where(on, np.minimum(z, groundshape.at(
                flat, np.full(gx.shape, corner + side * 2.0), gy)), z)
            if steps > 0:
                # A stated number of steps reaches the bottom of the flight,
                # and the path runs from there to the pavement.
                run = np.clip((gy - e) / np.maximum(foot - e, 0.1), 0.0, 1.0)
                path = groundshape.at(flat, gx, e) * (1 - run) + low * run
                z = np.where(on, path, z)
        ground = dict(ground, z=[[round(float(v), 3) for v in r] for r in z])
    return out.out(), ground, foot

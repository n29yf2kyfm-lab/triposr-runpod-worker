"""A house in the parts it is really made of.

One outline on the map can hold a two-storey house, a flat-roofed side
extension and a single-storey kitchen across the back. Drawing all of it
two storeys high under one roof is wrong in every direction, and no roof
fits it either. The 1 m height survey shows where each part starts: the
main roof is found first, as the largest rectangle whose heights follow
one plain roof, and what is left of the outline is divided by height.

Plan positions come from the map outline, heights and joints from the
survey, so every part is DERIVED and says so. Nothing is split when one
roof explains the whole outline.
"""
from __future__ import annotations

import math

import numpy as np

from . import groundshape, roofshape
from .provenance import CLASS_DERIVED

EAVES_M = 0.30            # how far a roof is drawn beyond the walls
TRACE_M = 0.25            # how far an outline is traced beyond the walls
TWO_UP_M = 4.05           # higher than this is two storeys
BUILT_M = 1.8
MIN_PART_M2 = 2.5
MIN_SIDE_M = 0.9
MAX_PARTS = 5


def _inside(ring, x, y):
    """Vectorised point in polygon."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    hit = np.zeros(x.shape, bool)
    for (ax, ay), (bx, by) in zip(ring, ring[1:] + ring[:1]):
        if ay == by:
            continue
        hit ^= ((ay > y) != (by > y)) & (
            x < (bx - ax) * (y - ay) / (by - ay) + ax)
    return hit


def _line_up(rings, p):
    """(dx, dy) that lays the traced outlines on the measured building."""
    built = p[:, 2] > BUILT_M
    best = (-1e9, 0.0, 0.0)
    for dx in np.arange(-2.0, 2.01, 0.25):
        for dy in np.arange(-2.0, 2.01, 0.25):
            on = np.zeros(len(p), bool)
            for r in rings:
                on |= _inside(r, p[:, 0] - dx, p[:, 1] - dy)
            s = (on & built).sum() - (on & ~built).sum() \
                - 1.5 * math.hypot(dx, dy)
            if s > best[0]:
                best = (s, float(dx), float(dy))
    return best[1:]


def _main(p, W, D, joined, want_m2, want_d=None):
    """The largest rectangle, as walls, whose heights are one plain roof.

    An attached house is half of a roof that runs on through the party
    wall, so both halves are fitted together."""
    left, right = "left" in joined, "right" in joined
    best = None

    def score(x0, w, y0, d):
        a = x0 - (w if left and not right else 0.0 if left else EAVES_M)
        b = x0 + w + (w if right and not left else 0.0 if right else EAVES_M)
        if left and not right:
            a -= EAVES_M
        if right and not left:
            b += EAVES_M
        c, e = y0 - EAVES_M, y0 + d + EAVES_M
        rx = np.minimum(p[:, 0] - a, b - p[:, 0])
        if left and right:
            rx = np.full(len(p), 99.0)
        ry = np.minimum(p[:, 1] - c, e - p[:, 1])
        on = (rx > 0.35) & (ry > 0.35) & (p[:, 0] > a) & (p[:, 0] < b)
        n = int(on.sum())
        if n < roofshape.MIN_POINTS:
            return None
        rx, ry, h = rx[on], ry[on], p[on, 2]
        tries = [("gabled", "x", ry, (e - c) / 2.0)]
        if not (left or right):
            tries.append(("gabled", "y", rx, (b - a) / 2.0))
        if not (left and right):
            tries.append(("hipped", "x" if b - a >= e - c else "y",
                          np.minimum(rx, ry), min(b - a, e - c) / 2.0))
        got = None
        for kind, along, run, half in tries:
            z, s, agree, rmse = roofshape._robust(run, h)
            if not 0.21 < s < 1.75 or z < TWO_UP_M:
                continue
            value = agree - 1.5 * (n - agree)
            if want_m2:                    # a nudge, not a rule
                value -= 25.0 * abs(w * d - want_m2) / want_m2
            if want_d:
                value -= 4.0 * abs(d - want_d)
            if got is None or value > got["value"]:
                got = {"value": value, "kind": kind, "ridge_along": along,
                       "pitch_deg": math.degrees(math.atan(s)), "eaves_m": z,
                       "ridge_m": z + s * half, "rmse_m": rmse,
                       "agree": agree / n, "points": n, "moved": (0.0, 0.0),
                       "walls": (x0, y0, w, d)}
        return got

    def consider(ws, ds, y0s, x0s):
        nonlocal best
        for w in ws:
            for x0 in x0s(w):
                if x0 < -0.6 or x0 + w > W + 0.6:
                    continue
                for d in ds:
                    for y0 in y0s:
                        if d < 4.5 or y0 + d > D + 0.6:
                            continue
                        got = score(x0, w, y0, d)
                        if got and (best is None
                                    or got["value"] > best["value"]):
                            best = got

    def along(w):
        if left:
            return [0.0]
        if right:
            return [W - w]
        return np.arange(0.0, W - w + 0.01, 0.5)
    one = left and right
    consider([W] if one else np.arange(4.0, W + 0.01, 0.5),
             np.arange(5.0, D + 0.01, 0.5), np.arange(0.0, 2.6, 0.5), along)
    if best is None:
        return None
    x0, y0, w, d = best["walls"]
    fine = (-0.25, 0.0, 0.25)

    def near(v):
        return along(v) if left or right else [x0 + k for k in fine]
    consider([w] if one else [w + k for k in fine], [d + k for k in fine],
             [y0 + k for k in fine], near)
    return best if best["agree"] >= roofshape.MIN_AGREE else None


def _lines(fixed, lo, hi, step=0.5):
    """Grid lines through every fixed line, about `step` apart."""
    keep = []
    for v in sorted(fixed):
        if lo - 1e-6 <= v <= hi + 1e-6 and (not keep or v - keep[-1] > 0.3):
            keep.append(v)
    out = []
    for a, b in zip(keep, keep[1:]):
        n = max(1, round((b - a) / step))
        out += [a + (b - a) * k / n for k in range(n)]
    return np.array(out + keep[-1:])


def _biggest(mask, xs, ys, min_side):
    """(area, i0, i1, j0, j1) of the largest all-true rectangle."""
    total = np.zeros((mask.shape[0] + 1, mask.shape[1] + 1), int)
    total[1:, 1:] = mask.cumsum(0).cumsum(1)
    best = None
    for j0 in range(mask.shape[0]):
        for j1 in range(j0 + 1, mask.shape[0] + 1):
            if ys[j1] - ys[j0] < min_side:
                continue
            for i0 in range(mask.shape[1]):
                for i1 in range(i0 + 1, mask.shape[1] + 1):
                    if xs[i1] - xs[i0] < min_side:
                        continue
                    n = (total[j1, i1] - total[j0, i1] - total[j1, i0]
                         + total[j0, i0])
                    if n < (j1 - j0) * (i1 - i0):
                        break                       # wider only gets worse
                    a = (xs[i1] - xs[i0]) * (ys[j1] - ys[j0])
                    if best is None or a > best[0] + 1e-9:
                        best = (a, i0, i1, j0, j1)
    return best


def _roof(p, box, two_up):
    """({roof}, height of its low edge) read off the cells over one part."""
    x0, y0, x1, y1 = box
    ix, iy = ((0.8 if v > 2.4 else v / 3.0) for v in (x1 - x0, y1 - y0))
    on = ((p[:, 0] > x0 + ix) & (p[:, 0] < x1 - ix)
          & (p[:, 1] > y0 + iy) & (p[:, 1] < y1 - iy)
          & (p[:, 2] > (TWO_UP_M if two_up else BUILT_M)))
    if not on.any():
        return {"kind": "flat"}, None
    q = p[on]
    if not two_up:                  # the edge of a taller wall next to it
        q = q[q[:, 2] < TWO_UP_M] if (q[:, 2] < TWO_UP_M).any() else q
    mid = float(np.median(q[:, 2]))
    if len(q) >= 6 and not two_up:
        # one row of cells says nothing about the slope across it
        X, Y = (q[:, i] * (np.ptp(q[:, i]) > 0.9) for i in (0, 1))
        A = np.column_stack([np.ones(len(q)), X, Y])
        a, bx, by = np.linalg.lstsq(A, q[:, 2], rcond=None)[0]
        s, along = (by, "x") if abs(by) >= abs(bx) else (bx, "y")
        fits = np.abs(A @ (a, bx, by) - q[:, 2]) < 0.3
        if 0.12 < abs(s) < 0.9 and fits.mean() > 0.7:
            low = float(min(a + bx * x + by * y for x, y in (
                (x0, y0), (x1, y0), (x0, y1), (x1, y1)))
                if along == "x" and abs(bx) < 0.02 else
                mid - abs(s) * ((y1 - y0) if along == "x"
                                else (x1 - x0)) / 2.0)
            return {"kind": "monopitch", "ridge_along": along,
                    "high_side": "max" if s > 0 else "min",
                    "pitch_deg": round(math.degrees(math.atan(abs(s))), 1)
                    }, max(low, 2.0)
    return {"kind": "flat"}, mid


def _name(box, main, two_up):
    x0, y0, x1, y1 = box
    mx0, my0, mx1, my1 = main
    across = min(x1, mx1) - max(x0, mx0)
    where = ("rear" if y0 >= my1 - 0.3 and across > 0.3 else
             "front" if y1 <= my0 + 0.3 else "side")
    return f"{'Two' if two_up else 'Single'}-storey {where} part"


def apply(bld, surface):
    """Divide a freshly built model into its real parts.

    Returns the main roof as roofshape.fit would, or None when the house
    is one plain block or the heights do not say."""
    from .model import Block, move_origin, polygon_area_m
    blk = bld.existing()
    if (blk is None or not surface or not surface.value.get("dsm")
            or blk.storeys < 2 or len(bld.blocks) != 1
            or {"front", "rear"} & set(bld.party_edges)):
        return None
    ground = groundshape.front_level(bld, surface)
    if ground is None:
        return None
    import osgb
    ring = [tuple(q) for q in bld.traced_ring]
    if ring[0] == ring[-1]:
        ring = ring[:-1]
    rings = [ring] + [[tuple(q) for q in r] for r in bld.attached]
    # half of a pair can only be read with room for the other half
    lo = (min(q[0] for q in ring) - blk.width - 3, min(q[1] for q in ring) - 3)
    hi = (max(q[0] for q in ring) + blk.width + 3, max(q[1] for q in ring) + 3)
    p = []
    for e, n, z in surface.value["dsm"]:
        lat, lon = osgb.easting_northing_to_latlon(e, n)[:2]
        x, y = bld.from_lonlat(lon, lat)
        if lo[0] < x < hi[0] and lo[1] < y < hi[1]:
            p.append((x, y, z - ground))
    if len(p) < roofshape.MIN_POINTS:
        return None
    p = np.array(p)
    dx, dy = _line_up(rings, p)
    p = p - np.array([dx, dy, 0.0])

    W, D = blk.width, blk.depth
    outline = polygon_area_m(ring)
    cells = p[_inside(ring, p[:, 0], p[:, 1])]
    low = float((cells[:, 2] < TWO_UP_M).mean()) * outline if len(cells) \
        else 0.0
    if low < 0.12 * outline and abs(outline - W * D) < 0.06 * W * D and \
            roofshape.fit((0, 0, W, D), p, 0.0):
        return None                         # one roof explains all of it
    fl = (bld.survey or {}).get("floors") or []
    want = fl[0].get("area_m2") if fl else None
    want = want * 1.22 if want else None                  # and its walls
    # the assessor taped the shared wall from inside; add the outside walls
    party = fl[0].get("party_wall_m") if fl and bld.party_edges else None
    got = _main(p, W, D, set(bld.party_edges), want,
                party + 0.6 if party else None)
    if not got:
        return None
    x0, y0, w, d = (float(v) for v in got["walls"])
    if w * d > 0.93 * outline:
        return None
    if y0 < 0.8:                            # flush with the traced front
        y0 = TRACE_M
    x1, y1 = x0 + w, y0 + d
    main = (x0, y0, x1, y1)

    # the rest of the outline, brought in from the roof edge to the walls
    side_l = 0.0 if "left" in bld.party_edges else TRACE_M
    side_r = 0.0 if "right" in bld.party_edges else TRACE_M
    X = [min(q[0] for q in ring) + side_l, max(q[0] for q in ring) - side_r]
    Y = [min(min(q[1] for q in ring) + TRACE_M, y0),
         max(q[1] for q in ring) - TRACE_M]
    if abs(X[0] - x0) < 0.5:
        X[0] = x0
    if abs(X[1] - x1) < 0.5:
        X[1] = x1
    if abs(Y[1] - y1) < 0.5:
        Y[1] = y1
    xs = _lines([x0, x1, *X] + [q[0] for q in ring
                                if min(abs(q[0] - v) for v in
                                       (x0, x1, *X)) > 0.6], X[0], X[1])
    ys = _lines([y0, y1, *Y] + [q[1] for q in ring
                                if min(abs(q[1] - v) for v in
                                       (y0, y1, *Y)) > 0.6], Y[0], Y[1])
    if len(xs) < 2 or len(ys) < 2:
        return None
    cx, cy = np.meshgrid((xs[1:] + xs[:-1]) / 2.0, (ys[1:] + ys[:-1]) / 2.0)
    free = _inside(ring, cx, cy) & ~(
        (cx > x0) & (cx < x1) & (cy > y0) & (cy < y1))
    # Beside a taller wall a 1 m cell is half wall, and at the outside edge
    # it is half garden: look a little away from both.
    look_x = cx + np.where(cx > x1, 0.35, np.where(cx < x0, -0.35, 0.0))
    look_y = cy + np.where(cy > y1, 0.35, np.where(cy < y0, -0.35, 0.0))
    look_x = np.clip(look_x, min(X[0] + 0.8, x0 + 0.8),
                     max(X[1] - 0.8, x1 - 0.8))
    look_y = np.clip(look_y, Y[0] + 0.8, Y[1] - 0.8)
    far = (p[:, 0][:, None] - look_x.ravel()[None]) ** 2 + (
        p[:, 1][:, None] - look_y.ravel()[None]) ** 2
    pick = np.argsort(far, axis=0)[:3]
    h = np.median(p[:, 2][pick], axis=0).reshape(cx.shape)

    # one odd cell (an aerial, a gutter) must not cut a part in two
    def around(m):
        q = np.pad(m.astype(int), 1)
        return sum(q[1 + j:q.shape[0] - 1 + j, 1 + i:q.shape[1] - 1 + i]
                   for j in (-1, 0, 1) for i in (-1, 0, 1))
    tall = free & (h > TWO_UP_M)
    tall |= free & (2 * around(tall) > around(free))
    found = []
    for two_up in (True, False):
        mask = tall.copy() if two_up else free.copy()
        while len(found) < MAX_PARTS:
            hit = _biggest(mask, xs, ys, 1.4 if two_up else MIN_SIDE_M)
            if not hit or hit[0] < MIN_PART_M2:
                break
            _, i0, i1, j0, j1 = hit
            mask[j0:j1, i0:i1] = free[j0:j1, i0:i1] = False
            found.append((two_up, (float(xs[i0]), float(ys[j0]),
                                   float(xs[i1]), float(ys[j1])),
                          float(np.median(h[j0:j1, i0:i1]))))
    if not found:
        return None

    move_origin(bld, x0, y0)
    blk.x = blk.y = 0.0
    blk.width, blk.depth = round(w, 3), round(d, 3)
    for k, (two_up, box, about) in enumerate(found, 1):
        n = blk.storeys if two_up else 1
        roof, top = _roof(p, box, two_up)
        top = max(top or about, 2.2 * n)     # too narrow for a clean cell
        roof.update(overhang=0.1, classification=CLASS_DERIVED)
        bld.blocks.append(Block(
            id=f"part{k}", name=_name(box, main, two_up),
            x=round(box[0] - x0, 3), y=round(box[1] - y0, 3),
            width=round(box[2] - box[0], 3), depth=round(box[3] - box[1], 3),
            storeys=n, storey_height=round(top / n, 3),
            classification=CLASS_DERIVED, roof=roof,
            note="position from the map outline, height from the national "
                 "height survey"))
    bld.notes = [n for n in bld.notes
                 if not n.startswith("The surveyed outline measures")]
    bld.notes.append(
        f"Read as {len(found) + 1} parts from the heights: a "
        f"{blk.width:.1f} x {blk.depth:.1f} m main house, and "
        + ", ".join(f"a {b.name.lower()} {b.width:.1f} x {b.depth:.1f} m"
                    for b in bld.blocks[1:])
        + ". Good to about half a metre: check with a tape before ordering.")
    said = (bld.survey or {}).get("floor_area_m2")
    if said and abs(bld.gia() - said) > 0.08 * said:
        bld.notes.append(
            f"The energy survey counted {said:.0f} m2 inside and these parts "
            f"make {bld.gia():.0f} m2. Assessors leave out garages and some "
            f"conservatories; if there is neither, a wall is out.")
    return got

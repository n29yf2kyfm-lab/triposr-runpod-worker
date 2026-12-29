"""What stands round the house in a picture of it.

FROM THE MAP: the line of the street, the neighbouring buildings and how
far each is from this one. MADE UP, and captioned as such: the garden,
hedges, trees, fence and paving. Plain numbers in the building frame, so
it can be checked without rendering.
"""
from __future__ import annotations

import math

CARRIAGEWAY_HALF = {"residential": 2.6, "living_street": 2.4,
                    "unclassified": 2.8, "tertiary": 3.2}
PAVEMENT_M = 1.8


def from_map(bld, roads=None, neighbours=()):
    """The mapped surroundings, turned into this building's own frame."""
    def ring(f):
        g = f["geometry"]
        r = (g["coordinates"][0] if g["type"] == "Polygon"
             else g["coordinates"][0][0])
        return [[round(v, 2) for v in bld.from_lonlat(p[0], p[1])] for p in r]
    rings = [ring(f) for f in neighbours]
    # nearest first: they are the ones a picture will show
    rings.sort(key=lambda r: math.hypot(sum(p[0] for p in r) / len(r),
                                        sum(p[1] for p in r) / len(r)))
    return {"roads": [{"name": r.get("name"), "kind": r.get("kind"),
                       "line": [[round(v, 2) for v in
                                 bld.from_lonlat(p[0], p[1])]
                                for p in r["line"]]} for r in roads or []],
            "neighbours": rings[:30]}


def _near(line, x, y):
    """(distance, nearest point, unit direction) of a polyline."""
    best = None
    for a, b in zip(line, line[1:]):
        vx, vy = b[0] - a[0], b[1] - a[1]
        L2 = vx * vx + vy * vy
        if not L2:
            continue
        t = max(0.0, min(1.0, ((x - a[0]) * vx + (y - a[1]) * vy) / L2))
        px, py = a[0] + t * vx, a[1] + t * vy
        d = math.hypot(px - x, py - y)
        if best is None or d < best[0]:
            L = math.sqrt(L2)
            best = (d, (px, py), (vx / L, vy / L))
    return best


def _strip(a, b, o0, o1):
    """The four corners between offsets o0 and o1 right of a -> b."""
    L = math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
    n = ((b[1] - a[1]) / L, -(b[0] - a[0]) / L)
    return [(a[0] + n[0] * o0, a[1] + n[1] * o0),
            (b[0] + n[0] * o0, b[1] + n[1] * o0),
            (b[0] + n[0] * o1, b[1] + n[1] * o1),
            (a[0] + n[0] * o1, a[1] + n[1] * o1)]


def front_road(rect, mapped):
    """((distance, nearest point, direction), road) in front, or None."""
    x0, y0, x1, _ = rect
    mid = ((x0 + x1) / 2.0, y0)
    road = None
    for r in (mapped or {}).get("roads") or []:
        if len(r["line"]) < 2:
            continue
        got = _near(r["line"], *mid)
        # It has to be in FRONT, and roughly along the front.
        if got and got[1][1] < y0 - 3.0 and abs(got[2][0]) > 0.6 \
                and (road is None or got[0] < road[0][0]):
            road = (got, r)
    return road


def garden(rect, joined, mapped, door_x=None, seed_rects=(), look=None):
    """Everything outside the walls, for blender_script.

    rect: the house. joined: its party edges. mapped: from_map().
    """
    x0, y0, x1, y1 = rect
    W = x1 - x0
    mid = (x0 + W / 2.0, y0)
    road = front_road(rect, mapped)
    if road:
        (_, foot, along), info = road
        half = CARRIAGEWAY_HALF.get(info.get("kind"), 3.0)
        slope = along[1] / along[0]
        line = info["line"]
    else:
        half, slope = 2.6, 0.0
        foot = (mid[0], y0 - 10.0)
        line = [[mid[0] - 80, foot[1]], [mid[0] + 80, foot[1]]]
    perp = math.cos(math.atan(slope))
    pave = max(0.9, min(PAVEMENT_M, (y0 - foot[1]) * perp - half - 2.5))

    def road_y(x):
        return foot[1] + slope * (x - foot[0])

    def edge_y(x):                     # back of the pavement
        return road_y(x) + (half + pave) / perp

    free_left = "left" not in joined
    side = -1.0 if free_left else 1.0
    wall = x0 if free_left else x1
    gap = 2.6
    for r in seed_rects:
        g = (x0 - r[2]) if free_left else (r[0] - x1)
        if g > 0.8 and r[1] < y1 and r[3] > y0:
            gap = min(gap, max(0.9, g / 2.0))
    out_x = wall + side * gap                       # side boundary
    inner = wall - side * max(0.7, 2.75 - gap)      # inside of the drive
    if door_x is not None:
        inner = (max(inner, door_x + 0.7) if free_left
                 else min(inner, door_x - 0.7))
    far = x1 if free_left else x0

    look = look or {}
    slabs = look.get("front") == "slabs"
    blocks = look.get("front") == "blocks"         # paved right across
    # planting stands clear of a bay or a porch
    out_m = 0.65 if (look.get("bay") not in (None, "no")
                     or look.get("porch") == "enclosed") else 0.0
    white_gates = look.get("side_gate") == "white" and gap > 1.6
    steps = look.get("side_steps") if slabs else None
    steps = {None: 0, "no": 0, "yes": -1}.get(steps) if not str(
        steps).isdigit() else int(steps)          # -1: as many as it takes
    if steps:                          # frontage.py draws gate and landing
        out_x = wall + side * 1.3

    def quad(a, b, near_y=y0):
        a, b = min(a, b), max(a, b)
        return [(a, edge_y(a)), (b, edge_y(b)), (b, near_y), (a, near_y)]

    roads = []
    for a, b in zip(line, line[1:]):
        if math.hypot(b[0] - a[0], b[1] - a[1]) < 0.2 \
                or min(math.hypot(p[0] - mid[0], p[1] - mid[1])
                       for p in (a, b)) > 160:
            continue
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        n = ((b[1] - a[1]) / L, -(b[0] - a[0]) / L)

        def off(p, o):
            return (p[0] + n[0] * o, p[1] + n[1] * o)
        roads.append({
            "carriageway": _strip(a, b, -half, half),
            "pavements": [_strip(a, b, half, half + pave),
                          _strip(a, b, -half - pave, -half)],
            "kerbs": [(off(a, half), off(b, half)),
                      (off(a, -half), off(b, -half))], "raised": True})

    bed = 0.65
    other = far + (far - inner)                     # next door, mirrored
    hedge_y = 0.36
    lo, hi = min(inner, far), max(inner, far)
    g = {"roads": roads, "drive": [] if slabs else [quad(out_x, inner)],
         "paving": [], "lawns": [], "hedges": [], "shrubs": [],
         "fences": [], "trees": [], "gates": [], "edge_y": edge_y,
         "steps": steps, "blocks": blocks,
         "slabs": slabs, "planters": look.get("planters") == "yes"}
    # the drive carries on beside the house to a gate
    gate_y = y0 + 1.2
    if not steps:
        g["drive"].append([(min(out_x, wall), y0), (max(out_x, wall), y0),
                           (max(out_x, wall), gate_y),
                           (min(out_x, wall), gate_y)])
    if blocks:
        g["drive"].append(quad(inner, far))
    elif not slabs:
        g["lawns"].append(quad(lo + 0.05, hi - 0.05, y0 - bed - out_m))
        a, b = sorted((inner, far))
        g["hedges"].append({"from": (a, edge_y(a) + hedge_y),
                            "to": (b, edge_y(b) + hedge_y),
                            "height": 0.92, "thick": 0.55})
    # the plot on the open side has a front garden too
    a, b = sorted((out_x + side * 0.15, out_x + side * 9.0))
    g["lawns"].append(quad(a, b, y0 + 1.0))
    a, b = sorted((out_x + side * 3.2, out_x + side * 9.0))
    g["hedges"].append({"from": (a, edge_y(a) + hedge_y),
                        "to": (b, edge_y(b) + hedge_y),
                        "height": 0.8, "thick": 0.5})
    if joined:
        g["drive"].append(quad(2 * far - out_x, other))
        a, b = sorted((far, other))
    if joined and blocks:
        g["drive"].append(quad(a, b))
    elif joined:
        g["lawns"].append(quad(a + 0.05, b, y0 - bed - out_m))
        g["hedges"].append({"from": (a, edge_y(a) + hedge_y),
                            "to": (b, edge_y(b) + hedge_y),
                            "height": 1.02, "thick": 0.55})
        if not slabs:                  # else a wall stands there
            g["hedges"].append({"from": (far, y0 - 0.5),
                                "to": (far, edge_y(far) + 0.7),
                                "height": 0.85, "thick": 0.42})
    n = max(2, int((hi - lo) / 0.75))
    for i in range(0 if slabs or blocks else n):
        x = lo + (hi - lo) * (i + 0.5) / n
        g["shrubs"].append((round(x, 2), y0 - 0.42 - out_m,
                            0.24 + 0.09 * math.sin(i * 2.4 + 1)))
    g["fences"] += [((out_x, y0 + 0.05 if steps else y0 - 0.2),
                     (out_x, y1 + 11.0)),
                    ((min(out_x, far), y1 + 11.0), (max(out_x, far),
                                                    y1 + 11.0))]
    if white_gates and not steps:
        a, b = sorted((out_x, wall))
        g["gates"].append({"from": (a, gate_y), "to": (b, gate_y),
                           "pier": "left" if free_left else "right"})
    elif not steps:
        g["fences"].append(((out_x, gate_y), (wall, gate_y))
                           if free_left else ((wall, gate_y), (out_x, gate_y)))
    g["paving"].append([(x0, y1), (x1, y1), (x1, y1 + 2.7), (x0, y1 + 2.7)])
    g["lawns"].append([(min(out_x, far), y1 + 2.7), (max(out_x, far), y1 + 2.7),
                       (max(out_x, far), y1 + 10.9),
                       (min(out_x, far), y1 + 10.9)])
    solid = [rect, *seed_rects]
    for i in range(120):
        t, r = i * 2.399963, 16.0 + 0.95 * i
        x, y = mid[0] + r * math.cos(t), (y0 + y1) / 2 + r * math.sin(t)
        s = 0.72 + 0.34 * (0.5 + 0.5 * math.sin(i * 5.7))
        if any(q[0] - 4 < x < q[2] + 4 and q[1] - 4 < y < q[3] + 4
               for q in solid):
            continue
        if _near(line, x, y)[0] < half + pave + 3.0:
            continue
        g["trees"].append((round(x, 2), round(y, 2), round(s, 2)))
    for i in range(170):                 # the far side of everything
        t, r = i * 2.399963, 75.0 + 0.55 * i
        x, y = mid[0] + r * math.cos(t), (y0 + y1) / 2 + r * math.sin(t)
        if (_near(line, x, y)[0] > half + pave + 6.0
                and not any(q[0] - 5 < x < q[2] + 5 and q[1] - 5 < y < q[3] + 5
                            for q in solid)):
            g["trees"].append((round(x, 2), round(y, 2),
                               round(1.15 + 0.4 * math.sin(i * 3.1), 2)))
    g["free_left"] = free_left
    return g


def street_camera(rect, joined, top):
    """From across the street, a little to the open side, at eye height."""
    x0, y0, x1, y1 = rect
    side = -1.0 if "left" not in joined else 1.0
    w = x1 - x0
    look = (x0 + w / 2.0 - side * 0.35 * (1 if joined else 0), y0 + 0.8,
            top * 0.44)
    d = max(12.5, 1.55 * top + 0.35 * w)
    a = math.radians(31.0)
    return {"pos": [look[0] + side * math.sin(a) * d,
                    y0 - math.cos(a) * d, 1.65],
            "look": list(look), "vfov_deg": 42.0, "level": True}


def orbit_camera(bounds, yaw, pitch, dist, look_z=0.0):
    """Exactly where the on-screen viewer is standing."""
    cx, cy = (bounds[0] + bounds[2]) / 2.0, (bounds[1] + bounds[3]) / 2.0
    return {"pos": [cx + math.sin(yaw) * math.cos(pitch) * dist,
                    cy - math.cos(yaw) * math.cos(pitch) * dist,
                    max(0.4, look_z + math.sin(pitch) * dist)],
            "look": [cx, cy, look_z], "vfov_deg": 45.0, "level": False}


def in_the_way(ring, cam, rect):
    """Would this neighbour stand between the camera and the house?"""
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    b = (min(xs) - 1.5, min(ys) - 1.5, max(xs) + 1.5, max(ys) + 1.5)
    px, py = cam["pos"][:2]
    for tx, ty in ((rect[0], rect[1]), (rect[2], rect[1]),
                   (cam["look"][0], cam["look"][1]),
                   (rect[0], rect[3]), (rect[2], rect[3])):
        for i in range(41):
            t = i / 40.0 * 0.96
            x, y = px + (tx - px) * t, py + (ty - py) * t
            if b[0] < x < b[2] and b[1] < y < b[3]:
                return True
    return False

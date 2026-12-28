"""The house as a builder would build it, in metres, as plain meshes.

Pure Python: no Blender, no numpy, so every claim the picture makes about
the building can be tested without rendering it. blender_script.py only
turns these parts into objects and lights them.

TWO KINDS OF THING ARE MADE HERE AND THEY ARE KEPT APART.
  shell()    walls and roof, from the measured model. These are the
             numbers the drawings use and nothing here may move them.
  details()  frames, sills, gutters, chimney: ordinary British building
             practice at ordinary sizes. Indicative, and captioned so.

Plan (x, y) with z up. Wall edges run front, right, rear, left, so the
outside of a wall is always on the right of its direction of travel:
outward = (uy, -ux). The renderer once had that sign backwards and hung
every window 90 mm in front of the brickwork.
"""
from __future__ import annotations

import math

REVEAL_M = 0.09            # how far a window sits back from the wall face
VERGE_MAX_M = 0.20
EDGES = ("front", "right", "rear", "left")


# ------------------------------------------------------------ helpers
def corners(ring):
    ring = [tuple(p) for p in ring]
    if len(ring) > 1 and ring[0] == ring[-1]:
        ring = ring[:-1]
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    return min(xs), min(ys), max(xs), max(ys)


def wall_edge(rect, edge):
    """((ax, ay), (bx, by)) in the direction sheets._edge_points uses."""
    x0, y0, x1, y1 = rect
    return {"front": ((x0, y0), (x1, y0)), "right": ((x1, y0), (x1, y1)),
            "rear": ((x1, y1), (x0, y1)), "left": ((x0, y1), (x0, y0))}[edge]


class WallFrame:
    """Coordinates on one wall: s along it, z up it, out away from it."""

    def __init__(self, a, b):
        self.a = a
        self.length = math.hypot(b[0] - a[0], b[1] - a[1])
        L = self.length or 1.0
        self.u = ((b[0] - a[0]) / L, (b[1] - a[1]) / L)
        self.n = (self.u[1], -self.u[0])               # OUTWARD

    def at(self, s, z, out=0.0):
        return (self.a[0] + self.u[0] * s + self.n[0] * out,
                self.a[1] + self.u[1] * s + self.n[1] * out, z)

    def box(self, s0, s1, z0, z1, o0, o1):
        """A box on this wall from offset o0 (inner) to o1 (outer)."""
        v = [self.at(s, z, o) for o in (o1, o0)
             for s, z in ((s0, z0), (s1, z0), (s1, z1), (s0, z1))]
        return v, [(0, 1, 2, 3), (5, 4, 7, 6), (4, 0, 3, 7),
                   (1, 5, 6, 2), (3, 2, 6, 7), (4, 5, 1, 0)]


class Parts:
    """Meshes grouped by material, so the scene has a dozen objects and
    not five hundred."""

    def __init__(self):
        self.by = {}

    def add(self, mat, mesh):
        verts, faces = mesh
        got = self.by.setdefault(mat, {"verts": [], "faces": []})
        k = len(got["verts"])
        got["verts"] += [tuple(round(c, 5) for c in v) for v in verts]
        got["faces"] += [tuple(i + k for i in f) for f in faces]

    def out(self):
        return [dict(m, mat=k) for k, m in self.by.items()]


def tube(points, r, sides=10):
    """A round pipe through points."""
    verts, faces = [], []
    for i, p in enumerate(points):
        q = points[min(i + 1, len(points) - 1)]
        o = points[max(i - 1, 0)]
        d = [q[k] - o[k] for k in range(3)]
        L = math.sqrt(sum(c * c for c in d)) or 1.0
        d = [c / L for c in d]
        ref = (0.0, 0.0, 1.0) if abs(d[2]) < 0.9 else (1.0, 0.0, 0.0)
        a = _unit(_cross(d, ref))
        b = _cross(d, a)
        for j in range(sides):
            t = 2 * math.pi * j / sides
            verts.append(tuple(p[k] + r * (a[k] * math.cos(t)
                                           + b[k] * math.sin(t))
                               for k in range(3)))
    for i in range(len(points) - 1):
        for j in range(sides):
            k = (j + 1) % sides
            faces.append((i * sides + j, i * sides + k,
                          (i + 1) * sides + k, (i + 1) * sides + j))
    n = (len(points) - 1) * sides
    faces += [tuple(reversed(range(sides))), tuple(range(n, n + sides))]
    return verts, faces


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0]]


def _unit(v):
    L = math.sqrt(sum(c * c for c in v)) or 1.0
    return [c / L for c in v]


# ------------------------------------------------------------ the roof
def hip_run(w, d, joined=()):
    """How far in from the eaves a hipped roof climbs before it meets
    itself. An edge joined to the house next door has no slope of its
    own: the roof carries on through the party wall."""
    j = set(joined or ())
    nx, ny = len({"left", "right"} & j), len({"front", "rear"} & j)
    rx = {0: w / 2.0, 1: w, 2: math.inf}[nx]
    ry = {0: d / 2.0, 1: d, 2: math.inf}[ny]
    run = min(rx, ry)
    return run if math.isfinite(run) else 0.0


def roof_form(solid):
    """Planes and edges of the roof over one block.

    planes  [{poly, eave: (p, q)}]  the surfaces that shed water
    eaves   [(p, q)]                edges that take a gutter
    verges  [(low, high)]           sloping gable edges, take a board
    ridges  [(p, q)]                ridge and hip lines, take a capping
    gables  [poly]                  walling between the eaves and the roof
    """
    x0, y0, x1, y1 = corners(solid["ring"])
    e = float(solid.get("eaves_m", 3.0))
    roof = solid.get("roof") or {}
    kind = roof.get("kind") or "flat"
    pitch = float(roof.get("pitch_deg") or 0.0)
    joined = set(roof.get("joined") or ())
    out = {"planes": [], "eaves": [], "verges": [], "ridges": [],
           "gables": [], "top": e, "kind": kind}
    if kind == "flat" or not pitch:
        p = [(x0, y0, e), (x1, y0, e), (x1, y1, e), (x0, y1, e)]
        out["planes"].append({"poly": p, "eave": (p[0], p[1])})
        out["kind"] = "flat"
        return out

    t = math.tan(math.radians(pitch))
    oh = max(0.0, float(roof.get("overhang") or 0.0))
    w, d = x1 - x0, y1 - y0
    along_x = (roof.get("ridge_along") or "y") == "x"
    if kind == "hipped":
        free = 2 - len({"left", "right"} & joined)
        along_x = w >= free * d / 2.0 - 1e-9 and (
            w >= d or len({"front", "rear"} & joined) == 0 and free < 2)

    # a runs along the ridge, b across it, z up; right-handed either way.
    if along_x:
        A, B, O, La, Lb = (1, 0), (0, 1), (x0, y0), w, d
        names = {"a0": "left", "a1": "right", "b0": "front", "b1": "rear"}
    else:
        A, B, O, La, Lb = (0, 1), (-1, 0), (x1, y0), d, w
        names = {"a0": "front", "a1": "rear", "b0": "right", "b1": "left"}

    def P(a, b, z):
        return (O[0] + A[0] * a + B[0] * b, O[1] + A[1] * a + B[1] * b, z)

    def ov(side, size):
        return 0.0 if names[side] in joined else size

    if kind == "monopitch":
        hi_b1 = (roof.get("high_side") == "max") == along_x
        top = e + Lb * t
        v0, v1 = ov("a0", min(oh, 0.05)), ov("a1", min(oh, 0.05))
        ez = e - oh * t
        if hi_b1:
            poly = [P(-v0, -oh, ez), P(La + v1, -oh, ez),
                    P(La + v1, Lb, top), P(-v0, Lb, top)]
            wall = [P(La, Lb, e), P(0, Lb, e), P(0, Lb, top), P(La, Lb, top)]
            tris = [[P(0, Lb, e), P(0, 0, e), P(0, Lb, top)],
                    [P(La, 0, e), P(La, Lb, e), P(La, Lb, top)]]
        else:
            poly = [P(La + v1, Lb + oh, ez), P(-v0, Lb + oh, ez),
                    P(-v0, 0, top), P(La + v1, 0, top)]
            wall = [P(0, 0, e), P(La, 0, e), P(La, 0, top), P(0, 0, top)]
            tris = [[P(0, Lb, e), P(0, 0, e), P(0, 0, top)],
                    [P(La, 0, e), P(La, Lb, e), P(La, 0, top)]]
        out["planes"].append({"poly": poly, "eave": (poly[0], poly[1])})
        out["eaves"].append((poly[0], poly[1]))
        out["verges"] += [(poly[1], poly[2]), (poly[0], poly[3])]
        out["gables"] += tris + [wall]
        out["top"] = top
        return out

    mid = Lb / 2.0
    top = e + mid * t
    ez = e - oh * t
    hip = kind == "hipped"
    ends = {}
    for side, at, sign in (("a0", 0.0, 1.0), ("a1", La, -1.0)):
        shared = names[side] in joined
        eave_a = at - sign * (0.0 if shared
                              else oh if hip else min(oh, VERGE_MAX_M))
        ends[side] = (eave_a, at + sign * mid if hip and not shared
                      else eave_a, hip and not shared, shared)
    (ea0, ra0, hip0, sh0), (ea1, ra1, hip1, sh1) = ends["a0"], ends["a1"]
    r0, r1 = P(ra0, mid, top), P(ra1, mid, top)
    f0, f1 = P(ea0, -oh, ez), P(ea1, -oh, ez)
    b1, b0 = P(ea1, Lb + oh, ez), P(ea0, Lb + oh, ez)
    out["planes"] += [{"poly": [f0, f1, r1, r0], "eave": (f0, f1)},
                      {"poly": [b1, b0, r0, r1], "eave": (b1, b0)}]
    out["eaves"] += [(f0, f1), (b1, b0)]
    if math.dist(r0, r1) > 1e-6:
        out["ridges"].append((r0, r1))
    for lo, hi_, hipped, shared, r, tri in (
            (b0, f0, hip0, sh0, r0, [P(0, Lb, e), P(0, 0, e), P(0, mid, top)]),
            (f1, b1, hip1, sh1, r1,
             [P(La, 0, e), P(La, Lb, e), P(La, mid, top)])):
        if hipped:
            out["planes"].append({"poly": [lo, hi_, r], "eave": (lo, hi_)})
            out["eaves"].append((lo, hi_))
            out["ridges"] += [(lo, r), (hi_, r)]
        else:
            out["gables"].append(tri)
            if not shared:
                out["verges"] += [(lo, r), (hi_, r)]
    out["top"] = top
    return out


# ------------------------------------------------------------ the shell
def wall_quads(frame, base, top, holes):
    """One wall face with rectangular holes left out of it.

    `holes` are (s0, s1, z0, z1). The wall is cut along every hole edge
    and the covered cells dropped: no boolean solver, nothing to fail."""
    ss = sorted({0.0, frame.length, *[h[0] for h in holes],
                 *[h[1] for h in holes]})
    zs = sorted({base, top, *[h[2] for h in holes], *[h[3] for h in holes]})
    out = []
    for s0, s1 in zip(ss, ss[1:]):
        for z0, z1 in zip(zs, zs[1:]):
            ms, mz = (s0 + s1) / 2.0, (z0 + z1) / 2.0
            if any(h[0] < ms < h[1] and h[2] < mz < h[3] for h in holes):
                continue
            out.append([frame.at(s0, z0), frame.at(s1, z0),
                        frame.at(s1, z1), frame.at(s0, z1)])
    return out


def upper_mat(look, edge):
    """What the wall upstairs is made of on this side of the house."""
    said = (look or {}).get("upper_walls")
    return "upper" if said == "render" or (
        said == "render_front" and edge == "front") else "wall"


def _split(solid):
    """Where upstairs begins, or None for a single storey."""
    base = float(solid.get("base_m", 0.0))
    sh = float(solid.get("storey_height") or 2.65)
    return base + sh if float(solid.get("eaves_m", 3.0)) - base > 1.5 * sh \
        else None


def shell(solid, holes=None, look=None):
    """Walls and roof, exactly as measured: {verts, faces, top}."""
    holes = holes or {}
    rect = corners(solid["ring"])
    base = float(solid.get("base_m", 0.0))
    eaves = float(solid.get("eaves_m", 3.0))
    form = roof_form(solid)
    verts, faces = [], []

    def face(kind, poly):
        k = len(verts)
        verts.extend(tuple(float(c) for c in p) for p in poly)
        faces.append((kind, list(range(k, k + len(poly)))))
    for edge in EDGES:
        fr = WallFrame(*wall_edge(rect, edge))
        mat, cut = upper_mat(look, edge), _split(solid)
        if mat == "wall" or cut is None:
            for q in wall_quads(fr, base, eaves, holes.get(edge, [])):
                face("wall", q)
            continue
        for kind, lo, hi in (("wall", base, cut), (mat, cut, eaves)):
            here = [(a, b, max(lo, c), min(hi, d))
                    for a, b, c, d in holes.get(edge, [])
                    if c < hi - 1e-6 and d > lo + 1e-6]
            for q in wall_quads(fr, lo, hi, here):
                face(kind, q)
    for g in form["gables"]:
        face(upper_mat(look, "gable") if _split(solid) else "wall", g)
    for p in form["planes"]:
        face("roof", p["poly"])
    return {"verts": verts, "faces": faces, "top": form["top"]}


# ------------------------------------------------------------ openings
def place(block, o):
    """(edge, s0, s1, z0, z1) of a recorded opening, or None if it does
    not fit on its wall."""
    if o.get("edge") not in EDGES:
        return None
    rect = (block["x"], block["y"], block["x"] + block["width"],
            block["y"] + block["depth"])
    L = WallFrame(*wall_edge(rect, o["edge"])).length
    s0 = float(o.get("along_m", 0.0))
    w, h = float(o.get("width", 1.2)), float(o.get("height", 1.2))
    if s0 < -1e-6 or s0 + w > L + 1e-6 or w <= 0 or h <= 0:
        return None
    z0 = (float(block.get("base_m", 0.0))
          + int(o.get("level", 0)) * float(block.get("storey_height", 2.65))
          + float(o.get("sill", 0.9)))
    return o["edge"], s0, s0 + w, z0, z0 + h


def _bars(parts, fr, mat, s0, s1, z0, z1, wide, o0, o1):
    """A rectangular frame of four bars."""
    for a, b, c, d in ((s0, s1, z0, z0 + wide), (s0, s1, z1 - wide, z1),
                       (s0, s0 + wide, z0 + wide, z1 - wide),
                       (s1 - wide, s1, z0 + wide, z1 - wide)):
        parts.add(mat, fr.box(a, b, c, d, o0, o1))


def _reveal(parts, fr, s0, s1, z0, z1, deep, mat="wall"):
    for q in ([(s0, z0, 0), (s0, z0, -deep), (s0, z1, -deep), (s0, z1, 0)],
              [(s1, z0, -deep), (s1, z0, 0), (s1, z1, 0), (s1, z1, -deep)],
              [(s0, z1, 0), (s0, z1, -deep), (s1, z1, -deep), (s1, z1, 0)],
              [(s0, z0, -deep), (s0, z0, 0), (s1, z0, 0), (s1, z0, -deep)]):
        parts.add(mat, ([fr.at(*p) for p in q], [(0, 1, 2, 3)]))


def _room(parts, fr, s0, s1, z0, z1, deep=2.2):
    """What is behind the glass: a dim room, so a window has depth
    instead of being a grey rectangle."""
    a, b = max(0.02, s0 - 0.5), min(fr.length - 0.02, s1 + 0.5)
    lo, hi = z0 - 0.25, z1 + 0.2
    n, f = -(REVEAL_M + 0.09), -(REVEAL_M + deep)
    c = [fr.at(s, z, o) for o in (n, f)
         for s, z in ((a, lo), (b, lo), (b, hi), (a, hi))]
    parts.add("room", (c, [(4, 5, 6, 7), (0, 4, 7, 3), (5, 1, 2, 6),
                           (7, 6, 2, 3), (0, 1, 5, 4)]))
    # the back of the wall round the opening, so daylight cannot leak in
    for q in ((a, s0, lo, hi), (s1, b, lo, hi), (s0, s1, lo, z0),
              (s0, s1, z1, hi)):
        if q[1] > q[0] and q[3] > q[2]:
            parts.add("room", ([fr.at(q[0], q[2], n), fr.at(q[1], q[2], n),
                                fr.at(q[1], q[3], n), fr.at(q[0], q[3], n)],
                               [(3, 2, 1, 0)]))


def _curtains(parts, fr, s0, s1, z0, z1):
    each = min(0.42, (s1 - s0) * 0.17)
    o = -(REVEAL_M + 0.20)
    for a, b in ((s0 - 0.04, s0 + each), (s1 - each, s1 + 0.04)):
        n = max(8, int((b - a) / 0.012))
        v, f = [], []
        for i in range(n + 1):
            s = a + (b - a) * i / n
            wave = 0.022 * math.sin(i * 0.95) + 0.008 * math.sin(i * 2.3)
            v += [fr.at(s, z0 - 0.1, o + wave), fr.at(s, z1 + 0.05, o + wave)]
        for i in range(n):
            f.append((2 * i, 2 * i + 2, 2 * i + 3, 2 * i + 1))
        parts.add("curtain", (v, f))


def window(parts, fr, s0, s1, z0, z1, seed=0, look=None, room=True,
           on="wall"):
    """A casement window with opening lights, sill and brick lintel.

    `on` is the wall it is in: there is no brick lintel to see in render,
    unless the window has brick dressings all round."""
    look = look or {}
    top = look.get("window_style") == "top_lights"
    middle = look.get("window_style") == "middle_vent"
    w, h = s1 - s0, z1 - z0
    back = -REVEAL_M
    dressed = room and on == "upper" and look.get(
        "window_surround") == "quoins"
    _reveal(parts, fr, s0, s1, z0, z1, REVEAL_M + 0.02,
            "dressing" if dressed else on)
    _bars(parts, fr, "frame", s0, s1, z0, z1, 0.055, back - 0.07, back)
    lights = 1 if w < 0.8 else 2 if w < 1.55 else 3 if w < 2.5 else 4
    inner0, inner1 = s0 + 0.055, s1 - 0.055
    if top:                              # one wide pane, or two with a rail
        lights = 1 if w < 1.35 else 2 if w < 2.2 else 3
    step = (inner1 - inner0) / lights
    ends = [inner0 + step * i for i in range(lights + 1)]
    if top and lights == 2:              # a big fixed pane beside an opener
        ends[1] = inner0 + (inner1 - inner0) * 0.66
    for i in range(1, lights):
        m = ends[i]
        parts.add("frame", fr.box(m - 0.03, m + 0.03, z0 + 0.05, z1 - 0.05,
                                  back - 0.07, back))
    for i in range(lights):
        a = ends[i] + (0.03 if i else 0.0)
        b = ends[i + 1] - (0.03 if i < lights - 1 else 0.0)
        lo, hi = z0 + 0.055, z1 - 0.055
        # Outer lights open and carry a top-hung vent; a middle one is
        # fixed. It is the commonest replacement-window pattern there is.
        opens = lights == 1 or i in (0, lights - 1)
        splits = [(lo, hi)]
        vent = opens and h > 1.0
        if middle and lights > 1:        # full-height sides, vent between
            vent = i == (0 if lights == 2 else 1)
            opens = not vent
        if top:
            vent = lights != 2 or i == 1
            opens = lights == 2 and i == 1
        if vent:
            cut = hi - (max(0.32, 0.30 * h) if middle else
                        max(0.28, 0.26 * h))
            parts.add("frame", fr.box(a, b, cut - 0.03, cut + 0.03,
                                      back - 0.07, back))
            splits = [(lo, cut - 0.03), (cut + 0.03, hi)]
        for k, (p, q) in enumerate(splits):
            if opens or (vent and k == 1):
                _bars(parts, fr, "frame", a, b, p, q, 0.042,
                      back - 0.06, back + 0.012)
            # Panes are never dead parallel; the small difference is why
            # real windows each catch a different bit of sky.
            r = math.sin(seed * 12.9 + i * 7.3 + k * 3.1) * 0.0022
            g = back - 0.034
            parts.add("glass", ([fr.at(a, p, g + r), fr.at(b, p, g - r),
                                 fr.at(b, q, g - r * 0.4),
                                 fr.at(a, q, g + r * 0.6)], [(0, 1, 2, 3)]))
    if dressed or look.get("sills") == "none":
        if dressed:
            from . import facade
            facade.quoins(parts, fr, s0, s1, z0, z1)
        parts.add("frame", fr.box(s0 - 0.03, s1 + 0.03, z0 - 0.045,
                                  z0 + 0.004, back - 0.02, 0.05))
    elif look.get("sills") == "brick":   # bricks on end under a plastic cill
        parts.add("frame", fr.box(s0 - 0.03, s1 + 0.03, z0 - 0.03, z0 + 0.004,
                                  back - 0.02, 0.05))
        parts.add("soldier", fr.box(s0 - 0.01, s1 + 0.01, z0 - 0.19,
                                    z0 - 0.03, -0.02, 0.018))
    else:
        parts.add("sill", fr.box(s0 - 0.05, s1 + 0.05, z0 - 0.07, z0 + 0.004,
                                 back - 0.02, 0.045))
        if on == "wall":
            parts.add("soldier", fr.box(max(0.0, s0 - 0.11),
                                        min(fr.length, s1 + 0.11),
                                        z1, z1 + 0.215, -0.02, 0.004))
    if room:
        _room(parts, fr, s0, s1, z0, z1)
    if look.get("curtains") == "nets":
        _nets(parts, fr, s0, s1, z0, z1)
    else:
        _curtains(parts, fr, s0, s1, z0, z1)


def _nets(parts, fr, s0, s1, z0, z1):
    """A net curtain right across, hung in close folds."""
    o, a, b = -(REVEAL_M + 0.16), s0 - 0.03, s1 + 0.03
    n = max(24, int((b - a) / 0.018))
    v = []
    for i in range(n + 1):
        s = a + (b - a) * i / n
        wave = 0.014 * math.sin(i * 0.8) + 0.007 * math.sin(i * 0.31 + a)
        v += [fr.at(s, z0 - 0.05, o + wave), fr.at(s, z1 + 0.05, o + wave)]
    parts.add("net", (v, [(2 * i, 2 * i + 2, 2 * i + 3, 2 * i + 1)
                          for i in range(n)]))


def door(parts, fr, s0, s1, z0, z1, look=None):
    """A panelled front door with a glazed top, step and letter plate."""
    look = look or {}
    back = -REVEAL_M
    fan = look.get("door_style") == "fanlight"
    _reveal(parts, fr, s0, s1, z0, z1, REVEAL_M + 0.02)
    _bars(parts, fr, "frame", s0, s1, z0, z1, 0.055, back - 0.07, back)
    a, b, lo, hi = s0 + 0.055, s1 - 0.055, z0 + 0.03, z1 - 0.055
    w, h = b - a, hi - lo
    face = back - 0.012
    m = 0.115                                   # stile and rail width
    mid = lo + h * 0.47
    c = (a + b) / 2
    # Stiles run full height and the rails butt between them. Overlapping
    # them put two faces in one plane, which renders as black squares.
    low, bar0, bar1, up = lo + m * 1.5, mid - m * 0.6, mid + m * 0.6, hi - m
    for q in () if fan else (
            (a, a + m, lo, hi), (b - m, b, lo, hi),
            (a + m, b - m, lo, low), (a + m, b - m, bar0, bar1),
            (a + m, b - m, up, hi),
            (c - m * 0.4, c + m * 0.4, low, bar0),
            (c - m * 0.4, c + m * 0.4, bar1, up)):
        parts.add("door", fr.box(*q, face - 0.044, face))
    if fan:
        from . import facade
        facade.leaf_door(parts, fr, a, b, lo, hi, face)
    else:
        parts.add("door", fr.box(a + 0.01, b - 0.01, lo + 0.01, mid,
                                 face - 0.038, face - 0.012))
    if fan:
        pass
    elif look.get("door_style") == "panelled":
        parts.add("door", fr.box(a + 0.01, b - 0.01, mid, hi - 0.01,
                                 face - 0.038, face - 0.012))
        parts.add("obscure", fr.box(c - 0.07, c + 0.07, mid + 0.16, hi - 0.34,
                                    face - 0.02, face + 0.004))
    else:
        parts.add("obscure", fr.box(a + m, b - m, mid, hi - m,
                                    face - 0.03, face - 0.02))
    parts.add("metal", fr.box((a + b) / 2 - 0.13, (a + b) / 2 + 0.13,
                              mid - 0.022, mid + 0.022, face, face + 0.008))
    if not fan:
        parts.add("metal", fr.box(b - 0.075, b - 0.045, mid - 0.09,
                                  mid + 0.13, face, face + 0.01))
        parts.add("metal", fr.box(b - 0.17, b - 0.055, mid + 0.005,
                                  mid + 0.025, face + 0.03, face + 0.05))
    if look.get("porch") == "surround":
        # painted render round the door, under a flat concrete hood
        lo_s, hi_s = max(0.0, s0 - 0.27), min(fr.length, s1 + 0.27)
        for q in ((lo_s, s0, z0 - 0.02, z1), (s1, hi_s, z0 - 0.02, z1),
                  (lo_s, hi_s, z1, z1 + 0.22)):
            parts.add("white", fr.box(*q, -0.02, 0.07))
        parts.add("white", fr.box(max(0.0, lo_s - 0.13),
                                  min(fr.length, hi_s + 0.13),
                                  z1 + 0.22, z1 + 0.30, -0.02, 0.36))
    else:
        parts.add("soldier", fr.box(max(0.0, s0 - 0.11),
                                    min(fr.length, s1 + 0.11),
                                    z1, z1 + 0.215, -0.02, 0.004))
    parts.add("sill", fr.box(s0 - 0.12, s1 + 0.12, z0 - 0.4, z0 + 0.02,
                             back, 0.34))
    _room(parts, fr, s0, s1, z0 + 0.3, z1)


# ------------------------------------------------------------ roof edges
def _slab(p, q, down, out, thick):
    """A board under the line p-q: `down` metres deep, `thick` thick,
    pushed towards `out` (a horizontal unit vector)."""
    v = []
    for k in (0.0, thick):
        for c, dz in ((p, 0.0), (q, 0.0), (q, -down), (p, -down)):
            v.append((c[0] + out[0] * k, c[1] + out[1] * k, c[2] + dz))
    return v, [(0, 1, 2, 3), (7, 6, 5, 4), (0, 4, 5, 1), (1, 5, 6, 2),
               (2, 6, 7, 3), (3, 7, 4, 0)]


def _open_runs(p, q, n, cover, z):
    """The lengths of a roof edge that no other part of the house, as tall
    as this or nearly, is built up against. [(s0, s1)] along p to q."""
    L = math.hypot(q[0] - p[0], q[1] - p[1])
    if L < 1e-6:
        return []
    u = ((q[0] - p[0]) / L, (q[1] - p[1]) / L)
    axis = 0 if abs(u[0]) > 0.5 else 1
    runs = [(0.0, L)]
    for r in cover:
        # just outside the wall line, whichever way the edge overhangs
        at = p[1 - axis] + n[1 - axis] * 0.04
        if r[4] < z - 0.6 or not r[1 - axis] - 0.35 < at < r[3 - axis] + 0.02:
            continue
        a, b = sorted(((r[axis] - p[axis]) * u[axis],
                       (r[2 + axis] - p[axis]) * u[axis]))
        runs = [(c, d) for s, e in runs for c, d in
                ((s, min(e, a)), (max(s, b), e)) if d - c > 0.5]
    return runs


def _flat_edges(parts, rect, e, cover):
    """Felt turned down over a white board, all round a flat roof."""
    for edge in EDGES:
        a, b = wall_edge(rect, edge)
        fr = WallFrame(a, b)
        for s0, s1 in _open_runs((*a, e), (*b, e), fr.n, cover, e):
            s0 -= 0.10 if s0 < 0.01 else 0.0
            s1 += 0.10 if s1 > fr.length - 0.01 else 0.0
            parts.add("fascia", fr.box(s0, s1, e - 0.17, e - 0.01, 0.0, 0.10))
            parts.add("felt", fr.box(s0, s1, e - 0.01, e + 0.06, -0.16, 0.13))


def roof_edges(parts, solid, form, pipes=True, cover=()):
    """Fascias, soffits, gutters, bargeboards and downpipes.

    `cover`: (x0, y0, x1, y1, top) of the other parts of the house, so an
    edge built up against gets no gutter and no pipe."""
    rect = corners(solid["ring"])
    if form["kind"] == "flat":
        _flat_edges(parts, rect, form["top"], cover)
        return
    centre = ((rect[0] + rect[2]) / 2.0, (rect[1] + rect[3]) / 2.0)
    base = float(solid.get("base_m", 0.0))
    shared = set((solid.get("roof") or {}).get("joined") or ())
    lengths = []
    for p, q in form["eaves"]:
        L = math.hypot(q[0] - p[0], q[1] - p[1])
        if L < 0.2:
            continue
        u = ((q[0] - p[0]) / L, (q[1] - p[1]) / L)
        n = (u[1], -u[0])
        if ((p[0] - centre[0]) * n[0] + (p[1] - centre[1]) * n[1]) < 0:
            n = (-n[0], -n[1])
        for s0, s1 in _open_runs(p, q, n, cover, p[2]) if cover \
                else ((0.0, L),):
            lengths.append((
                tuple(p[k] + (q[k] - p[k]) * s0 / L for k in range(3)),
                tuple(p[k] + (q[k] - p[k]) * s1 / L for k in range(3)),
                s1 - s0, u, n))
    for p, q, L, u, n in lengths:
        lo = p[2] - 0.17
        parts.add("fascia", _slab((p[0], p[1], p[2] - 0.012),
                                  (q[0], q[1], q[2] - 0.012), 0.16,
                                  (-n[0], -n[1]), 0.02))
        # soffit, back to the wall face
        deep = max(0.02, min(
            abs((p[0] - rect[0 if n[0] < 0 else 2]) * n[0])
            + abs((p[1] - rect[1 if n[1] < 0 else 3]) * n[1]), 0.8))
        s = [(p[0], p[1], lo), (q[0], q[1], lo),
             (q[0] - n[0] * deep, q[1] - n[1] * deep, lo),
             (p[0] - n[0] * deep, p[1] - n[1] * deep, lo)]
        parts.add("fascia", (s, [(3, 2, 1, 0)]))
        # half-round gutter, 112 mm
        r, z = 0.056, p[2] - 0.03
        v, f = [], []
        k = 9
        for e in (p, q):
            for radius in (r, r - 0.004):
                for i in range(k):
                    a = math.pi * i / (k - 1)
                    off = r + 0.004 - math.cos(a) * radius
                    v.append((e[0] + n[0] * off, e[1] + n[1] * off,
                              z - math.sin(a) * radius))
        for i in range(k - 1):
            f += [(i, i + 1, 2 * k + i + 1, 2 * k + i),
                  (k + i + 1, k + i, 3 * k + i, 3 * k + i + 1),
                  (i, k + i, k + i + 1, i + 1),
                  (2 * k + i, 2 * k + i + 1, 3 * k + i + 1, 3 * k + i)]
        parts.add("gutter", (v, f))
        if not pipes:
            continue
        # a downpipe near one end, stepping back to the wall; never on the
        # line with next door when there is a corner of its own to use
        s0 = 0.28 if L > 1.0 else L / 2
        at = [(("left", rect[0]), ("right", rect[2])) if abs(n[1]) > 0.5
              else (("front", rect[1]), ("rear", rect[3]))][0]
        axis = 0 if abs(n[1]) > 0.5 else 1
        if any(e in shared and abs(p[axis] - w) < 0.5 for e, w in at):
            s0 = L - s0
        if cover:                    # nor in the angle with another part
            def boxed(s):
                x, y = (p[k] + u[k] * s + n[k] * 0.05 for k in (0, 1))
                return any(r[0] - 0.4 < x < r[2] + 0.4
                           and r[1] - 0.4 < y < r[3] + 0.4 for r in cover)
            if boxed(s0) and not boxed(L - s0):
                s0 = L - s0
        g = (p[0] + u[0] * s0 + n[0] * r, p[1] + u[1] * s0 + n[1] * r)
        back = deep + r - 0.05
        wall = (g[0] - n[0] * back, g[1] - n[1] * back)
        parts.add("gutter", tube([
            (g[0], g[1], z - r), (g[0], g[1], z - r - 0.10),
            (wall[0], wall[1], z - r - 0.10 - max(0.12, back * 0.7)),
            (wall[0], wall[1], base + 0.12)], 0.034))
        for zc in (base + 0.9, base + 2.6, base + 4.2):
            if zc < z - 0.7:
                parts.add("gutter", tube([(wall[0], wall[1], zc),
                                          (wall[0], wall[1], zc + 0.04)],
                                         0.043))
    for lo_, hi_ in form["verges"]:
        d = (hi_[0] - lo_[0], hi_[1] - lo_[1])
        L = math.hypot(*d) or 1.0
        n = (d[1] / L, -d[0] / L)
        if ((lo_[0] - centre[0]) * n[0] + (lo_[1] - centre[1]) * n[1]) < 0:
            n = (-n[0], -n[1])
        a = (lo_[0], lo_[1], lo_[2] - 0.012)
        b = (hi_[0], hi_[1], hi_[2] - 0.012)
        parts.add("fascia", _slab(a, b, 0.17, (-n[0], -n[1]), 0.022))
        deep = abs((lo_[0] - rect[0 if n[0] < 0 else 2]) * n[0]) \
            + abs((lo_[1] - rect[1 if n[1] < 0 else 3]) * n[1])
        if deep > 0.02:
            parts.add("fascia", ([
                (a[0], a[1], a[2] - 0.16), (b[0], b[1], b[2] - 0.16),
                (b[0] - n[0] * deep, b[1] - n[1] * deep, b[2] - 0.16),
                (a[0] - n[0] * deep, a[1] - n[1] * deep, a[2] - 0.16)],
                [(0, 1, 2, 3)]))


def chimney(parts, form, joined=(), ends=False, brick="wall",
            slopes=False):
    """One stack on the ridge: on the party wall of an attached house,
    where two homes share it, else near one end. INDICATIVE: nothing
    recorded says the house still has one."""
    level = [r for r in form["ridges"] if abs(r[0][2] - r[1][2]) < 1e-6]
    if not level:
        return
    p, q = max(level, key=lambda r: math.dist(*r))
    L = math.dist(p, q)
    u = ((q[0] - p[0]) / L, (q[1] - p[1]) / L)
    at_end = None
    if "left" in joined or "front" in joined:
        at_end = p
    if "right" in joined or "rear" in joined:
        at_end = q
    c = at_end or (p[0] + u[0] * L * 0.8, p[1] + u[1] * L * 0.8, p[2])
    if slopes and at_end is not None:
        # this home's own two stacks by the party wall, one each side
        k = 1 if at_end is p else -1
        plane = form["planes"][0]["poly"]
        half = abs((c[0] - plane[0][0]) * u[1]) + abs(
            (c[1] - plane[0][1]) * u[0])
        fall = (c[2] - plane[0][2]) / (half or 1.0)
        for d, off in (((u[1], -u[0]), 1.15), ((-u[1], u[0]), 1.15)):
            _stack(parts, (c[0] + k * u[0] * 0.75 + d[0] * off,
                           c[1] + k * u[1] * 0.75 + d[1] * off, c[2]),
                   d, brick, down=fall * (off + 0.5) + 0.2,
                   lead=(fall, fall * off))
        return
    if ends:
        # a stack of its own for each home, at the end away from next door
        far = [e for e, k in ((p, 1), (q, -1))
               if at_end is None or e is not at_end]
        for e in far:
            k = 1 if e is p else -1
            d = min(0.55, L / 2.0)
            _stack(parts, (e[0] + k * u[0] * d, e[1] + k * u[1] * d, e[2]), u,
                   brick)
        return
    _stack(parts, c, u, brick)


def _stack(parts, c, u, brick="wall", down=1.0, lead=None):
    """One brick stack with two pots, astride the ridge at c."""
    p = c
    half_u, half_n = 0.45, 0.335
    top = p[2] + 0.95

    def blockat(mat, hu, hn, z0, z1):
        f = WallFrame((c[0] - u[0] * hu, c[1] - u[1] * hu),
                      (c[0] + u[0] * hu, c[1] + u[1] * hu))
        parts.add(mat, f.box(0, 2 * hu, z0, z1, -hn, hn))
    blockat(brick, half_u, half_n, p[2] - down, top - 0.15)
    blockat(brick, half_u + 0.03, half_n + 0.03, top - 0.15, top - 0.075)
    blockat(brick, half_u + 0.055, half_n + 0.055, top - 0.075, top)
    blockat("mortar", half_u - 0.02, half_n - 0.02, top, top + 0.05)
    if lead is None:
        blockat("lead", half_u + 0.012, half_n + 0.012, p[2] - 0.42,
                p[2] - 0.05)
    else:                          # dressed down the slope it stands on
        fall, drop = lead
        a = (-u[1], u[0])
        for k in (-1, 1):
            at = (c[0] + a[0] * k * (half_n + 0.012),
                  c[1] + a[1] * k * (half_n + 0.012))
            v = [(at[0] + u[0] * h, at[1] + u[1] * h, c[2] - drop - fall * h
                  + z) for h, z in ((-half_u, -0.03), (half_u, -0.03),
                                    (half_u, 0.15), (-half_u, 0.15))]
            parts.add("lead", (v, [(0, 1, 2, 3), (3, 2, 1, 0)]))
        foot = (c[0] + u[0] * (half_u + 0.012), c[1] + u[1] * (half_u + 0.012))
        low = c[2] - drop - fall * half_u
        v = [(foot[0] + a[0] * w, foot[1] + a[1] * w, low + z) for w, z in (
            (-half_n, -0.05), (half_n, -0.05), (half_n, 0.15),
            (-half_n, 0.15))]
        parts.add("lead", (v, [(0, 1, 2, 3), (3, 2, 1, 0)]))
    for k in (-0.21, 0.21):
        x, y = c[0] + u[0] * k, c[1] + u[1] * k
        parts.add("pot", tube([(x, y, top), (x, y, top + 0.05)], 0.125, 18))
        parts.add("pot", tube([(x, y, top + 0.05), (x, y, top + 0.28)],
                              0.098, 18))
        parts.add("pot", tube([(x, y, top + 0.28), (x, y, top + 0.33)],
                              0.118, 18))


def details(solid, block, openings, *, pipes=True, stack=True, look=None,
            cover=()):
    """Everything fixed to the shell. Returns (parts, holes)."""
    parts, holes = Parts(), {}
    rect = corners(solid["ring"])
    joined = tuple((solid.get("roof") or {}).get("joined") or ())
    form = roof_form(solid)
    eaves = float(solid.get("eaves_m", 3.0))
    for i, o in enumerate(openings):
        at = place(block, o)
        if at is None or at[0] in joined or at[4] > eaves - 0.02:
            continue
        edge, s0, s1, z0, z1 = at
        fr = WallFrame(*wall_edge(rect, edge))
        holes.setdefault(edge, []).append((s0, s1, z0, z1))
        if o.get("kind") == "door":
            door(parts, fr, s0, s1, z0, z1, look)
        elif o.get("kind") == "garage":
            from . import facade
            facade.garage(parts, fr, s0, s1, z0, z1)
        else:
            cut = _split(solid)
            window(parts, fr, s0, s1, z0, z1, seed=i, look=look,
                   on=upper_mat(look, edge) if cut and z1 > cut + 0.3
                   else "wall")
    roof_edges(parts, solid, form, pipes=pipes, cover=cover)
    if stack:
        chimney(parts, form, joined, (look or {}).get("chimney") == "ends",
                "sooty" if (look or {}).get("chimney_brick") == "weathered"
                else "wall", (look or {}).get("chimney") == "slopes")
    return parts.out(), holes

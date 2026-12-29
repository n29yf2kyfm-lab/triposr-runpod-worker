"""The front of a house, as somebody who has seen it describes it.

A bay, an enclosed porch and garage under a lean-to, brick dressings on
rendered walls: none of it is in any public record and none of it is
measured. It is asked for with set_look, built at ordinary British sizes,
and never reaches a drawing, an area or a price.

Everything is in the building's own frame with the street at -y.
"""
from __future__ import annotations

import math

from . import house_mesh
from .house_mesh import Parts, WallFrame, _bars

BAY_W, BAY_OUT, BAY_CANT = 2.35, 0.60, 0.55
LEAN_OUT = 0.70
LEAN_EAVE, LEAN_TOP = 2.60, 3.40        # clear of the upstairs sills
PORCH_W, GARAGE_W = 1.75, 2.40
FOOT = -0.45                            # walls carry on into the ground
FLUSH_M = 0.6


def door_on_right(joined, look):
    """The door is on the open side of a pair unless somebody says."""
    side = (look or {}).get("door_side")
    return side == "right" if side else "left" in set(joined)


def front_run(plan):
    """(x0, x1) of the whole front: the main house and any part of it
    that comes forward to the same line."""
    main = plan[0]
    x0, x1 = main["x"], main["x"] + main["width"]
    rest = [b for b in plan[1:] if abs(b["y"] - main["y"]) <= FLUSH_M]
    grew = True
    while grew:
        grew = False
        for b in rest:
            a, c = b["x"], b["x"] + b["width"]
            if a < x0 - 0.05 and c > x0 - 0.3:
                x0, grew = a, True
            if c > x1 + 0.05 and a < x1 + 0.3:
                x1, grew = c, True
    return x0, x1


def layout(plan, storeys, joined, look):
    """What goes where along the front: {bay, lean} or None for each."""
    look = look or {}
    main = plan[0]
    n = storeys.get(main["id"], 2)
    right = door_on_right(joined, look)
    out = {"bay": None, "lean": None, "right": right}
    W, x = main["width"], main["x"]
    if look.get("bay") in ("two_storey", "ground") and W >= 4.2:
        mid = max(0.29 * W, BAY_W / 2.0 + 0.2)
        mid = x + mid if right else x + W - mid
        out["bay"] = {"x0": mid - BAY_W / 2.0, "x1": mid + BAY_W / 2.0,
                      "levels": min(n, 2) if look["bay"] == "two_storey"
                      else 1}
    if look.get("porch") == "enclosed":
        a, b = front_run(plan)
        bay = out["bay"]
        if right:
            a = bay["x1"] if bay else x + 0.52 * W
        else:
            b = bay["x0"] if bay else x + 0.48 * W
        garage = look.get("garage") == "yes"
        if garage and b - a < PORCH_W + 1.9 + 0.8:
            garage = False                       # no room for a car
        if b - a >= 1.5:
            out["lean"] = {"x0": a, "x1": b, "garage": garage}
    return out


def hidden(o, plan, where):
    """Is this ordinary window or door replaced by the bay or lean-to?"""
    if o.get("edge") != "front":
        return False
    b = next(p for p in plan if p["id"] == o["block_id"])
    if abs(b["y"] - plan[0]["y"]) > FLUSH_M:
        return False
    a = b["x"] + o["along_m"]
    c = a + o["width"]
    bay, lean = where["bay"], where["lean"]
    if bay and int(o["level"]) < bay["levels"] and a < bay["x1"] \
            and c > bay["x0"]:
        return True
    return bool(lean and int(o["level"]) == 0
                and a < lean["x1"] and c > lean["x0"])


# ------------------------------------------------------------ the bay
def bay(where, block, eaves, roof, look, upper):
    """A canted bay. Returns (parts, holes, tiled planes).

    `upper` is the material of the wall upstairs."""
    parts, holes, planes = Parts(), [], []
    b, y = where["bay"], block["y"]
    x0, x1 = b["x0"], b["x1"]
    base = block["base_m"]
    sh = block["storey_height"]
    pts = [(x0, y), (x0 + BAY_CANT, y - BAY_OUT),
           (x1 - BAY_CANT, y - BAY_OUT), (x1, y)]
    frames = [WallFrame(p, q) for p, q in zip(pts, pts[1:])]
    t = math.tan(math.radians(float(roof.get("pitch_deg") or 0.0)))
    oh = float(roof.get("overhang") or 0.0)
    pitched = roof.get("kind") not in (None, "flat") and t > 0
    ez = eaves - oh * t if pitched else eaves
    tops = []
    for lvl in range(b["levels"]):
        floor = base + lvl * sh
        last = lvl == block.get("storeys", 2) - 1
        head = min(floor + 2.46, ez - 0.20) if last else floor + 2.42
        sill = head - (1.22 if lvl else 1.45)
        tops.append((sill, head))
    for i, (sill, head) in enumerate(tops):
        under = base + FOOT if i == 0 else tops[i - 1][1]
        for k, fr in enumerate(frames):
            L = fr.length
            mat = "wall" if i == 0 else upper
            parts.add(mat, _wall(fr, 0.0, L, under, sill))
            house_mesh.window(parts, fr, 0.045, L - 0.045, sill, head,
                              seed=11 + 3 * i + k, look=dict(
                                  look, window_style="top_lights",
                                  sills="none"), room=False)
            # the white corner posts and the drip under the glass
            for s0, s1 in ((0.0, 0.045), (L - 0.045, L)):
                parts.add("frame", fr.box(s0, s1, sill, head, -0.12, 0.004))
            parts.add("frame", fr.box(-0.03, L + 0.03, sill - 0.045,
                                      sill + 0.01, -0.10, 0.055))
            if i:
                parts.add("lead", fr.box(-0.01, L + 0.01, sill - 0.075,
                                         sill - 0.045, -0.02, 0.03))
        s0, s1 = x0 - block["x"] + 0.12, x1 - block["x"] - 0.12
        holes.append((s0, s1, sill - 0.05, head))
        _bay_room(parts, pts, y, sill, head)
    ceiling = tops[-1][1]
    two = b["levels"] >= block.get("storeys", 2)
    if two and pitched:
        # The main roof carries on down over the bay at an easier slope.
        lip = 0.16
        out = y - BAY_OUT - lip
        c0, c1 = x0 + BAY_CANT - lip * 0.4, x1 - BAY_CANT + lip * 0.4
        w0, w1 = x0 - lip, x1 + lip
        back = y + 0.9
        up = ez + (0.9 + oh) * t + 0.015
        E0, C0 = (w0, y - oh, ez + 0.015), (c0, out, ez)
        C1, E1 = (c1, out, ez), (w1, y - oh, ez + 0.015)
        T0, T1 = (c0, back, up), (c1, back, up)
        planes += [{"poly": [C0, C1, T1, T0], "eave": (C0, C1)},
                   {"poly": [E0, C0, T0], "eave": (E0, C0)},
                   {"poly": [C1, E1, T1], "eave": (C1, E1)}]
        for p, q in ((E0, C0), (C0, C1), (C1, E1)):
            fr = WallFrame(p[:2], q[:2])
            parts.add("fascia", fr.box(0, fr.length, ez - 0.17, ez - 0.012,
                                       -0.02, 0.0))
            parts.add("gutter", fr.box(-0.02, fr.length + 0.02, ez - 0.085,
                                       ez - 0.02, 0.004, 0.10))
        parts.add("fascia", ([(*p[:2], ez - 0.17) for p in
                              (E0, C0, C1, E1)], [(3, 2, 1, 0)]))
        for fr in frames:
            parts.add("frame", _wall(fr, 0.0, fr.length, ceiling, ez - 0.16))
    else:                              # a little lead roof of its own
        top = ceiling + 0.12
        for fr in frames:
            parts.add("fascia", fr.box(-0.05, fr.length + 0.05, ceiling, top,
                                       -0.05, 0.09))
        rim = [(x0 - 0.12, y), (x0 + BAY_CANT - 0.05, y - BAY_OUT - 0.1),
               (x1 - BAY_CANT + 0.05, y - BAY_OUT - 0.1), (x1 + 0.12, y)]
        v = [(*p, top) for p in rim] + [(x0, y, top + 0.16),
                                        (x1, y, top + 0.16)]
        parts.add("lead", (v, [(0, 1, 4), (1, 2, 5, 4), (2, 3, 5)]))
    return parts.out(), holes, planes


def _wall(fr, s0, s1, z0, z1):
    return ([fr.at(s0, z0), fr.at(s1, z0), fr.at(s1, z1), fr.at(s0, z1)],
            [(0, 1, 2, 3)])


def _bay_room(parts, pts, y, sill, head):
    """One dim room behind all three sides of the glass."""
    lo, hi, back = sill - 0.05, head + 0.02, y + 2.4
    a, d = pts[0][0] - 0.3, pts[3][0] + 0.3
    in_ = 0.16
    floor = [(a, back), (a, y + in_), (pts[0][0] + 0.12, y + in_),
             (pts[1][0] + 0.06, pts[1][1] + in_),
             (pts[2][0] - 0.06, pts[2][1] + in_),
             (pts[3][0] - 0.12, y + in_), (d, y + in_), (d, back)]
    n = len(floor)
    v = [(*p, lo) for p in floor] + [(*p, hi) for p in floor]
    parts.add("room", (v, [tuple(range(n)), tuple(range(n, 2 * n))[::-1],
                           (n - 1, 0, n, 2 * n - 1), (0, 1, n + 1, n),
                           (n - 2, n - 1, 2 * n - 1, 2 * n - 2),
                           (1, 2, n + 2, n + 1),
                           (n - 3, n - 2, 2 * n - 2, 2 * n - 3)]))


# ---------------------------------------------------- porch and garage
def lean_to(where, block, look):
    """The ground floor brought forward under a tiled lean-to: a glazed
    porch and, where there is one, a garage. (parts, planes, door quad)"""
    parts = Parts()
    ln, y = where["lean"], block["y"]
    x0, x1 = ln["x0"], ln["x1"]
    z = block["base_m"]
    fr = WallFrame((x0, y - LEAN_OUT), (x1, y - LEAN_OUT))
    L = fr.length
    ew = z + LEAN_EAVE
    head = ew - 0.12
    room = L - 0.8 - PORCH_W if ln["garage"] else 0.0
    gw = min(GARAGE_W, room)
    pw = min(PORCH_W, L - 0.1) if ln["garage"] else min(
        PORCH_W, max(1.45, L - 0.5))
    if ln["garage"]:                  # house to street end: porch, pier, car
        spare = L - pw - gw - 0.05
        p0, g0 = 0.05, 0.05 + pw + spare * 0.44
    else:
        p0, g0 = (0.05 if where["bay"] else (L - pw) / 2.0), None
    if not where["right"]:            # mirrored
        p0 = L - p0 - pw
        g0 = None if g0 is None else L - g0 - gw
    gh = z + 2.14
    holes = [(p0, p0 + pw, z, head)]
    if g0 is not None:
        holes.append((g0, g0 + gw, z - 0.02, gh))
    for q in house_mesh.wall_quads(fr, z + FOOT, ew, holes):
        parts.add("wall", (q, [(0, 1, 2, 3)]))
    # the two ends, up to the slope
    rise = LEAN_TOP - LEAN_EAVE
    for x in (x0, x1):
        a, b = (x, y - LEAN_OUT), (x, y)
        parts.add("wall", ([(*a, z + FOOT), (*b, z + FOOT), (*b, ew + rise),
                            (*a, ew)],
                           [(0, 1, 2, 3)] if x == x1 else [(3, 2, 1, 0)]))
    door = _porch(parts, fr, p0, p0 + pw, z, head, look, where["right"])
    if g0 is not None:
        garage(parts, fr, g0, g0 + gw, z, gh)
        parts.add("soldier", fr.box(g0 - 0.1, g0 + gw + 0.1, gh + 0.075,
                                    min(ew - 0.12, gh + 0.29), -0.02, 0.004))
    # roof, lead and gutter
    lip = 0.14
    drop = lip * rise / LEAN_OUT
    side0 = 0.0 if where["bay"] and where["right"] else 0.05
    side1 = 0.0 if where["bay"] and not where["right"] else 0.05
    lo, hi = ew - drop + 0.03, ew + rise + 0.03
    P = [(x0 - side0, y - LEAN_OUT - lip, lo), (x1 + side1,
                                               y - LEAN_OUT - lip, lo),
         (x1 + side1, y, hi), (x0 - side0, y, hi)]
    wall = WallFrame((x0 - side0, y), (x1 + side1, y))
    W = wall.length
    parts.add("lead", wall.box(0, W, hi - 0.02, hi + 0.13, 0.0, 0.012))
    k = rise / LEAN_OUT
    parts.add("lead", ([wall.at(0, hi + 0.06, 0.012), wall.at(W, hi + 0.06,
                                                              0.012),
                        wall.at(W, hi + 0.06 - 0.17 * k, 0.18),
                        wall.at(0, hi + 0.06 - 0.17 * k, 0.18)],
                       [(3, 2, 1, 0)]))
    eave = WallFrame(P[0][:2], P[1][:2])
    parts.add("fascia", eave.box(0, W, lo - 0.17, lo - 0.02, -0.02, 0.0))
    parts.add("fascia", ([eave.at(0, lo - 0.17), eave.at(W, lo - 0.17),
                          eave.at(W, lo - 0.17, -lip), eave.at(0, lo - 0.17,
                                                               -lip)],
                         [(0, 1, 2, 3)]))
    parts.add("gutter", eave.box(-0.02, W + 0.02, lo - 0.09, lo - 0.025,
                                 0.004, 0.10))
    end = W - 0.10 if where["right"] else 0.10
    parts.add("gutter", house_mesh.tube([
        eave.at(end, lo - 0.08, 0.05), eave.at(end, lo - 0.2, 0.05),
        eave.at(end, lo - 0.36, -lip + 0.045),
        eave.at(end, z + 0.1, -lip + 0.045)], 0.034))
    for q0, q1 in ((P[0], P[3]), (P[1], P[2])):
        parts.add("mortar", _strip_under(q0, q1))
    return parts.out(), [{"poly": P, "eave": (P[0], P[1])}], door


def _strip_under(a, b, down=0.06):
    """The bedding seen along the end of a tiled slope."""
    v = [a, b, (b[0], b[1], b[2] - down), (a[0], a[1], a[2] - down)]
    return v, [(0, 1, 2, 3), (3, 2, 1, 0)]


def _porch(parts, fr, s0, s1, z0, z1, look, right):
    """A white glazed screen: the door, a sidelight, and lights above.

    Returns the door's quad, for steps and paths to find."""
    back = -0.05
    _bars(parts, fr, "frame", s0, s1, z0, z1, 0.07, back - 0.07, back + 0.02)
    over = z1 - 0.43
    leaf = min(0.86, (s1 - s0) * 0.52)
    a, b = s0 + 0.07, s1 - 0.07
    # the hinge side is the house side
    d0, d1 = (a, a + leaf) if right else (b - leaf, b)
    m0, m1 = (d1, d1 + 0.09) if right else (d0 - 0.09, d0)
    q0, q1 = (m1, b) if right else (a, m0)
    parts.add("frame", fr.box(a, b, over, over + 0.075, back - 0.07,
                              back + 0.015))
    parts.add("frame", fr.box(m0, m1, z0 + 0.05, z1 - 0.07, back - 0.07,
                              back + 0.015))
    g = back - 0.035

    def pane(p, q, lo, hi, mat="glass"):
        parts.add(mat, ([fr.at(p, lo, g), fr.at(q, lo, g + 0.001),
                         fr.at(q, hi, g), fr.at(p, hi, g - 0.001)],
                        [(0, 1, 2, 3)]))
    for p, q in ((d0, d1), (q0, q1)):
        pane(p, q, over + 0.075, z1 - 0.07)
    waist = z0 + 0.92
    parts.add("frame", fr.box(q0, q1, waist, waist + 0.085, back - 0.07,
                              back + 0.015))
    pane(q0, q1, waist + 0.085, over)
    parts.add("frame", fr.box(q0, q1, z0 + 0.06, waist, g - 0.03, g))
    w = (q1 - q0) / 2.0
    for k in (0, 1):
        _raised(parts, "frame", fr, q0 + k * w + 0.05, q0 + (k + 1) * w - 0.05,
                z0 + 0.17, waist - 0.08, g)
    parts.add("metal", fr.box((q0 + q1) / 2 - 0.13, (q0 + q1) / 2 + 0.13,
                              waist + 0.022, waist + 0.062, back + 0.015,
                              back + 0.022))
    leaf_door(parts, fr, d0 + 0.02, d1 - 0.02, z0 + 0.06, over - 0.012,
              back - 0.012, handle_right=right)
    parts.add("frame", fr.box(s0 - 0.03, s1 + 0.03, z0 - 0.03, z0 + 0.05,
                              back - 0.05, 0.09))
    house_mesh._room(parts, fr, s0, s1, z0 + 0.3, z1,
                     deep=LEAN_OUT - 0.12)
    return [fr.at(d0, z0), fr.at(d1, z0), fr.at(d1, over), fr.at(d0, over)]


def leaf_door(parts, fr, s0, s1, z0, z1, face, handle_right=True, fan=True):
    """A plastic door leaf: four raised panels under a half-moon light."""
    w, h = s1 - s0, z1 - z0
    parts.add("door", fr.box(s0, s1, z0, z1, face - 0.044, face))
    m, c = 0.12 * w / 0.82, (s0 + s1) / 2.0
    cols = ((s0 + m, c - m * 0.35), (c + m * 0.35, s1 - m))
    for a, b in cols:
        for lo, hi in ((0.09, 0.37), (0.43, 0.70)):
            _raised(parts, "door", fr, a, b, z0 + lo * h, z0 + hi * h, face)
    if fan:
        r = w * 0.30
        y = z0 + 0.79 * h
        k = 13
        arc = [(c + r * math.cos(math.pi * i / (k - 1)),
                y + r * 0.92 * math.sin(math.pi * i / (k - 1)))
               for i in range(k)]
        parts.add("obscure", ([fr.at(s, z, face + 0.004) for s, z in arc],
                              [tuple(range(k))]))
        rim = [(c + (r + 0.03) * math.cos(math.pi * i / (k - 1)),
                y + (r * 0.92 + 0.03) * math.sin(math.pi * i / (k - 1)))
               for i in range(k)]
        v = [fr.at(s, z, face + 0.012) for s, z in arc + rim]
        parts.add("door", (v, [(i, k + i, k + i + 1, i + 1)
                               for i in range(k - 1)]))
        parts.add("door", fr.box(c - r - 0.03, c + r + 0.03, y - 0.03, y,
                                 face, face + 0.012))
    x = s1 - 0.055 if handle_right else s0 + 0.055
    mid = z0 + 0.48 * h
    parts.add("metal", fr.box(x - 0.016, x + 0.016, mid - 0.11, mid + 0.13,
                              face, face + 0.012))
    a, b = (x - 0.12, x) if handle_right else (x, x + 0.12)
    parts.add("metal", fr.box(a, b, mid + 0.02, mid + 0.04, face + 0.03,
                              face + 0.05))


def _raised(parts, mat, fr, s0, s1, z0, z1, face, arch=0.0):
    """A moulded panel standing 14 mm proud, with a sloped edge."""
    top = [(s1, z1), (s0, z1)] if not arch else [
        (s0 + (s1 - s0) * (1 - i / 8.0),
         z1 + arch * math.sin(math.pi * i / 8.0) ** 1.5) for i in range(9)]
    ring = [(s0, z0), (s1, z0), *top]
    cs, cz = (s0 + s1) / 2.0, (z0 + z1) / 2.0

    def inner(s, z, by):
        return (s + math.copysign(min(by, abs(cs - s)), cs - s) if s != cs
                else s, z + math.copysign(by, cz - z))
    n = len(ring)
    v = [fr.at(s, z, face + 0.0015) for s, z in ring]
    v += [fr.at(*inner(s, z, 0.022), face + 0.014) for s, z in ring]
    parts.add(mat, (v, [tuple(range(n, 2 * n))] + [
        (i, (i + 1) % n, n + (i + 1) % n, n + i) for i in range(n)]))


def garage(parts, fr, s0, s1, z0, z1):
    """Three tall white leaves with arched panels, in a white frame."""
    house_mesh._reveal(parts, fr, s0, s1, z0, z1, 0.11)
    parts.add("frame", fr.box(s0 - 0.05, s1 + 0.05, z1, z1 + 0.075, -0.09,
                              0.03))
    back = -0.05
    for a, b in ((s0, s0 + 0.06), (s1 - 0.06, s1)):
        parts.add("frame", fr.box(a, b, z0, z1, back - 0.06, back + 0.02))
    a, b = s0 + 0.06, s1 - 0.06
    w = (b - a) / 3.0
    for i in range(3):
        p, q = a + i * w + 0.006, a + (i + 1) * w - 0.006
        parts.add("frame", fr.box(p, q, z0 + 0.03, z1 - 0.005, back - 0.05,
                                  back))
        h = z1 - z0
        _raised(parts, "frame", fr, p + 0.10, q - 0.10, z0 + 0.14,
                z0 + 0.32 * h, back)
        _raised(parts, "frame", fr, p + 0.10, q - 0.10, z0 + 0.39 * h,
                z0 + 0.86 * h, back, arch=0.09)
    x = a + 2 * w + 0.05
    parts.add("metal", fr.box(x - 0.014, x + 0.014, z0 + 0.92, z0 + 1.08,
                              back, back + 0.012))
    parts.add("metal", fr.box(x, x + 0.11, z0 + 1.0, z0 + 1.02, back + 0.03,
                              back + 0.05))
    parts.add("gutter", fr.box(a, b, z0 - 0.02, z0 + 0.03, back - 0.05,
                               back - 0.03))


def quoins(parts, fr, s0, s1, z0, z1):
    """Brick dressings, toothed in and out, round a window in render."""
    o0, o1 = -0.02, 0.014
    z, i = z0 - 0.15, 0
    while z < z1 - 0.02:
        top = min(z + 0.225, z1 + 0.02)
        out = 0.225 if i % 2 == 0 else 0.1125
        for a, b in ((s0 - out, s0), (s1, s1 + out)):
            a, b = max(0.0, a), min(fr.length, b)
            if b - a > 0.02:
                parts.add("dressing", fr.box(a, b, z, top, o0, o1))
        z, i = top, i + 1
    parts.add("dressing", fr.box(s0, s1, z0 - 0.15, z0 - 0.045, o0, o1))

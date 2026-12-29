"""Photoreal rendering of the MEASURED geometry, locally, in Blender.

WHY THIS IS A DIFFERENT CLAIM FROM providers/visual.py. The impression
path sends a picture of the model to an image model and asks it not to
move anything; it can, so fidelity.py checks and refuses. This path
never leaves the model at all. Blender is handed the same rectangles,
eaves and ridge the floor plan and the schedules are drawn from, and
Cycles photographs them. The geometry cannot drift because nothing
regenerates it — fidelity is 1.0 by construction, and there is nothing
to check.

So the honest caption changes, and that is the point:

    impression:  "ARTIST'S IMPRESSION — generated, not a photograph."
    this:        "MEASURED GEOMETRY — materials and openings indicative."

IT IS COMPLETELY OFFLINE. No key, no account, no network: the render is
a subprocess, not a request. Every material is PROCEDURAL — Blender's
own brick, noise and wave textures evaluated on the user's machine —
because a texture library would mean a download, a licence and a thing
to go missing. `offline_render()` asserts it, and a test pins it.

WHAT MAKES IT THIS HOUSE AND NOT A HOUSE. Four things, in descending
order of how much they are worth:

  1. The footprint, the heights, and the roof pitch when it has been
     read from the height survey (assumed_shape() lists what was not).
  2. The openings, when the model has them — the renderer draws the
     windows that were recorded, where they were recorded, matching the
     elevation sheets exactly.
  3. The materials, when OpenStreetMap recorded what the walls and roof
     are made of. Rare on British housing, but free and real when there.
  4. Failing 3, an assumption, which `palette()` labels as assumed so
     the caption can say so rather than implying a survey.

The honest ceiling without a photograph is "a house of exactly these
dimensions, in plausible materials". To go past that you need a picture
of the actual building, which is what building/facade.py rectifies onto
a measured wall — the true one-of-one clone, and the next step up.
"""
from __future__ import annotations

import datetime
import json
import math
import os
import shutil
import subprocess
import tempfile

from . import house_mesh
from . import facade, frontage, groundshape
from . import setting as setting_mod

BLENDER = os.environ.get("BLENDER_BIN", "blender")
MIN_VERSION = (4, 2)

# The caption says what is measured and stops there. It used to add that
# "heights and roof pitch are survey-derived", on every house, including
# the ones where the pitch was the 30 degrees the model starts with.
CAPTION = "MEASURED GEOMETRY — materials and openings are indicative."
CAPTION_TAGGED = ("MEASURED GEOMETRY — materials as recorded for this "
                  "building.")


def assumed_shape(bld) -> list:
    """Which parts of the SHAPE nobody measured, in plain words."""
    ex = bld.existing() if bld is not None else None
    if ex is None:
        return []
    out = []
    if ex.classification == "estimated":
        out.append("number of storeys")
    if (ex.roof or {}).get("classification") == "estimated":
        out.append("roof type and pitch")
    if not any(f.get("height_m") for f in
               (bld.survey or {}).get("floors") or []):
        out.append("ceiling heights")
    if not getattr(bld, "terrain", None):
        out.append("level ground")
    return out


class NotAvailable(RuntimeError):
    """Raised with a reason a person can act on."""


def usable() -> tuple:
    """(ok, reason). Checked before the UI offers the button."""
    exe = shutil.which(BLENDER)
    if not exe:
        return (False, f"Blender is not on PATH (looked for {BLENDER!r}). "
                       f"It is a free download from blender.org; this "
                       f"renderer needs {MIN_VERSION[0]}.{MIN_VERSION[1]} "
                       f"or newer and nothing else — no key, no account, "
                       f"no network.")
    try:
        out = subprocess.run([exe, "--version"], capture_output=True,
                             text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError) as e:
        return (False, f"Blender would not start: {e}")
    ver = _parse_version(out)
    if ver is None:
        return (False, f"could not read a version out of {out.strip()[:60]!r}")
    if ver < MIN_VERSION:
        return (False, f"Blender {ver[0]}.{ver[1]} is too old; this needs "
                       f"{MIN_VERSION[0]}.{MIN_VERSION[1]} or newer")
    return (True, "")


def _parse_version(text: str):
    for token in (text or "").split():
        bits = token.split(".")
        if len(bits) >= 2 and bits[0].isdigit() and bits[1].isdigit():
            return (int(bits[0]), int(bits[1]))
    return None


# ------------------------------------------------------- materials

# Real British domestic colours, as linear RGB. Named so the report can
# say which was used and whether it was recorded or assumed.
_WALL = {
    "brick": (0.185, 0.062, 0.042),
    "red_brick": (0.225, 0.088, 0.060),
    "yellow_brick": (0.30, 0.23, 0.12),
    "london_stock": (0.26, 0.20, 0.12),
    "sandstone": (0.33, 0.26, 0.17),
    "stone": (0.28, 0.26, 0.23),
    "limestone": (0.40, 0.37, 0.31),
    "render": (0.52, 0.50, 0.46),
    "plaster": (0.52, 0.50, 0.46),
    "concrete": (0.44, 0.44, 0.42),
    "wood": (0.25, 0.15, 0.08),
    "timber": (0.25, 0.15, 0.08),
}
_BRICKS = ("brick", "red_brick", "yellow_brick", "london_stock")
_DOOR = {"green": (0.022, 0.050, 0.040), "white": (0.74, 0.74, 0.72),
         "black": (0.012, 0.012, 0.013), "red": (0.19, 0.016, 0.014),
         "blue": (0.018, 0.045, 0.125), "brown": (0.085, 0.038, 0.018),
         "oak": (0.31, 0.092, 0.022), "grey": (0.10, 0.11, 0.12)}
_ROOF = {
    "tile": (0.105, 0.062, 0.046),
    "tiles": (0.105, 0.062, 0.046),
    "roof_tiles": (0.105, 0.062, 0.046),
    "clay": (0.145, 0.055, 0.032),
    "slate": (0.026, 0.028, 0.032),
    "concrete": (0.058, 0.049, 0.041),
    "old_tile": (0.078, 0.063, 0.050),
    "metal": (0.18, 0.19, 0.20),
    "thatch": (0.34, 0.26, 0.13),
}
# Colour words OSM uses, where no material was given.
_NAMED = {
    "red": (0.33, 0.07, 0.05), "brown": (0.22, 0.13, 0.07),
    "white": (0.80, 0.79, 0.76), "cream": (0.73, 0.69, 0.57),
    "grey": (0.33, 0.33, 0.33), "gray": (0.33, 0.33, 0.33),
    "black": (0.035, 0.035, 0.035), "yellow": (0.52, 0.42, 0.18),
    "buff": (0.47, 0.40, 0.26), "green": (0.14, 0.22, 0.12),
    "blue": (0.12, 0.16, 0.30),
}


def _hex_rgb(text):
    t = (text or "").strip().lstrip("#")
    if len(t) == 6:
        try:
            srgb = [int(t[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
        except ValueError:
            return None
        # sRGB -> linear, because Blender's Base Color is linear and a
        # hex pasted straight in comes out washed out.
        return tuple(c / 12.92 if c <= 0.04045
                     else ((c + 0.055) / 1.055) ** 2.4 for c in srgb)
    return None


def palette(bld) -> dict:
    """Colours for this building, and whether they were recorded.

    `assumed` lists what nobody told us, so the caller can caption the
    picture honestly instead of implying the brick was surveyed.
    """
    m = (getattr(bld, "materials", None) or {})
    assumed, used = [], {}

    def pick(table, mat_key, col_key, default, what):
        mat = (m.get(mat_key) or "").strip().lower().replace(" ", "_")
        col = m.get(col_key)
        rgb = _hex_rgb(col) or _NAMED.get((col or "").strip().lower())
        if mat in table:
            used[what] = mat
            # A recorded colour refines a recorded material.
            return rgb or table[mat]
        if rgb is not None:
            used[what] = f"colour {col}"
            return rgb
        assumed.append(what)
        return default

    wall = pick(_WALL, "wall_material", "wall_colour",
                _WALL["red_brick"], "walls")
    roof = pick(_ROOF, "roof_material", "roof_colour",
                _ROOF["tile"], "roof")
    wall_mat = (m.get("wall_material") or "").strip().lower()
    # An energy assessor records whether the frames are plastic, and in
    # Britain plastic frames are white until somebody says otherwise.
    if (getattr(bld, "survey", None) or {}).get("white_upvc"):
        used["windows"] = "uPVC, from the energy survey"
    return {
        "frame_rgb": [0.80, 0.80, 0.78],
        "door_rgb": list(_DOOR.get(m.get("door_colour"), _DOOR["green"])),
        "wall_rgb": list(wall),
        "upper_rgb": [0.56, 0.50, 0.385],            # cream masonry paint
        "brick_rgb": list(wall if wall_mat in _BRICKS
                          else _WALL["red_brick"]),
        "roof_rgb": list(roof),
        # Concrete tiles are big and rolled; clay and slate lie flat.
        "roof_rolled": used.get("roof") == "concrete",
        "roof_aged": used.get("roof") == "old_tile",
        # Render and stone are smooth; brick gets a bond pattern.
        "wall_is_masonry": wall_mat not in ("render", "plaster", "concrete"),
        "recorded": used,
        "assumed": assumed,
    }


# ------------------------------------------------------- geometry

def solid_mesh(solid: dict, holes=None, look=None) -> dict:
    """Walls and roof for one block, as verts and faces in metres.

    The maths is house_mesh.shell, and its ridge is Building.ridge_m to
    the millimetre: the picture and the schedules are one building.
    """
    return house_mesh.shell(solid, holes, look)


# ------------------------------------------------------- openings

def edge_points(b, edge):
    """EXACTLY sheets._edge_points, so a window in the render is the
    window on the elevation."""
    if edge not in house_mesh.EDGES:
        return None
    return house_mesh.wall_edge(
        (b["x"], b["y"], b["x"] + b["width"], b["y"] + b["depth"]), edge)


def opening_quads(blocks, openings, inset=house_mesh.REVEAL_M):
    """Each opening that fits its wall, as the plane its glass sits in:
    `inset` metres BEHIND the wall face, never in front of it."""
    by_id = {b["id"]: b for b in blocks}
    out = []
    for o in openings:
        b = by_id.get(o.get("block_id"))
        at = house_mesh.place(b, o) if b else None
        if at is None:
            continue
        edge, s0, s1, z0, z1 = at
        fr = house_mesh.WallFrame(*edge_points(b, edge))
        out.append({"kind": o.get("kind", "window"), "edge": edge,
                    "block_id": b["id"],
                    "quad": [list(fr.at(s, z, -inset)) for s, z in
                             ((s0, z0), (s1, z0), (s1, z1), (s0, z1))]})
    return out


def derived_openings(blocks, storeys_by_block, joined=(), door_side=None,
                     look=None):
    """Where a house this size usually has its door and windows.

    INDICATIVE AND LABELLED AS SUCH: no public record says where a
    house's windows are. Anything the model DOES record is used instead.
    A wall shared with next door gets none, because it cannot have any.
    """
    out = []
    joined = set(joined)
    look = look or {}
    tall = look.get("bay") not in (None, "no")
    for k, b in enumerate(blocks):
        n = max(1, int(storeys_by_block.get(b["id"], 2)))
        # The door is on the open side of a pair unless somebody who has
        # seen the house says otherwise. Left and right are from the street.
        mirror = (door_side == "right" if door_side else "left" in joined)

        # Upstairs windows of this kind of house sit right under the eaves.
        head = min(2.35, float(b.get("storey_height") or 2.65) - 0.17)

        def put(edge, lvl, centre, w, h, sill, kind="window", most=0.46):
            (ax, ay), (bx, by) = edge_points(b, edge)
            L = math.hypot(bx - ax, by - ay)
            if mirror:
                centre = 1.0 - centre
            w = min(w, L * most)
            a = min(max(centre * L - w / 2.0, 0.35), L - w - 0.35)
            out.append({"block_id": b["id"], "edge": edge, "kind": kind,
                        "along_m": a, "width": w, "height": h,
                        "sill": sill, "level": lvl})
        for edge in house_mesh.EDGES:
            (ax, ay), (bx, by) = edge_points(b, edge)
            L = math.hypot(bx - ax, by - ay)
            if edge in joined or L < 2.2:
                continue
            for lvl in range(n):
                if edge == "front" and k and L <= 3.6:
                    # one window, or the garage door, in a side extension
                    if lvl == 0 and look.get("garage") == "yes" and L > 2.2:
                        put(edge, lvl, 0.5, 2.3, 2.1, 0.0, "garage", 0.95)
                    elif lvl == 0:
                        put(edge, lvl, 0.5, 1.8, 1.25, 1.0, most=0.72)
                    else:
                        put(edge, lvl, 0.5, 1.8, 1.2, head - 1.2, most=0.72)
                elif edge == "front":
                    # The hall and stairs run up the open side, and the
                    # big rooms are against the party wall.
                    if lvl == 0 and k == 0:
                        put(edge, lvl, 0.24, 0.90, 2.08, 0.0, "door")
                    elif lvl == 0:
                        put(edge, lvl, 0.24, 0.95, 1.0, 1.1)
                    elif tall:
                        put(edge, lvl, 0.24, 1.07, 1.2, head - 1.2)
                    else:
                        put(edge, lvl, 0.24, 0.98, 0.98, head - 0.98)
                    if L > 3.6:
                        wide = 1.98 if L < 7.5 else 2.35
                        if lvl == 0:
                            put(edge, lvl, 0.68, wide, 1.32, 0.98)
                        else:
                            put(edge, lvl, 0.68, wide, 0.98, head - 0.98)
                elif edge == "rear":
                    put(edge, lvl, 0.30, 1.75, 1.2, 0.95)
                    if L > 3.6:
                        put(edge, lvl, 0.76, 1.2, 1.1, 1.05)
                elif lvl == n - 1 and L > 4.0:
                    put(edge, lvl, 0.52, 0.62, 0.95, 1.1)
                elif lvl == 0 and L > 7.0:
                    put(edge, lvl, 0.7, 0.62, 0.95, 1.1)
    return out


def sun_vector(lat_deg: float, lon_deg: float, when) -> dict:
    """Where the sun actually is, by NOAA's low-precision algorithm.

    The SAME algorithm as the viewer's setSun, so a shadow in the render
    falls where the shadow on screen falls. Good to about a degree,
    which is far inside what a massing study can justify.
    """
    rad = math.pi / 180.0
    start = when.replace(month=1, day=1, hour=0, minute=0, second=0,
                         microsecond=0)
    day = (when - start).total_seconds() / 86400.0 + 1.0
    g = (357.529 + 0.98560028 * day) * rad
    q = (280.459 + 0.98564736 * day) * rad
    L = q + (1.915 * math.sin(g) + 0.020 * math.sin(2 * g)) * rad
    e = (23.439 - 0.00000036 * day) * rad
    dec = math.asin(math.sin(e) * math.sin(L))
    hours = when.hour + when.minute / 60.0
    ha = ((hours - 12.0) * 15.0 + lon_deg) * rad
    la = lat_deg * rad
    alt = math.asin(math.sin(la) * math.sin(dec) +
                    math.cos(la) * math.cos(dec) * math.cos(ha))
    az = math.atan2(-math.sin(ha),
                    math.tan(dec) * math.cos(la) - math.sin(la) * math.cos(ha))
    return {"altitude_deg": alt / rad,
            "azimuth_deg": (az / rad + 360.0) % 360.0,
            "above_horizon": alt > 0}


def best_sun(bld, side_left: bool, lat, lon):
    """An hour on midsummer day when the front of THIS house is lit.

    Photographers wait for the sun to come round; so does this. The sun
    is where it really is at that hour, not wherever looks nicest. A
    front that faces north gets whatever slanting light it ever gets."""
    faces = (float(getattr(bld, "bearing_deg", 0.0) or 0.0) + 180.0) % 360.0
    best = None
    for half in range(10, 39):
        when = datetime.datetime(2026, 6, 21, half // 2, 30 * (half % 2))
        s = sun_vector(lat, lon, when)
        if s["altitude_deg"] < 20.0:
            continue
        off = (s["azimuth_deg"] - faces + 180.0) % 360.0 - 180.0
        cos_in = (math.cos(math.radians(s["altitude_deg"]))
                  * math.cos(math.radians(off)))
        # 45 degrees across the front is what shows brickwork; and the
        # side the camera can see should be the lit side.
        lit = 1.0 - abs(cos_in - 0.55)
        lit += 0.18 if (off > 0) == side_left else 0.0
        if best is None or lit > best[0]:
            best = (lit, when, s)
    return best[1], best[2]


def _built(solid, plan, openings, *, near, pipes=True, stack=True, look=None,
           cover=(), front=None):
    """One house, ready for the scene. `front`: facade.layout() for it."""
    parts, holes = house_mesh.details(solid, plan, openings, pipes=pipes,
                                      stack=stack, look=look, cover=cover)
    form = house_mesh.roof_form(solid)
    planes, lean = list(form["planes"]), []
    if front and front["bay"]:
        more, gaps, tiled = facade.bay(
            front, plan, float(solid.get("eaves_m", 5.3)),
            solid.get("roof") or {}, look,
            house_mesh.upper_mat(look, "front"))
        parts = parts + more
        holes["front"] = holes.get("front", []) + gaps
        planes += tiled
    if front and front["lean"]:
        more, lean, _ = facade.lean_to(front, plan, look)
        parts = parts + more
    return {"shell": solid_mesh(solid, holes, look), "parts": parts,
            "planes": planes, "lean": lean, "ridges": form["ridges"],
            # how many of the planes are the roof that was measured
            "measured": len(form["planes"]),
            "roof_kind": form["kind"], "near": near, "floor": 0.0,
            "ring": [tuple(p[:2]) for p in solid["ring"]]}


def _turned(house, cx, cy, ang, up=0.0):
    """A house built at the origin, moved to where the map has it."""
    c, s = math.cos(ang), math.sin(ang)

    def go(p):
        return (cx + p[0] * c - p[1] * s, cy + p[0] * s + p[1] * c, p[2] + up)
    house["shell"]["verts"] = [go(p) for p in house["shell"]["verts"]]
    for m in house["parts"]:
        m["verts"] = [go(p) for p in m["verts"]]
    for p in house["planes"] + house["lean"]:
        p["poly"] = [go(q) for q in p["poly"]]
        p["eave"] = [go(q) for q in p["eave"]]
    house["ridges"] = [[go(q) for q in r] for r in house["ridges"]]
    house["ring"] = [go((x, y, 0.0))[:2] for x, y in house["ring"]]
    house["floor"] += up
    return house


def _stand(bld, sc, around) -> dict:
    """Set every house on the surveyed ground, and return that ground.

    Each gets brickwork down to the ground where it falls away from the
    floor, and the front doors get steps. None if nobody surveyed it."""
    terrain = getattr(bld, "terrain", None)
    if not terrain:
        return None
    houses = [*sc["blocks"], *around]
    ground = groundshape.for_picture(terrain, [
        (min(p[0] for p in h["ring"]), min(p[1] for p in h["ring"]),
         max(p[0] for p in h["ring"]), max(p[1] for p in h["ring"]),
         h["floor"]) for h in houses])
    for h in houses:
        got = groundshape.skirt([tuple(p) for p in h["ring"]], h["floor"],
                                ground)
        if got:
            h["parts"].append({"mat": "wall", "verts": got[0],
                               "faces": got[1]})
    for o in sc["openings"]:
        if o["kind"] != "door" or o["edge"] != "front":
            continue
        (ax, ay), (bx, _) = o["quad"][0][:2], o["quad"][1][:2]
        look = getattr(bld, "materials", None) or {}
        doors = [((ax + bx) / 2.0, sc["blocks"][0])]
        main = sc["plan"][0]
        for side in sc["joined"]:               # next door is the mirror
            line = main["x"] + (main["width"] if side == "right" else 0.0)
            if side in ("left", "right") and around:
                doors.append((2 * line - doors[0][0], around[0]))
        for i, (x, h) in enumerate(doors):
            if i == 0 and look.get("front") == "slabs":
                continue                          # it has a landing instead
            verts, faces = [], []
            for x0, y0, x1, y1, z0, z1 in groundshape.door_steps(
                    x, ay, ground):
                k = len(verts)
                verts += [(px, py, z) for z in (z0, z1) for px, py in
                          ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
                faces += [tuple(k + i for i in f) for f in
                          ((4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5),
                           (2, 3, 7, 6), (3, 0, 4, 7))]
            if verts:
                h["parts"].append({"mat": "sill", "verts": verts,
                                   "faces": faces})
    return ground


def _plan(solid, bid):
    x0, y0, x1, y1 = house_mesh.corners(solid["ring"])
    return {"id": bid, "x": x0, "y": y0, "width": x1 - x0, "depth": y1 - y0,
            "base_m": float(solid.get("base_m", 0.0)),
            "storeys": max(1, round(
                (float(solid.get("eaves_m", 5.3))
                 - float(solid.get("base_m", 0.0)))
                / float(solid.get("storey_height") or 2.65))),
            "storey_height": float(solid.get("storey_height") or 2.65)}


def scene(massing: dict, bld=None) -> dict:
    """The whole model, plus what a camera needs to frame it."""
    solids = massing.get("solids") or []
    if not solids:
        raise NotAvailable("there is no geometry to render")
    plan = [_plan(s, s.get("id") or f"b{i}") for i, s in enumerate(solids)]
    storeys = {b["id"]: b["storeys"] for b in plan}
    recorded = [o.as_dict() if hasattr(o, "as_dict") else dict(o)
                for o in (getattr(bld, "openings", None) or [])]
    joined = tuple((solids[0].get("roof") or {}).get("joined") or ())
    look = getattr(bld, "materials", None) or {}
    front = facade.layout(plan, storeys, joined, look)
    openings = [o for o in recorded or derived_openings(
        plan, storeys, joined, look.get("door_side"), look)
        if not facade.hidden(o, plan, front)
        and (recorded or not _covered(o, plan))]
    solid_box = [(b["x"], b["y"], b["x"] + b["width"], b["y"] + b["depth"],
                  float(s.get("eaves_m", 5.3)))
                 for s, b in zip(solids, plan)]
    blocks = [_built(s, b, [o for o in openings
                            if o.get("block_id") == b["id"]],
                     near=True, look=look,
                     stack=i == 0 and look.get("chimney") != "no",
                     cover=[c for k, c in enumerate(solid_box) if k != i],
                     front=front if i == 0 else None)
              for i, (s, b) in enumerate(zip(solids, plan))]
    xs = [v[0] for b in blocks for v in b["shell"]["verts"]]
    ys = [v[1] for b in blocks for v in b["shell"]["verts"]]
    quads = opening_quads(plan, openings)
    if front["lean"]:
        quads.append({"kind": "door", "edge": "front",
                      "quad": facade.lean_to(front, plan[0], look)[2]})
    x0, x1 = facade.front_run(plan)
    return {"blocks": blocks, "openings": quads,
            # everything outdoors is laid out from the whole front
            "front": [x0, plan[0]["y"], x1,
                      max(b["y"] + b["depth"] for b in plan)],
            "opening_source": "model" if recorded else "derived",
            "bounds": [min(xs), min(ys), max(xs), max(ys)],
            "top": max(b["shell"]["top"] for b in blocks),
            "joined": list(joined), "plan": plan}


def _covered(o, plan):
    """Is this wall position behind an extension? Then it has no window."""
    b = next(p for p in plan if p["id"] == o["block_id"])
    at = house_mesh.place(b, o)
    if at is None:
        return True
    fr = house_mesh.WallFrame(*edge_points(b, at[0]))
    for s in (at[1], (at[1] + at[2]) / 2.0, at[2]):
        x, y, _ = fr.at(s, 0.0, 0.15)
        if any(p is not b and p["x"] < x < p["x"] + p["width"]
               and p["y"] < y < p["y"] + p["depth"] for p in plan):
            return True
    return False


def context(massing, bld, sc, cam=None, limit=14) -> list:
    """The other half of the pair, and the real houses round about.

    Positions and outlines are from the map; their looks are borrowed
    from this house, because nothing says otherwise."""
    solid = massing["solids"][0]
    main = sc["plan"][0]
    rect = house_mesh.corners(solid["ring"])
    out = []
    joined = set(sc["joined"])
    opposite = {"left": "right", "right": "left"}
    look = getattr(bld, "materials", None) or {}
    door_side = look.get("door_side")
    # Same builder, so the same windows and stacks; but whatever this house
    # has done to its own front door, next door has not.
    look = {k: v for k, v in look.items() if k not in (
        "door_style", "porch", "garage", "chimney_brick", "curtains",
        "window_surround")}
    ends = look.get("chimney") == "ends"
    for side in joined & set(opposite):
        w = main["width"]
        x0 = rect[2] if side == "right" else rect[0] - w
        roof = dict(solid.get("roof") or {}, joined=[opposite[side]])
        ring = [[x0, rect[1]], [x0 + w, rect[1]], [x0 + w, rect[3]],
                [x0, rect[3]]]
        twin = dict(solid, ring=ring, roof=roof)
        p = _plan(twin, "attached")
        n = {"attached": p["storeys"]}
        its = dict(look, door_side=opposite.get(door_side))
        front = facade.layout([p], n, roof["joined"], its)
        out.append(_built(twin, p, [
            o for o in derived_openings([p], n, roof["joined"],
                                        opposite.get(door_side), look)
            if not facade.hidden(o, [p], front)],
            near=True, stack=ends, look=look, front=front))
    rings = ((getattr(bld, "setting", None) or {}).get("neighbours") or [])
    from .model import oriented_bbox
    for ring in rings[:limit]:
        if cam and setting_mod.in_the_way(ring, cam, rect):
            continue
        cx, cy, w, d, ang = oriented_bbox(ring)
        if w < d:
            w, d, ang = d, w, ang + math.pi / 2
        if not (4.0 < w < 40.0 and 3.5 < d < 16.0):
            continue
        # turn the long side with the door towards our street
        if math.sin(ang - math.pi / 2) > 0:
            ang += math.pi
        s = {"ring": [[-w / 2, -d / 2], [w / 2, -d / 2], [w / 2, d / 2],
                      [-w / 2, d / 2]], "base_m": 0.0,
             "eaves_m": solid["eaves_m"],
             "roof": dict(solid.get("roof") or {}, joined=[],
                          ridge_along="x")}
        p = dict(_plan(s, "n"), storey_height=main["storey_height"])
        n = max(1, round(float(s["eaves_m"]) / p["storey_height"]))
        up = 0.0
        if getattr(bld, "terrain", None):       # its own ground, not ours
            up = float(groundshape.at(bld.terrain, [q[0] for q in ring],
                                      [q[1] for q in ring]).mean())
        its = facade.layout([p], {"n": n}, (), look)
        out.append(_turned(_built(s, p, [
            o for o in derived_openings([p], {"n": n}, look=look)
            if not facade.hidden(o, [p], its)],
            near=False, pipes=False, look=look, front=its,
            stack=look.get("chimney") != "no"), cx, cy, ang, up))
    for h in out:
        for part in h["parts"]:
            if part["mat"] == "door":
                part["mat"] = "doorx"
    return out


def _srgb(rgb):
    return [round(12.92 * c if c <= 0.0031308
                  else 1.055 * c ** (1 / 2.4) - 0.055, 3) for c in rgb]


# Behind-the-glass parts are only worth drawing with real light.
_SCREEN_SKIPS = {"room", "curtain", "mortar"}


def screen_look(massing, bld) -> dict:
    """The same house as the render, light enough to spin on screen.

    [{mat, own, verts, tris}] with `own` False for next door and the
    neighbours. One geometry, two renderers: what is on screen is what
    the picture will show."""
    sc = scene(massing, bld)
    pal = palette(bld)
    meshes = {}

    def put(mat, own, verts, faces):
        got = meshes.setdefault((mat, own), ([], []))
        k = len(got[0]) // 3
        for v in verts:
            got[0].extend(round(c, 3) for c in v)
        for f in faces:
            for i in range(1, len(f) - 1):
                got[1].extend((f[0] + k, f[i] + k, f[i + 1] + k))
    around = context(massing, bld, sc, limit=8)
    ground = _stand(bld, sc, around)
    g = _garden(massing, bld, sc)
    ground = _pave(massing, sc, g, ground)
    if ground:
        for mat, quads, lift in (
                ("road", [r["carriageway"] for r in g["roads"]], 0.10),
                ("pavement", [p for r in g["roads"]
                              for p in r["pavements"]], 0.13),
                ("drive", g["drive"], 0.12)):
            for q in quads:
                if max(abs(v) for p in q for v in p) < groundshape.HALF_M:
                    put(mat, False, *groundshape.drape(q, ground, lift, 0.5))
    for own, houses in ((True, sc["blocks"]), (False, around)):
        for h in houses:
            for kind in ("wall", "upper", "roof"):
                put("felt" if kind == "roof" and h["roof_kind"] == "flat"
                    else kind, own, h["shell"]["verts"],
                    [f for k, f in h["shell"]["faces"] if k == kind])
            for kind, planes in (("roof", h["planes"][h["measured"]:]),
                                 ("leanroof", h["lean"])):
                for p in planes:
                    put(kind, own, p["poly"], [tuple(range(len(p["poly"])))])
            for p in h["parts"]:
                if p["mat"] not in _SCREEN_SKIPS:
                    put(p["mat"], own, p["verts"], p["faces"])
    return {
        "meshes": [{"mat": m, "own": own, "verts": v, "tris": t}
                   for (m, own), (v, t) in meshes.items() if t],
        "colours": {
            "wall": _srgb(pal["wall_rgb"]), "soldier": _srgb(pal["wall_rgb"]),
            "upper": _srgb(pal["upper_rgb"]),
            "dressing": _srgb(pal["brick_rgb"]),
            "roof": _srgb(pal["roof_rgb"]), "door": _srgb(pal["door_rgb"]),
            "frame": _srgb(pal["frame_rgb"]),
            "fascia": _srgb(pal["frame_rgb"])},
        "brick": pal["wall_is_masonry"], "joined": sc["joined"],
        "openings_from": sc["opening_source"],
        # every other line: a metre is plenty to spin round on screen
        "ground": dict(ground, step=ground["step"] * 2,
                       z=[r[::2] for r in ground["z"][::2]])
        if ground else None}


def _garden(massing, bld, sc) -> dict:
    """The made-up garden round the mapped street, for this house."""
    mapped = getattr(bld, "setting", None) or {}
    door = next((o for o in sc["openings"] if o["kind"] == "door"
                 and o["edge"] == "front"), None)
    return setting_mod.garden(
        tuple(sc["front"]), sc["joined"],
        mapped, seed_rects=[house_mesh.corners(r)
                            for r in mapped.get("neighbours") or []],
        door_x=(door["quad"][0][0] + door["quad"][1][0]) / 2.0
        if door else None, look=getattr(bld, "materials", None))


def _pave(massing, sc, g, ground):
    """Slabs, landing and steps, where the house is known to have them."""
    edge_y = g.pop("edge_y")
    if not g["slabs"]:
        return ground
    rect = tuple(sc["front"])
    parts, ground, foot = frontage.paved(rect, sc["joined"], edge_y, ground,
                                         g["steps"],
                                         [o["quad"] for o in sc["openings"]
                                          if o["edge"] == "front"
                                          and o["kind"] != "door"
                                          and o["quad"][0][2] < 2.0]
                                         if g["planters"] else ())
    sc["blocks"][0]["parts"] += parts
    if foot is not None:                          # path from steps to street
        side = -1.0 if g["free_left"] else 1.0
        a, b = sorted((rect[0] if g["free_left"] else rect[2],
                       (rect[0] if g["free_left"] else rect[2])
                       + side * frontage.STEPS_W))
        g["paving"].append([(a, edge_y(a)), (b, edge_y(b)), (b, foot),
                            (a, foot)])
    return ground


# --------------------------------------------------------- render
#
# Every surface is PROCEDURAL and every leaf is geometry: no image files,
# so no download, no licence and nothing to go missing.
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "blender_script.py"), encoding="utf-8") as _fh:
    _SCRIPT = _fh.read()


def specification(massing, *, out_path, bld=None, width=1500, height=1000,
                  samples=96, yaw=None, pitch=0.3, dist=None, sun_alt=None,
                  sun_az=None, look_z=0.0, cloud=0.75, sky=0.21, sun_energy=4.6,
                  exposure=0.0) -> dict:
    """Everything Blender is told. No yaw means "from the street"."""
    sc = scene(massing, bld)
    pal = palette(bld if bld is not None else _NoMaterials())
    rect = tuple(sc["front"])
    joined = sc["joined"]
    if yaw is None:
        cam = setting_mod.street_camera(rect, joined, sc["top"])
    else:
        # The walls, not the eaves: what the viewer centres itself on.
        x0 = min(p["x"] for p in sc["plan"])
        y0 = min(p["y"] for p in sc["plan"])
        x1 = max(p["x"] + p["width"] for p in sc["plan"])
        y1 = max(p["y"] + p["depth"] for p in sc["plan"])
        cam = setting_mod.orbit_camera(
            (x0, y0, x1, y1), yaw, pitch,
            dist or max(x1 - x0, y1 - y0, 6.0) * 2.1, look_z)
    when = None
    if sun_az is None or sun_alt is None:
        when, s = best_sun(bld, "left" not in joined,
                           float(getattr(bld, "anchor_lat", None) or 52.5),
                           float(getattr(bld, "anchor_lon", None) or -1.9))
        sun_alt, sun_az = s["altitude_deg"], s["azimuth_deg"]
    sc["context"] = context(massing, bld, sc, cam, limit=24)
    around = _garden(massing, bld, sc)
    around["ground"] = _pave(massing, sc, around,
                             _stand(bld, sc, sc["context"]))
    if around["ground"]:
        # A person stands on the street, wherever the street is.
        under = groundshape.at(around["ground"], *cam["pos"][:2])
        cam["pos"][2] = (cam["pos"][2] + under if yaw is None
                         else max(cam["pos"][2], under + 0.4))
    # nothing may grow between the camera and the house
    around["trees"] = [t for t in around["trees"]
                       if not setting_mod.in_the_way(
                           [(t[0] - 2, t[1] - 2), (t[0] + 2, t[1] + 2)],
                           cam, rect)]
    # THE SUN ARRIVES AS A COMPASS BEARING AND THE SCENE IS NOT NORTH-UP:
    # it is the building's own frame, whose +y lies at bearing_deg.
    turn = float(getattr(bld, "bearing_deg", 0.0) or 0.0)
    return {"scene": sc, "palette": pal, "setting": around, "camera": cam,
            "out": out_path, "width": width, "height": height,
            "samples": samples, "sun_alt": sun_alt,
            "sun_az": (sun_az - turn) % 360.0, "sun_az_compass": sun_az,
            "sun_at": when.strftime("21 June, %H:%M UTC") if when else None,
            "sky": sky, "sun_energy": sun_energy, "exposure": exposure,
            "cloud": cloud, "cloud_seed": 3.7, "seed": 7}


def render(massing: dict, *, out_path: str, bld=None, timeout_s=1800,
           **options) -> dict:
    """Render the measured massing with Cycles. Returns a report.

    Offline by construction: Blender is launched with --factory-startup
    and --offline-mode, every texture is procedural, and nothing in the
    spec is a URL.
    """
    ok, why = usable()
    if not ok:
        raise NotAvailable(why)
    spec = specification(massing, out_path=out_path, bld=bld, **options)
    sc, pal = spec["scene"], spec["palette"]
    with tempfile.TemporaryDirectory() as tmp:
        spec_path = os.path.join(tmp, "spec.json")
        script_path = os.path.join(tmp, "build.py")
        with open(spec_path, "w") as fh:
            json.dump(spec, fh)
        with open(script_path, "w") as fh:
            fh.write(_SCRIPT)
        env = dict(os.environ, TWIN_SPEC=spec_path)
        try:
            proc = subprocess.run(
                blender_argv(script_path),
                capture_output=True, text=True, timeout=timeout_s, env=env)
        except subprocess.TimeoutExpired:
            raise NotAvailable(f"Blender did not finish within {timeout_s}s")
    if "TWIN_RENDER_OK" not in (proc.stdout or ""):
        tail = ((proc.stderr or "") + (proc.stdout or ""))[-1200:]
        raise NotAvailable(f"Blender failed to render: {tail}")
    if not os.path.exists(out_path):
        raise NotAvailable("Blender reported success but wrote no file")
    told = getattr(bld, "materials", None) or {}
    assumed = assumed_shape(bld)
    assumed += [f"{w[:-1] if w == 'walls' else w} material"
                for w in pal["assumed"]]
    if sc["opening_source"] == "derived":
        assumed.append("window positions" if told.get("door_side")
                       else "door and window positions")
    assumed.append(("" if told.get("chimney") else "chimney, ")
                   + ("sizes of the paving and steps, back garden and trees"
                      if told.get("front") == "slabs"
                      else "gutters, garden, hedges and trees"))
    return {
        "path": out_path,
        "engine": "cycles",
        "samples": spec["samples"],
        "blocks": len(sc["blocks"]),
        "openings": len(sc["openings"]),
        "openings_from": sc["opening_source"],
        "materials_recorded": pal["recorded"],
        "materials_assumed": pal["assumed"],
        "assumed": assumed,
        "classification": "derived",
        "caption": CAPTION_TAGGED if pal["recorded"] and not pal["assumed"]
        else CAPTION,
        "offline": True,
        "sun_azimuth_compass": spec["sun_az_compass"],
        "sun_azimuth_scene": spec["sun_az"],
        "sun_altitude": spec["sun_alt"],
        "sun_at": spec["sun_at"],
        # NOT a fidelity score. There is nothing to score: the renderer
        # was handed the measured geometry and photographed it.
        "geometry": "measured — rendered directly, not regenerated",
    }


def blender_argv(script_path):
    """The exact command line. Separated so a test can assert it.

    --offline-mode stops Blender contacting anything (extensions, update
    checks); --factory-startup ignores whatever add-ons the machine has,
    so the render is the same on every machine and cannot be changed by
    something installed locally.
    """
    return [shutil.which(BLENDER), "--background", "--factory-startup",
            "--offline-mode", "--python", script_path]


class _NoMaterials:
    materials = {}
    openings = []

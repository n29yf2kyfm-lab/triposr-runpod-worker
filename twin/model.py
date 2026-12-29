"""THE authoritative building model. One geometry, every view.

The brief is explicit and it is the right call: "Maintain one
authoritative geometry model behind both interfaces. Do not maintain
disconnected fake 2D and 3D representations." So this module is the
single source of truth, and the 3D viewer, the floor plan, the
quantities and the regulations check are all READERS of it. Editing
happens through commands.py, never by touching two pictures.

THE FRAME. Everything is metres on a tangent plane whose origin is a
corner of the building and whose +y axis runs along the building's
depth, +x along its frontage. Working in a building-aligned frame rather
than north-up is what makes a rear extension "extend +y" instead of
"extend along a bearing of 20.4 degrees", and it is what lets the
existing building/model3d.py engine — which wants axis-aligned rectangles
— consume this without a reprojection step that could silently rotate a
house.

WHAT IS MEASURED AND WHAT IS NOT, per element. A footprint traced by OSM
volunteers is `verified` as published. A storey count inferred from a
LIDAR height is `derived`. A wall the user drags is `user`. The model
carries that per element and never averages it away — a drawing that
cannot tell you which of its lines were surveyed is a drawing nobody
should build from.
"""
from __future__ import annotations

import math
import uuid
from dataclasses import asdict, dataclass, field
from typing import List, Optional

from . import geodesy, house_mesh
from .provenance import (CLASS_DERIVED, CLASS_ESTIMATED, CLASS_USER,
                         CLASS_VERIFIED, Provenance)

DEFAULT_STOREY_H = 2.65
DEFAULT_WALL_T = 0.3
MIN_WALL_M = 0.3


# --------------------------------------------------------------- shapes
def oriented_bbox(ring):
    """Minimum-area rectangle around a ring: (cx, cy, w, d, bearing_rad).

    Rotating calipers over the convex hull. The axis-aligned bbox is the
    wrong tool here — a house at 20 degrees to north gets a bbox 25%
    too big, and every quantity derived from it inherits that.
    """
    pts = [tuple(p) for p in (ring[:-1] if ring[0] == ring[-1] else ring)]
    if len(pts) < 3:
        raise ValueError("need at least 3 points")
    hull = _convex_hull(pts)
    best = None
    for i in range(len(hull)):
        ax, ay = hull[i]
        bx, by = hull[(i + 1) % len(hull)]
        ang = math.atan2(by - ay, bx - ax)
        c, s = math.cos(-ang), math.sin(-ang)
        xs = [p[0] * c - p[1] * s for p in hull]
        ys = [p[0] * s + p[1] * c for p in hull]
        w, h = max(xs) - min(xs), max(ys) - min(ys)
        if best is None or w * h < best[0]:
            cx = (max(xs) + min(xs)) / 2
            cy = (max(ys) + min(ys)) / 2
            # back to world
            best = (w * h, cx * c + cy * s, -cx * s + cy * c, w, h, ang)
    _, cx, cy, w, h, ang = best
    return cx, cy, w, h, ang


def _convex_hull(pts):
    pts = sorted(set(pts))
    if len(pts) <= 2:
        return pts

    def half(points):
        out = []
        for p in points:
            while len(out) >= 2:
                (ox, oy), (px, py) = out[-2], out[-1]
                if (px - ox) * (p[1] - oy) - (py - oy) * (p[0] - ox) > 0:
                    break
                out.pop()
            out.append(p)
        return out

    return half(pts)[:-1] + half(reversed(pts))[:-1]


def polygon_area_m(ring):
    """Shoelace, in a metric frame. Metres in, m2 out."""
    pts = ring[:-1] if ring[0] == ring[-1] else ring
    s = 0.0
    for i in range(len(pts)):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % len(pts)]
        s += x0 * y1 - x1 * y0
    return abs(s) / 2.0


def rect_ring(x, y, w, d):
    return [[x, y], [x + w, y], [x + w, y + d], [x, y + d], [x, y]]


# --------------------------------------------------------------- pieces
@dataclass
class Block:
    """A rectangular mass: the house, or an extension, or a garage.

    Rectangles rather than free polygons because every downstream
    consumer — the regulations check, the quantities take-off, the floor
    plan — is built on them, and because a rear extension IS a rectangle.
    A free-form footprint is carried on the Building as the traced
    outline and reconciled against the blocks, with the difference
    reported rather than hidden.
    """
    id: str
    name: str
    x: float
    y: float
    width: float
    depth: float
    storeys: int = 2
    base_level: int = 0
    storey_height: float = DEFAULT_STOREY_H
    classification: str = CLASS_USER
    roof: Optional[dict] = None
    note: str = ""

    def ring(self):
        return rect_ring(self.x, self.y, self.width, self.depth)

    def area(self):
        return self.width * self.depth

    def edges(self):
        """(id, name, [p0, p1], outward_normal) for each side."""
        x0, y0, x1, y1 = self.x, self.y, self.x + self.width, self.y + self.depth
        return [
            (f"{self.id}:front", "front", [[x0, y0], [x1, y0]], (0.0, -1.0)),
            (f"{self.id}:right", "right", [[x1, y0], [x1, y1]], (1.0, 0.0)),
            (f"{self.id}:rear", "rear", [[x1, y1], [x0, y1]], (0.0, 1.0)),
            (f"{self.id}:left", "left", [[x0, y1], [x0, y0]], (-1.0, 0.0)),
        ]

    def as_dict(self):
        d = asdict(self)
        d.update(ring=self.ring(), area_m2=round(self.area(), 2))
        return d


@dataclass
class Room:
    """A room inside a block, on one level. The unit the REGULATIONS see.

    Until rooms exist the regulations gate can only say "massing": there
    is no hall for a stair to rise from, no habitable room to need an
    escape window, no wet room to extract from. A room is therefore not
    decoration on the drawing — it is what turns a compliance verdict
    from a shrug into an answer.

    `kind` is the load-bearing field. buildable.py branches on
    circulation / room / kitchen / wet, and getting it wrong is how a
    hall becomes a bedroom that needs a window.
    """
    id: str
    block_id: str
    level: int
    name: str
    kind: str                # room | circulation | kitchen | wet | store
    x: float
    y: float
    width: float
    depth: float
    classification: str = CLASS_USER

    def ring(self):
        return rect_ring(self.x, self.y, self.width, self.depth)

    def area(self):
        return self.width * self.depth

    def as_dict(self):
        d = asdict(self)
        d.update(ring=self.ring(), area_m2=round(self.area(), 2))
        return d


ROOM_KINDS = ("room", "circulation", "kitchen", "wet", "store")

# Minimum sensible dimensions. Not regulations — Part K and the NDSS have
# the real numbers and buildable.py checks them — but a partition dragged
# to 400 mm is a mistake, not a design, and refusing it early is kinder
# than a compliance failure three screens later.
MIN_ROOM_M = 0.9
MIN_ROOM_AREA_M2 = 1.2


@dataclass
class Opening:
    id: str
    block_id: str
    edge: str                 # "front" | "rear" | "left" | "right"
    kind: str                 # "window" | "door" | "bifold" | "rooflight"
    along_m: float            # from the edge's start
    width: float
    height: float
    sill: float = 0.9
    level: int = 0
    classification: str = CLASS_USER

    def as_dict(self):
        return asdict(self)


@dataclass
class Building:
    """The whole twin: what is there, what is proposed, and who says so."""
    id: str
    anchor_lat: float
    anchor_lon: float
    bearing_deg: float                 # compass bearing of local +y
    blocks: List[Block] = field(default_factory=list)
    rooms: List[Room] = field(default_factory=list)
    openings: List[Opening] = field(default_factory=list)
    traced_ring: Optional[list] = None       # the real outline, in metres
    source: Optional[dict] = None            # provenance of the footprint
    address: Optional[str] = None
    ground_m_aod: Optional[float] = None
    notes: List[str] = field(default_factory=list)
    # WHAT THIS HOUSE IS MADE OF, where anybody recorded it. Keys:
    # wall_material, wall_colour, roof_material, roof_colour, each
    # either a string from OpenStreetMap or absent. ABSENT MEANS
    # NOBODY RECORDED IT, never "brick": the renderer falls back to an
    # assumption and must say that it did. This is the difference
    # between a render of a house and a render of THIS house.
    materials: dict = field(default_factory=dict)
    # The energy assessor's own site survey of this home (providers/epc),
    # the walls it shares, and the outlines it shares them with.
    survey: Optional[dict] = None
    party_edges: List[str] = field(default_factory=list)
    attached: list = field(default_factory=list)       # rings, in metres
    setting: Optional[dict] = None     # mapped street and neighbours
    terrain: Optional[dict] = None     # surveyed ground (groundshape.py)
    # WHAT A PERSON HAS VOUCHED FOR. Two facts drive every quantity in
    # this model and neither is truly measured: the storey count (an OSM
    # tag, a LIDAR reading, or a guess) and the fitted rectangle (a best
    # fit to a traced outline that may not be rectangular). Until someone
    # who has seen the house confirms both, no number that depends on
    # them is trusted — the price and the take-off are withheld, and the
    # drawings say PROVISIONAL in the title block.
    confirmed: dict = field(default_factory=lambda: {"storeys": False,
                                                     "footprint": False})

    # -- trust -------------------------------------------------------
    def trust(self):
        """Is this model confirmed enough to quote from?

        Returns what is confirmed, what is not, and for each unconfirmed
        fact the exact question to put to the person — with the value
        the model is currently using and where it came from, so they
        can say yes or correct it rather than guess what is being asked.
        """
        ex = self.existing()
        c = self.confirmed or {}
        asks = []
        if not c.get("storeys"):
            if ex is None:
                src = "there is no surveyed block to confirm"
            elif (self.survey or {}).get("storeys") == ex.storeys:
                src = ("counted on site by an energy assessor, "
                       f"{self.survey.get('surveyed_on')}")
            elif ex.classification == CLASS_VERIFIED:
                src = "from the OpenStreetMap building:levels tag"
            elif ex.classification == CLASS_DERIVED:
                src = "read from LIDAR ridge height with a roof allowed for"
            elif ex.classification == CLASS_USER:
                src = "set by you, not yet confirmed"
            else:
                src = "ASSUMED — nothing published and no LIDAR height"
            asks.append({"what": "storeys",
                         "current": ex.storeys if ex else None,
                         "source": src,
                         "question": (f"Is the existing house "
                                      f"{ex.storeys} storey"
                                      f"{'s' if ex and ex.storeys != 1 else ''}?"
                                      if ex else "How many storeys?")})
        if not c.get("footprint"):
            traced = (polygon_area_m(self.traced_ring)
                      if self.traced_ring else None)
            parts = [b for b in self.blocks if b is not ex
                     and b.id.startswith("part")]
            rect = (ex.area() + sum(b.area() for b in parts)) if ex else None
            off = (abs(traced - rect) / rect * 100
                   if traced and rect else None)
            src = "minimum-area rectangle fitted to the surveyed outline"
            if ex and self.walls_from_survey():
                # The outline is the roof edge and these are the walls:
                # the gap between them is eaves, not a bad fit.
                off, src = None, ("worked out from the room sizes an energy "
                                  "assessor measured, "
                                  f"{self.survey.get('surveyed_on')}")
            if parts:
                src = ("the map outline, divided where the height survey "
                       "steps up or down")
                ask = (f"Is the main house {ex.width:.1f} m by "
                       f"{ex.depth:.1f} m, with "
                       + ", ".join(f"a {b.name.lower()} {b.width:.1f} m by "
                                   f"{b.depth:.1f} m" for b in parts) + "?")
            elif ex:
                ask = (f"Does a {ex.width:.2f} m by {ex.depth:.2f} m "
                       f"rectangle match the house?")
            else:
                ask = "Does the outline match the house?"
            asks.append({"what": "footprint",
                         "current": ({"width_m": ex.width, "depth_m": ex.depth,
                                      "area_m2": round(rect, 2)}
                                     if ex else None),
                         "traced_area_m2": (round(traced, 2)
                                            if traced else None),
                         "mismatch_pct": (round(off, 1)
                                          if off is not None else None),
                         "source": src,
                         "question": ask})
        ok = not asks
        return {
            "confirmed": ok,
            "storeys": bool(c.get("storeys")),
            "footprint": bool(c.get("footprint")),
            "status": "CONFIRMED" if ok else "PROVISIONAL",
            "reason": ("" if ok else
                       "storeys and the fitted outline have not been "
                       "confirmed by someone who has seen the house — "
                       "areas are shown, but nothing is priced from them"),
            "asks": asks,
        }

    # -- frames ------------------------------------------------------
    def frame(self):
        return geodesy.LocalFrame(self.anchor_lat, self.anchor_lon)

    def to_lonlat(self, x, y):
        """Building-frame metres -> (lon, lat). Rotation then tangent."""
        b = math.radians(self.bearing_deg)
        east = x * math.cos(b) + y * math.sin(b)
        north = -x * math.sin(b) + y * math.cos(b)
        f = self.frame()
        return f.to_lonlat(east, north)

    def from_lonlat(self, lon, lat):
        f = self.frame()
        east, north = f.to_m(lon, lat)
        b = math.radians(self.bearing_deg)
        return (east * math.cos(b) - north * math.sin(b),
                east * math.sin(b) + north * math.cos(b))

    def ring_to_lonlat(self, ring):
        return [list(self.to_lonlat(p[0], p[1])) for p in ring]

    # -- reads -------------------------------------------------------
    def block(self, block_id):
        for b in self.blocks:
            if b.id == block_id:
                return b
        return None

    def room(self, room_id):
        for r in self.rooms:
            if r.id == room_id:
                return r
        return None

    def rooms_on(self, level):
        return [r for r in self.rooms if r.level == level]

    def has_rooms(self):
        return bool(self.rooms)

    def existing(self):
        """The block that came from the survey, not from an edit."""
        for b in self.blocks:
            if b.classification in (CLASS_VERIFIED, CLASS_DERIVED):
                return b
        return self.blocks[0] if self.blocks else None

    def walls_from_survey(self):
        """Is the house still the size the assessor's figures give?
        False once somebody has moved a wall."""
        dims, ex = surveyed_rectangle(
            self.survey, _outline_sides(self)), self.existing()
        return bool(dims and ex and all(
            abs(a - b) < 0.005 for a, b in zip(
                sorted(dims), sorted((ex.width, ex.depth)))))

    def wall_thickness(self):
        return (self.survey or {}).get("wall_thickness_m") or DEFAULT_WALL_T

    def block_gia(self, blk):
        """Floor area INSIDE the outer walls, every storey, m2.

        This used to be the outside footprint times the storeys, printed
        on the schedule as "gross internal area": 13 m2 too much on an
        80 m2 semi. An extension's wall against the house belongs to the
        house, so it is not taken off twice."""
        t = self.wall_thickness()

        def off(edge, at, lo, hi, along_x):
            if blk is self.existing() and edge in self.party_edges:
                return PARTY_HALF_M
            for o in self.blocks[:self.blocks.index(blk)]:
                sides = (o.y, o.y + o.depth) if along_x else (o.x, o.x + o.width)
                a, b = ((o.x, o.x + o.width) if along_x
                        else (o.y, o.y + o.depth))
                if (min(abs(at - s) for s in sides) < 0.02
                        and min(hi, b) - max(lo, a) > (hi - lo) / 2.0):
                    return 0.0
            return t
        x0, y0, x1, y1 = blk.x, blk.y, blk.x + blk.width, blk.y + blk.depth
        w = blk.width - (off("left", x0, y0, y1, False)
                         + off("right", x1, y0, y1, False))
        d = blk.depth - (off("front", y0, x0, x1, True)
                         + off("rear", y1, x0, x1, True))
        return max(w, 0.0) * max(d, 0.0) * blk.storeys

    def gia(self):
        return sum(self.block_gia(b) for b in self.blocks)

    def footprint(self):
        return sum(b.area() for b in self.blocks)

    def eaves_m(self):
        return max((b.base_level + b.storeys) * b.storey_height
                   for b in self.blocks) if self.blocks else 0.0

    def ridge_m(self):
        top = 0.0
        for b in self.blocks:
            base = (b.base_level + b.storeys) * b.storey_height
            r = b.roof or {}
            t = math.tan(math.radians(r.get("pitch_deg", 30)))
            # The slope runs ACROSS the ridge the spec names, exactly as
            # the 3D draws it; min(w, d) was a third convention that
            # understated the schedule's ridge height whenever the roof
            # climbed the longer side.
            ra = r.get("ridge_along")
            if ra not in ("x", "y"):
                ra = "y" if b.depth >= b.width else "x"
            span = b.depth if ra == "x" else b.width
            if r.get("kind") == "gabled":
                top = max(top, base + (span / 2) * t)
            elif r.get("kind") == "hipped":
                top = max(top, base + t * house_mesh.hip_run(
                    b.width, b.depth, r.get("joined")))
            elif r.get("kind") == "monopitch":
                top = max(top, base + span * t)
            else:
                top = max(top, base)
        return top

    def measurements(self):
        return {
            "footprint_m2": round(self.footprint(), 2),
            "gia_m2": round(self.gia(), 2),
            "rooms": len(self.rooms),
            "room_area_m2": round(sum(r.area() for r in self.rooms), 2),
            "eaves_height_m": round(self.eaves_m(), 2),
            "ridge_height_m": round(self.ridge_m(), 2),
            "blocks": [{"id": b.id, "name": b.name,
                        "area_m2": round(b.area(), 2),
                        "gia_m2": round(self.block_gia(b), 2),
                        "storeys": b.storeys,
                        "classification": b.classification}
                       for b in self.blocks],
            "trust": self.trust(),
        }

    def geojson(self):
        """Every block as a georeferenced feature, classification intact."""
        feats = []
        for b in self.blocks:
            feats.append({
                "type": "Feature", "id": b.id,
                "geometry": {"type": "Polygon",
                             "coordinates": [self.ring_to_lonlat(b.ring())]},
                "properties": {"name": b.name, "storeys": b.storeys,
                               "classification": b.classification,
                               "area_m2": round(b.area(), 2),
                               "note": b.note},
            })
        if self.traced_ring:
            feats.append({
                "type": "Feature", "id": "traced",
                "geometry": {"type": "Polygon",
                             "coordinates": [
                                 self.ring_to_lonlat(self.traced_ring)]},
                "properties": {"name": "surveyed outline",
                               "classification": CLASS_VERIFIED},
            })
        return {"type": "FeatureCollection", "features": feats}

    def as_dict(self):
        return {
            "id": self.id,
            "anchor": {"lat": self.anchor_lat, "lon": self.anchor_lon,
                       "bearing_deg": self.bearing_deg},
            "address": self.address,
            "ground_m_aod": self.ground_m_aod,
            "blocks": [b.as_dict() for b in self.blocks],
            "rooms": [r.as_dict() for r in self.rooms],
            "openings": [o.as_dict() for o in self.openings],
            "traced_ring": self.traced_ring,
            "source": self.source,
            "measurements": self.measurements(),
            "geojson": self.geojson(),
            "notes": self.notes,
            "confirmed": dict(self.confirmed or {}),
            "materials": dict(self.materials or {}),
            "survey": self.survey,
            "party_edges": list(self.party_edges),
            "attached": self.attached,
        }


# ------------------------------------------------------- construction
# Floor zone between storeys and the step up to the ground floor, neither
# of which an energy survey records. Ordinary domestic construction.
FLOOR_ZONE_M = 0.25
GROUND_STEP_M = 0.15

# What an energy survey's wall description says about the OUTSIDE of the
# wall. A cavity wall is deliberately absent: its outer leaf is usually
# brick, but the survey does not say so.
_SURVEY_WALL = (("solid brick", "brick"), ("sandstone", "sandstone"),
                ("limestone", "limestone"), ("granite", "stone"),
                ("whinstone", "stone"))


def survey_storey_height(survey):
    """Floor-to-floor height from surveyed ceiling heights, or None."""
    hs = [f.get("height_m") for f in (survey or {}).get("floors") or []]
    if not hs or any(not h for h in hs):
        return None
    return round((sum(hs) + FLOOR_ZONE_M * (len(hs) - 1) + GROUND_STEP_M)
                 / len(hs), 3)


PARTY_HALF_M = 0.11       # this home's half of a one-brick party wall


EAVES_M = 0.3             # how far a roof edge usually stands off its wall


def surveyed_rectangle(survey, outline=None):
    """(frontage, depth) outside the walls from the assessor's figures,
    or None when they do not describe a plain rectangle.

    A map outline is traced from the air and follows the ROOF, so it
    comes out larger than the house by the eaves. The survey was
    measured in the rooms. Floor area, exposed wall and party wall are
    three figures for two unknowns, so the third one CHECKS the answer:
    a house with a bay or a rear wing fails it and keeps its outline.

    A porch or a step in the front wall fails it too, though, by a little.
    So on a near miss the map is asked instead: if `outline` (frontage,
    depth) is the floor and party wall that were measured plus ordinary
    eaves, those two figures are right and the wall length has the step in.
    """
    s = survey or {}
    if s.get("extensions") or s.get("measured") not in ("inside", "outside"):
        return None
    fl = [f for f in s.get("floors") or []]
    if not fl or not fl[0].get("area_m2") or not fl[0].get("exposed_wall_m"):
        return None
    area, exposed = fl[0]["area_m2"], fl[0]["exposed_wall_m"]
    party = fl[0].get("party_wall_m") or 0.0
    form = s.get("built_form")
    if form in ("semi-detached", "end-terrace") and party:
        w, d, shared = (exposed - party) / 2.0, party, 1
    elif form == "mid-terrace" and party:
        w, d, shared = exposed / 2.0, party / 2.0, 2
    elif form == "detached" and not party:
        half = exposed / 2.0
        disc = half * half - 4.0 * area
        if disc < 0:
            return None
        d = (half + math.sqrt(disc)) / 2.0
        w, shared = half - d, 0
    else:
        return None
    if w <= 1.0 or d <= 1.0:
        return None
    off = abs(w * d - area) / area
    witness = off > 0.04
    if witness:
        if not (outline and shared and off <= 0.12):
            return None
        w = area / d
    if s["measured"] == "inside":
        t = s.get("wall_thickness_m") or 0.3
        w += (2 - shared) * t + shared * PARTY_HALF_M
        d += 2.0 * t
    if witness and max(abs(outline[0] - w - (2 - shared) * EAVES_M),
                       abs(outline[1] - d - 2.0 * EAVES_M)) > 0.5:
        return None
    return round(w, 3), round(d, 3)


def _outline_sides(bld):
    """(across, along) the party wall, of the outline the map gave."""
    if not bld.traced_ring:
        return None
    xs, ys = zip(*(p[:2] for p in bld.traced_ring))
    w, d = max(xs) - min(xs), max(ys) - min(ys)
    return (d, w) if {"front", "rear"} & set(bld.party_edges) else (w, d)


def street_side(feature, roads, typed=""):
    """Compass bearing from a building to the street it fronts, or None.

    The nearest point of the nearest road, from the building's centre. If
    the street was typed with the address, only that street counts: a
    corner house is often nearer to the side road than to its own.
    """
    if not roads:
        return None
    said = str(typed).lower()
    roads = [r for r in roads if r.get("name")
             and r["name"].lower() in said] or roads
    lon, lat = geodesy.centroid(feature["geometry"])[:2]
    f = geodesy.LocalFrame(lat, lon)
    best = None
    for r in roads:
        pts = [f.to_m(p[0], p[1]) for p in r["line"]]
        for (ax, ay), (bx, by) in zip(pts, pts[1:]):
            vx, vy = bx - ax, by - ay
            L2 = vx * vx + vy * vy
            t = 0.0 if not L2 else max(0.0, min(1.0, -(ax * vx + ay * vy) / L2))
            px, py = ax + t * vx, ay + t * vy
            dist = math.hypot(px, py)
            if best is None or dist < best[0]:
                best = (dist, px, py)
    if best is None or not 1.0 < best[0] < 80.0:
        return None
    return math.degrees(math.atan2(best[1], best[2])) % 360.0


def find_party_edges(bld, rings):
    """Which walls of the existing block have somebody else's building
    hard against them. `rings` are outlines in the building frame."""
    b = bld.existing()
    if b is None:
        return []
    x0, y0, x1, y1 = b.x, b.y, b.x + b.width, b.y + b.depth
    out = []
    for edge, (ax, ay), (bx, by), (nx, ny) in (
            ("front", (x0, y0), (x1, y0), (0, -1)),
            ("rear", (x0, y1), (x1, y1), (0, 1)),
            ("left", (x0, y0), (x0, y1), (-1, 0)),
            ("right", (x1, y0), (x1, y1), (1, 0))):
        hit = 0
        for t in (0.25, 0.5, 0.75):
            px = ax + (bx - ax) * t + nx * 0.4
            py = ay + (by - ay) * t + ny * 0.4
            hit += any(geodesy.point_in_polygon(
                px, py, {"type": "Polygon", "coordinates": [r]})
                for r in rings)
        if hit >= 2:
            out.append(edge)
    return out


def from_footprint(feature, *, lidar=None, address=None, storey_height=None,
                   survey=None, attached=(), front_bearing=None):
    """Build a twin from a REAL selected footprint. Nothing invented.

    `front_bearing` is the compass direction of the street (street_side).
    With it, "front" means the wall facing the road; without it, the
    short side, which is only the usual case.

    Storeys come from an energy assessor's visit if there was one, then
    from an OSM tag if there is one (verified), otherwise
    from the LIDAR height divided by a storey (derived, and said so),
    otherwise the model carries NO storey count and the caller must ask.
    The one thing this must never do is default quietly to two.
    """
    geom = feature["geometry"]
    ring_ll = (geom["coordinates"][0] if geom["type"] == "Polygon"
               else geom["coordinates"][0][0])
    centre = geodesy.centroid(geom)
    f = geodesy.LocalFrame(centre[1], centre[0])
    ring_m = [list(f.to_m(p[0], p[1])) for p in ring_ll]

    cx, cy, w, d, ang = oriented_bbox(ring_m)
    # The long axis is the depth of a UK terrace/semi far more often than
    # not, and the FRONT is the short side. Orient so +y runs along the
    # longer dimension; the bearing records the truth either way.
    if w > d:
        w, d = d, w
        ang += math.pi / 2
    next_door = [[f.to_m(p[0], p[1]) for p in r] for r in attached]

    def off(k):
        if front_bearing is None:
            return (0, 2, 1, 3).index(k)
        # The front looks along local -y, i.e. at bearing + 180.
        faces = -math.degrees(ang + k * math.pi / 2) + 180.0
        return abs((faces - front_bearing + 180.0) % 360.0 - 180.0)

    def shared(k):
        """Is this side against next door? Then it is nobody's front."""
        a = ang + k * math.pi / 2
        run, out = (d, w) if k % 2 else (w, d)
        hits = 0
        for t in (-0.25, 0.0, 0.25):
            x = cx + run * t * math.cos(a) + (out / 2 + 0.4) * math.sin(a)
            y = cy + run * t * math.sin(a) - (out / 2 + 0.4) * math.cos(a)
            hits += any(geodesy.point_in_polygon(
                x, y, {"type": "Polygon", "coordinates": [r]})
                for r in next_door)
        return hits >= 2
    if front_bearing is not None or next_door:
        k = min(range(4), key=lambda k: (shared(k), off(k)))
        ang += k * math.pi / 2
        if k % 2:
            w, d = d, w
    # BEARING IS THE COMPASS BEARING OF LOCAL +Y, WHICH IS DEPTH.
    # `ang` is the angle of the WIDTH axis, so taking 90 - ang gave the
    # bearing of the wrong side and rotated every model 90 degrees off
    # the real building. Depth runs along (-sin ang, cos ang) in
    # east/north, whose compass bearing is -ang.
    bearing = (-math.degrees(ang)) % 360.0

    props = feature.get("properties", {}) or {}
    storeys, storeys_class, note = None, None, ""
    survey = survey or {}
    if storey_height is None:
        storey_height = survey_storey_height(survey)
    lv = props.get("levels")
    if survey.get("storeys"):
        storeys = int(survey["storeys"])
        storeys_class = CLASS_VERIFIED
        note = ("storeys counted on site by an energy assessor, "
                f"{survey.get('surveyed_on')}")
    elif lv not in (None, ""):
        try:
            storeys = max(1, int(float(str(lv).split()[0])))
            storeys_class = CLASS_VERIFIED
            note = "storeys from the OpenStreetMap building:levels tag"
        except ValueError:
            pass
    sh = storey_height or DEFAULT_STOREY_H
    if storeys is None and lidar and lidar.get("height_above_ground_m"):
        h = float(lidar["height_above_ground_m"])
        if h > 1.5:
            # THE LIDAR HEIGHT IS TO THE RIDGE, NOT THE EAVES. Dividing
            # the whole height by a storey rounded a 6.9 m semi — two
            # storeys and a roof — up to three. Take a pitched roof's
            # rise off first: half the shorter plan side at 30 degrees,
            # which is what the estimated roof below is drawn at, so
            # the reading and the model agree with each other.
            rise = (min(w, d) / 2.0) * math.tan(math.radians(30.0))
            walls = max(sh, h - rise)
            storeys = max(1, int(round(walls / sh)))
            storeys_class = CLASS_DERIVED
            note = (f"storeys derived from a LIDAR height of {h:.1f} m: "
                    f"about {rise:.1f} m of roof taken off, then "
                    f"{sh:.2f} m per storey — a reading, not a survey")
    if storeys is None:
        storeys = 1
        storeys_class = CLASS_ESTIMATED
        note = ("NO storey count is published for this building and no "
                "LIDAR height was available: one storey is assumed and "
                "must be corrected before anything is ordered")

    # Local frame: origin at the rectangle's near-left corner, +y depth.
    blk = Block(id="existing", name="Existing building",
                x=0.0, y=0.0, width=round(w, 3), depth=round(d, 3),
                storeys=storeys, storey_height=sh,
                classification=storeys_class or CLASS_ESTIMATED,
                # The estimated ridge follows the LONGER plan side, the
                # way a UK roof almost always does — hardcoding "y" put
                # the ridge across the frontage of any house wider than
                # it is deep.
                roof={"kind": "gabled", "pitch_deg": 30.0, "overhang": 0.3,
                      "ridge_along": "y" if d >= w else "x",
                      "classification": CLASS_ESTIMATED},
                note=note)

    # Anchor at the rectangle corner so local (0,0) is a real place.
    #
    # The block sits at x in [0, w], y in [0, d], so its centre is at
    # (w/2, d/2) in the building frame and the anchor is the rectangle
    # centre MINUS that offset rotated into east/north. to_lonlat uses
    # [[cos b, sin b], [-sin b, cos b]], so both depth terms subtract;
    # adding them put the origin on the opposite corner and slid the
    # whole model off the building it was fitted to.
    b = math.radians(bearing)
    corner_e = cx - (w / 2) * math.cos(b) - (d / 2) * math.sin(b)
    corner_n = cy + (w / 2) * math.sin(b) - (d / 2) * math.cos(b)
    alon, alat = f.to_lonlat(corner_e, corner_n)

    bld = Building(id=uuid.uuid4().hex[:12], anchor_lat=alat, anchor_lon=alon,
                   bearing_deg=bearing, blocks=[blk], address=address,
                   source=props.get("provenance"),
                   ground_m_aod=(lidar or {}).get("ground_m_aod"),
                   # Only what was actually tagged. A key missing here
                   # is the renderer's cue to assume and say so.
                   materials={k: props[k] for k in
                              ("wall_material", "wall_colour",
                               "roof_material", "roof_colour")
                              if props.get(k)},
                   survey=dict(survey) or None)
    fitted_area = blk.area()
    bld.traced_ring = [list(bld.from_lonlat(p[0], p[1])) for p in ring_ll]
    bld.attached = [[[round(v, 3) for v in bld.from_lonlat(p[0], p[1])]
                     for p in r] for r in attached]
    bld.party_edges = find_party_edges(bld, bld.attached)
    if bld.party_edges:
        # A shared roof runs through the party wall, so its ridge
        # crosses that wall: along x when the wall is on the left or
        # right, along y when it is front or rear.
        sides = {"left", "right"} & set(bld.party_edges)
        blk.roof["ridge_along"] = "x" if sides else "y"
        blk.roof["joined"] = list(bld.party_edges)
    _apply_surveyed_rectangle(bld, blk, survey)
    if "wall_material" not in bld.materials:
        said = str(survey.get("walls") or "").lower()
        for phrase, material in _SURVEY_WALL:
            if phrase in said:
                bld.materials["wall_material"] = material
                break

    traced = polygon_area_m(bld.traced_ring)
    rect = fitted_area
    if rect > 0 and abs(traced - rect) / rect > 0.06:
        bld.notes.append(
            f"The surveyed outline measures {traced:.1f} m2 but the "
            f"rectangle fitted to it is {rect:.1f} m2 "
            f"({abs(traced - rect) / rect * 100:.0f}% apart). This "
            f"building is not rectangular: quantities from the rectangle "
            f"are indicative until the shape is edited to match.")
    if storeys_class == CLASS_ESTIMATED:
        bld.notes.append(note)
    return bld


def _apply_surveyed_rectangle(bld, blk, survey):
    """Shrink a roof-traced rectangle onto the surveyed walls.

    The party wall stays where it is, because it is the line two homes
    share; every other side comes in evenly."""
    dims = surveyed_rectangle(survey, _outline_sides(bld))
    if not dims:
        return
    w, d = dims
    party = set(bld.party_edges)
    if party & {"front", "rear"}:
        w, d = d, w                      # the shared wall runs along x
    dw, dd = blk.width - w, blk.depth - d
    if max(abs(dw), abs(dd)) > 1.2:
        bld.notes.append(
            f"The energy survey describes a {w:.2f} x {d:.2f} m house and "
            f"the map outline is {blk.width:.2f} x {blk.depth:.2f} m. They "
            f"are too far apart to be the same shape, so the map outline "
            f"is kept: check one wall with a tape.")
        return
    left = 0.0 if "left" in party else dw if "right" in party else dw / 2.0
    near = 0.0 if "front" in party else dd if "rear" in party else dd / 2.0
    bld.notes.append(
        f"Walls are {w:.2f} x {d:.2f} m outside, worked out from room "
        f"sizes an energy assessor measured on site. The map outline is "
        f"{blk.width:.2f} x {blk.depth:.2f} m because it is traced round "
        f"the roof edge.")
    if not surveyed_rectangle(survey):
        bld.notes.append(
            "The assessor measured a little more outside wall than a plain "
            "rectangle has, so there is a small bay, porch or step in the "
            "walls that this model does not show.")
    move_origin(bld, left, near)
    blk.width, blk.depth = w, d


def move_origin(bld, x, y):
    """Move the ORIGIN to (x, y), so the main block still starts at (0, 0)
    as every sheet and schedule assumes. Blocks are left to the caller."""
    alon, alat = bld.to_lonlat(x, y)
    ring = [bld.to_lonlat(*p) for p in bld.traced_ring]
    joined = [[bld.to_lonlat(*p) for p in r] for r in bld.attached]
    bld.anchor_lon, bld.anchor_lat = alon, alat
    bld.traced_ring = [list(bld.from_lonlat(*p)) for p in ring]
    bld.attached = [[[round(v, 3) for v in bld.from_lonlat(*p)] for p in r]
                    for r in joined]


# ------------------------------------------------- room geometry
def rect_union_area(rects):
    """Union area of axis-aligned rectangles, exactly.

    The obvious sum double-counts wherever two rectangles overlap, and
    the coverage test built on the sum was provably wrong: two stacked
    rooms in one corner summed to 75% of a block that was 62% bare, so
    the whole-block fallback was suppressed and most of the floor plate
    vanished from the engine. Coordinate compression is a dozen lines
    and exact, so there is no reason to approximate.
    """
    rects = [(x0, y0, x1, y1) for x0, y0, x1, y1 in rects
             if x1 - x0 > 1e-12 and y1 - y0 > 1e-12]
    if not rects:
        return 0.0
    xs = sorted({v for r in rects for v in (r[0], r[2])})
    ys = sorted({v for r in rects for v in (r[1], r[3])})
    area = 0.0
    for i in range(len(xs) - 1):
        cx = (xs[i] + xs[i + 1]) / 2.0
        for j in range(len(ys) - 1):
            cy = (ys[j] + ys[j + 1]) / 2.0
            if any(r[0] <= cx <= r[2] and r[1] <= cy <= r[3]
                   for r in rects):
                area += (xs[i + 1] - xs[i]) * (ys[j + 1] - ys[j])
    return area


def room_block_overlap(room, blk):
    """Plan-area overlap between a room and a block, in m²."""
    ox = min(blk.x + blk.width, room.x + room.width) - max(blk.x, room.x)
    oy = min(blk.y + blk.depth, room.y + room.depth) - max(blk.y, room.y)
    return max(0.0, ox) * max(0.0, oy)


def room_inside_building(bld, room, tol=1e-6):
    """Is the room's whole rectangle inside SOME block on its level?

    This is the containment test everything must use instead of "inside
    the block named by room.block_id": the moment a knock-through makes
    one room across two blocks, the anchor block stops being the
    container, and every check still using it either refuses a genuinely
    internal wall or lets a room hang in the open air.
    """
    inside = rect_union_area([
        (max(b.x, room.x), max(b.y, room.y),
         min(b.x + b.width, room.x + room.width),
         min(b.y + b.depth, room.y + room.depth))
        for b in bld.blocks
        if b.base_level <= room.level < b.base_level + b.storeys])
    return inside >= room.area() - tol


# --------------------------------------------- bridge to building/
def to_engine_rooms(bld):
    """Blocks -> building/model3d Room list, for the real pipeline.

    This is the join that makes the twin more than a viewer: the same
    regulations gate, take-off and IFC export the rest of this project
    already does, driven by what the user just dragged on screen.
    """
    import sys
    import os as _os
    p = _os.path.join(_os.path.dirname(_os.path.dirname(
        _os.path.abspath(__file__))), "building")
    if p not in sys.path:
        sys.path.insert(0, p)
    import model3d as M

    # REAL ROOMS WHEN THEY EXIST. A block with rooms drawn in it goes to
    # the engine as those rooms, so the regulations gate sees a hall, a
    # kitchen and a bathroom rather than one solid lump. Only a block
    # with nothing drawn in it falls back to being its own room, and
    # design.assess labels that case "massing" so nobody mistakes the
    # resulting refusals for a verdict on the design.
    # A ROOM CAN SPAN TWO BLOCKS. Knocking a kitchen through into a rear
    # extension makes one room across the old wall, which is the whole
    # point of the job — so the fallback cannot be "this block has no
    # rooms OF ITS OWN". It must be "this block is not covered by any
    # room", or the extension gets a phantom room laid over the real one
    # and the gate reports an island that cannot be entered.
    rooms = []
    for r in bld.rooms:
        # Ceiling height from the room's OWN block where it still means
        # something, else any block on the level — a room spanning two
        # blocks of different heights is inherently ambiguous, but a
        # room inside its own block must use that block's.
        h = None
        own = bld.block(r.block_id)
        candidates = ([own] if own is not None else []) + bld.blocks
        for b in candidates:
            if b.base_level <= r.level < b.base_level + b.storeys:
                h = round(b.storey_height - 0.35, 2)
                break
        rooms.append(M.Room(
            r.name, round(r.x, 3), round(r.y, 3),
            round(r.width, 3), round(r.depth, 3),
            kind=r.kind, storeys=1, base_level=r.level,
            height=h or (DEFAULT_STOREY_H - 0.35)))

    def _covered(blk, level):
        """Fraction of a block's plan occupied by the UNION of rooms."""
        area = blk.width * blk.depth
        if area <= 0:
            return 1.0
        hit = rect_union_area([
            (max(blk.x, r.x), max(blk.y, r.y),
             min(blk.x + blk.width, r.x + r.width),
             min(blk.y + blk.depth, r.y + r.depth))
            for r in bld.rooms if r.level == level])
        return hit / area

    for b in bld.blocks:
        for lvl in range(b.storeys):
            level = b.base_level + lvl
            if _covered(b, level) > 0.6:
                continue
            rooms.append(M.Room(
                f"{b.name} L{level}",
                round(b.x, 3), round(b.y, 3),
                round(b.width, 3), round(b.depth, 3),
                kind="room", storeys=1, base_level=level,
                height=round(b.storey_height - 0.35, 2)))
    return rooms, M


def auto_layout(bld, block_id, level=0, id_seed=None, id_start=0):
    """A sensible STARTING layout for a block, not a design.

    A blank rectangle is a bad place to start from and a wrong place to
    stay: the gate needs a hall, and a user asked to draw one from
    nothing will not bother. This lays out the ordinary UK arrangement
    for the level — hall down one side on the ground floor with the
    living space beside it and the kitchen at the back; landing and
    bedrooms above — sized to whatever the block actually is.

    It is explicitly a starting point. Every room is user-classified and
    every partition is draggable, and the note says so.

    `id_seed` MATTERS MORE THAN IT LOOKS. Undo replays the history, so a
    room id minted from a fresh uuid on every apply() comes back
    different after an undo/redo round trip — the same room under a new
    name, which strands the selection and refuses the next command that
    names it. The caller mints one seed when the command is constructed
    and the ids fall out of it deterministically.
    """
    blk = bld.block(block_id)
    if blk is None:
        raise ValueError(f"no block {block_id!r}")
    if not (blk.base_level <= level < blk.base_level + blk.storeys):
        raise ValueError(f"block {block_id!r} has no level {level}")
    w, d = blk.width, blk.depth
    out = []
    # AN EXTENSION IS NOT A HOUSE. Laying a hall-and-rooms plan into a
    # 4 m rear extension produces rooms reached through rooms, which the
    # gate correctly refuses as inner rooms. What actually gets built is
    # one open space, so that is what is laid out — and it is the user's
    # to change.
    #
    # DETECTED BY SIZE, NOT BY CLASSIFICATION. The first version asked
    # "is some other block survey-classified" — but MoveWall marks the
    # house as user-edited the moment its wall is corrected, after which
    # a 4 m extension got the full hall-and-rooms treatment and the gate
    # refused the layout's own inner rooms. A block half the size of a
    # neighbour it stands against is the annexe whatever the labels say.
    is_extension = any(o is not blk and o.area() >= 2.0 * blk.area()
                       for o in bld.blocks)

    seed = id_seed or uuid.uuid4().hex[:6]

    def R(name, kind, x, y, rw, rd):
        out.append(Room(
            id=f"rm-{seed}-{id_start + len(out)}",
            block_id=blk.id, level=level,
            name=name, kind=kind, x=round(blk.x + x, 3),
            y=round(blk.y + y, 3), width=round(rw, 3), depth=round(rd, 3)))

    def one_room():
        out.clear()
        R("Kitchen/diner" if is_extension else "Room",
          "kitchen" if is_extension else "room", 0, 0, w, d)
        return out

    # A hall wide enough to be one, but never more than a third of the
    # frontage — on a narrow terrace that is what actually gets built.
    # The subdivision needs room for every band it makes: a kitchen of
    # at least ~2 m and a front zone of 2.5 m, so anything shallower
    # than 4.5 m stays one space rather than being minced.
    hall_w = max(0.9, min(1.95, w * 0.33))
    if is_extension or w < 2.4 or d < 4.5:
        return one_room()

    # BAND EDGES ARE ROUNDED COORDINATES, DEPTHS ARE THEIR DIFFERENCES.
    # Rounding each band's depth separately meant Dining's rear edge
    # (round(a)+round(b)) and Kitchen's front edge (round(a+b)) could
    # disagree by a millimetre — outside the partition-pairing tolerance,
    # so a dragged wall sailed through its neighbour. Rounding the CUT
    # LINES once and deriving depths from consecutive cuts makes the
    # bands tile exactly, always.
    if level == blk.base_level:
        kitchen_d = max(2.0, min(max(3.0, d * 0.34), d - 2.5))
        front_d = d - kitchen_d
        y_split = round(front_d * 0.58, 3)
        y_kitchen = round(front_d, 3)
        R("Hall", "circulation", 0, 0, hall_w, y_kitchen)
        R("Living room", "room", hall_w, 0, w - hall_w, y_split)
        R("Dining room", "room", hall_w, y_split,
          w - hall_w, y_kitchen - y_split)
        R("Kitchen", "kitchen", 0, y_kitchen, w, d - y_kitchen)
    else:
        bath_d = max(1.5, min(max(1.9, d * 0.2), d - 3.0))
        rest_d = d - bath_d
        y_split = round(rest_d * 0.55, 3)
        y_bath = round(rest_d, 3)
        R("Landing", "circulation", 0, 0, hall_w, y_bath)
        R("Bedroom 1", "room", hall_w, 0, w - hall_w, y_split)
        R("Bedroom 2", "room", hall_w, y_split,
          w - hall_w, y_bath - y_split)
        R("Bathroom", "wet", 0, y_bath, w, d - y_bath)

    # THE LAYOUT MUST OBEY ITS OWN RULES. AddRoom and MovePartition
    # refuse anything under MIN_ROOM_M; a starting layout that mints a
    # 0.7 m kitchen or a zero-depth bathroom hands the user a plan the
    # editor itself would have refused. If the arithmetic cannot fit
    # legal rooms into this block, one open room is the honest layout.
    for r in out:
        if (r.width < MIN_ROOM_M - 1e-9 or r.depth < MIN_ROOM_M - 1e-9
                or r.area() < MIN_ROOM_AREA_M2 - 1e-9):
            return one_room()
    return out

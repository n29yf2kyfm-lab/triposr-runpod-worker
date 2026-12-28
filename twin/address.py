"""Postcode and house number -> that one house.

    typed address -> EPC register -> UPRN + energy survey   (providers/epc)
    UPRN          -> OS Open UPRN -> its point on the map   (uprn)
    point         -> OpenStreetMap -> the building's outline
    outline       -> cut at the party walls -> the ONE home

THE LAST STEP IS THE ONE THAT WAS MISSING. OpenStreetMap usually draws a
pair of semis as a single building. Modelling that outline as "the house"
gave number 9 its neighbour's rooms as well: 197 m2 of floor for a home
the assessor measured at 80. The UPRN points inside an outline say how
many homes it holds and which end each one is.
"""
from __future__ import annotations

import math
import re

from . import geodesy, uprn as uprn_mod
from .provenance import CLASS_DERIVED, Missing, Sourced
from .providers.epc import EPCRegister, house_key

POSTCODE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\s*(\d[A-Z]{2})\b", re.I)
NEAR_M = 12.0             # a UPRN point may sit just off the outline
MAX_HOMES = 12            # beyond this it is flats, not a terrace


def parse_query(text):
    """("B69 1SU", "9") from "9 Fairway Avenue, b691su"; None if the
    text is not a UK address with both halves."""
    m = POSTCODE.search(text or "")
    if not m:
        return None
    rest = ((text[:m.start()] + " " + text[m.end():]).strip(" ,"))
    number = house_key(rest)
    if not number or not re.search(r"\d", number) and "," not in rest \
            and len(rest.split()) < 2:
        return None
    return f"{m.group(1)} {m.group(2)}".upper(), rest


def _outer(geom):
    return (geom["coordinates"][0] if geom["type"] == "Polygon"
            else geom["coordinates"][0][0])


def _clip(ring, axis, lo, hi):
    """The part of a ring whose projection on `axis` lies in [lo, hi]."""
    for sign, limit in ((1.0, lo), (-1.0, -hi)):
        out = []
        for i, p in enumerate(ring):
            q = ring[(i + 1) % len(ring)]
            dp = sign * (p[0] * axis[0] + p[1] * axis[1]) - limit
            dq = sign * (q[0] * axis[0] + q[1] * axis[1]) - limit
            if dp >= 0:
                out.append(p)
            if (dp < 0) != (dq < 0):
                t = dp / (dp - dq)
                out.append((p[0] + (q[0] - p[0]) * t,
                            p[1] + (q[1] - p[1]) * t))
        ring = out
    return ring


def split_homes(ring, points):
    """One ring per home, in the order of `points` (all in metres).

    Homes in a pair or terrace are built to one plan, so the outline is
    divided equally along the line the points run in. If a point does
    not fall in its own share the homes are not equal, and the cut goes
    halfway between neighbouring points instead.
    """
    from .model import oriented_bbox
    n = len(points)
    if n < 2:
        return [list(ring)]
    _, _, w, d, ang = oriented_bbox(list(ring))
    axes = [(math.cos(ang), math.sin(ang)), (-math.sin(ang), math.cos(ang))]

    def spread(ax):
        v = [p[0] * ax[0] + p[1] * ax[1] for p in points]
        return max(v) - min(v)
    axis = max(axes, key=spread)
    along = [p[0] * axis[0] + p[1] * axis[1] for p in points]
    proj = [p[0] * axis[0] + p[1] * axis[1] for p in ring]
    lo, hi = min(proj), max(proj)
    order = sorted(range(n), key=lambda i: along[i])
    cuts = [lo + (hi - lo) * k / n for k in range(n + 1)]
    if any(not cuts[k] - 0.5 <= along[i] <= cuts[k + 1] + 0.5
           for k, i in enumerate(order)):
        cuts = [lo] + [(along[order[k]] + along[order[k + 1]]) / 2
                       for k in range(n - 1)] + [hi]
    out = [None] * n
    for k, i in enumerate(order):
        out[i] = _clip([tuple(p) for p in ring], axis, cuts[k], cuts[k + 1])
    return out


def find(postcode, number, reg, register=None, index=uprn_mod):
    """Sourced house, or Missing with what to do about it.

    value: feature (outline of this home alone), lat, lon, survey,
    attached (outlines of the homes it is joined to), homes, notes.
    """
    survey = (register or EPCRegister()).survey(postcode, number)
    if not survey:
        return survey
    facts = survey.value
    if not index.available():
        return Missing("the property-number index is not installed",
                       asked=("os-open-uprn",), detail=index.HOW_TO)
    at = index.locate(facts["uprn"])
    if at is None:
        return Missing(
            f"property number {facts['uprn']} is outside the installed index",
            asked=("os-open-uprn",), detail=index.HOW_TO)
    lat, lon = at
    dlat = 60 / 111320.0
    dlon = dlat / math.cos(math.radians(lat))
    fc = reg.buildings(lon - dlon, lat - dlat, lon + dlon, lat + dlat)
    if not fc:
        return fc
    frame = geodesy.LocalFrame(lat, lon)

    def away(f):
        if geodesy.point_in_polygon(lon, lat, f["geometry"]):
            return 0.0
        ring = [frame.to_m(*p[:2]) for p in _outer(f["geometry"])]
        return min(_seg_dist((0.0, 0.0), a, b)
                   for a, b in zip(ring, ring[1:]))
    feats = sorted(fc.value["features"], key=away)
    if not feats or away(feats[0]) > NEAR_M:
        return Missing("no building outline is mapped at this address",
                       asked=("overpass",),
                       detail="The address was found but OpenStreetMap has "
                              "no building there. Trace it on the map.")
    building = feats[0]
    ring = [frame.to_m(*p[:2]) for p in _outer(building["geometry"])][:-1]

    lons = [p[0] for p in _outer(building["geometry"])]
    lats = [p[1] for p in _outer(building["geometry"])]
    inside = [(u, frame.to_m(lo, la)) for u, la, lo in
              index.within(min(lons), min(lats), max(lons), max(lats))
              if geodesy.point_in_polygon(lo, la, building["geometry"])]
    if facts["uprn"] not in [u for u, _ in inside]:
        inside.append((facts["uprn"], (0.0, 0.0)))
    if facts.get("built_form") == "detached":
        inside = [(facts["uprn"], (0.0, 0.0))]
    if len(inside) > MAX_HOMES:
        return Missing(
            f"the building at this address holds {len(inside)} homes",
            asked=("os-open-uprn",),
            detail="It is mapped as one block of flats, so a single home "
                   "cannot be cut out of its outline.")
    rings = split_homes(ring, [p for _, p in inside])
    mine = [u for u, _ in inside].index(facts["uprn"])

    def lonlat(r):
        out = [list(frame.to_lonlat(x, y)) for x, y in r]
        return out + [out[0]]
    feature = {
        "type": "Feature", "id": building.get("id"),
        "geometry": {"type": "Polygon", "coordinates": [lonlat(rings[mine])]},
        "properties": dict(building.get("properties") or {})}
    attached = [lonlat(r) for i, r in enumerate(rings) if i != mine]
    notes = []
    if attached:
        notes.append(
            f"The map draws {len(rings)} homes as one building. This model "
            f"is this home only, cut at the party wall.")
    return Sourced(
        value={"feature": feature, "lat": lat, "lon": lon, "survey": facts,
               "attached": attached, "homes": len(rings), "notes": notes,
               "neighbours": [f for f in feats[1:]]},
        provenance=survey.provenance, classification=CLASS_DERIVED)


def _seg_dist(p, a, b):
    vx, vy = b[0] - a[0], b[1] - a[1]
    L2 = vx * vx + vy * vy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, (
        (p[0] - a[0]) * vx + (p[1] - a[1]) * vy) / L2))
    return math.hypot(p[0] - a[0] - t * vx, p[1] - a[1] - t * vy)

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
from .providers.localosm import LocalOSMProvider

POSTCODE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\s*(\d[A-Z]{2})\b", re.I)
NEAR_M = 12.0             # a UPRN point may sit just off the outline
MAX_HOMES = 12            # beyond this it is flats, not a terrace
POINT_SLACK_M = 3.0       # and so may next door's
SAME_SPOT_M = 0.6         # two numbers on one spot are one house
MIN_SHARED_M = 2.5        # less of a shared wall than this is a corner touching


def parse_query(text):
    """("AB1 2CD", "9") from "9 High Street, ab12cd"; None if the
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

# An outline is traced round the roof; the assessor measured the rooms. This is
# the usual ratio between them: the middle of the Birmingham homes that have an
# outline to themselves and a survey to compare it with.
ROOF_OVER_ROOMS = 1.28
CLEARLY = 0.15            # how much nearer another cut must be to be believed
FITS = 0.45               # past this the outline and the survey disagree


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


def split_homes(ring, points, halfway=False):
    """One ring per home, in the order of `points` (all in metres).

    Homes in a pair or terrace are built to one plan, so the outline is
    divided equally along the line the points run in. `halfway` cuts midway
    between neighbouring points instead, for homes that are not equal.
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
    if halfway:
        cuts = [lo] + [(along[order[k]] + along[order[k + 1]]) / 2
                       for k in range(n - 1)] + [hi]
    out = [None] * n
    for k, i in enumerate(order):
        out[i] = _clip([tuple(p) for p in ring], axis, cuts[k], cuts[k + 1])
    return out


def _area(ring):
    return abs(sum(p[0] * q[1] - q[0] * p[1]
                   for p, q in zip(ring, ring[1:] + ring[:1]))) / 2.0


def surveyed_m2(facts):
    """Floor area of one storey inside this home, as the assessor measured
    it, or None. The rooms listed leave extensions out, so a home that has
    one is judged on its total instead."""
    if facts.get("extensions"):
        total, n = facts.get("floor_area_m2"), facts.get("storeys")
        return total / n if total and n else None
    return max((f.get("area_m2") or 0.0 for f in facts.get("floors") or []),
               default=0.0) or None


def misfit(ring, m2):
    """How far an outline is from the surveyed size: 0 is spot on."""
    return abs(math.log(max(_area(ring), 0.01) / (m2 * ROOF_OVER_ROOMS)))


def cut_home(ring, points, mine, m2):
    """(this home's ring, the other homes' rings) out of a shared outline.

    Property-number points are only good to a metre or two, so they say how
    many homes there are and in what order, not where the party wall is.
    The survey says how big this home is, and that settles it: an equal
    share, unless a cut between the points, or no cut at all (the outline is
    this home and next door's point strayed in), is clearly nearer.
    """
    ways = [split_homes(ring, points)]
    if m2 and len(points) > 1:
        ways += [split_homes(ring, points, halfway=True),
                 [list(ring) if i == mine else None
                  for i in range(len(points))]]
    fits = [misfit(w[mine], m2) for w in ways] if m2 else [0.0]
    best = min(range(len(ways)), key=lambda i: fits[i])
    if fits[0] - fits[best] < CLEARLY:
        best = 0
    return ways[best][mine], [r for i, r in enumerate(ways[best])
                              if i != mine and r]


def next_door(ring, others, frame, index, most):
    """The homes built up against this one but drawn as outlines of their
    own, longest shared wall first. A garage touching the house is not a
    home: a neighbour has to have a property number inside it."""
    def shared(other):
        """Metres of our outline with the other one just beyond it."""
        gj = {"type": "Polygon", "coordinates": [other]}
        run = 0.0
        for (ax, ay), (bx, by) in zip(ring, list(ring[1:]) + [ring[0]]):
            L = math.hypot(bx - ax, by - ay)
            if L < 0.5:
                continue
            nx, ny = (by - ay) / L, (ax - bx) / L
            n = max(1, round(L / 0.25))
            for side in (0.4, -0.4):
                run += sum(geodesy.point_in_polygon(
                    ax + (bx - ax) * (k + 0.5) / n + nx * side,
                    ay + (by - ay) * (k + 0.5) / n + ny * side, gj)
                    for k in range(n)) * L / n
        return run
    found = []
    for f, other in others:
        near = min(math.hypot(p[0] - q[0], p[1] - q[1])
                   for p in ring for q in other)
        if near > 30.0:
            continue
        run = shared(other)
        if run < MIN_SHARED_M:
            continue
        lon = [p[0] for p in _outer(f["geometry"])]
        lat = [p[1] for p in _outer(f["geometry"])]
        if any(geodesy.point_in_polygon(lo, la, f["geometry"])
               for _, la, lo in index.within(min(lon), min(lat),
                                             max(lon), max(lat))):
            found.append((run, f))
    found.sort(key=lambda t: -t[0])
    return [f for _, f in found[:most]]


def find(postcode, number, reg, register=None, index=uprn_mod):
    """Sourced house, or Missing with what to do about it.

    value: feature (outline of this home alone), lat, lon, survey,
    attached (outlines of the homes it is joined to), homes, notes.
    """
    survey = (register or EPCRegister()).survey(postcode, number)
    if not survey:
        return survey
    # The register's address line is licensed to look at, not to keep: it says
    # which road the house faces and goes no further than that.
    facts = dict(survey.value)
    line = facts.pop("address", None)
    if not index.available():
        return Missing("the property-number index is not installed",
                       asked=("os-open-uprn",), detail=index.HOW_TO)
    at = index.locate(facts["uprn"])
    if at is None:
        return Missing(
            f"property number {facts['uprn']} is outside the installed index",
            asked=("os-open-uprn",), detail=index.HOW_TO)
    lat, lon = at
    fc = reg.street(lat, lon)
    if not fc:
        return fc
    frame = geodesy.LocalFrame(lat, lon)

    def away(f, x=lon, y=lat):
        if geodesy.point_in_polygon(x, y, f["geometry"]):
            return 0.0
        ring = [frame.to_m(*p[:2]) for p in _outer(f["geometry"])]
        return min(_seg_dist(frame.to_m(x, y), a, b)
                   for a, b in zip(ring, ring[1:]))
    feats = sorted(fc.value["features"], key=away)
    if (not feats or away(feats[0]) > NEAR_M) and \
            fc.provenance.source_provider == LocalOSMProvider.name:
        # The copy on this machine can be older than the house.
        now = reg.street(lat, lon, live=True)
        if now:
            feats = sorted(now.value["features"], key=away)
    if not feats or away(feats[0]) > NEAR_M:
        return Missing("no building outline is mapped at this address",
                       asked=("overpass",),
                       detail="The address was found but OpenStreetMap has "
                              "no building there. Trace it on the map.")
    building = feats[0]
    ring = [frame.to_m(*p[:2]) for p in _outer(building["geometry"])][:-1]

    lons = [p[0] for p in _outer(building["geometry"])]
    lats = [p[1] for p in _outer(building["geometry"])]
    dlat, dlon = POINT_SLACK_M / 111320.0, POINT_SLACK_M / 68000.0
    inside = []
    for u, la, lo in index.within(min(lons) - dlon, min(lats) - dlat,
                                  max(lons) + dlon, max(lats) + dlat):
        if geodesy.point_in_polygon(lo, la, building["geometry"]) or (
                away(building, lo, la) <= POINT_SLACK_M
                and min(feats, key=lambda f: away(f, lo, la)) is building):
            inside.append((u, frame.to_m(lo, la)))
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
    points = [p for u, p in inside if u == facts["uprn"]]
    flat = re.search("flat|maisonette", str(facts.get("dwelling")), re.I)
    for u, p in inside:
        if u != facts["uprn"] and (flat or all(
                math.dist(p, q) > SAME_SPOT_M for q in points)):
            points.append(p)
    m2 = None if flat else surveyed_m2(facts)
    own, others = cut_home(ring, points, 0, m2)

    def lonlat(r):
        out = [list(frame.to_lonlat(x, y)) for x, y in r]
        return out + [out[0]]
    feature = {
        "type": "Feature", "id": building.get("id"),
        "geometry": {"type": "Polygon", "coordinates": [lonlat(own)]},
        "properties": dict(building.get("properties") or {})}
    attached = [lonlat(r) for r in others]
    touching = []
    if facts.get("built_form") != "detached":
        touching = next_door(own, [
            (f, [frame.to_m(*p[:2]) for p in _outer(f["geometry"])])
            for f in feats[1:40]], frame, index,
            2 if "terrace" in str(facts.get("built_form")) else 1)
        # one side of a pair is taken already when the outline held both
        touching = touching[:max(0, (2 if "terrace" in str(
            facts.get("built_form")) else 1) - len(attached))]
        attached += [lonlat([frame.to_m(*p[:2]) for p in
                             _outer(f["geometry"])][:-1]) for f in touching]
    notes = []
    if touching:
        notes.append("Next door is mapped as its own outline, hard against "
                     "this one, so the wall between them is shared.")
    homes = 1 + len(others)
    if homes > 1:
        notes.append(
            f"The map draws {homes} homes as one building. This model "
            f"is this home only, cut at the party wall.")
    if m2 and misfit(own, m2) > FITS:
        notes.append(
            f"Check the size of this one. The map outline covers "
            f"{_area(own):.0f} m\u00b2 and the energy survey measured "
            f"{m2:.0f} m\u00b2 a floor, so one of them is wrong.")
    return Sourced(
        value={"feature": feature, "lat": lat, "lon": lon, "survey": facts,
               "line": line,
               "attached": attached, "homes": homes, "notes": notes,
               "neighbours": [f for f in feats[1:40] if f not in touching],
               "touching": [f.get("id") for f in touching]},
        provenance=survey.provenance, classification=CLASS_DERIVED)


def _seg_dist(p, a, b):
    vx, vy = b[0] - a[0], b[1] - a[1]
    L2 = vx * vx + vy * vy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, (
        (p[0] - a[0]) * vx + (p[1] - a[1]) * vy) / L2))
    return math.hypot(p[0] - a[0] - t * vx, p[1] - a[1] - t * vy)

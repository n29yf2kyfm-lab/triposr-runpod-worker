"""Building footprints, worldwide, from OpenStreetMap via Overpass.

This is the layer the whole product stands on: without a real footprint
there is no property to select, measure or extend. It returns polygons
in WGS84 with their OSM tags intact, because the tags carry the only
building metadata OSM has — `building:levels`, `height`, `roof:shape` —
and those feed the 3D stage rather than being invented there.

MIRRORS, NOT A HOST. The main overpass-api.de endpoint is unreachable
from some networks (including this project's own container), so the
provider holds an ordered list and fails over. The first mirror that
answers wins and is remembered for the process, which keeps the retry
cost off every subsequent call.

WHAT IT CANNOT TELL YOU. OSM buildings are traced from imagery by
volunteers. Positional accuracy is typically a metre or two against
aerial, worse where the imagery was oblique, and the trace often follows
the ROOF EDGE rather than the wall face — which is why `accuracy_m` is
stated at 3 m and the classification is verified-as-published rather
than surveyed. A building absent from OSM is absent, not zero: that is a
Missing with the reason, and the UI offers the draw-it-yourself path.
"""
from __future__ import annotations

import json
import math
import os
import queue
import threading
import time

import requests

from .. import cache as cache_mod
from ..provenance import CLASS_VERIFIED, Missing, Provenance
from .base import (CAP_AVAILABLE, CAP_NONE, Capability, Provider, sourced,
                   transport_missing)

MIRRORS = [m for m in os.environ.get(
    "TWIN_OVERPASS",
    "https://overpass.kumi.systems/api/interpreter,"
    "https://overpass.private.coffee/api/interpreter,"
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter,"
    "https://overpass-api.de/api/interpreter").split(",") if m.strip()]
UA = os.environ.get("TWIN_USER_AGENT", "triposr-twin/0.1")
LICENCE = "overpass-policy"
MIN_INTERVAL = float(os.environ.get("TWIN_OVERPASS_INTERVAL", "1.1"))

# OSM tracing accuracy against aerial imagery. Stated, not guessed at
# render time: the map draws a tolerance band from this number.
FOOTPRINT_ACCURACY_M = 3.0
HEDGE_S = 5.0              # how long before a second mirror is asked too

_STREETS = ("residential|unclassified|tertiary|secondary|primary|trunk|"
            "living_street|pedestrian")
# One neighbourhood, one question. The box is snapped to a grid, so every
# house in the street asks the same thing and only the first one waits.
CELL_LAT, CELL_LON = 0.002, 0.0034                   # about 220 m
EDGE_LAT, EDGE_LON = 0.0009, 0.0015                  # about 100 m

_QUERY = """[out:json][timeout:{timeout}];
(way["building"]({s},{w},{n},{e});
 relation["building"]["type"="multipolygon"]({s},{w},{n},{e}););
out body geom;"""


class OverpassProvider(Provider):
    name = "overpass"
    licence = LICENCE
    countries = ("*",)
    capabilities = {
        "building": Capability(
            CAP_AVAILABLE,
            "OpenStreetMap building footprints worldwide. Completeness "
            "varies: near-total in Western Europe, partial elsewhere. "
            "Traced from imagery, so edges follow the roof, not the wall.",
            LICENCE),
        "parcel": Capability(
            CAP_NONE,
            "OSM holds no legal land parcels; those come from a national "
            "cadastre where one is published."),
    }

    def __init__(self, cache=None, session=None):
        self.cache = cache or cache_mod.default()
        self.session = session or requests.Session()
        self._live_mirror = None
        self._guard, self._asking = threading.Lock(), {}

    # localosm.py answers the same questions out of a file, by replacing the
    # next three and nothing else.
    def _ask(self, query, what, south, west, north, east):
        """(elements, cached) for one box."""
        data, cached = self._post(query)
        return data.get("elements", []), cached

    def _elsewhere(self, south, west, north, east):
        """A Missing if this box is not ours to answer for."""
        return None

    def _as_of(self):
        """The date of the data, where the source gives one."""
        return None

    def _post(self, query: str, timeout=45):
        """The answer, from the cache if anybody has asked before. Two
        people asking the same thing at once share one request."""
        with self._guard:
            turn = self._asking.setdefault(query, threading.Lock())
        with turn:
            return self._fetch(query, timeout)

    def _fetch(self, query, timeout):
        key = cache_mod.Cache.key(self.name, query)
        hit = self.cache.get(key)
        if hit is not None:
            return hit, True
        order = ([self._live_mirror] if self._live_mirror else []) + \
                [m for m in MIRRORS if m != self._live_mirror]
        # The public mirrors are volunteers: one may take 20 s while
        # another answers in 2, and they drop connections under load. So
        # if one is slow, a second is asked as well (never more than two
        # at once) and the first answer wins; round twice before failing.
        todo, live, last = order * 2, 0, None
        answers = queue.Queue()

        def ask(mirror):
            try:
                r = self.session.post(mirror, data={"data": query},
                                      headers={"User-Agent": UA},
                                      timeout=timeout)
                r.raise_for_status()
                answers.put((mirror, r.json(), None))
            except Exception as e:                # try the next mirror
                answers.put((mirror, None, e))
        while todo or live:
            if todo and live < 2:
                if len(todo) == len(order):
                    time.sleep(1.5)
                self.cache.throttle(self.name, MIN_INTERVAL)
                threading.Thread(target=ask, args=(todo.pop(0),),
                                 daemon=True).start()
                live += 1
            try:
                mirror, data, err = answers.get(
                    timeout=HEDGE_S if todo and live < 2 else timeout + 5)
            except queue.Empty:
                if todo and live < 2:
                    continue
                break
            live -= 1
            if err is None:
                self._live_mirror = mirror
                self.cache.put(key, self.name, LICENCE, data, ttl=14 * 86400)
                return data, False
            last = err
        raise RuntimeError(
            f"all {len(order)} Overpass mirrors failed; last: {last}")

    def _prov(self, el, cached: bool):
        return Provenance(
            source_provider=self.name,
            source_dataset="openstreetmap",
            source_identifier=f"{el.get('type')}/{el.get('id')}",
            licence=self.licence,
            observation_date=self._as_of(),
            accuracy_m=FOOTPRINT_ACCURACY_M,
            confidence=0.8,
            processing_method="OSM way geometry, as traced"
                              + (" (cached)" if cached else ""),
        )

    @staticmethod
    def _ring(geom):
        ring = [[p["lon"], p["lat"]] for p in geom or []]
        if len(ring) < 4:
            return None
        if ring[0] != ring[-1]:
            ring.append(ring[0])
        return ring

    @classmethod
    def _rings(cls, lines):
        """Closed outlines from a building's boundary lines. A big building
        is often traced in several pieces that meet end to end; closing each
        piece on itself instead draws slivers that are not there."""
        lines = [list(g) for g in lines if g and len(g) > 1]
        rings = [g for g in lines if g[0] == g[-1]]
        loose = [g for g in lines if g[0] != g[-1]]
        while loose:
            run = loose.pop(0)
            while run[0] != run[-1]:
                for i, g in enumerate(loose):
                    if g[0] == run[-1] or g[-1] == run[-1]:
                        run += (g if g[0] == run[-1] else g[::-1])[1:]
                        del loose[i]
                        break
                else:
                    break                    # a gap in the map: close it here
            rings.append(run)
        return [r for r in map(cls._ring, rings) if r]

    def street(self, lat, lon):
        """{features, roads}: the buildings and streets round a point, in
        one request instead of three."""
        s = math.floor(lat / CELL_LAT) * CELL_LAT - EDGE_LAT
        w = math.floor(lon / CELL_LON) * CELL_LON - EDGE_LON
        n, e = s + CELL_LAT + 2 * EDGE_LAT, w + CELL_LON + 2 * EDGE_LON
        no = self._elsewhere(s, w, n, e)
        if no is not None:
            return no
        box = f"({s:.5f},{w:.5f},{n:.5f},{e:.5f})"
        q = (f'[out:json][timeout:45];(way["building"]{box};'
             f'relation["building"]["type"="multipolygon"]{box};'
             f'way["highway"~"^({_STREETS})$"]{box};);out body geom;')
        try:
            els, cached = self._ask(q, ("building", "highway"), s, w, n, e)
        except Exception as err:
            return transport_missing(self.name, "building", err)
        feats = self._features(
            [el for el in els if "building" in (el.get("tags") or {})], cached)
        if not feats:
            return Missing("no buildings mapped here in OpenStreetMap",
                           asked=(self.name,),
                           detail="Trace the outline on the map instead.")
        return sourced(
            {"features": feats, "roads": self._lines(
                [el for el in els if "highway" in (el.get("tags") or {})
                 and "building" not in el["tags"]])},
            Provenance(
                source_provider=self.name, source_dataset="openstreetmap",
                source_identifier=f"bbox/{w:.5f},{s:.5f}",
                licence=self.licence, observation_date=self._as_of(),
                accuracy_m=FOOTPRINT_ACCURACY_M, confidence=0.8,
                processing_method="OpenStreetMap buildings and streets"),
            CLASS_VERIFIED)

    @staticmethod
    def _lines(elements):
        return [{"name": (el.get("tags") or {}).get("name"),
                 "kind": (el.get("tags") or {}).get("highway"),
                 "line": [[p["lon"], p["lat"]] for p in el["geometry"]]}
                for el in elements if el.get("geometry")]

    def roads(self, west, south, east, north):
        """[{name, kind, line: [[lon, lat], ...]}]: the streets a house
        could front. Footpaths and service alleys are left out, because
        a house backing onto an alley does not face it."""
        if (east - west) * (north - south) > 0.0025:
            return Missing("area too large for a road query",
                           asked=(self.name,))
        no = self._elsewhere(south, west, north, east)
        if no is not None:
            return no
        q = (f'[out:json][timeout:45];way["highway"~"^({_STREETS})$"]'
             f'({south},{west},{north},{east});out tags geom;')
        try:
            els, _ = self._ask(q, ("highway",), south, west, north, east)
        except Exception as e:
            return transport_missing(self.name, "roads", e)
        out = self._lines(els)
        if not out:
            return Missing("no street is mapped here", asked=(self.name,))
        return sourced(out, Provenance(
            source_provider=self.name, source_dataset="openstreetmap",
            source_identifier=f"bbox/{west:.5f},{south:.5f}",
            licence=self.licence, observation_date=self._as_of(),
            accuracy_m=FOOTPRINT_ACCURACY_M, confidence=0.8,
            processing_method="OpenStreetMap streets"), CLASS_VERIFIED)

    def _features(self, elements, cached):
        feats = []
        for el in elements:
            tags = el.get("tags", {}) or {}
            if el.get("type") == "way":
                ring = self._ring(el.get("geometry"))
                if not ring:
                    continue
                geometry = {"type": "Polygon", "coordinates": [ring]}
            elif el.get("type") == "relation":
                outers = self._rings([m.get("geometry")
                                      for m in el.get("members", [])
                                      if m.get("role") == "outer"])
                if not outers:
                    continue
                geometry = {"type": "MultiPolygon",
                            "coordinates": [[r] for r in outers]}
            else:
                continue
            feats.append({
                "type": "Feature",
                "id": f"{el['type']}/{el['id']}",
                "geometry": geometry,
                "properties": {
                    "osm_id": f"{el['type']}/{el['id']}",
                    "building": tags.get("building"),
                    "name": tags.get("name"),
                    "housenumber": tags.get("addr:housenumber"),
                    "street": tags.get("addr:street"),
                    "postcode": tags.get("addr:postcode"),
                    # Height metadata OSM sometimes carries. Passed through
                    # UNCONVERTED where absent — the 3D stage must see a
                    # null and say so, not receive a default storey count.
                    "levels": tags.get("building:levels"),
                    "height_m": tags.get("height"),
                    "roof_shape": tags.get("roof:shape"),
                    "roof_levels": tags.get("roof:levels"),
                    # WHAT THIS PARTICULAR HOUSE IS MADE OF. Rarely
                    # tagged on British housing, but when it is, it is
                    # the difference between a render of a house and a
                    # render of THIS house — so it is carried through
                    # as verified fact and the renderer prefers it over
                    # any assumption. Absent stays absent: a null here
                    # means "nobody recorded it", never "brick".
                    "wall_material": tags.get("building:material"),
                    "wall_colour": (tags.get("building:colour")
                                    or tags.get("building:color")),
                    "roof_material": tags.get("roof:material"),
                    "roof_colour": (tags.get("roof:colour")
                                    or tags.get("roof:color")),
                    "provenance": self._prov(el, cached).as_dict(),
                },
            })
        return feats

    def buildings(self, west, south, east, north):
        if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
            return Missing("bbox is not on the earth", asked=(self.name,),
                           detail=f"{west},{south},{east},{north}")
        # A wide bbox asks a volunteer server for a city. Refuse rather
        # than issue it: the policy limit is real and the UI has no use
        # for ten thousand footprints at once.
        if (east - west) * (north - south) > 0.0025:      # ~ 0.05 deg square
            return Missing(
                "area too large for a footprint query",
                asked=(self.name,),
                detail="Zoom in: buildings load below about a 3 km box.")
        no = self._elsewhere(south, west, north, east)
        if no is not None:
            return no
        q = _QUERY.format(s=south, w=west, n=north, e=east, timeout=45)
        try:
            els, cached = self._ask(q, ("building",), south, west, north, east)
        except Exception as e:
            return transport_missing(self.name, "building", e)
        feats = self._features(els, cached)
        if not feats:
            return Missing(
                "no buildings mapped here in OpenStreetMap",
                asked=(self.name,),
                detail="The area may be unmapped rather than empty. You can "
                       "trace the footprint yourself and it will be stored "
                       "as user-created geometry.")
        prov = Provenance(
            source_provider=self.name, source_dataset="openstreetmap",
            source_identifier=f"bbox/{west:.5f},{south:.5f},{east:.5f},{north:.5f}",
            licence=self.licence, observation_date=self._as_of(),
            accuracy_m=FOOTPRINT_ACCURACY_M, confidence=0.8,
            processing_method=f"OpenStreetMap ways and relations, {len(feats)} "
                              f"features" + (" (cached)" if cached else ""))
        return sourced({"type": "FeatureCollection", "features": feats},
                       prov, CLASS_VERIFIED)

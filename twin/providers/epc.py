"""The energy survey of one dwelling: what an assessor measured inside it.

An Energy Performance Certificate is the only free national record that
says something about a SPECIFIC house: how many storeys, the area and
ceiling height of each, how much wall it shares with next door, what the
walls are, when it was built. It also carries the property's UPRN, which
is what turns an address into a position (see uprn.py).

It is somebody's site visit, so storeys and floor sizes from here outrank
anything derived from a map or a height reading.

ADDRESSES ARE COMPARED, NOT KEPT. The survey fields and the UPRN are open
(OGL); the address lines are Royal Mail and Ordnance Survey property. The
search answer is matched against the number the user typed and dropped,
and only the certificate's open fields go in the cache.
"""
from __future__ import annotations

import os
import re

import requests

from .. import cache as cache_mod
from ..provenance import CLASS_VERIFIED, Missing, Provenance
from .base import sourced, transport_missing

BASE = "https://api.get-energy-performance-data.communities.gov.uk/api"
KEY_ENV = "BUILDING_EPC_API_KEY"
LICENCE = "epc-register"
ASKED = ("epc-register",)

# Bump when parse() gains a field: what is cached is its OUTPUT.
PARSE_VERSION = 2

BUILT_FORM = {1: "detached", 2: "semi-detached", 3: "end-terrace",
              4: "mid-terrace", 5: "enclosed end-terrace",
              6: "enclosed mid-terrace"}
AGE_BAND = {"A": "before 1900", "B": "1900-1929", "C": "1930-1949",
            "D": "1950-1966", "E": "1967-1975", "F": "1976-1982",
            "G": "1983-1990", "H": "1991-1995", "I": "1996-2002",
            "J": "2003-2006", "K": "2007-2011", "L": "2012 onwards",
            "M": "2023 onwards"}


def house_key(text):
    """"9, High Street" -> "9"; "12 A High St" -> "12A"; a named house
    -> its name. None for a flat, whose building holds several homes."""
    t = str(text or "").strip().upper()
    if re.match(r"^(FLAT|APARTMENT|APT|UNIT|ROOM)\b", t):
        return None
    m = re.match(r"^(\d+)\s*([A-Z])?\b(?![A-Z])", t)
    if m:
        return m.group(1) + (m.group(2) or "")
    return re.sub(r"[^A-Z0-9]", "", t.split(",")[0]) or None


def _num(v):
    """The register writes 2.46 as 2.46, "2.46" or {"value": 2.46},
    depending on which year's schema the survey was lodged under."""
    if isinstance(v, dict):
        v = v.get("value")
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _text(v):
    if isinstance(v, list):
        v = v[0] if v else None
    if isinstance(v, dict):
        v = v.get("description", v.get("value"))
        if isinstance(v, dict):
            v = v.get("value")
    return str(v) if v not in (None, "") else None


def parse(cert: dict) -> dict:
    """The fields this project uses, from any schema year. Absent fields
    stay None; nothing here is defaulted."""
    parts = cert.get("sap_building_parts") or []
    if isinstance(parts, dict):
        parts = [parts]
    main = next((p for p in parts
                 if "main" in str(p.get("identifier", "")).lower()),
                parts[0] if parts else {})
    dims = main.get("sap_floor_dimensions") or []
    if isinstance(dims, dict):
        dims = [dims]
    floors = []
    for d in dims:
        floors.append({
            "level": int(_num(d.get("floor")) or 0),
            "area_m2": _num(d.get("total_floor_area")),
            "height_m": _num(d.get("room_height")),
            "party_wall_m": _num(d.get("party_wall_length")),
            "exposed_wall_m": _num(d.get("heat_loss_perimeter"))})
    floors.sort(key=lambda f: f["level"])
    form = _num(cert.get("built_form"))
    age = str(main.get("construction_age_band") or "").strip().upper()
    thick = _num(main.get("wall_thickness"))
    return {
        "uprn": int(cert["uprn"]) if cert.get("uprn") else None,
        "surveyed_on": str(cert.get("inspection_date")
                           or cert.get("registration_date") or "")[:10] or None,
        "dwelling": _text(cert.get("dwelling_type")),
        "built_form": BUILT_FORM.get(int(form)) if form else None,
        "built": AGE_BAND.get(age[-1:]) if age else None,
        "storeys": len(floors) or None,
        "floors": floors,
        "floor_area_m2": _num(cert.get("total_floor_area")),
        "measured": {1: "inside", 2: "outside"}.get(
            int(_num(cert.get("measurement_type")) or 0)),
        "wall_thickness_m": thick / 1000.0 if thick else None,
        "walls": _text(cert.get("walls")),
        "roof": _text(cert.get("roofs")),
        "windows": _text(cert.get("window")),
        "white_upvc": {"true": True, "false": False}.get(
            str(cert.get("pvc_window_frames")).lower()),
        "extensions": int(_num(cert.get("extensions_count")) or 0),
        "rooms": int(_num(cert.get("habitable_room_count")) or 0) or None,
    }


class EPCRegister:
    name = "epc-register"

    def __init__(self, cache=None, session=None):
        self.cache = cache or cache_mod.default()
        self.session = session or requests.Session()

    def _get(self, path, params):
        r = self.session.get(f"{BASE}/{path}", params=params, timeout=40,
                             headers={"Accept": "application/json",
                                      "Authorization": "Bearer "
                                      + os.environ[KEY_ENV]})
        r.raise_for_status()
        return r.json().get("data") or {}

    def survey(self, postcode, number):
        """The latest survey of the house with this number, or Missing."""
        if not os.environ.get(KEY_ENV):
            return Missing(
                f"no {KEY_ENV} is set, so house numbers cannot be looked up",
                asked=ASKED,
                detail="The key is free from get-energy-performance-data."
                       "communities.gov.uk. Without it, tap the house on "
                       "the map instead.")
        want = house_key(number)
        try:
            rows = self._get("domestic/search",
                             {"postcode": postcode, "page_size": 200})
        except Exception as e:
            code = getattr(getattr(e, "response", None), "status_code", None)
            if code == 400:
                return Missing(f"{postcode} is not a postcode the energy "
                               "register knows", asked=ASKED,
                               detail="Check the postcode and try again.")
            return transport_missing(self.name, "energy survey", e)
        mine = [r for r in rows or [] if want
                and house_key(r.get("addressLine1")) == want]
        if not mine:
            return Missing(
                f"no energy certificate is lodged for {number} at "
                f"{postcode}", asked=ASKED,
                detail="Homes not sold or let since 2008 often have none. "
                       "Tap the house on the map instead.")
        if len({r.get("uprn") for r in mine}) > 1:
            return Missing(
                f"{number} at {postcode} is more than one home",
                asked=ASKED,
                detail="Several dwellings share that number. Tap the "
                       "building on the map instead.")
        latest = max(mine, key=lambda r: str(r.get("registrationDate")))
        ident = latest["certificateNumber"]
        key = cache_mod.Cache.key(self.name, f"cert-v{PARSE_VERSION}", ident)
        facts = self.cache.get(key)
        if facts is None:
            try:
                facts = parse(self._get("certificate",
                                        {"certificate_number": ident}))
            except Exception as e:
                return transport_missing(self.name, "energy survey", e)
            self.cache.put(key, self.name, LICENCE, facts, ttl=90 * 86400)
        facts = dict(facts, uprn=facts.get("uprn") or latest.get("uprn"),
                     address=latest.get("addressLine1"))
        return sourced(facts, Provenance(
            source_provider=self.name, source_dataset="domestic EPC",
            source_identifier=f"uprn/{facts['uprn']}", licence=LICENCE,
            confidence=0.9,
            processing_method=f"energy assessor's site survey, "
                              f"{facts['surveyed_on']}"), CLASS_VERIFIED)

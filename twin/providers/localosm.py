"""OpenStreetMap from the file on this machine (see outlines.py).

The same questions as the Overpass provider and the same reader for the
answers; only where the data comes from differs. It is asked first, and it
steps aside for anything outside its area.
"""
from __future__ import annotations

from .. import outlines
from ..provenance import Missing
from .base import CAP_AVAILABLE, CAP_NONE, Capability
from .overpass import OverpassProvider


class LocalOSMProvider(OverpassProvider):
    name = "openstreetmap-file"
    licence = "odbl-1.0"          # our own copy, so no server's rules on top
    on_this_machine = True

    def __init__(self):
        pass                      # no cache and no session: it is a file

    def ready(self):
        return outlines.facts() is not None

    def capability(self, layer):
        if layer != "building":
            return Capability(CAP_NONE, f"{self.name} does not serve {layer}")
        f = outlines.facts()
        if not f:
            return Capability(CAP_NONE, "No outlines are stored on this "
                                        "machine. " + outlines.HOW_TO)
        return Capability(
            CAP_AVAILABLE,
            f"OpenStreetMap outlines stored on this machine, as of "
            f"{f['as_of']}. Traced from imagery, so edges follow the roof, "
            f"not the wall.", self.licence)

    def _as_of(self):
        return (outlines.facts() or {}).get("as_of")

    def _ask(self, query, what, south, west, north, east):
        return outlines.elements(what, south, west, north, east), False

    def _elsewhere(self, south, west, north, east):
        if outlines.covers(west, south, east, north):
            return None
        return Missing("outside the area stored on this machine",
                       asked=(self.name,))

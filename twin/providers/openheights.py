"""England's 1 m height survey, from an open copy that anybody may read.

WHY A COPY. The Environment Agency's own service turns callers away for
hours at a time, and while it does every roof in this app is a guess.
Source Cooperative hosts the same survey, under the same Open Government
Licence, converted to cloud-optimised GeoTIFF by Rebalance Earth: plain
files on a file server, in 5 km squares, from which the 60 m round one
house can be read without fetching the rest.

WHAT IT IS. First-return DSM (the top of whatever is there, so a tree over
a roof reads as the tree) and bare-earth DTM, 1 m cells, National Grid.

The reader below understands exactly what those files use (tiled,
DEFLATE, 32-bit float) and refuses anything else, rather than bringing in
GDAL to open one kind of file.
"""
from __future__ import annotations

import math
import os
import struct
import zlib

import numpy as np
import requests

BASE = os.environ.get("TWIN_HEIGHTS",
                      "https://data.source.coop/rebalance-earth/ea-dem")
DATASETS = {"dsm": "FZ_DSM/DEFLATE/{sq}_FZ_DSM_1m.tif",
            "dtm": "DTM/DEFLATE/{sq}_DTM_1m.tif"}
SQUARE_M = 5000
HEAD_BYTES = 65536
_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 11: 4, 12: 8, 16: 8}
_FMT = {1: "B", 3: "H", 4: "I", 11: "f", 12: "d", 16: "Q"}


class NotThere(LookupError):
    """No file for this square: outside England, or not surveyed."""


def square(e: float, n: float) -> str:
    """The 5 km sheet name a point is on: SO98ne."""
    a, b = int(e // 100000), int(n // 100000)
    i = (19 - b) - (19 - b) % 5 + (a + 10) // 5
    j = (19 - b) * 5 % 25 + a % 5
    letters = "".join(chr(65 + k + (k > 7)) for k in (i, j))
    return (f"{letters}{int(e % 100000 // 10000)}{int(n % 100000 // 10000)}"
            f"{'n' if n % 10000 >= SQUARE_M else 's'}"
            f"{'e' if e % 10000 >= SQUARE_M else 'w'}")


class Cog:
    """Enough of one GeoTIFF to read a window out of it."""

    def __init__(self, read):
        self.read = read
        head = read(0, HEAD_BYTES)
        if head[:2] not in (b"II", b"MM"):
            raise ValueError("not a TIFF")
        self.o = o = "<" if head[:2] == b"II" else ">"
        big = struct.unpack(o + "H", head[2:4])[0] == 43
        at = struct.unpack(o + ("Q" if big else "I"),
                           head[8:16] if big else head[4:8])[0]

        def get(p, k):
            return head[p:p + k] if p + k <= len(head) else read(p, k)
        count, entry, step, slot = (("Q", 8, 20, 8) if big
                                    else ("H", 2, 12, 4))
        n = struct.unpack(o + count, get(at, entry))[0]
        body = get(at + entry, n * step)
        tags = {}
        for k in range(n):
            raw = body[k * step:(k + 1) * step]
            tag, kind = struct.unpack(o + "HH", raw[:4])
            num = struct.unpack(o + ("Q" if big else "I"),
                                raw[4:12] if big else raw[4:8])[0]
            size = _SIZE.get(kind, 1) * num
            val = raw[-slot:]
            if size > slot:
                val = get(struct.unpack(o + ("Q" if big else "I"), val)[0],
                          size)
            if kind in _FMT:
                tags[tag] = struct.unpack(f"{o}{num}{_FMT[kind]}", val[:size])
        self.w, self.h = tags[256][0], tags[257][0]
        self.tw, self.th = tags[322][0], tags[323][0]
        self.predictor = tags.get(317, (1,))[0]
        if (tags[259][0] not in (8, 32946) or tags[258][0] != 32
                or tags.get(339, (1,))[0] != 3
                or tags.get(277, (1,))[0] != 1
                or self.predictor not in (1, 3)):
            raise ValueError("this height file is stored in a way the "
                             "reader does not know")
        self.offs, self.lens = tags[324], tags[325]
        sx, sy = tags[33550][:2]
        px, py, _, gx, gy = tags[33922][:5]
        self.cell, self.x0, self.y1 = sx, gx - px * sx, gy + py * sy
        if abs(sx - sy) > 1e-9:
            raise ValueError("height cells are not square")

    def _tile(self, r, c):
        k = r * math.ceil(self.w / self.tw) + c
        if not self.lens[k]:
            return np.full((self.th, self.tw), np.nan, "f4")
        raw = zlib.decompress(self.read(self.offs[k], self.lens[k]))
        if self.predictor == 3:
            # Bytes are grouped by significance along each row, then
            # differenced. Undo both.
            b = np.frombuffer(raw, "u1").reshape(self.th, self.tw * 4)
            b = np.cumsum(b, axis=1, dtype="u1")
            b = b.reshape(self.th, 4, self.tw).transpose(0, 2, 1)
            return np.ascontiguousarray(b).view(">f4")[..., 0].astype("f4")
        return np.frombuffer(raw, self.o + "f4").reshape(self.th, self.tw)

    def points(self, e0, n0, e1, n1):
        """[(E, N, z)] for the cells whose centres are inside the box."""
        c0 = max(0, math.ceil((e0 - self.x0) / self.cell - 0.5))
        c1 = min(self.w - 1, math.floor((e1 - self.x0) / self.cell - 0.5))
        r0 = max(0, math.ceil((self.y1 - n1) / self.cell - 0.5))
        r1 = min(self.h - 1, math.floor((self.y1 - n0) / self.cell - 0.5))
        out = []
        for tr in range(r0 // self.th, r1 // self.th + 1):
            for tc in range(c0 // self.tw, c1 // self.tw + 1):
                if r1 < r0 or c1 < c0:
                    continue
                t = self._tile(tr, tc)
                for r in range(max(r0, tr * self.th),
                               min(r1, (tr + 1) * self.th - 1) + 1):
                    for c in range(max(c0, tc * self.tw),
                                   min(c1, (tc + 1) * self.tw - 1) + 1):
                        z = float(t[r - tr * self.th, c - tc * self.tw])
                        if -200.0 < z < 1500.0:
                            out.append((self.x0 + (c + 0.5) * self.cell,
                                        self.y1 - (r + 0.5) * self.cell, z))
        return out


def _reader(url, session):
    def read(at, size):
        r = session.get(url, timeout=20,
                        headers={"Range": f"bytes={at}-{at + size - 1}"})
        if r.status_code in (403, 404):
            raise NotThere(url.rsplit("/", 1)[-1])
        r.raise_for_status()
        # A server that ignores Range sends the whole 60 MB from the start.
        return r.content if r.status_code == 206 else r.content[at:at + size]
    return read


def heights(which, box, session=None):
    """[(E, N, z)] over a National Grid box, across sheet edges."""
    session = session or requests.Session()
    e0, n0, e1, n1 = box
    out, missing = [], 0
    sheets = {square(e, n) for e in (e0, e1) for n in (n0, n1)}
    for sq in sorted(sheets):
        try:
            out += Cog(_reader(f"{BASE}/{DATASETS[which].format(sq=sq)}",
                               session)).points(*box)
        except NotThere:
            missing += 1
    if missing == len(sheets):
        raise NotThere(", ".join(sorted(sheets)))
    return out

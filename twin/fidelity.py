"""Did the picture keep the geometry it was given?

WHY THIS EXISTS. An image model is asked to dress a measured massing in
brick and glass without moving a wall. Nothing about a prompt makes it
obey; a depth-conditioned model obeys more often, and a free-form one
less. Either way the only honest position is to CHECK, on every image,
and to refuse the ones that drifted — because a photoreal picture with
the ridge 40 cm too high is not a slightly worse picture, it is a
falsified survey with good lighting.

THE MEASURE. The massing render has straight edges exactly where the
geometry is: eaves, ridge, verges, corners, the line where wall meets
ground. Each of those lines is found in the reference, cut into short
pieces, and looked for in the candidate: the brightness step ACROSS the
line, averaged ALONG it, has to be there within a few pixels. The score
is the share of the line length that is.

Averaging along the line is the point. The first version compared the
strongest 6% of pixels in each picture, and in a realistic picture those
are leaves and brick joints, so the house's own outline fell off the
list and a faithful picture was refused. Texture points every way and
cancels out along a line; a wall does not. The same thing works the
other way round: leaves can no longer stand in for a wall that moved.

It is deliberately simple so that what it accepts and refuses can be
reasoned about, and needs nothing but Pillow and numpy.
"""
from __future__ import annotations

import io
import math

import numpy as np
from PIL import Image, ImageFilter

# Below this, the picture did not keep the measured geometry.
FIDELITY_MIN = 0.80
# An edge counts as kept if the candidate has one within this many
# pixels at reference resolution. Six pixels at ~1000 px wide is under
# 1% of the frame — a moved ridge is tens of pixels.
TOLERANCE_PX = 6
WORK_W = 1024


def _grey(png: bytes, size=None) -> np.ndarray:
    im = Image.open(io.BytesIO(png)).convert("L")
    if size and im.size != size:
        im = im.resize(size, Image.BILINEAR)
    return np.asarray(im, dtype=np.float32) / 255.0


def _edges(g: np.ndarray, keep_fraction: float = 0.06) -> np.ndarray:
    """Sobel magnitude, thresholded so the strongest `keep_fraction` of
    pixels count as edge. A relative threshold makes the measure
    indifferent to overall contrast — a dim render and a bright photo
    yield edge maps of comparable density."""
    gx = np.zeros_like(g)
    gy = np.zeros_like(g)
    gx[:, 1:-1] = g[:, 2:] - g[:, :-2]
    gy[1:-1, :] = g[2:, :] - g[:-2, :]
    mag = np.hypot(gx, gy)
    if not mag.any():
        return np.zeros(g.shape, dtype=bool)
    cut = np.quantile(mag, 1.0 - keep_fraction)
    return mag > max(cut, 1e-4)


def _dilate(mask: np.ndarray, r: int) -> np.ndarray:
    im = Image.fromarray((mask * 255).astype(np.uint8))
    size = 2 * r + 1
    return np.asarray(im.filter(ImageFilter.MaxFilter(size))) > 0


PIECE_PX = 70              # length of line judged at a time
SEARCH_PX = 22             # how far off the line to look for a stronger one
LONG_LINE = 0.12           # of the picture width: a wall or a roof edge
CLEAR = 0.45               # the step on the line, against the best nearby


def _smooth(g: np.ndarray, r: float) -> np.ndarray:
    im = Image.fromarray((np.clip(g, 0, 1) * 255).astype(np.uint8))
    return np.asarray(im.filter(ImageFilter.GaussianBlur(r)),
                      dtype=np.float32) / 255.0


def _lines(edge: np.ndarray, g: np.ndarray, least: int) -> list:
    """Straight runs of edge pixels: [(points, unit normal)]."""
    gy, gx = np.gradient(_smooth(g, 1.2))
    ys, xs = np.nonzero(edge)
    ang = np.arctan2(gy[ys, xs], gx[ys, xs]) % np.pi
    left = np.ones(len(xs), bool)
    thetas = np.arange(0, np.pi, np.pi / 60)
    out = []
    diag = int(math.hypot(*edge.shape)) + 2
    for _ in range(24):
        if left.sum() < least:
            break
        px, py, pa = xs[left], ys[left], ang[left]
        best = (0, None, None)
        for t in thetas:
            d = np.abs((pa - t + np.pi / 2) % np.pi - np.pi / 2)
            ok = d < 0.22
            if ok.sum() < least:
                continue
            rho = px[ok] * math.cos(t) + py[ok] * math.sin(t)
            h = np.bincount(((rho + diag) / 2).astype(int),
                            minlength=diag + 2)
            h = h[:-1] + h[1:]
            k = int(h.argmax())
            if h[k] > best[0]:
                best = (int(h[k]), t, (k + 1) * 2 - diag)
        if best[0] < least:
            break
        t, rho = best[1], best[2]
        near = left & (np.abs(xs * math.cos(t) + ys * math.sin(t) - rho) < 3.2)
        near &= np.abs((ang - t + np.pi / 2) % np.pi - np.pi / 2) < 0.35
        if near.sum() < least:
            left &= ~(np.abs(xs * math.cos(t) + ys * math.sin(t) - rho) < 3.2)
            continue
        p = np.column_stack([xs[near], ys[near]]).astype(np.float64)
        c = p - p.mean(0)
        along = np.linalg.svd(c, full_matrices=False)[2][0]
        out.append((p[np.argsort(c @ along)],
                    np.array([-along[1], along[0]])))
        left &= ~near
    return out


def _step_across(g: np.ndarray, pts: np.ndarray, n: np.ndarray) -> np.ndarray:
    """Mean brightness step at each offset -SEARCH..SEARCH off a line."""
    h, w = g.shape
    rows = []
    for o in range(-SEARCH_PX - 2, SEARCH_PX + 3):
        q = np.rint(pts + n * o).astype(int)
        rows.append(g[np.clip(q[:, 1], 0, h - 1),
                      np.clip(q[:, 0], 0, w - 1)].mean())
    v = np.array(rows)
    return np.abs(v[4:] - v[:-4]) / 2.0


def edge_recall(reference_png: bytes, candidate_png: bytes,
                mask_png: bytes | None = None,
                tolerance_px: int = TOLERANCE_PX) -> dict:
    """Share of the reference's straight geometry the candidate kept.

    reference_png: the massing render (the geometry, as drawn)
    candidate_png: the generated picture, any size; resized to match
    mask_png:      optional silhouette pass; white = building. When
                   given, only lines on or near the building are scored,
                   so ground texture never counts.
    """
    w, h = Image.open(io.BytesIO(reference_png)).size
    if w > WORK_W:
        h = int(round(h * WORK_W / w))
        w = WORK_W
    size = (w, h)
    ref = _grey(reference_png, size)
    cand = _smooth(_grey(candidate_png, size), 1.0)
    ref_e = _edges(ref)
    if mask_png is not None:
        ref_e &= _dilate(_grey(mask_png, size) > 0.5, tolerance_px * 2)

    lines = _lines(ref_e, ref, max(18, w // 40))
    total = matched = 0
    lost = 0
    for pts, n in lines:
        before = matched
        for piece in np.array_split(pts, max(1, round(len(pts) / PIECE_PX))):
            step = _step_across(cand, piece, n)
            mid = SEARCH_PX
            here = step[mid - tolerance_px:mid + tolerance_px + 1].max()
            total += len(piece)
            if here > 0.008 and here >= CLEAR * step.max():
                matched += len(piece)
        # A good average must not hide one wrong roof slope: six right
        # lines out of eight is still a different house.
        if (np.ptp(pts, axis=0).max() > w * LONG_LINE
                and matched - before < 0.4 * len(pts)):
            lost += 1
    if total == 0:
        return {"recall": 0.0, "reference_edge_px": 0, "matched_px": 0,
                "tolerance_px": tolerance_px, "threshold": FIDELITY_MIN,
                "passed": False,
                "reason": "the reference render has no edges to check "
                          "against — was the canvas blank?"}
    recall = matched / total
    passed = recall >= FIDELITY_MIN and not lost
    return {"recall": round(recall, 4), "reference_edge_px": total,
            "matched_px": matched, "tolerance_px": tolerance_px,
            "threshold": FIDELITY_MIN, "passed": passed,
            "lines": len(lines), "lines_lost": lost,
            "reason": ("" if passed else
                       f"{lost} of the {len(lines)} main lines of the house "
                       f"(a wall or a roof edge) moved"
                       if recall >= FIDELITY_MIN else
                       f"the picture kept only {recall * 100:.0f}% of the "
                       f"measured geometry's edges (needs "
                       f"{FIDELITY_MIN * 100:.0f}%) — a wall, roof line "
                       f"or the camera moved")}

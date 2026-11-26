"""Is one photo a crop (or a re-framed, bordered, rescaled copy) of another? Second stage of the merged gallery.

The fingerprints of `photohash` / `gallery` only survive re-encoding and resizing: a site that cuts a strip off a
picture (a 4:3 thumbnail of a portrait photo, a plan without its margins) gives another fingerprint. This module
looks at the two FILES: ORB keypoints, a similarity transform (scale + translation, hardly any rotation) fitted with
RANSAC, then the check that matters: once aligned, the part the two pictures share must be the same picture
(fingerprints and correlation of the aligned overlap), and that part must be most of the smaller one.

Expensive (tens of milliseconds a pair), so: only between photos of ONE flat's gallery, once per pair (the verdicts
are stored in `photo_crop_pairs`, see gallery.refresh_crops), never at request time. OpenCV and numpy are imported
lazily: the read layer and the dashboard never load them.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

VERSION = 1                         # of the method and its thresholds: stored with each verdict
MAX_SIDE = 640                      # pictures are compared at this size (longest side)
N_FEATURES = 1500


@dataclass(frozen=True)
class Params:
    """Tuned on pairs of the live galleries looked at one by one (tools/eval_cropmatch.py, tools/cropmatch_labels.json):
    the keypoints only FIND the alignment; what decides is the agreement of the aligned pictures, as a whole (`ncc`)
    and everywhere (`cells`, `c10`): two shots of one room from nearly the same spot align and correlate as a whole
    (0.90 to 0.98) but not locally (c10 <= 0.56 on the labelled pairs, >= 0.78 for the true copies)."""
    ratio: float = 0.75             # Lowe's ratio test
    min_inliers: int = 20           # keypoint pairs agreeing with the transform
    min_inlier_ratio: float = 0.0   # ... and their share of the pairs that passed the ratio test (not used)
    max_rotation_deg: float = 2.0   # a crop does not turn the picture
    min_scale: float = 0.2          # between the two pictures at comparison size
    max_scale: float = 5.0
    min_cover: float = 0.80         # the shared part / the smaller picture's frame: one is (mostly) inside the other
    min_spread: float = 0.0         # spread of the agreeing keypoints over the shared part (not used: a bare wall has few)
    max_hamming: int = 10           # aligned shared part: horizontal and vertical 64-bit difference hashes
    min_ncc: float = 0.95           # ... correlation of the two at 48 x 48
    min_cells: float = 0.90         # ... share of the 6 x 6 cells that agree
    min_c10: float = 0.70           # ... and the 10th percentile of the cells' correlations


def _cv():
    import cv2
    import numpy as np
    return cv2, np


def trim_box(gray) -> tuple[int, int, int, int]:
    """(x0, y0, x1, y1) of the picture without its uniform margins (white or black bands added around it)."""
    _, np = _cv()
    h, w = gray.shape
    x0, y0, x1, y1 = 0, 0, w, h

    def flat(line) -> bool:
        return float(line.std()) < 4.0 and (float(line.mean()) > 235 or float(line.mean()) < 20)
    while y1 - y0 > h // 2 and flat(gray[y0, x0:x1]):
        y0 += 1
    while y1 - y0 > h // 2 and flat(gray[y1 - 1, x0:x1]):
        y1 -= 1
    while x1 - x0 > w // 2 and flat(gray[y0:y1, x0]):
        x0 += 1
    while x1 - x0 > w // 2 and flat(gray[y0:y1, x1 - 1]):
        x1 -= 1
    # a band of a few pixels is the picture's own edge, not a margin
    if x0 < 4 and y0 < 4 and w - x1 < 4 and h - y1 < 4:
        return 0, 0, w, h
    return x0, y0, x1, y1


def features(path) -> dict | None:
    """What `compare` needs of one file: the picture at comparison size (margins trimmed), its keypoints, and how
    many original pixels one of its pixels stands for. None when the file cannot be read."""
    cv2, np = _cv()
    try:
        data = np.fromfile(str(path), dtype=np.uint8)
        gray = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)
    except Exception:  # noqa: BLE001
        gray = None
    if gray is None or min(gray.shape) < 32:
        return None
    full_h, full_w = gray.shape
    f = max(full_w, full_h) / MAX_SIDE
    if f > 1:
        gray = cv2.resize(gray, (max(1, round(full_w / f)), max(1, round(full_h / f))), interpolation=cv2.INTER_AREA)
    else:
        f = 1.0
    x0, y0, x1, y1 = trim_box(gray)
    trimmed = (x0, y0, x1, y1) != (0, 0, gray.shape[1], gray.shape[0])
    gray = np.ascontiguousarray(gray[y0:y1, x0:x1])
    orb = cv2.ORB_create(nfeatures=N_FEATURES, fastThreshold=10)
    kp, desc = orb.detectAndCompute(gray, None)
    pts = np.float32([k.pt for k in kp]) if kp else np.zeros((0, 2), np.float32)
    return {"gray": gray, "pts": pts, "desc": desc, "f": f, "w": gray.shape[1], "h": gray.shape[0],
            "trimmed": trimmed}


def _hashes(img) -> tuple[int, int]:
    cv2, _ = _cv()
    a = cv2.resize(img, (9, 8), interpolation=cv2.INTER_AREA)
    b = cv2.resize(img, (8, 9), interpolation=cv2.INTER_AREA)
    h = v = 0
    for y in range(8):
        for x in range(8):
            h = (h << 1) | (1 if a[y, x] > a[y, x + 1] else 0)
            v = (v << 1) | (1 if b[y, x] > b[y + 1, x] else 0)
    return h, v


GRID, CELL = 6, 32


def _cells(ca, cb) -> tuple[float, float]:
    """Local agreement of two aligned pictures: both at 192 x 192, lightly blurred, cut in 6 x 6 cells; the
    correlation of each pair of cells (a cell that is flat in both, a bare wall, agrees when its brightness does).
    Returns (share of the cells that agree: correlation >= 0.6, 10th percentile of the correlations). Two shots of
    one room agree as a whole and disagree locally (what moved, what the other angle shows); a copy agrees
    everywhere but under a watermark."""
    cv2, np = _cv()
    n = GRID * CELL
    xa = cv2.GaussianBlur(cv2.resize(ca, (n, n), interpolation=cv2.INTER_AREA), (0, 0), 1.0).astype(np.float32)
    xb = cv2.GaussianBlur(cv2.resize(cb, (n, n), interpolation=cv2.INTER_AREA), (0, 0), 1.0).astype(np.float32)
    xa = (xa - xa.mean()) / (xa.std() + 1e-6)       # exposure and contrast of the whole picture do not count
    xb = (xb - xb.mean()) / (xb.std() + 1e-6)
    vals = []
    for gy in range(GRID):
        for gx in range(GRID):
            a = xa[gy * CELL:(gy + 1) * CELL, gx * CELL:(gx + 1) * CELL]
            b = xb[gy * CELL:(gy + 1) * CELL, gx * CELL:(gx + 1) * CELL]
            sa, sb = float(a.std()), float(b.std())
            if sa < 0.08 and sb < 0.08:
                vals.append(1.0 if abs(float(a.mean()) - float(b.mean())) < 0.35 else 0.0)
            else:
                a0, b0 = a - a.mean(), b - b.mean()
                vals.append(float((a0 * b0).sum() / (math.sqrt(float((a0 * a0).sum()) * float((b0 * b0).sum())) + 1e-6)))
    vals.sort()
    return round(sum(1 for v in vals if v >= 0.6) / len(vals), 3), round(vals[len(vals) // 10], 3)


def compare(a: dict | None, b: dict | None, p: Params | None = None) -> dict:
    """Verdict about two pictures (`features`): {"same": bool, "why": what failed or "ok", measures...}.
    When same: "scale" = pixels of b per pixel of a on the shared part, in ORIGINAL pixels (> 1: b is the sharper
    copy), "fov" = scene shown by a / scene shown by b (> 1: a shows more)."""
    cv2, np = _cv()
    p = p or Params()
    out = {"same": False, "why": "unreadable", "good": 0, "inliers": 0, "cover": None, "spread": None, "dh": None, "dv": None,
           "ncc": None, "cells": None, "c10": None, "scale": None, "fov": None, "rot": None}
    if a is None or b is None:
        return out
    if a["desc"] is None or b["desc"] is None or len(a["pts"]) < p.min_inliers or len(b["pts"]) < p.min_inliers:
        return {**out, "why": "few keypoints"}
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(a["desc"], b["desc"], k=2)
    good = [m[0] for m in pairs if len(m) == 2 and m[0].distance < p.ratio * m[1].distance]
    out["good"] = len(good)
    if len(good) < p.min_inliers:
        return {**out, "why": "few matches"}
    pa = np.float32([a["pts"][m.queryIdx] for m in good])
    pb = np.float32([b["pts"][m.trainIdx] for m in good])
    M, mask = cv2.estimateAffinePartial2D(pa, pb, method=cv2.RANSAC, ransacReprojThreshold=3.0, maxIters=2000, confidence=0.995)
    if M is None or mask is None:
        return {**out, "why": "no transform"}
    inl = mask.ravel().astype(bool)
    n = int(inl.sum())
    s = math.hypot(M[0, 0], M[1, 0])
    rot = math.degrees(math.atan2(M[1, 0], M[0, 0]))
    out.update(inliers=n, rot=round(rot, 2))
    if n < p.min_inliers or n < p.min_inlier_ratio * len(good):
        return {**out, "why": "few inliers"}
    if abs(rot) > p.max_rotation_deg or not p.min_scale <= s <= p.max_scale:
        return {**out, "why": "not a crop (rotation or scale)"}
    # a's frame seen in b's picture, and the part they share
    ax0, ay0 = M[0, 2], M[1, 2]
    ax1, ay1 = ax0 + s * a["w"], ay0 + s * a["h"]
    ox0, oy0, ox1, oy1 = max(0.0, ax0), max(0.0, ay0), min(float(b["w"]), ax1), min(float(b["h"]), ay1)
    if ox1 - ox0 < 16 or oy1 - oy0 < 16:
        return {**out, "why": "no overlap"}
    overlap = (ox1 - ox0) * (oy1 - oy0)
    cover = overlap / min(s * a["w"] * s * a["h"], b["w"] * b["h"])
    ib = pb[inl]
    spread = float((ib[:, 0].max() - ib[:, 0].min()) * (ib[:, 1].max() - ib[:, 1].min())) / overlap
    out.update(cover=round(float(cover), 3), spread=round(float(spread), 3))
    if cover < p.min_cover:
        return {**out, "why": "frames do not contain each other"}
    if spread < p.min_spread:
        return {**out, "why": "matches in one corner"}
    # the aligned shared part must be one picture
    X0, Y0, X1, Y1 = int(math.ceil(ox0)), int(math.ceil(oy0)), int(math.floor(ox1)), int(math.floor(oy1))
    warped = cv2.warpAffine(a["gray"], M, (b["w"], b["h"]), flags=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR)
    ca, cb = warped[Y0:Y1, X0:X1], b["gray"][Y0:Y1, X0:X1]
    ha, va = _hashes(ca)
    hb, vb = _hashes(cb)
    ta = cv2.resize(ca, (48, 48), interpolation=cv2.INTER_AREA).astype(np.float32)
    tb = cv2.resize(cb, (48, 48), interpolation=cv2.INTER_AREA).astype(np.float32)
    ta -= ta.mean()
    tb -= tb.mean()
    den = float(np.sqrt((ta * ta).sum() * (tb * tb).sum()))
    ncc = float((ta * tb).sum() / den) if den > 1e-6 else 0.0
    dh, dv = (ha ^ hb).bit_count(), (va ^ vb).bit_count()
    cells, c10 = _cells(ca, cb)
    out.update(cells=cells, c10=c10)
    scale = s * b["f"] / a["f"]                       # in original pixels
    fov = (a["w"] * a["h"] * s * s) / (b["w"] * b["h"])
    out.update(dh=dh, dv=dv, ncc=round(ncc, 3), scale=round(scale, 4), fov=round(fov, 4))
    if dh > p.max_hamming or dv > p.max_hamming or ncc < p.min_ncc or cells < p.min_cells or c10 < p.min_c10:
        return {**out, "why": "aligned pictures differ"}
    return {**out, "same": True, "why": "ok"}

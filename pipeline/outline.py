"""Modular outline/contour smoothing, macro-corner detection, and Bezier fitting.

Pipeline per closed contour:
    ring -> multi-scale macro-corner detection -> arc-length resample
    -> shrink-compensated Gaussian smoothing (corners pinned, deviation-checked)
    -> Schneider cubic Bezier fit -> straight-line collapse.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from editor.curves import fit_ring_subpath
from editor.svgpath import Subpath

# Tunables for contour refinement
SHRINK_COMP = 0.25  # 0 = plain Gaussian (max smoothing, slight shrink), 1 = full shrink cancel
CORNER_ANGLE_DEG = 62.0  # minimum turning angle to count as a REAL corner
FITTER_CORNER_ANGLE_DEG = 85.0  # corner angle handed to the Schneider fitter


def ring_area_and_perim(pts: list[tuple[float, float]]) -> tuple[float, float]:
    n = len(pts)
    if n < 3:
        return 0.0, 0.0
    area2 = 0.0
    perim = 0.0
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        area2 += x1 * y2 - x2 * y1
        perim += math.hypot(x2 - x1, y2 - y1)
    return abs(area2) * 0.5, perim


def ring_bbox(pts: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def subpath_within_bbox(
    subpath: Subpath,
    bbox: tuple[float, float, float, float],
    margin: float,
) -> bool:
    min_x, min_y, max_x, max_y = bbox
    x0, y0, x1, y1 = min_x - margin, min_y - margin, max_x + margin, max_y + margin
    for seg in subpath:
        cmd = seg[0]
        if cmd == "Z":
            continue
        coords = seg[1:]
        for i in range(0, len(coords) - 1, 2):
            cx, cy = coords[i], coords[i + 1]
            if cx < x0 or cx > x1 or cy < y0 or cy > y1:
                return False
    return True


def _turn_angles(ext: np.ndarray, cum: np.ndarray, n: int, arm: float) -> np.ndarray:
    """Turning angle (deg) at each ring vertex using chord arms of >= `arm` px."""
    idx = np.arange(n, 2 * n)
    s = cum[idx]
    hi = len(ext) - 1
    j = np.clip(np.searchsorted(cum, s + arm, side="left"), 0, hi)
    k = np.clip(np.searchsorted(cum, s - arm, side="right") - 1, 0, hi)
    v1 = ext[k] - ext[idx]
    v2 = ext[j] - ext[idx]
    l1 = np.hypot(v1[:, 0], v1[:, 1])
    l2 = np.hypot(v2[:, 0], v2[:, 1])
    valid = (l1 > 1e-6) & (l2 > 1e-6)
    dot = np.zeros(n)
    dot[valid] = (v1[valid] * v2[valid]).sum(axis=1) / (l1[valid] * l2[valid])
    interior = np.degrees(np.arccos(np.clip(dot, -1.0, 1.0)))
    turn = 180.0 - interior
    turn[~valid] = 0.0
    return turn


def macro_corner_indices(
    ring: list[tuple[float, float]],
    corner_angle: float = CORNER_ANGLE_DEG,
    min_arm: float = 6.0,
) -> list[int]:
    """Detect real geometric corners that persist across both base and 2x arm scales."""
    n = len(ring)
    if n < 6:
        return []
    arr = np.asarray(ring, dtype=float)
    ext = np.tile(arr, (3, 1))
    seg = np.hypot(*np.diff(ext, axis=0).T)
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    total = float(cum[n] - cum[0])
    if total < 6.0 * min_arm:
        return []

    t_tight = _turn_angles(ext, cum, n, max(2.0, 0.40 * min_arm))
    t1 = _turn_angles(ext, cum, n, min_arm)
    t2 = _turn_angles(ext, cum, n, 2.0 * min_arm) if total > 8.0 * min_arm else t1
    # A true sharp corner concentrates its turn at the vertex (high t_tight vs t1),
    # whereas a smooth rounded cap spreads its turn linearly across the arc.
    cand = np.where(
        (t_tight >= 0.76 * corner_angle)
        & (t_tight >= 0.58 * t1)
        & (t1 >= corner_angle)
        & (t2 >= 0.70 * corner_angle)
    )[0]
    if cand.size == 0:
        return []

    pos = cum[n : 2 * n]
    order = cand[np.argsort(-t1[cand])]
    chosen: list[int] = []
    for i in order:
        ok = True
        for c in chosen:
            d = abs(pos[i] - pos[c])
            d = min(d, total - d)
            if d < min_arm:
                ok = False
                break
        if ok:
            chosen.append(int(i))
    return sorted(chosen)


def resample_closed(ring: Any, step: float) -> np.ndarray:
    a = np.asarray(ring, dtype=float)
    if len(a) < 3:
        return a
    c = np.vstack([a, a[:1]])
    seg = np.hypot(*np.diff(c, axis=0).T)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    total = float(s[-1])
    if total < 1e-9:
        return a
    m = max(8, int(round(total / step)))
    u = np.linspace(0.0, total, m, endpoint=False)
    return np.column_stack([np.interp(u, s, c[:, 0]), np.interp(u, s, c[:, 1])])


def _resample_open(a: np.ndarray, step: float) -> tuple[np.ndarray, float]:
    """Uniform arc-length resample of an open run, endpoints included."""
    if len(a) < 2:
        return a, 0.0
    seg = np.hypot(*np.diff(a, axis=0).T)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    total = float(s[-1])
    if total < 1e-9:
        return a[:1], 0.0
    m = max(1, int(round(total / step)))
    u = np.linspace(0.0, total, m + 1)
    return np.column_stack([np.interp(u, s, a[:, 0]), np.interp(u, s, a[:, 1])]), total


def _gauss_pass(v: np.ndarray, k: np.ndarray, r: int, closed: bool) -> np.ndarray:
    if closed:
        p = np.pad(v, r, mode="wrap")
    else:
        p = np.pad(v, r, mode="reflect", reflect_type="odd")
    return np.convolve(p, k, "valid")


def _smooth_polyline(pts: np.ndarray, sigma: float, step: float, closed: bool) -> np.ndarray:
    """Shrink-compensated Gaussian smoothing on an arc-length uniform polyline."""
    if sigma < 0.3 or len(pts) < 4:
        return pts
    r = int(math.ceil(3.0 * sigma / step))
    if len(pts) < 2 * r + 2:
        return pts
    k = np.exp(-0.5 * (np.arange(-r, r + 1) * step / sigma) ** 2)
    k /= k.sum()
    out = np.empty_like(pts)
    for ax in (0, 1):
        v = pts[:, ax]
        s1 = _gauss_pass(v, k, r, closed)
        s2 = _gauss_pass(s1, k, r, closed)
        out[:, ax] = s1 + SHRINK_COMP * (s1 - s2)
    if not closed:
        out[0] = pts[0]
        out[-1] = pts[-1]
    return out


def smooth_ring(
    ring: list[tuple[float, float]],
    corners: list[int],
    sigma: float,
    step: float,
) -> tuple[list[tuple[float, float]], list[int]]:
    """Resample + smooth every corner-to-corner run; corners stay pinned exactly."""
    arr = np.asarray(ring, dtype=float)
    if not corners:
        pts = resample_closed(arr, step)
        sg = min(sigma, len(pts) * step / 8.0)
        sm = _smooth_polyline(pts, sg, step, True)
        return sm.tolist(), []

    out: list[tuple[float, float]] = []
    idxs: list[int] = []
    k_cnt = len(corners)
    for ci in range(k_cnt):
        c0 = corners[ci]
        c1 = corners[(ci + 1) % k_cnt]
        run = arr[c0 : c1 + 1] if c1 > c0 else np.vstack([arr[c0:], arr[: c1 + 1]])
        pts, length = _resample_open(run, step)
        sg = min(sigma, length / 8.0)
        sm = _smooth_polyline(pts, sg, step, False)
        idxs.append(len(out))
        out.extend(map(tuple, sm[:-1].tolist()))
    return out, idxs


def max_deviation(pts: list[tuple[float, float]], dense: np.ndarray) -> float:
    a = np.asarray(pts, dtype=float)
    worst = 0.0
    for s in range(0, len(a), 256):
        chunk = a[s : s + 256]
        d2 = ((chunk[:, None, :] - dense[None, :, :]) ** 2).sum(axis=2).min(axis=1)
        worst = max(worst, float(d2.max()))
    return math.sqrt(worst)


def polyline_subpath(pts: list[tuple[float, float]]) -> Subpath:
    segs: list[tuple[Any, ...]] = [("M", float(pts[0][0]), float(pts[0][1]))]
    for x, y in pts[1:]:
        segs.append(("L", float(x), float(y)))
    segs.append(("Z",))
    return tuple(segs)


def collapse_straight_cubics(subpath: Subpath, straight_tol: float = 0.55) -> Subpath:
    """Replace near-collinear cubic Beziers with exact straight L segments."""
    out: list[tuple[Any, ...]] = []
    cur_x, cur_y = 0.0, 0.0
    for seg in subpath:
        cmd = seg[0]
        if cmd in ("M", "L"):
            cur_x, cur_y = float(seg[1]), float(seg[2])
            out.append(seg)
        elif cmd == "C":
            x1, y1, x2, y2, x3, y3 = (float(v) for v in seg[1:])
            dx, dy = x3 - cur_x, y3 - cur_y
            chord = math.hypot(dx, dy)
            if chord > 1e-6:
                d1 = abs((x1 - cur_x) * dy - (y1 - cur_y) * dx) / chord
                d2 = abs((x2 - cur_x) * dy - (y2 - cur_y) * dx) / chord
                if d1 <= straight_tol and d2 <= straight_tol:
                    out.append(("L", x3, y3))
                    cur_x, cur_y = x3, y3
                    continue
            out.append(seg)
            cur_x, cur_y = x3, y3
        else:
            out.append(seg)
    return tuple(out)


def refine_subpaths_adaptive(
    item: Any,
    curve_tol: float,
    canvas_max_dim: int = 1024,
    smooth_sigma: float = 3.5,
) -> tuple[Subpath, ...] | None:
    """Standalone corner-pinned Gaussian smoothing + Schneider cubic fitting for one PathItem."""
    if curve_tol <= 0.0 or not item.bakeable:
        return None

    closed_flags = [bool(sp and sp[-1][0] == "Z") for sp in item.subpaths]
    if item.has_transform and not all(closed_flags):
        return None

    scale = max(0.6, min(4.0, canvas_max_dim / 1000.0))
    thickness = (2.0 * item.area / item.perim) if item.perim > 1e-6 else 10.0
    base_sigma = smooth_sigma * scale

    if item.area < 200.0:
        local_tol = curve_tol * 0.55
        sigma = 1.6 * scale if item.area >= 40.0 else 0.0
    elif thickness < 3.0 * scale:
        local_tol = curve_tol * 0.85 * scale
        sigma = min(base_sigma * 0.75, max(2.2 * scale, 0.75 * thickness))
    else:
        local_tol = curve_tol * 1.1 * scale
        sigma = min(base_sigma, max(2.5 * scale, 0.75 * thickness))

    dev_limit = min(max(2.8 * scale, 0.65 * thickness), 9.0 * scale)
    straight_tol = max(0.50, 0.65 * scale)
    min_arm = min(max(0.75 * thickness, 6.0 * scale), 16.0 * scale)
    step = max(1.0, 1.35 * scale)

    new_subpaths: list[Subpath] = []
    changed = False
    for sp, ring, is_closed in zip(item.subpaths, item.rings, closed_flags):
        if not is_closed or len(sp) < 4 or len(ring) < 6:
            new_subpaths.append(sp)
            continue

        ring_box = ring_bbox(ring)
        margin = max(4.0 * scale, 3.0 * local_tol)
        perim = ring_area_and_perim(ring)[1]
        dstep = max(1.0, perim / 5000.0)
        dense = resample_closed(ring, dstep)

        corners = macro_corner_indices(ring, corner_angle=CORNER_ANGLE_DEG, min_arm=min_arm)

        smoothed: list[tuple[float, float]] | None = None
        smoothed_corners: list[int] = []
        for factor in (1.0, 0.6, 0.35, 0.0):
            cand, cand_corners = smooth_ring(ring, corners, sigma * factor, step)
            if len(cand) < 4:
                continue
            if factor == 0.0 or max_deviation(cand, dense) <= dev_limit + dstep:
                smoothed, smoothed_corners = cand, cand_corners
                break
        if smoothed is None:
            new_subpaths.append(sp)
            continue

        fitted: Subpath | None = None
        for tol_mul in (1.25, 0.8, 1.8):
            cand_sp = fit_ring_subpath(
                smoothed,
                tol=local_tol * tol_mul,
                break_indices=smoothed_corners,
                corner_angle=FITTER_CORNER_ANGLE_DEG,
            )
            if cand_sp and subpath_within_bbox(cand_sp, ring_box, margin):
                fitted = collapse_straight_cubics(cand_sp, straight_tol=straight_tol)
                break
        if fitted is None:
            fitted = polyline_subpath(smoothed)

        new_subpaths.append(fitted)
        changed = True

    return tuple(new_subpaths) if changed else None

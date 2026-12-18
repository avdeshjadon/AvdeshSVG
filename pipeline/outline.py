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
from scipy.spatial import cKDTree

from editor.curves import fit_ring_subpath
from editor.svgpath import Subpath

# Tunables for contour refinement
SHRINK_COMP = 0.42  # Taubin-style shrink-compensation factor (0 = plain Gaussian, ~0.42 = volume-preserving)
CORNER_ANGLE_DEG = 56.0  # minimum turning angle to count as a REAL corner
FITTER_CORNER_ANGLE_DEG = 85.0  # corner angle handed to the Schneider fitter


def ring_area_and_perim(pts: list[tuple[float, float]]) -> tuple[float, float]:
    n = len(pts)
    if n < 3:
        return 0.0, 0.0
    a = np.asarray(pts, dtype=np.float64)
    nxt = np.roll(a, -1, axis=0)
    area2 = float(np.abs(np.sum(a[:, 0] * nxt[:, 1] - nxt[:, 0] * a[:, 1])))
    diff = nxt - a
    perim = float(np.hypot(diff[:, 0], diff[:, 1]).sum())
    return area2 * 0.5, perim


def ring_bbox(pts: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    a = np.asarray(pts, dtype=np.float64)
    return float(a[:, 0].min()), float(a[:, 1].min()), float(a[:, 0].max()), float(a[:, 1].max())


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
    """Multi-scale confidence-based corner detection preserving nearby corners."""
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

    t_tight = _turn_angles(ext, cum, n, max(2.0, 0.35 * min_arm))
    t1 = _turn_angles(ext, cum, n, min_arm)
    t2 = _turn_angles(ext, cum, n, 2.0 * min_arm) if total > 5.0 * min_arm else t1
    # Multi-scale confidence: true corners concentrate their turn at the vertex,
    # and acute V-tips (t_tight >= 95 deg) are always preserved even on short arms.
    cand = np.where(
        (t_tight >= 95.0)
        | (
            (t_tight >= 0.65 * corner_angle)
            & (t_tight >= 0.52 * t1)
            & (t1 >= corner_angle)
            & (t2 >= 0.65 * corner_angle)
        )
    )[0]
    if cand.size == 0:
        return []

    sharpness = np.minimum(1.5, t_tight[cand] / np.maximum(t1[cand], 1e-6))
    confidence = (0.45 * t_tight[cand] + 0.35 * t1[cand] + 0.20 * t2[cand]) * sharpness
    pos = cum[n : 2 * n]
    order = cand[np.argsort(-confidence)]
    # Compact NMS radius preserves legitimate nearby corners (bevels/chamfers)
    nms_arm = max(2.5, 0.55 * min_arm)
    chosen: list[int] = []
    for i in order:
        ok = True
        for c in chosen:
            d = abs(pos[i] - pos[c])
            d = min(d, total - d)
            if d < nms_arm:
                ok = False
                break
        if ok:
            chosen.append(int(i))
    return sorted(chosen)


def open_corner_indices(
    pts: list[tuple[float, float]],
    corner_angle: float = CORNER_ANGLE_DEG,
    min_arm: float = 5.0,
) -> list[int]:
    """Detect internal sharp corners on an open polyline (excluding endpoints 0 and n-1)."""
    n = len(pts)
    if n < 6:
        return []
    arr = np.asarray(pts, dtype=np.float64)
    seg = np.hypot(*np.diff(arr, axis=0).T)
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    total = float(cum[-1])
    if total < 2.5 * min_arm:
        return []

    tight_arm = max(2.0, 0.45 * min_arm)
    cand_scores: list[tuple[float, int]] = []
    for i in range(2, n - 2):
        s_i = cum[i]
        if s_i < min_arm * 0.7 or (total - s_i) < min_arm * 0.7:
            continue
        # Tight arm
        j_t = min(n - 1, int(np.searchsorted(cum, s_i + tight_arm, side="left")))
        k_t = max(0, int(np.searchsorted(cum, s_i - tight_arm, side="right")) - 1)
        # Main arm
        j_1 = min(n - 1, int(np.searchsorted(cum, s_i + min_arm, side="left")))
        k_1 = max(0, int(np.searchsorted(cum, s_i - min_arm, side="right")) - 1)

        def _ang(k_idx: int, j_idx: int) -> float:
            v1 = arr[k_idx] - arr[i]
            v2 = arr[j_idx] - arr[i]
            l1, l2 = math.hypot(v1[0], v1[1]), math.hypot(v2[0], v2[1])
            if l1 < 1e-6 or l2 < 1e-6:
                return 0.0
            dot = max(-1.0, min(1.0, float((v1[0] * v2[0] + v1[1] * v2[1]) / (l1 * l2))))
            return 180.0 - math.degrees(math.acos(dot))

        t_tight = _ang(k_t, j_t)
        t1 = _ang(k_1, j_1)
        if t_tight >= 95.0 or (t_tight >= 0.65 * corner_angle and t1 >= corner_angle and t_tight >= 0.52 * t1):
            score = (0.5 * t_tight + 0.5 * t1) * min(1.5, t_tight / max(t1, 1e-6))
            cand_scores.append((score, i))

    if not cand_scores:
        return []
    cand_scores.sort(key=lambda x: -x[0])
    nms_arm = max(2.5, 0.55 * min_arm)
    chosen: list[int] = []
    for _, idx in cand_scores:
        if all(abs(cum[idx] - cum[c]) >= nms_arm for c in chosen):
            chosen.append(idx)
    return sorted(chosen)


def compute_gradient_map(source_rgb: np.ndarray) -> np.ndarray:
    """Compute central-difference RGB gradient magnitude (H, W) float32 once per image."""
    img = source_rgb.astype(np.float32)
    gx = np.zeros_like(img)
    gy = np.zeros_like(img)
    gx[:, 1:-1, :] = 0.5 * (img[:, 2:, :] - img[:, :-2, :])
    gy[1:-1, :, :] = 0.5 * (img[2:, :, :] - img[:-2, :, :])
    return np.sqrt((gx * gx).sum(axis=2) + (gy * gy).sum(axis=2))


def _bilinear_sample(grid: np.ndarray, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """Vectorized bilinear interpolation on a 2D float32 grid."""
    h, w = grid.shape
    x = np.clip(xs, 0.0, w - 1.001)
    y = np.clip(ys, 0.0, h - 1.001)
    x0 = np.floor(x).astype(np.int32)
    y0 = np.floor(y).astype(np.int32)
    dx = x - x0
    dy = y - y0
    v00 = grid[y0, x0]
    v10 = grid[y0, x0 + 1]
    v01 = grid[y0 + 1, x0]
    v11 = grid[y0 + 1, x0 + 1]
    return (
        v00 * (1.0 - dx) * (1.0 - dy)
        + v10 * dx * (1.0 - dy)
        + v01 * (1.0 - dx) * dy
        + v11 * dx * dy
    )


def subpixel_refine_ring(
    ring: list[tuple[float, float]],
    grad_mag: np.ndarray,
    max_shift: float = 1.2,
) -> list[tuple[float, float]]:
    """Snap contour vertices to sub-pixel image gradient peaks along local normals."""
    n = len(ring)
    if n < 6:
        return ring
    pts = np.asarray(ring, dtype=np.float64)
    p_prev = np.roll(pts, 1, axis=0)
    p_next = np.roll(pts, -1, axis=0)
    tang = p_next - p_prev
    t_len = np.hypot(tang[:, 0], tang[:, 1])
    valid_t = t_len > 1e-6
    normals = np.zeros_like(pts)
    normals[valid_t, 0] = -tang[valid_t, 1] / t_len[valid_t]
    normals[valid_t, 1] = tang[valid_t, 0] / t_len[valid_t]

    offsets = np.array([-max_shift, -0.5 * max_shift, 0.0, 0.5 * max_shift, max_shift])
    # Sample shape (n, 5)
    sx = pts[:, 0:1] + normals[:, 0:1] * offsets[None, :]
    sy = pts[:, 1:2] + normals[:, 1:2] * offsets[None, :]
    vals = _bilinear_sample(grad_mag, sx.ravel(), sy.ravel()).reshape(n, 5)

    best_k = np.argmax(vals, axis=1)
    max_v = vals[np.arange(n), best_k]
    min_v = vals.min(axis=1)
    strong = valid_t & (max_v > 10.0) & (max_v > 1.08 * min_v)

    shifts = offsets[best_k].copy()
    # Parabolic sub-sample peak refinement for interior maxima (k in 1, 2, 3)
    interior = strong & (best_k >= 1) & (best_k <= 3)
    idx_i = np.where(interior)[0]
    if idx_i.size > 0:
        ki = best_k[idx_i]
        v_l = vals[idx_i, ki - 1]
        v_c = vals[idx_i, ki]
        v_r = vals[idx_i, ki + 1]
        denom = 2.0 * (v_l - 2.0 * v_c + v_r)
        ok_p = np.abs(denom) > 1e-6
        delta_k = np.zeros_like(denom)
        delta_k[ok_p] = np.clip((v_l[ok_p] - v_r[ok_p]) / denom[ok_p], -0.5, 0.5)
        step_t = 0.5 * max_shift
        shifts[idx_i] = np.clip(offsets[ki] + delta_k * step_t, -max_shift, max_shift)

    refined = pts.copy()
    refined[strong] += normals[strong] * shifts[strong, None]
    return [(float(x), float(y)) for x, y in refined]


def _orthogonal_line_error(pts: np.ndarray) -> tuple[float, np.ndarray, np.ndarray]:
    """Fit orthogonal least-squares line to pts (m, 2). Returns (max_perp_err, mean, unit_dir)."""
    mean = pts.mean(axis=0)
    centered = pts - mean
    cov = centered.T @ centered
    eigvals, eigvecs = np.linalg.eigh(cov)
    # Largest eigenvector is line direction; smallest is normal
    u_dir = eigvecs[:, 1]
    u_norm = eigvecs[:, 0]
    if np.dot(u_dir, pts[-1] - pts[0]) < 0.0:
        u_dir = -u_dir
    err = float(np.abs(centered @ u_norm).max())
    return err, mean, u_dir


def lock_straight_runs(
    ring: list[tuple[float, float]],
    corners: list[int],
    line_tol: float = 0.6,
    min_len: float = 10.0,
) -> tuple[list[tuple[float, float]], list[int]]:
    """Snap maximal straight runs onto exact orthogonal-regression lines and pin their endpoints.

    Preserves all existing `corners`, and adds transition vertices where a locked
    straight line meets a curve so Bezier fitting has zero straight-line wave.
    """
    n = len(ring)
    if n < 6:
        return ring, corners

    pts = np.asarray(ring, dtype=np.float64)
    corner_set = set(int(c) % n for c in corners)
    locked = pts.copy()

    # Build contiguous runs between corners (or whole ring if no corners)
    if corner_set:
        sorted_c = sorted(corner_set)
        runs: list[list[int]] = []
        for ci in range(len(sorted_c)):
            c0 = sorted_c[ci]
            c1 = sorted_c[(ci + 1) % len(sorted_c)]
            if c1 > c0:
                runs.append(list(range(c0, c1 + 1)))
            else:
                runs.append(list(range(c0, n)) + list(range(0, c1 + 1)))
    else:
        runs = [list(range(n)) + [0]]

    for idxs in runs:
        m = len(idxs)
        if m < 5:
            continue
        i = 0
        while i <= m - 5:
            # Greedily extend straight run as far as orthogonal error <= line_tol
            best_j = -1
            for j in range(i + 4, m):
                sub = pts[idxs[i : j + 1]]
                chord = float(np.hypot(sub[-1, 0] - sub[0, 0], sub[-1, 1] - sub[0, 1]))
                if chord < min_len:
                    continue
                err, mean, u_dir = _orthogonal_line_error(sub)
                if err <= line_tol:
                    best_j = j
                elif best_j != -1:
                    break
            if best_j != -1:
                sub_idxs = idxs[i : best_j + 1]
                sub = pts[sub_idxs]
                err, mean, u_dir = _orthogonal_line_error(sub)
                # Guard against chopping smooth curves into chords: a curved arc bows
                # monotonically to one side of its endpoints even when err <= line_tol.
                u_norm = np.array([-u_dir[1], u_dir[0]])
                signed = (sub - mean) @ u_norm
                end_mean = 0.5 * (signed[0] + signed[-1])
                mid_dev = float(signed[len(signed) // 2] - end_mean)
                is_curved_bow = abs(mid_dev) > 0.18 and (
                    (signed[1:-1] - end_mean).min() > -0.08 or (signed[1:-1] - end_mean).max() < 0.08
                )
                if is_curved_bow and err > 0.15:
                    i += 1
                    continue
                # Project interior points onto the exact fitted line; keep endpoints pinned if corners
                proj_t = (sub - mean) @ u_dir
                proj = mean + proj_t[:, None] * u_dir[None, :]
                for k_pos, r_idx in enumerate(sub_idxs):
                    if k_pos == 0 or k_pos == len(sub_idxs) - 1:
                        if r_idx not in corner_set:
                            locked[r_idx] = proj[k_pos]
                            corner_set.add(r_idx)
                    else:
                        locked[r_idx] = proj[k_pos]
                i = best_j
            else:
                i += 1

    return [(float(x), float(y)) for x, y in locked], sorted(corner_set)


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
    """Adaptive shape-preserving Taubin-compensated Gaussian smoothing."""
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
    # Per-vertex displacement clamp preserves thin features and prevents shrinkage
    max_disp = max(0.8 * step, min(2.0 * step, 0.55 * sigma))
    delta = out - pts
    dist = np.hypot(delta[:, 0], delta[:, 1])
    over = dist > max_disp
    if np.any(over):
        scale_f = (max_disp / dist[over])[:, None]
        out[over] = pts[over] + delta[over] * scale_f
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
    """Vectorized bidirectional geometric (Hausdorff) deviation via cKDTree."""
    a = np.asarray(pts, dtype=np.float64)
    if len(a) == 0 or len(dense) == 0:
        return 0.0
    d_fwd = float(cKDTree(dense).query(a)[0].max())
    d_bwd = float(cKDTree(a).query(dense)[0].max())
    return max(d_fwd, d_bwd)


def _subpath_sample_points(subpath: Subpath, cubic_steps: int = 4) -> np.ndarray:
    """Flatten a closed subpath into a dense polyline for intersection checking."""
    pts: list[tuple[float, float]] = []
    cur_x, cur_y = 0.0, 0.0
    start_x, start_y = 0.0, 0.0
    for seg in subpath:
        cmd = seg[0]
        if cmd == "M":
            cur_x, cur_y = float(seg[1]), float(seg[2])
            start_x, start_y = cur_x, cur_y
            pts.append((cur_x, cur_y))
        elif cmd == "L":
            cur_x, cur_y = float(seg[1]), float(seg[2])
            pts.append((cur_x, cur_y))
        elif cmd == "C":
            x1, y1, x2, y2, x3, y3 = (float(v) for v in seg[1:])
            for s in range(1, cubic_steps + 1):
                t = s / cubic_steps
                mt = 1.0 - t
                px = mt * mt * mt * cur_x + 3 * mt * mt * t * x1 + 3 * mt * t * t * x2 + t * t * t * x3
                py = mt * mt * mt * cur_y + 3 * mt * mt * t * y1 + 3 * mt * t * t * y2 + t * t * t * y3
                pts.append((px, py))
            cur_x, cur_y = x3, y3
        elif cmd == "Z":
            if pts and (abs(cur_x - start_x) > 1e-6 or abs(cur_y - start_y) > 1e-6):
                pts.append((start_x, start_y))
    return np.asarray(pts, dtype=np.float64)


def subpath_has_self_intersection(subpath: Subpath, max_segments: int = 800) -> bool:
    """Vectorized bounding-box-filtered self-intersection check on a closed subpath."""
    arr = _subpath_sample_points(subpath)
    if len(arr) < 4:
        return False
    # Remove duplicate consecutive points
    keep = np.ones(len(arr), dtype=bool)
    keep[1:] = np.hypot(np.diff(arr[:, 0]), np.diff(arr[:, 1])) > 1e-6
    arr = arr[keep]
    m = len(arr) - 1
    if m < 4 or m > max_segments:
        return False

    p = arr[:-1]
    q = arr[1:]
    min_x = np.minimum(p[:, 0], q[:, 0])
    max_x = np.maximum(p[:, 0], q[:, 0])
    min_y = np.minimum(p[:, 1], q[:, 1])
    max_y = np.maximum(p[:, 1], q[:, 1])

    for i in range(m - 2):
        hi = m - 1 if i == 0 else m
        j = np.arange(i + 2, hi)
        if j.size == 0:
            continue
        overlap = (
            (max_x[i] >= min_x[j])
            & (min_x[i] <= max_x[j])
            & (max_y[i] >= min_y[j])
            & (min_y[i] <= max_y[j])
        )
        cand = j[overlap]
        if cand.size == 0:
            continue
        ax, ay = p[i, 0], p[i, 1]
        bx, by = q[i, 0], q[i, 1]
        abx, aby = bx - ax, by - ay
        cx, cy = p[cand, 0], p[cand, 1]
        dx, dy = q[cand, 0], q[cand, 1]
        cdx, cdy = dx - cx, dy - cy
        denom = abx * cdy - aby * cdx
        valid = np.abs(denom) > 1e-9
        if not np.any(valid):
            continue
        denom_v = denom[valid]
        acx = cx[valid] - ax
        acy = cy[valid] - ay
        t = (acx * cdy[valid] - acy * cdx[valid]) / denom_v
        u = (acx * aby - acy * abx) / denom_v
        if np.any((t > 1e-4) & (t < 1.0 - 1e-4) & (u > 1e-4) & (u < 1.0 - 1e-4)):
            return True
    return False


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
            if (
                cand_sp
                and subpath_within_bbox(cand_sp, ring_box, margin)
                and not subpath_has_self_intersection(cand_sp)
            ):
                fitted = collapse_straight_cubics(cand_sp, straight_tol=straight_tol)
                break
        if fitted is None:
            poly_sp = polyline_subpath(smoothed)
            fitted = poly_sp if not subpath_has_self_intersection(poly_sp) else sp

        new_subpaths.append(fitted)
        changed = True

    return tuple(new_subpaths) if changed else None

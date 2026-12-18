"""Curve fitting (Schneider-style cubic Bezier fitting) and polyline utilities."""

from __future__ import annotations

import math
from typing import Sequence

from editor.svgpath import Point, Segment, Subpath

_ITER_TOL = 1e-6


def _norm(v: Point) -> Point:
    d = math.hypot(v[0], v[1])
    if d < 1e-12:
        return (1.0, 0.0)
    return (v[0] / d, v[1] / d)


def _dot(a: Point, b: Point) -> float:
    return a[0] * b[0] + a[1] * b[1]


def _sub(a: Point, b: Point) -> Point:
    return (a[0] - b[0], a[1] - b[1])


def _add(a: Point, b: Point) -> Point:
    return (a[0] + b[0], a[1] + b[1])


def _mul(a: Point, s: float) -> Point:
    return (a[0] * s, a[1] * s)


def _dist(a: Point, b: Point) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _chord_params(points: Sequence[Point]) -> list[float]:
    u = [0.0]
    for i in range(1, len(points)):
        u.append(u[-1] + _dist(points[i - 1], points[i]))
    total = u[-1]
    if total <= 1e-12:
        return [i / max(1, len(points) - 1) for i in range(len(points))]
    return [v / total for v in u]


def _bezier_eval(p0: Point, p1: Point, p2: Point, p3: Point, t: float) -> Point:
    mt = 1.0 - t
    b0 = mt * mt * mt
    b1 = 3.0 * mt * mt * t
    b2 = 3.0 * mt * t * t
    b3 = t * t * t
    return (
        b0 * p0[0] + b1 * p1[0] + b2 * p2[0] + b3 * p3[0],
        b0 * p0[1] + b1 * p1[1] + b2 * p2[1] + b3 * p3[1],
    )


def _generate_bezier(
    points: Sequence[Point], u: Sequence[float], t1: Point, t2: Point
) -> tuple[Point, Point, Point, Point]:
    p0 = points[0]
    p3 = points[-1]
    n = len(points)
    c00 = c01 = c11 = 0.0
    x0 = x1 = 0.0
    for p, t in zip(points, u):
        mt = 1.0 - t
        b0 = mt * mt * mt
        b1 = 3.0 * mt * mt * t
        b2 = 3.0 * mt * t * t
        b3 = t * t * t
        a1 = _mul(t1, b1)
        a2 = _mul(t2, b2)
        c00 += _dot(a1, a1)
        c01 += _dot(a1, a2)
        c11 += _dot(a2, a2)
        tmp = _sub(p, _add(_mul(p0, b0 + b1), _mul(p3, b2 + b3)))
        x0 += _dot(a1, tmp)
        x1 += _dot(a2, tmp)
    det = c00 * c11 - c01 * c01
    if abs(det) > 1e-9:
        alpha_l = (x0 * c11 - x1 * c01) / det
        alpha_r = (c00 * x1 - c01 * x0) / det
    else:
        alpha_l = alpha_r = 0.0
    seg_len = _dist(p0, p3)
    eps = 1e-6 * seg_len
    if alpha_l < eps or alpha_r < eps or alpha_l > seg_len * 2.0 or alpha_r > seg_len * 2.0:
        alpha_l = alpha_r = seg_len / 3.0
    p1 = _add(p0, _mul(t1, alpha_l))
    p2 = _add(p3, _mul(t2, alpha_r))
    return (p0, p1, p2, p3)


def _max_error(
    points: Sequence[Point], u: Sequence[float], bez: tuple[Point, Point, Point, Point]
) -> tuple[float, int]:
    max_d = 0.0
    split = len(points) // 2
    p0, p1, p2, p3 = bez
    for i, (p, t) in enumerate(zip(points, u)):
        q = _bezier_eval(p0, p1, p2, p3, t)
        d = _dist(p, q)
        if d > max_d:
            max_d = d
            split = i
    return max_d, max(1, min(len(points) - 2, split))


def _bezier_derivs(
    p0: Point, p1: Point, p2: Point, p3: Point, t: float
) -> tuple[Point, Point, Point]:
    """Evaluate Q(t), Q'(t), and Q''(t) for a cubic Bezier."""
    mt = 1.0 - t
    q = _bezier_eval(p0, p1, p2, p3, t)
    d1x = 3.0 * (mt * mt * (p1[0] - p0[0]) + 2.0 * mt * t * (p2[0] - p1[0]) + t * t * (p3[0] - p2[0]))
    d1y = 3.0 * (mt * mt * (p1[1] - p0[1]) + 2.0 * mt * t * (p2[1] - p1[1]) + t * t * (p3[1] - p2[1]))
    d2x = 6.0 * (mt * (p2[0] - 2.0 * p1[0] + p0[0]) + t * (p3[0] - 2.0 * p2[0] + p1[0]))
    d2y = 6.0 * (mt * (p2[1] - 2.0 * p1[1] + p0[1]) + t * (p3[1] - 2.0 * p2[1] + p1[1]))
    return q, (d1x, d1y), (d2x, d2y)


def _reparameterize(
    points: Sequence[Point],
    u: Sequence[float],
    bez: tuple[Point, Point, Point, Point],
) -> list[float]:
    """One Newton-Raphson pass to refine parameter values u_i against bez."""
    p0, p1, p2, p3 = bez
    out = list(u)
    n = len(points)
    for i in range(1, n - 1):
        t = out[i]
        q, q1, q2 = _bezier_derivs(p0, p1, p2, p3, t)
        diff_x = q[0] - points[i][0]
        diff_y = q[1] - points[i][1]
        num = diff_x * q1[0] + diff_y * q1[1]
        den = (q1[0] * q1[0] + q1[1] * q1[1]) + (diff_x * q2[0] + diff_y * q2[1])
        if abs(den) > 1e-12:
            t_new = t - num / den
            if 0.0 <= t_new <= 1.0:
                out[i] = t_new
            else:
                out[i] = max(0.0, min(1.0, t_new))
    # Enforce monotonicity so parameter ordering never inverts
    for i in range(1, n - 1):
        if out[i] < out[i - 1]:
            out[i] = out[i - 1]
    out[-1] = 1.0
    return out


def _fit_cubic(
    points: Sequence[Point],
    t1: Point,
    t2: Point,
    tol: float,
    depth: int = 0,
    max_depth: int = 18,
) -> list[tuple[Point, Point, Point, Point]]:
    n = len(points)
    if n < 2:
        return []
    if n == 2:
        p0, p3 = points[0], points[1]
        d = _dist(p0, p3) / 3.0
        return [(p0, _add(p0, _mul(t1, d)), _add(p3, _mul(t2, d)), p3)]
    u = _chord_params(points)
    bez = _generate_bezier(points, u, t1, t2)
    err, split = _max_error(points, u, bez)
    if err <= tol:
        return [bez]

    # Newton-Raphson reparameterization when error is within iteration band
    if err < max(tol * 4.5, tol + 1.0):
        u_cur = u
        for _ in range(4):
            u_next = _reparameterize(points, u_cur, bez)
            bez_next = _generate_bezier(points, u_next, t1, t2)
            err_next, split_next = _max_error(points, u_next, bez_next)
            if err_next < err:
                bez, err, split, u_cur = bez_next, err_next, split_next, u_next
            else:
                break
            if err <= tol:
                return [bez]

    if depth >= max_depth or n <= 3:
        return [bez]

    # Ensure split is interior
    split = max(1, min(n - 2, split))
    center_tangent = _norm(_sub(points[split - 1], points[split + 1]))
    left = _fit_cubic(points[: split + 1], t1, center_tangent, tol, depth + 1, max_depth)
    right = _fit_cubic(points[split:], _mul(center_tangent, -1.0), t2, tol, depth + 1, max_depth)
    return left + right


def _is_straight(points: Sequence[Point], tol: float) -> bool:
    """Check collinearity (perpendicular dev <= tol) AND monotonic projection along chord."""
    if len(points) <= 2:
        return True
    p0, p1 = points[0], points[-1]
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    length = math.hypot(dx, dy)
    if length < 1e-9:
        return False
    ux, uy = dx / length, dy / length
    prev_s = 0.0
    eps = max(1e-4, tol * 0.1)
    for p in points[1:]:
        px, py = p[0] - p0[0], p[1] - p0[1]
        dev = abs(px * uy - py * ux)
        if dev > tol:
            return False
        s = px * ux + py * uy
        if s < prev_s - eps or s < -eps or s > length + eps:
            return False
        prev_s = s
    return True


def _run_tangents(points: Sequence[Point]) -> tuple[Point, Point]:
    # Use a compact local window for accurate endpoint tangents without chord tilt
    k = min(max(1, len(points) // 16), 3)
    start = points[min(k, len(points) - 1)]
    end = points[max(0, len(points) - 1 - k)]
    t1 = _norm(_sub(start, points[0])) if _dist(start, points[0]) > 1e-9 else _norm(_sub(points[1], points[0]))
    t2 = _norm(_sub(end, points[-1])) if _dist(end, points[-1]) > 1e-9 else _norm(_sub(points[-2], points[-1]))
    return t1, t2


def _ring_angles(points: Sequence[Point]) -> list[float]:
    n = len(points)
    angles = [0.0] * n
    for i in range(n):
        p_prev = points[(i - 1) % n]
        p = points[i]
        p_next = points[(i + 1) % n]
        v1 = _norm(_sub(p, p_prev))
        v2 = _norm(_sub(p_next, p))
        c = max(-1.0, min(1.0, _dot(v1, v2)))
        angles[i] = math.degrees(math.acos(c))
    return angles


def fit_ring_subpath(
    points: Sequence[Point],
    tol: float = 0.6,
    break_indices: Sequence[int] | None = None,
    corner_angle: float = 40.0,
) -> Subpath:
    """Fit a closed ring of points into a clean subpath of L/C/Z segments.

    Sharp corners become breakpoints (straight or cubic runs are fit per section);
    smooth runs use recursive cubic Bezier fitting. `tol` is the maximum geometric error.
    """
    pts = [(float(x), float(y)) for x, y in points]
    # remove duplicates and closing duplicate
    cleaned: list[Point] = []
    for p in pts:
        if not cleaned or _dist(p, cleaned[-1]) > 1e-7:
            cleaned.append(p)
    if len(cleaned) > 1 and _dist(cleaned[0], cleaned[-1]) < 1e-7:
        cleaned.pop()
    n = len(cleaned)
    if n < 3:
        if n == 2:
            return (("M", cleaned[0][0], cleaned[0][1]), ("L", cleaned[1][0], cleaned[1][1]), ("Z",))
        if n == 1:
            return (("M", cleaned[0][0], cleaned[0][1]), ("Z",))
        return tuple()

    smooth_loop = False
    if break_indices is None:
        angles = _ring_angles(cleaned)
        breaks = [i for i, a in enumerate(angles) if a >= corner_angle]
    else:
        breaks = sorted({int(i) % n for i in break_indices})
    if not breaks:
        # Smooth closed loop: anchor quarters and preserve G1 tangent continuity across them
        smooth_loop = True
        q = max(1, n // 4)
        breaks = sorted({0, q, min(n - 1, 2 * q), min(n - 1, 3 * q)})
    if len(breaks) > 1:
        # Limit excessive breakpoints (very dense small turns) by merging tiny runs
        filtered = [breaks[0]]
        for b in breaks[1:]:
            if b - filtered[-1] >= 2:
                filtered.append(b)
        if len(filtered) > 1 and (n - filtered[-1]) < 2:
            filtered.pop()
        breaks = filtered

    # Rotate ring so first breakpoint is index 0
    offset = breaks[0]
    rot = cleaned[offset:] + cleaned[:offset]
    bset = sorted({(b - offset) % n for b in breaks})
    if 0 not in bset:
        bset = [0] + bset

    def _central_tangent(idx: int) -> Point:
        w = min(max(1, n // 32), 4)
        p_prev = rot[(idx - w) % n]
        p_next = rot[(idx + w) % n]
        if _dist(p_next, p_prev) > 1e-9:
            return _norm(_sub(p_next, p_prev))
        return _norm(_sub(rot[(idx + 1) % n], rot[(idx - 1) % n]))

    # Pre-extract runs so we can check adjacent straight segments for G1 tangent matching
    runs_list: list[tuple[int, int, list[Point], bool]] = []
    for bi in range(len(bset)):
        start = bset[bi]
        end = bset[bi + 1] if bi + 1 < len(bset) else n
        if end == n:
            run = rot[start:] + [rot[0]]
        elif end >= start:
            run = rot[start : end + 1]
        else:
            run = rot[start:] + rot[: end + 1]
        if len(run) < 2:
            continue
        run = _simplify_run(run, tol * 0.25)
        straight = len(run) == 2 or _is_straight(run, tol * 0.72)
        runs_list.append((start, end, run, straight))

    segments: list[Segment] = [("M", rot[0][0], rot[0][1])]
    num_runs = len(runs_list)
    for ri, (start, end, run, straight) in enumerate(runs_list):
        if straight:
            p = run[-1]
            segments.append(("L", p[0], p[1]))
            continue
        if smooth_loop:
            t1 = _central_tangent(start)
            t2 = _mul(_central_tangent(end % n), -1.0)
        else:
            t1, t2 = _run_tangents(run)
            # G1 tangent matching when smoothly transitioning from/to an adjacent straight line
            prev_run = runs_list[(ri - 1) % num_runs]
            if prev_run[3]:
                l_dir = _norm(_sub(prev_run[2][-1], prev_run[2][0]))
                if _dot(l_dir, t1) > 0.82:  # within ~35 deg (smooth transition, not sharp corner)
                    t1 = l_dir
            next_run = runs_list[(ri + 1) % num_runs]
            if next_run[3]:
                l_dir_rev = _norm(_sub(next_run[2][0], next_run[2][-1]))
                if _dot(l_dir_rev, t2) > 0.82:
                    t2 = l_dir_rev
        cubics = _fit_cubic(run, t1, t2, tol)
        for _, c1, c2, p3 in cubics:
            segments.append(("C", c1[0], c1[1], c2[0], c2[1], p3[0], p3[1]))
    segments.append(("Z",))
    return tuple(segments)


def _simplify_run(points: Sequence[Point], tol: float) -> list[Point]:
    """Remove collinear / near-duplicate points before curve fitting."""
    if len(points) <= 2:
        return list(points)
    out: list[Point] = [points[0]]
    for i in range(1, len(points) - 1):
        p = points[i]
        if _dist(p, out[-1]) < max(tol * 0.1, 1e-4):
            continue
        # drop point if nearly collinear with prev kept and next
        nxt = points[i + 1]
        prev = out[-1]
        ax, ay = p[0] - prev[0], p[1] - prev[1]
        bx, by = nxt[0] - p[0], nxt[1] - p[1]
        la, lb = math.hypot(ax, ay), math.hypot(bx, by)
        if la > 1e-9 and lb > 1e-9:
            cross = abs(ax * by - ay * bx) / max(la * lb, 1e-9)
            # only drop if roughly same direction (not a turn)
            same_dir = (ax * bx + ay * by) > 0
            if same_dir and cross < 0.01 and abs(la - lb) < tol:
                continue
        out.append(p)
    out.append(points[-1])
    return out


def polyline_to_ring(points: Sequence[Point]) -> list[Point]:
    out: list[Point] = []
    for p in points:
        if not out or _dist(p, out[-1]) > 1e-7:
            out.append((float(p[0]), float(p[1])))
    if len(out) > 1 and _dist(out[0], out[-1]) < 1e-7:
        out.pop()
    return out

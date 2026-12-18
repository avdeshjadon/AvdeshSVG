"""Curvature-aware corner detection and geometric corner editing (sharp / rounded)."""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass
from typing import Any, Sequence

import numpy as np
from shapely.geometry import Polygon

from editor.curves import fit_ring_subpath, polyline_to_ring
from editor.document import Region, VectorDocument, clean_geometry, geometry_to_subpaths, rings_to_geometry
from editor.svgpath import Point, Subpath, flatten_subpath, points_to_subpath


@dataclass
class _RingData:
    subpath_index: int
    points: list[Point]
    cum: list[float]
    perimeter: float
    resampled: list[Point]
    ds: float
    curvature: np.ndarray
    jump: np.ndarray
    turn_big: np.ndarray


def _ring_cum(points: Sequence[Point]) -> tuple[list[float], float]:
    cum = [0.0]
    for i in range(1, len(points)):
        cum.append(cum[-1] + math.hypot(points[i][0] - points[i - 1][0], points[i][1] - points[i - 1][1]))
    perim = cum[-1] + math.hypot(points[0][0] - points[-1][0], points[0][1] - points[-1][1])
    return cum, perim


def _resample_closed(points: Sequence[Point], n: int) -> list[Point]:
    m = len(points)
    if m == 0:
        return []
    cum, perim = _ring_cum(points)
    if perim <= 1e-9:
        return list(points)
    # extended cumulative including closing edge
    out: list[Point] = []
    seg = 0
    for i in range(n):
        s = perim * i / n
        while seg < m - 1 and cum[seg + 1] < s:
            seg += 1
        # segment seg -> seg+1 (or closing)
        if seg >= m - 1:
            p0, p1 = points[-1], points[0]
            s0, s1 = cum[-1], perim
        else:
            p0, p1 = points[seg], points[seg + 1]
            s0, s1 = cum[seg], cum[seg + 1]
        seg_len = s1 - s0
        t = 0.0 if seg_len <= 1e-12 else (s - s0) / seg_len
        out.append((p0[0] + (p1[0] - p0[0]) * t, p0[1] + (p1[1] - p0[1]) * t))
    return out


def _angle_between(v1: Point, v2: Point) -> float:
    l1 = math.hypot(v1[0], v1[1])
    l2 = math.hypot(v2[0], v2[1])
    if l1 < 1e-12 or l2 < 1e-12:
        return 0.0
    c = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (l1 * l2)))
    return math.acos(c)


def _chord_dir(pts: Sequence[Point], i0: int, i1: int) -> Point:
    n = len(pts)
    a = pts[i0 % n]
    b = pts[i1 % n]
    return (b[0] - a[0], b[1] - a[1])


def _analyze_ring(subpath_index: int, points: list[Point]) -> _RingData | None:
    n_pts = len(points)
    cum, perim = _ring_cum(points)
    if n_pts < 3 or perim < 1e-6:
        return None
    ds_target = max(0.5, min(1.5, perim / 700.0))
    n = max(24, min(1400, int(round(perim / ds_target))))
    ds = perim / n
    res = _resample_closed(points, n)

    w_curv = max(2.0, min(7.0, perim / 80.0))
    k_curv = max(1, min(n // 8, int(round(w_curv / ds))))
    k_jump = max(1, min(n // 8, int(round(0.75 / ds))))
    w_big = max(2.0, min(10.0, perim / 60.0))
    k_big = max(2, min(n // 6, int(round(w_big / ds))))

    curvature = np.zeros(n, dtype=np.float64)
    jump = np.zeros(n, dtype=np.float64)
    turn_big = np.zeros(n, dtype=np.float64)
    span_curv = k_curv * ds
    for i in range(n):
        v_prev = _chord_dir(res, i - k_curv, i)
        v_next = _chord_dir(res, i, i + k_curv)
        ang = _angle_between(v_prev, v_next)
        curvature[i] = ang / max(span_curv, 1e-9)

        jv_prev = _chord_dir(res, i - k_jump, i)
        jv_next = _chord_dir(res, i, i + k_jump)
        jump[i] = math.degrees(_angle_between(jv_prev, jv_next))

        bv_prev = _chord_dir(res, i - k_big, i)
        bv_next = _chord_dir(res, i, i + k_big)
        turn_big[i] = math.degrees(_angle_between(bv_prev, bv_next))

    # Circular box smoothing removes curvature spikes caused by polyline vertices of
    # flattened Bezier curves while preserving localized corner curvature.
    smooth_win = max(1, min(n // 12, int(round(2.5 / ds))))
    if smooth_win > 1:
        kernel = np.ones(2 * smooth_win + 1) / (2 * smooth_win + 1)
        padded = np.concatenate([curvature[-smooth_win:], curvature, curvature[:smooth_win]])
        curvature = np.convolve(padded, kernel, mode="valid")
    return _RingData(subpath_index, points, cum, perim, res, ds, curvature, jump, turn_big)


def _orig_vertex_angles(points: Sequence[Point]) -> list[float]:
    """Turn angle at each original ring vertex (handles resampled-point rounding artifacts)."""
    n = len(points)
    out = [0.0] * n
    for i in range(n):
        p = points[i]
        # nearest distinct previous / next vertex
        prev = points[(i - 1) % n]
        step = 1
        while step < n and math.hypot(prev[0] - p[0], prev[1] - p[1]) < 1e-9:
            step += 1
            prev = points[(i - step) % n]
        nxt = points[(i + 1) % n]
        step2 = 1
        while step2 < n and math.hypot(nxt[0] - p[0], nxt[1] - p[1]) < 1e-9:
            step2 += 1
            nxt = points[(i + step2) % n]
        v1 = (p[0] - prev[0], p[1] - prev[1])
        v2 = (nxt[0] - p[0], nxt[1] - p[1])
        out[i] = math.degrees(_angle_between(v1, v2))
    return out


def _map_s_to_orig(cum: Sequence[float], perim: float, s: float) -> int:
    s = s % perim if perim > 0 else 0.0
    idx = bisect.bisect_right(cum, s) - 1
    if idx < 0:
        idx = 0
    if idx >= len(cum) - 1:
        # closer to closing vertex
        return len(cum) - 1 if (s - cum[-1]) < (perim - s) else 0
    return idx if (s - cum[idx]) <= (cum[idx + 1] - s) else idx + 1


def _run_total_turn(res: Sequence[Point], start: int, end: int, run_len: int, n: int, k: int) -> float:
    # tangent just before run and just after run
    i0 = start - 1
    i1 = end + 1
    v_before = _chord_dir(res, i0 - k, i0)
    v_after = _chord_dir(res, i1, i1 + k)
    return math.degrees(_angle_between(v_before, v_after))


def detect_region_corners(
    region: Region,
    sharp_angle: float = 55.0,
    rounded_angle: float = 22.0,
    uncertain_angle: float = 12.0,
) -> list[dict[str, Any]]:
    """Detect geometric corners of one region using curvature and tangent discontinuity."""
    corners: list[dict[str, Any]] = []
    for sp_idx, sp in enumerate(region.subpaths):
        pts = polyline_to_ring(flatten_subpath(sp, 0.25))
        ring = _analyze_ring(sp_idx, pts)
        if ring is None:
            continue
        n = len(ring.resampled)
        n_orig = len(pts)
        orig_angles = _orig_vertex_angles(pts)
        curv = ring.curvature
        median_curv = float(np.median(curv))
        threshold = max(median_curv * 1.5, 0.004)
        active = curv >= threshold
        runs: list[tuple[int, int]] = []
        if active.any():
            if active.all():
                runs = [(0, n - 1)]
            else:
                start_inactive = int(np.where(~active)[0][0])
                rotated = np.roll(active, -start_inactive)
                i = 0
                while i < n:
                    if rotated[i]:
                        j = i
                        while j + 1 < n and rotated[j + 1]:
                            j += 1
                        runs.append(((i + start_inactive) % n, (j + start_inactive) % n))
                        i = j + 1
                    else:
                        i += 1

        w_curv = max(2.0, min(7.0, ring.perimeter / 80.0))
        k_turn = max(1, min(n // 8, int(round(w_curv / ring.ds))))
        ring_corners: list[dict[str, Any]] = []

        for run_start, run_end in runs:
            if run_start <= run_end:
                idxs = list(range(run_start, run_end + 1))
            else:
                idxs = list(range(run_start, n)) + list(range(0, run_end + 1))
            run_len = len(idxs)
            if run_len >= max(4, int(n * 0.72)):
                # Active almost everywhere: smooth high-curvature closed loop (e.g., circle)
                continue
            peak_i = max(idxs, key=lambda i: (curv[i], ring.jump[i]))
            peak_curv = float(curv[peak_i])
            peak_s = peak_i * ring.ds

            # Identify an original polygon vertex if the peak sits on a real corner.
            near_orig = _map_s_to_orig(ring.cum, ring.perimeter, peak_s)
            best_orig = None
            best_angle = 0.0
            for delta in (-1, 0, 1):
                jo = (near_orig + delta) % n_orig
                if orig_angles[jo] > best_angle:
                    s_orig = ring.cum[jo]
                    darc = abs(s_orig - peak_s)
                    darc = min(darc, ring.perimeter - darc)
                    if darc <= max(3.0, 2.0 * w_curv):
                        best_angle = orig_angles[jo]
                        best_orig = jo
            is_sharp_vertex = best_orig is not None and best_angle >= sharp_angle

            jump_deg = float(best_angle) if is_sharp_vertex else float(ring.jump[peak_i])
            total_turn = _run_total_turn(ring.resampled, run_start, run_end, run_len, n, k_turn)
            turn_measure = max(float(ring.turn_big[peak_i]), total_turn)
            if is_sharp_vertex:
                turn_measure = max(turn_measure, float(best_angle))

            if is_sharp_vertex or jump_deg >= sharp_angle:
                ctype = "sharp"
            elif turn_measure >= rounded_angle:
                ctype = "rounded"
            elif turn_measure >= uncertain_angle or jump_deg >= uncertain_angle:
                ctype = "uncertain"
            else:
                continue

            if ctype == "sharp":
                orig_idx = best_orig if best_orig is not None else near_orig
                pos = pts[orig_idx]
                s_start = ring.cum[orig_idx]
                s_end = s_start
                arc_len = 0.0
            else:
                orig_idx = near_orig
                pos = ring.resampled[peak_i]
                s_start = ((run_start - 0.5) * ring.ds) % ring.perimeter
                s_end = ((run_end + 0.5) * ring.ds) % ring.perimeter
                arc_len = run_len * ring.ds
            arc_start_idx = _map_s_to_orig(ring.cum, ring.perimeter, s_start)
            arc_end_idx = _map_s_to_orig(ring.cum, ring.perimeter, s_end)

            if ctype == "sharp":
                radius = 0.0
            else:
                outside_curv = max(
                    float(curv[(run_start - 3) % n]),
                    float(curv[(run_end + 3) % n]),
                    median_curv,
                )
                if peak_curv < 3.2 * outside_curv and jump_deg < sharp_angle:
                    continue
                radius_est = 1.0 / max(peak_curv, 1e-6)
                # Reject smooth varying-curvature shapes (e.g., ellipses): at roughly
                # two radii away from a true corner the curvature drops toward zero.
                probe = int(round(max(4.0, 2.0 * radius_est) / ring.ds))
                curv_a = float(curv[(peak_i - probe) % n])
                curv_b = float(curv[(peak_i + probe) % n])
                if min(curv_a, curv_b) > 0.18 * peak_curv and jump_deg < sharp_angle:
                    continue
                radius = radius_est
                radius = max(0.1, min(radius, ring.perimeter / 2.0))

            ring_corners.append(
                {
                    "id": f"{region.id}:{sp_idx}:0",
                    "region_id": region.id,
                    "subpath_index": sp_idx,
                    "ordinal": 0,
                    "x": round(float(pos[0]), 2),
                    "y": round(float(pos[1]), 2),
                    "type": ctype,
                    "turn_deg": round(float(turn_measure), 1),
                    "jump_deg": round(float(jump_deg), 1),
                    "curvature": round(float(peak_curv), 4),
                    "radius": round(float(radius), 2),
                    "arc_length": round(float(arc_len), 2),
                    "arc_pos": round(float((peak_s % ring.perimeter) / ring.perimeter), 4),
                    "orig_index": int(orig_idx),
                    "arc_start_index": int(arc_start_idx),
                    "arc_end_index": int(arc_end_idx),
                    "arc_start_s": round(float(s_start), 3),
                    "arc_end_s": round(float(s_end), 3),
                    "arc_len": round(float(arc_len), 3),
                }
            )

        # Guarantee all true sharp polygon vertices are reported even if curvature
        # thresholding missed (very small corners).
        for jo in range(n_orig):
            if orig_angles[jo] < sharp_angle:
                continue
            s_orig = ring.cum[jo]
            pos = pts[jo]
            covered = False
            for c in ring_corners:
                d = math.hypot(c["x"] - pos[0], c["y"] - pos[1])
                if d <= max(2.0, 2.0 * ring.ds):
                    covered = True
                    break
            if covered:
                continue
            ring_corners.append(
                {
                    "id": f"{region.id}:{sp_idx}:0",
                    "region_id": region.id,
                    "subpath_index": sp_idx,
                    "ordinal": 0,
                    "x": round(float(pos[0]), 2),
                    "y": round(float(pos[1]), 2),
                    "type": "sharp",
                    "turn_deg": round(float(orig_angles[jo]), 1),
                    "jump_deg": round(float(orig_angles[jo]), 1),
                    "curvature": 0.0,
                    "radius": 0.0,
                    "arc_length": 0.0,
                    "arc_pos": round(float(s_orig / ring.perimeter), 4),
                    "orig_index": int(jo),
                    "arc_start_index": int(jo),
                    "arc_end_index": int(jo),
                    "arc_start_s": round(float(s_orig), 3),
                    "arc_end_s": round(float(s_orig), 3),
                    "arc_len": 0.0,
                }
            )

        ring_corners.sort(key=lambda c: c["arc_pos"])
        for c in ring_corners:
            corners.append(c)

    corners.sort(key=lambda c: (c["subpath_index"], c["arc_pos"]))
    for i, c in enumerate(corners):
        c["id"] = f"{c['region_id']}:{c['subpath_index']}:{i}"
        c["ordinal"] = i
    return corners


def analyze_corners(
    doc: VectorDocument,
    sharp_angle: float = 55.0,
    rounded_angle: float = 22.0,
    uncertain_angle: float = 12.0,
    region_ids: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Analyze all (or selected) regions and return corners and summary counts."""
    wanted = set(region_ids) if region_ids else None
    by_region: dict[str, list[dict[str, Any]]] = {}
    occurrences: list[dict[str, Any]] = []
    counts = {"sharp": 0, "rounded": 0, "uncertain": 0}
    for r in doc.regions:
        if wanted is not None and r.id not in wanted:
            continue
        if r.geometry.is_empty:
            continue
        cs = detect_region_corners(r, sharp_angle, rounded_angle, uncertain_angle)
        if cs:
            by_region[r.id] = cs
            occurrences.extend(cs)
            for c in cs:
                counts[c["type"]] = counts.get(c["type"], 0) + 1
    return {
        "corners": occurrences,
        "by_region": by_region,
        "summary": {
            "total": len(occurrences),
            "sharp": counts["sharp"],
            "rounded": counts["rounded"],
            "uncertain": counts["uncertain"],
            "smooth": 0,
        },
        "params": {
            "sharp_angle": sharp_angle,
            "rounded_angle": rounded_angle,
            "uncertain_angle": uncertain_angle,
        },
    }


# ---------------------------------------------------------------------------
# Ring editing: sharpen rounded corners / round sharp corners
# ---------------------------------------------------------------------------

def _arc_corner_points(points: list[Point], arcs: list[dict[str, Any]]) -> list[Point]:
    """Replace arc ranges (rounded corners) with virtual sharp apex intersections."""
    n = len(points)
    if n < 3 or not arcs:
        return points
    arc_ranges: list[tuple[int, int, int, float]] = []
    for c in arcs:
        start = int(c["arc_start_index"]) % n
        end = int(c["arc_end_index"]) % n
        orig_idx = int(c["orig_index"]) % n
        arc_len_idx = n - ((end - start) % n) if start != end else 1
        # Guard against arcs that wrap the entire ring
        if arc_len_idx >= n - 2:
            continue
        arc_ranges.append((start, end, orig_idx, float(c.get("arc_len", 1.0))))
    if not arc_ranges:
        return points

    # Rotate ring so no arc wraps around index 0
    offset = 0
    for start, end, _, _ in arc_ranges:
        if start > end:
            offset = (end + 1) % n
            break
    rot = points[offset:] + points[:offset]
    shifted: list[tuple[int, int, int, float]] = []
    for start, end, orig_idx, arc_len in arc_ranges:
        s2 = (start - offset) % n
        e2 = (end - offset) % n
        o2 = (orig_idx - offset) % n
        shifted.append((s2, e2, o2, arc_len))
    shifted.sort(key=lambda t: t[0])
    # drop overlapping arcs
    cleaned: list[tuple[int, int, int, float]] = []
    last_end = -1
    for s2, e2, o2, arc_len in shifted:
        if s2 <= last_end:
            continue
        cleaned.append((s2, e2, o2, arc_len))
        last_end = max(s2, e2)
    if not cleaned:
        return points

    def _line_intersection(a1: Point, a2: Point, b1: Point, b2: Point) -> Point | None:
        dax, day = a2[0] - a1[0], a2[1] - a1[1]
        dbx, dby = b2[0] - b1[0], b2[1] - b1[1]
        den = dax * dby - day * dbx
        if abs(den) < 1e-9:
            return None
        t = ((b1[0] - a1[0]) * dby - (b1[1] - a1[1]) * dbx) / den
        return (a1[0] + dax * t, a1[1] + day * t)

    remove: set[int] = set()
    insert_after: dict[int, Point] = {}
    n_orig = n
    arc_interiors: dict[int, list[int]] = {}
    for s2, e2, orig_idx, arc_len in cleaned:
        interior: list[int] = []
        j = (s2 + 1) % n_orig
        guard = 0
        while j != e2 and guard < n_orig:
            interior.append(j)
            j = (j + 1) % n_orig
            guard += 1
        arc_interiors[s2] = interior
        for k in interior:
            remove.add(k)

    rot_perimeter = sum(math.hypot(rot[(i + 1) % n][0] - rot[i][0], rot[(i + 1) % n][1] - rot[i][1]) for i in range(n))
    for s2, e2, orig_idx, arc_len in cleaned:
        interior = arc_interiors[s2]

        def collect(side: int, arc_len_local: float) -> list[Point]:
            pts_out: list[Point] = []
            if side < 0:
                j = s2 % n_orig
                budget = max(20.0, min(rot_perimeter * 0.45, 8.0 * max(arc_len_local, 1.0) + 40.0))
                dist = 0.0
                prev = rot[j]
                pts_out.append(prev)
                for _ in range(min(n_orig, 60)):
                    j = (j - 1) % n_orig
                    if j in remove or j == s2:
                        break
                    p = rot[j]
                    dist += math.hypot(p[0] - prev[0], p[1] - prev[1])
                    if dist > budget:
                        break
                    pts_out.append(p)
                    prev = p
            else:
                j = e2 % n_orig
                budget = max(20.0, min(rot_perimeter * 0.45, 8.0 * max(arc_len_local, 1.0) + 40.0))
                dist = 0.0
                prev = rot[j]
                pts_out.append(prev)
                for _ in range(min(n_orig, 60)):
                    j = (j + 1) % n_orig
                    if j in remove or j == e2:
                        break
                    p = rot[j]
                    dist += math.hypot(p[0] - prev[0], p[1] - prev[1])
                    if dist > budget:
                        break
                    pts_out.append(p)
                    prev = p
            return pts_out

        def fit_line(ppts: list[Point]) -> tuple[Point, Point] | None:
            if len(ppts) < 2:
                return None
            cx = sum(p[0] for p in ppts) / len(ppts)
            cy = sum(p[1] for p in ppts) / len(ppts)
            sxx = sum((p[0] - cx) ** 2 for p in ppts)
            syy = sum((p[1] - cy) ** 2 for p in ppts)
            sxy = sum((p[0] - cx) * (p[1] - cy) for p in ppts)
            theta = 0.5 * math.atan2(2 * sxy, sxx - syy)
            dx, dy = math.cos(theta), math.sin(theta)
            return ((cx, cy), (cx + dx, cy + dy))

        before_pts = collect(-1, arc_len)
        after_pts = collect(1, arc_len)
        apex: Point | None = None
        line_a = fit_line(before_pts)
        line_b = fit_line(after_pts)
        if line_a is not None and line_b is not None:
            try:
                apex = _line_intersection(line_a[0], line_a[1], line_b[0], line_b[1])
            except Exception:
                apex = None
        arc_mid = rot[orig_idx]
        if apex is not None:
            max_dist = max(8.0, 4.0 * arc_len + 6.0, 4.0 * math.sqrt(max(1.0, arc_len * arc_len)))
            if math.hypot(apex[0] - arc_mid[0], apex[1] - arc_mid[1]) > max_dist:
                apex = None
        if apex is None:
            if len(before_pts) >= 2 and len(after_pts) >= 2:
                v1 = (before_pts[0][0] - before_pts[-1][0], before_pts[0][1] - before_pts[-1][1])
                v2 = (after_pts[-1][0] - after_pts[0][0], after_pts[-1][1] - after_pts[0][1])
                l1, l2 = math.hypot(*v1), math.hypot(*v2)
                if l1 > 1e-9 and l2 > 1e-9:
                    a1 = before_pts[0]
                    a2 = (a1[0] + v1[0] / l1, a1[1] + v1[1] / l1)
                    b1 = after_pts[0]
                    b2 = (b1[0] + v2[0] / l2, b1[1] + v2[1] / l2)
                    try:
                        apex = _line_intersection(a1, a2, b1, b2)
                    except Exception:
                        apex = None
            if apex is None:
                apex = (arc_mid[0], arc_mid[1])
        insert_after[s2] = apex

    new_pts: list[Point] = []
    for i in range(n):
        if i in remove:
            continue
        new_pts.append(rot[i])
        if i in insert_after:
            new_pts.append(insert_after[i])
    out = polyline_to_ring(new_pts)
    if len(out) < 3:
        return points
    try:
        poly = Polygon(out)
        if not poly.is_valid or abs(poly.area) < 1e-6:
            return points
    except Exception:
        return points
    return out


def _normalize_ring_edit_indices(arcs: list[dict[str, Any]], points: list[Point]) -> list[Point]:
    # `_arc_corner_points` uses dicts with arc ranges; keep wrapper for clarity
    return _arc_corner_points(points, arcs)


def _compute_round_arc(
    vertex: Point,
    u_in: Point,
    u_out: Point,
    radius: float,
) -> dict[str, Any] | None:
    cross = u_in[0] * u_out[1] - u_in[1] * u_out[0]
    dot = max(-1.0, min(1.0, u_in[0] * u_out[0] + u_in[1] * u_out[1]))
    phi = math.atan2(cross, dot)  # signed turn angle
    abs_phi = abs(phi)
    if abs_phi < math.radians(4.0) or abs_phi > math.radians(178.0):
        return None
    theta = math.pi - abs_phi
    if theta < math.radians(2.0):
        return None
    tan_half = math.tan(abs_phi / 2.0)
    if tan_half < 1e-6:
        return None
    t = radius / tan_half
    # Cap tangent distance so adjacent fillets cannot overlap
    max_t = max(0.01, radius * 8.0) if radius > 0 else 0.0
    t = min(t, max_t)
    effective_radius = t * tan_half
    if effective_radius <= 1e-4:
        return None
    sin_half_theta = math.sin(theta / 2.0)
    if sin_half_theta < 1e-6:
        return None
    bis = (u_out[0] - u_in[0], u_out[1] - u_in[1])
    bl = math.hypot(bis[0], bis[1])
    if bl < 1e-9:
        return None
    bis = (bis[0] / bl, bis[1] / bl)
    center = (
        vertex[0] + bis[0] * (effective_radius / sin_half_theta),
        vertex[1] + bis[1] * (effective_radius / sin_half_theta),
    )
    t1 = (vertex[0] - u_in[0] * t, vertex[1] - u_in[1] * t)
    t2 = (vertex[0] + u_out[0] * t, vertex[1] + u_out[1] * t)
    a1 = math.atan2(t1[1] - center[1], t1[0] - center[0])
    a2 = math.atan2(t2[1] - center[1], t2[0] - center[0])
    delta = a2 - a1
    while delta > math.pi:
        delta -= 2 * math.pi
    while delta < -math.pi:
        delta += 2 * math.pi
    if phi > 0 and delta < 0:
        delta += 2 * math.pi
    elif phi < 0 and delta > 0:
        delta -= 2 * math.pi
    # sanity: delta magnitude should match turn angle
    if abs(abs(delta) - abs_phi) > math.radians(15.0):
        sign = 1.0 if phi >= 0 else -1.0
        delta = sign * abs_phi
    steps = max(2, min(20, int(math.ceil(abs(math.degrees(delta)) / 12.0))))
    arc_pts: list[Point] = [t1]
    for i in range(1, steps):
        ang = a1 + delta * (i / steps)
        arc_pts.append((center[0] + effective_radius * math.cos(ang), center[1] + effective_radius * math.sin(ang)))
    arc_pts.append(t2)
    return {
        "t": t,
        "radius": effective_radius,
        "t1": t1,
        "t2": t2,
        "arc_points": arc_pts,
        "vertex": vertex,
        "phi": phi,
    }


def _round_ring(
    points: list[Point],
    specs: list[dict[str, Any]],
    barriers: Sequence[int],
    radius_default: float,
) -> list[Point]:
    """Round the given corner vertices of a ring with circular fillets."""
    n = len(points)
    if n < 3 or not specs:
        return points
    # dedupe vertex indices
    spec_by_idx: dict[int, float] = {}
    for s in specs:
        idx = int(s["orig_index"]) % n
        r = float(s.get("radius", radius_default) or radius_default)
        spec_by_idx[idx] = max(0.05, r)
    if not spec_by_idx:
        return points

    cum, perim = _ring_cum(points)
    if perim <= 1e-6:
        return points
    barrier_set_vals = {int(b) % n for b in barriers}
    # Also treat any sharp turn already present on the ring as a barrier
    for i in range(n):
        p_prev = points[(i - 1) % n]
        p = points[i]
        p_next = points[(i + 1) % n]
        v1 = (p[0] - p_prev[0], p[1] - p_prev[1])
        v2 = (p_next[0] - p[0], p_next[1] - p[1])
        l1, l2 = math.hypot(*v1), math.hypot(*v2)
        if l1 < 1e-9 or l2 < 1e-9:
            continue
        ang = math.degrees(math.acos(max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (l1 * l2)))))
        if ang >= 30.0:
            barrier_set_vals.add(i)
    barrier_set = sorted(barrier_set_vals)
    # helper distance along ring between two indices (forward)
    def forward_dist(i: int, j: int) -> float:
        i %= n
        j %= n
        if j >= i:
            if j == n:
                return perim
            return cum[j] - cum[i]
        return perim - (cum[i] - cum[j])

    def prev_index(idx: int) -> int:
        p = points[(idx - 1) % n]
        v = points[idx]
        if math.hypot(v[0] - p[0], v[1] - p[1]) < 1e-7:
            for step in range(2, n):
                p = points[(idx - step) % n]
                if math.hypot(v[0] - p[0], v[1] - p[1]) >= 1e-7:
                    return (idx - step) % n
        return (idx - 1) % n

    def next_index(idx: int) -> int:
        p = points[(idx + 1) % n]
        v = points[idx]
        if math.hypot(v[0] - p[0], v[1] - p[1]) < 1e-7:
            for step in range(2, n):
                p = points[(idx + step) % n]
                if math.hypot(v[0] - p[0], v[1] - p[1]) >= 1e-7:
                    return (idx + step) % n
        return (idx + 1) % n

    # Find nearest barrier distances for each selected corner
    corners = sorted(spec_by_idx.keys())
    computed: dict[int, dict[str, Any]] = {}
    for idx in corners:
        radius = spec_by_idx[idx]
        v = points[idx]
        pi, ni = prev_index(idx), next_index(idx)
        p_prev, p_next = points[pi], points[ni]
        u_in_raw = (v[0] - p_prev[0], v[1] - p_prev[1])
        u_out_raw = (p_next[0] - v[0], p_next[1] - v[1])
        l_in = math.hypot(*u_in_raw)
        l_out = math.hypot(*u_out_raw)
        if l_in < 1e-9 or l_out < 1e-9:
            continue
        u_in = (u_in_raw[0] / l_in, u_in_raw[1] / l_in)
        u_out = (u_out_raw[0] / l_out, u_out_raw[1] / l_out)
        # distance to nearest barrier in each direction
        dists_prev = [forward_dist(b, idx) for b in barrier_set if b != idx and forward_dist(b, idx) > 1e-6]
        dists_next = [forward_dist(idx, b) for b in barrier_set if b != idx and forward_dist(idx, b) > 1e-6]
        edge_prev = min(dists_prev) if dists_prev else perim
        edge_next = min(dists_next) if dists_next else perim
        # Don't trim beyond the immediate available straight run before another detected corner
        # Immediate ring segment lengths (avoid overshooting when corners aren't marked barriers)
        arc_len = _compute_round_arc(v, u_in, u_out, radius)
        if arc_len is None:
            continue
        cross = u_in[0] * u_out[1] - u_in[1] * u_out[0]
        dot = max(-1.0, min(1.0, u_in[0] * u_out[0] + u_in[1] * u_out[1]))
        phi = math.atan2(cross, dot)
        abs_phi = abs(phi)
        tan_half = math.tan(abs_phi / 2.0)
        t_want = arc_len["t"]
        t_cap = 0.45 * min(edge_prev, edge_next)
        if t_want > t_cap:
            effective_r = max(0.01, t_cap * tan_half)
            arc_len = _compute_round_arc(v, u_in, u_out, effective_r)
            if arc_len is None:
                continue
        arc_len["idx"] = idx
        computed[idx] = arc_len

    if not computed:
        return points
    sel = sorted(computed.keys())
    # Rotate so first selected vertex is index 0
    offset = sel[0]
    rot = points[offset:] + points[:offset]
    cum_rot, _ = _ring_cum(rot)
    sel_rot = sorted((idx - offset) % n for idx in sel)
    # map computed by rotated index
    comp_rot = {(idx - offset) % n: computed[idx] for idx in sel}
    # bounds for each selected corner after rotation
    k_count = len(sel_rot)
    # For cumulative distances in rotated ring, index j in [0, n] maps to
    # distance along ring from rot[0].
    def rot_dist(i: int, j: int) -> float:
        # forward distance from rotated index i (0<=i<n) to j (i <= j <= i+n)
        if j <= n:
            return cum_rot[j] - cum_rot[i] if j < n else perim - cum_rot[i]
        return (perim - cum_rot[i]) + cum_rot[j - n]

    new_pts: list[Point] = []
    for k in range(k_count):
        idx = sel_rot[k]
        nxt = sel_rot[k + 1] if k + 1 < k_count else sel_rot[0] + n
        if k + 1 == k_count:
            # next corner is at rotated index sel_rot[0] + n
            pass
        arc = comp_rot[idx]
        t_k = arc["t"]
        new_pts.extend(arc["arc_points"])
        # Next corner's arc (for t_next)
        nxt_mod = nxt % n
        arc_next = comp_rot.get(nxt_mod)
        t_next = arc_next["t"] if arc_next is not None else 0.0
        seg_len = rot_dist(idx, nxt)
        # Add original points strictly between tangent cutbacks
        j = idx + 1
        while j < nxt:
            d_from_k = rot_dist(idx, j)
            d_to_next = seg_len - d_from_k
            if d_from_k > t_k + 1e-6 and d_to_next > t_next + 1e-6:
                p = rot[j % n]
                if not new_pts or math.hypot(p[0] - new_pts[-1][0], p[1] - new_pts[-1][1]) > 1e-7:
                    new_pts.append(p)
            j += 1
    out = polyline_to_ring(new_pts)
    if len(out) < 3:
        return points
    try:
        poly = Polygon(out)
        if not poly.is_valid or abs(poly.area) < 1e-6:
            return points
    except Exception:
        return points
    return out


def _refit_region_subpath(region: Region, subpath_index: int, points: list[Point], tol: float = 0.6) -> Region:
    new_sp = fit_ring_subpath(points, tol=tol)
    subpaths = list(region.subpaths)
    # Preserve subpath count/indices (some degenerate subpaths may not be in rings)
    while len(subpaths) <= subpath_index:
        subpaths.append(tuple())
    subpaths[subpath_index] = new_sp
    return region.replace(subpaths=tuple(subpaths), primitive=None)


def _apply_corner_actions(
    doc: VectorDocument,
    action: str,
    region_ids: Sequence[str] | None,
    corner_ids: Sequence[str] | None,
    radius: float,
    params: dict[str, float],
) -> dict[str, Any]:
    analysis = analyze_corners(
        doc,
        sharp_angle=params.get("sharp_angle", 55.0),
        rounded_angle=params.get("rounded_angle", 22.0),
        uncertain_angle=params.get("uncertain_angle", 12.0),
        region_ids=region_ids,
    )
    all_corners = analysis["corners"]
    if corner_ids:
        wanted = set(corner_ids)
        selected = [c for c in all_corners if c["id"] in wanted]
    else:
        selected = all_corners
    if region_ids and not corner_ids:
        wanted_r = set(region_ids)
        selected = [c for c in selected if c["region_id"] in wanted_r]
    if not selected:
        return {"changed_regions": 0, "changed_corners": 0, "message": "No corners matched."}

    by_region: dict[str, list[dict[str, Any]]] = {}
    for c in selected:
        by_region.setdefault(c["region_id"], []).append(c)
    # All detected corners per region (for barrier cap during rounding)
    all_by_region = analysis["by_region"]

    updated_regions: list[Region] = []
    changed_regions = 0
    changed_corners = 0
    for region in doc.regions:
        cs = by_region.get(region.id)
        if not cs:
            updated_regions.append(region)
            continue
        # Group selected corners by subpath/ring
        by_sp: dict[int, list[dict[str, Any]]] = {}
        for c in cs:
            by_sp.setdefault(int(c["subpath_index"]), []).append(c)
        new_region = region
        region_changed = False
        for sp_idx, ring_corners in by_sp.items():
            if sp_idx >= len(region.subpaths):
                continue
            pts = polyline_to_ring(flatten_subpath(region.subpaths[sp_idx], 0.25))
            ring = _analyze_ring(sp_idx, pts)
            if ring is None:
                continue
            ring_pts = ring.points
            all_ring_corners = [c for c in all_by_region.get(region.id, []) if c["subpath_index"] == sp_idx]
            barriers = sorted({int(c["orig_index"]) % len(ring_pts) for c in all_ring_corners})

            if action == "sharp":
                # Target rounded and uncertain corners
                arcs = [c for c in ring_corners if c["type"] in ("rounded", "uncertain")]
                if not arcs:
                    continue
                new_pts = _arc_corner_points(ring_pts, arcs)
                if len(new_pts) == len(ring_pts) and all(
                    abs(a[0] - b[0]) < 1e-6 and abs(a[1] - b[1]) < 1e-6 for a, b in zip(new_pts, ring_pts)
                ):
                    continue
                new_region = _refit_region_subpath(new_region, sp_idx, new_pts)
                changed_corners += len(arcs)
                region_changed = True
            elif action == "round":
                # Round sharp/uncertain corners; re-round existing rounded corners to the
                # requested radius if they were explicitly targeted.
                explicitly_targeted = {c["id"] for c in ring_corners}
                if corner_ids:
                    target_sharp = [c for c in ring_corners]
                else:
                    target_sharp = [c for c in ring_corners if c["type"] in ("sharp", "uncertain", "rounded")]
                to_sharpen_existing = []
                to_round = []
                for c in target_sharp:
                    if c["type"] in ("sharp", "uncertain"):
                        to_round.append(c)
                    elif c["type"] == "rounded" and (corner_ids or radius > 0):
                        # Rebuild existing rounded corner with requested radius
                        to_sharpen_existing.append(c)
                        to_round.append(c)
                work_pts = ring_pts
                if to_sharpen_existing:
                    work_pts = _arc_corner_points(work_pts, to_sharpen_existing)
                    # Re-detect corners on the modified ring to locate vertices accurately
                    tmp_region = new_region.replace(
                        subpaths=tuple(
                            fit_ring_subpath(work_pts) if i == sp_idx else sp for i, sp in enumerate(new_region.subpaths)
                        ),
                        primitive=None,
                    )
                    fresh = detect_region_corners(tmp_region, params.get("sharp_angle", 55.0), params.get("rounded_angle", 22.0), params.get("uncertain_angle", 12.0))
                    # Fast path: use nearest original vertex from prior detection mapped by geometry
                    to_round = _remap_corners_after_sharpen(to_round, to_sharpen_existing, work_pts)
                    barriers = sorted({int(c["orig_index"]) % len(work_pts) for c in to_round})
                    ring_pts = work_pts
                radius_effective = max(0.1, float(radius))
                specs = []
                for c in to_round:
                    if "orig_index" in c:
                        specs.append({"orig_index": int(c["orig_index"]), "radius": radius_effective})
                if not specs:
                    continue
                new_pts = _round_ring(ring_pts, specs, barriers or [s["orig_index"] for s in specs], radius_effective)
                if len(new_pts) == len(ring_pts) and all(
                    abs(a[0] - b[0]) < 1e-6 and abs(a[1] - b[1]) < 1e-6 for a, b in zip(new_pts, ring_pts)
                ):
                    continue
                new_region = _refit_region_subpath(new_region, sp_idx, new_pts)
                changed_corners += len(specs)
                region_changed = True
        if region_changed:
            changed_regions += 1
        updated_regions.append(new_region)

    if changed_regions == 0:
        return {"changed_regions": 0, "changed_corners": 0, "message": "No corner geometry changed."}
    doc.commit(regions=updated_regions)
    return {"changed_regions": changed_regions, "changed_corners": changed_corners}


def _remap_corners_after_sharpen(
    to_round: list[dict[str, Any]],
    sharpened: list[dict[str, Any]],
    new_pts: list[Point],
) -> list[dict[str, Any]]:
    """Map rounded corners being rebuilt onto the sharpened ring vertices.

    After replacing each arc with its virtual apex, the target sharp corner is the
    nearest point of the new ring to the old corner's peak position.
    """
    out: list[dict[str, Any]] = []
    n = len(new_pts)
    # For each sharpened corner we replaced an arc around its peak; find nearest vertex
    for c in to_round:
        best_i = 0
        best_d = float("inf")
        for i in range(n):
            p = new_pts[i]
            d = (p[0] - c["x"]) ** 2 + (p[1] - c["y"]) ** 2
            if d < best_d:
                best_d = d
                best_i = i
        nc = dict(c)
        nc["orig_index"] = best_i
        out.append(nc)
    return out


def set_corner_style(
    doc: VectorDocument,
    action: str,
    radius: float = 8.0,
    region_ids: Sequence[str] | None = None,
    corner_ids: Sequence[str] | None = None,
    sharp_angle: float = 55.0,
    rounded_angle: float = 22.0,
    uncertain_angle: float = 12.0,
) -> dict[str, Any]:
    """Make selected/all corners sharp or round with real geometry changes."""
    if action not in ("sharp", "round"):
        raise ValueError("action must be 'sharp' or 'round'")
    if radius <= 0 and action == "round":
        raise ValueError("radius must be positive")
    return _apply_corner_actions(
        doc,
        action,
        region_ids,
        corner_ids,
        radius,
        {
            "sharp_angle": sharp_angle,
            "rounded_angle": rounded_angle,
            "uncertain_angle": uncertain_angle,
        },
    )


def set_single_corner(
    doc: VectorDocument,
    corner_id: str,
    corner_type: str,
    radius: float = 8.0,
    sharp_angle: float = 55.0,
    rounded_angle: float = 22.0,
    uncertain_angle: float = 12.0,
) -> dict[str, Any]:
    if corner_type not in ("sharp", "round"):
        raise ValueError("corner_type must be 'sharp' or 'round'")
    action = "sharp" if corner_type == "sharp" else "round"
    result = _apply_corner_actions(
        doc,
        action,
        None,
        [corner_id],
        radius,
        {
            "sharp_angle": sharp_angle,
            "rounded_angle": rounded_angle,
            "uncertain_angle": uncertain_angle,
        },
    )
    if result.get("changed_corners", 0) == 0:
        raise ValueError("Corner not found or could not be changed.")
    return result

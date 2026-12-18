"""Primitive fitting (circles, ellipses, rectangles) for selected vector regions."""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np
from shapely.geometry import LineString, MultiPolygon, Polygon
from shapely.ops import unary_union

from editor.curves import polyline_to_ring
from editor.document import Region, VectorDocument, clean_geometry, geometry_to_subpaths, polygon_list
from editor.svgpath import flatten_subpath, points_to_subpath


def _ring_points(region: Region, tol: float = 0.25) -> list[list[tuple[float, float]]]:
    rings: list[list[tuple[float, float]]] = []
    for sp in region.subpaths:
        pts = polyline_to_ring(flatten_subpath(sp, tol))
        if len(pts) >= 3:
            rings.append(pts)
    return rings


def _outer_ring(region: Region) -> list[tuple[float, float]] | None:
    # Largest area ring (sufficient for primitive fitting; regions with holes are skipped by caller)
    rings = _ring_points(region)
    if not rings:
        return None
    best = max(rings, key=lambda r: abs(_signed_area(r)))
    return best


def _signed_area(ring: Sequence[tuple[float, float]]) -> float:
    s = 0.0
    n = len(ring)
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return s * 0.5


def _corner_indices(ring: Sequence[tuple[float, float]], angle_deg: float = 35.0) -> list[int]:
    n = len(ring)
    out: list[int] = []
    for i in range(n):
        p0 = ring[(i - 1) % n]
        p1 = ring[i]
        p2 = ring[(i + 1) % n]
        v1 = (p0[0] - p1[0], p0[1] - p1[1])
        v2 = (p2[0] - p1[0], p2[1] - p1[1])
        l1 = math.hypot(*v1)
        l2 = math.hypot(*v2)
        if l1 < 1e-9 or l2 < 1e-9:
            continue
        c = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (l1 * l2)))
        ang = math.degrees(math.acos(c))
        if ang >= angle_deg:
            out.append(i)
    return out


def fit_circle_points(points: Sequence[tuple[float, float]]) -> dict[str, float] | None:
    pts = np.asarray(points, dtype=np.float64)
    if len(pts) < 6:
        return None
    # Kasa least-squares circle fit, normalized around centroid for conditioning.
    mean = pts.mean(axis=0)
    span = max(float(np.ptp(pts[:, 0])), float(np.ptp(pts[:, 1])), 1e-6)
    p = (pts - mean) / span
    x, y = p[:, 0], p[:, 1]
    A = np.column_stack([x, y, np.ones_like(x)])
    b = x * x + y * y
    try:
        sol, *_ = np.linalg.lstsq(A, b, rcond=None)
    except Exception:
        return None
    cx, cy = sol[0] / 2.0, sol[1] / 2.0
    r2 = sol[2] + cx * cx + cy * cy
    if not np.isfinite(r2) or r2 <= 1e-10:
        return None
    r = math.sqrt(float(r2))
    cx = float(cx * span + mean[0])
    cy = float(cy * span + mean[1])
    r = float(r * span)
    return {"cx": cx, "cy": cy, "r": r}


def fit_ellipse_points(points: Sequence[tuple[float, float]]) -> dict[str, float] | None:
    pts = np.asarray(points, dtype=np.float64)
    if len(pts) < 8:
        return None
    mean = pts.mean(axis=0)
    span = max(float(np.ptp(pts[:, 0])), float(np.ptp(pts[:, 1])), 1e-6)
    u = (pts[:, 0] - mean[0]) / span
    v = (pts[:, 1] - mean[1]) / span
    D = np.column_stack([u * u, u * v, v * v, u, v, np.ones_like(u)])
    try:
        _, _, vt = np.linalg.svd(D, full_matrices=False)
        A, B, C, Dc, Ec, F = vt[-1]
    except Exception:
        return None
    if abs(A) + abs(C) < 1e-9:
        return None
    M = np.array([[2 * A, B], [B, 2 * C]], dtype=np.float64)
    rhs = np.array([-Dc, -Ec], dtype=np.float64)
    try:
        u0, v0 = np.linalg.solve(M, rhs)
    except Exception:
        return None
    Fc = A * u0 * u0 + B * u0 * v0 + C * v0 * v0 + Dc * u0 + Ec * v0 + F
    if not np.isfinite(Fc) or abs(Fc) < 1e-14:
        return None
    Q = np.array([[A, B / 2.0], [B / 2.0, C]], dtype=np.float64)
    try:
        evals, evecs = np.linalg.eigh(Q)
    except Exception:
        return None
    axes: list[tuple[float, np.ndarray]] = []
    for i, lam in enumerate(evals):
        if abs(lam) < 1e-14:
            return None
        val = -Fc / lam
        if val <= 0:
            return None
        axes.append((math.sqrt(float(val)) * span, evecs[:, i]))
    major, minor = (axes[0], axes[1]) if axes[0][0] >= axes[1][0] else (axes[1], axes[0])
    rx, vec = major
    ry = minor[0]
    if not (np.isfinite(rx) and np.isfinite(ry)) or rx <= 1e-6 or ry <= 1e-6:
        return None
    cx = float(u0 * span + mean[0])
    cy = float(v0 * span + mean[1])
    angle = math.atan2(float(vec[1]), float(vec[0]))
    return {"cx": cx, "cy": cy, "rx": float(rx), "ry": float(ry), "rotation": angle}


def _ellipse_polygon(cx: float, cy: float, rx: float, ry: float, rotation: float = 0.0, steps: int = 96) -> Polygon:
    ca, sa = math.cos(rotation), math.sin(rotation)
    pts: list[tuple[float, float]] = []
    for i in range(steps):
        t = 2 * math.pi * i / steps
        ex, ey = rx * math.cos(t), ry * math.sin(t)
        pts.append((cx + ex * ca - ey * sa, cy + ex * sa + ey * ca))
    p = Polygon(pts)
    if not p.is_valid:
        p = p.buffer(0)
    return p


def _rotated_rect_polygon(cx: float, cy: float, w: float, h: float, rotation: float) -> Polygon:
    ca, sa = math.cos(rotation), math.sin(rotation)
    hw, hh = w / 2.0, h / 2.0
    corners = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
    pts = [(cx + x * ca - y * sa, cy + x * sa + y * ca) for x, y in corners]
    return Polygon(pts)


def _primitive_subpaths(region: Region, geom: Any) -> tuple[Any, ...]:
    return geometry_to_subpaths(clean_geometry(geom))


def _diff_ratio(original: Any, fitted: Any) -> float:
    try:
        orig_area = max(float(original.area), 1e-9)
        diff = float(original.symmetric_difference(fitted).area)
        return diff / orig_area
    except Exception:
        return 1.0


def fit_region_primitive(
    region: Region,
    tolerance: float = 0.025,
    min_area: float = 4.0,
) -> tuple[dict[str, Any], Any] | None:
    """Attempt to fit circle, ellipse or rectangle to one region's outer contour."""
    if region.hole_count > 0 or len(region.subpaths) != 1:
        return None
    if region.area < min_area:
        return None
    outer = _outer_ring(region)
    if not outer or len(outer) < 4:
        return None

    best: tuple[float, dict[str, Any], Any] | None = None

    # Circle
    circ = fit_circle_points(outer)
    if circ is not None and circ["r"] > 1e-6:
        cg = _ellipse_polygon(circ["cx"], circ["cy"], circ["r"], circ["r"], 0.0)
        ratio = _diff_ratio(region.geometry, cg)
        if ratio <= tolerance:
            prim = {"type": "circle", "cx": round(circ["cx"], 2), "cy": round(circ["cy"], 2), "r": round(circ["r"], 2)}
            best = (ratio, prim, cg)

    # Ellipse
    ell = fit_ellipse_points(outer)
    if ell is not None:
        eg = _ellipse_polygon(ell["cx"], ell["cy"], ell["rx"], ell["ry"], ell["rotation"])
        ratio = _diff_ratio(region.geometry, eg)
        if ratio <= tolerance:
            ratio_axes = ell["rx"] / max(ell["ry"], 1e-9)
            if ratio_axes <= 1.08:
                prim = {
                    "type": "circle",
                    "cx": round(ell["cx"], 2),
                    "cy": round(ell["cy"], 2),
                    "r": round((ell["rx"] + ell["ry"]) / 2.0, 2),
                }
                cand_geom = _ellipse_polygon(ell["cx"], ell["cy"], (ell["rx"] + ell["ry"]) / 2.0, (ell["rx"] + ell["ry"]) / 2.0, 0.0)
                cand_ratio = _diff_ratio(region.geometry, cand_geom)
            else:
                prim = {
                    "type": "ellipse",
                    "cx": round(ell["cx"], 2),
                    "cy": round(ell["cy"], 2),
                    "rx": round(ell["rx"], 2),
                    "ry": round(ell["ry"], 2),
                    "rotation": round(math.degrees(ell["rotation"]), 2),
                }
                cand_geom = eg
                cand_ratio = ratio
            if best is None or cand_ratio < best[0]:
                best = (cand_ratio, prim, cand_geom)

    # Minimum rotated rectangle
    try:
        mrr = region.geometry.minimum_rotated_rectangle
        if mrr.geom_type == "Polygon" and not mrr.is_empty:
            coords = list(mrr.exterior.coords)
            if len(coords) >= 4:
                # take 4 unique corners
                pts = coords[:-1]
                # identify edges and orientation
                p0, p1, p2 = pts[0], pts[1], pts[2]
                e1 = (p1[0] - p0[0], p1[1] - p0[1])
                e2 = (p2[0] - p1[0], p2[1] - p1[1])
                w = math.hypot(*e1)
                h = math.hypot(*e2)
                rot = math.atan2(e1[1], e1[0])
                cx = sum(p[0] for p in pts) / 4.0
                cy = sum(p[1] for p in pts) / 4.0
                ratio = _diff_ratio(region.geometry, mrr)
                if ratio <= tolerance:
                    prim = {
                        "type": "rectangle",
                        "cx": round(cx, 2),
                        "cy": round(cy, 2),
                        "width": round(w, 2),
                        "height": round(h, 2),
                        "rotation": round(math.degrees(rot), 2),
                    }
                    if best is None or ratio < best[0]:
                        best = (ratio, prim, mrr)
    except Exception:
        pass

    if best is None:
        return None
    ratio, prim, geom = best
    return prim, geom


def fit_primitives(
    doc: VectorDocument,
    region_ids: Sequence[str] | None = None,
    tolerance: float = 0.025,
) -> dict[str, Any]:
    ids = set(region_ids) if region_ids else None
    new_regions: list[Region] = []
    fitted: list[dict[str, Any]] = []
    changed = 0
    for r in doc.regions:
        if ids is not None and r.id not in ids:
            new_regions.append(r)
            continue
        result = fit_region_primitive(r, tolerance=tolerance)
        if result is None:
            new_regions.append(r)
            continue
        prim, geom = result
        subpaths = geometry_to_subpaths(clean_geometry(geom))
        nr = r.replace(subpaths=subpaths, primitive=prim)
        new_regions.append(nr)
        fitted.append({"region_id": r.id, "primitive": prim})
        changed += 1
    if changed:
        doc.commit(regions=new_regions)
    return {"changed": changed, "fitted": fitted}


def clear_primitives(doc: VectorDocument, region_ids: Sequence[str] | None = None) -> dict[str, Any]:
    ids = set(region_ids) if region_ids else None
    new_regions: list[Region] = []
    changed = 0
    for r in doc.regions:
        if r.primitive is not None and (ids is None or r.id in ids):
            new_regions.append(r.replace(primitive=None))
            changed += 1
        else:
            new_regions.append(r)
    if changed:
        doc.commit(regions=new_regions)
    return {"changed": changed}

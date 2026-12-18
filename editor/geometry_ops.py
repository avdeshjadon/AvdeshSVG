"""Geometric editing operations: transforms, simplification, symmetry and repetition sync."""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np
from shapely import affinity
from shapely.geometry import Polygon
from shapely.ops import unary_union

from editor.document import Region, VectorDocument, clean_geometry, geometry_to_subpaths, polygon_list
from editor.svgpath import flatten_subpath


def _selected(doc: VectorDocument, region_ids: Sequence[str] | None) -> set[str] | None:
    return set(region_ids) if region_ids else None


def _replace_geometry(doc: VectorDocument, updates: dict[str, Any], clear_primitive: bool = True) -> dict[str, Any]:
    new_regions: list[Region] = []
    changed = 0
    for r in doc.regions:
        if r.id in updates:
            g = clean_geometry(updates[r.id])
            if g.is_empty:
                changed += 1
                continue
            if r.primitive is not None and not clear_primitive:
                new_regions.append(r)
                continue
            new_regions.append(r.replace(geometry=g))
            changed += 1
        else:
            new_regions.append(r)
    if changed:
        doc.commit(regions=new_regions)
    return {"changed": changed}


def transform_regions(
    doc: VectorDocument,
    region_ids: Sequence[str] | None = None,
    translate: tuple[float, float] | None = None,
    scale: float | tuple[float, float] | None = None,
    rotate: float | None = None,
    origin: tuple[float, float] | None = None,
    mirror_axis: str | None = None,
    mirror_coordinate: float | None = None,
) -> dict[str, Any]:
    ids = _selected(doc, region_ids)
    updates: dict[str, Any] = {}
    for r in doc.regions:
        if ids is not None and r.id not in ids:
            continue
        g = r.geometry
        if g.is_empty:
            continue
        if translate:
            g = affinity.translate(g, xoff=float(translate[0]), yoff=float(translate[1]))
        if scale is not None:
            sx, sy = (float(scale), float(scale)) if isinstance(scale, (int, float)) else (float(scale[0]), float(scale[1]))
            g = affinity.scale(g, xfact=sx, yfact=sy, origin=origin or (0.0, 0.0))
        if rotate:
            g = affinity.rotate(g, float(rotate), origin=origin or "center")
        if mirror_axis:
            if mirror_axis == "vertical":
                coord = doc.width / 2.0 if mirror_coordinate is None else float(mirror_coordinate)
                g = affinity.scale(g, xfact=-1.0, yfact=1.0, origin=(coord, 0.0))
            else:
                coord = doc.height / 2.0 if mirror_coordinate is None else float(mirror_coordinate)
                g = affinity.scale(g, xfact=1.0, yfact=-1.0, origin=(0.0, coord))
        updates[r.id] = g
    return _replace_geometry(doc, updates)


def simplify_regions(
    doc: VectorDocument,
    tolerance: float = 0.8,
    region_ids: Sequence[str] | None = None,
) -> dict[str, Any]:
    tol = max(0.0, min(1000.0, float(tolerance)))
    if tol <= 1e-6:
        return {"changed": 0, "tolerance": tol}
    ids = _selected(doc, region_ids)
    updates: dict[str, Any] = {}
    for r in doc.regions:
        if ids is not None and r.id not in ids:
            continue
        try:
            g = r.geometry.simplify(tol, preserve_topology=True)
            g = clean_geometry(g)
            if not g.is_empty and abs(g.area - r.area) <= max(1e-6, r.area * 1e-4):
                updates[r.id] = g
        except Exception:
            continue
    return _replace_geometry(doc, updates)


def symmetrize_regions(
    doc: VectorDocument,
    axis: str = "vertical",
    mode: str = "union",
    coordinate: float | None = None,
    region_ids: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Make regions symmetric using mirror, union-with-mirror, or add mirrored copies."""
    ids = _selected(doc, region_ids)
    if axis not in ("vertical", "horizontal"):
        raise ValueError("axis must be 'vertical' or 'horizontal'")
    if mode not in ("union", "mirror", "new"):
        raise ValueError("mode must be 'union', 'mirror' or 'new'")
    coord = (doc.width / 2.0 if axis == "vertical" else doc.height / 2.0) if coordinate is None else float(coordinate)
    new_regions: list[Region] = []
    changed = 0
    added: list[str] = []
    for r in doc.regions:
        if ids is not None and r.id not in ids:
            new_regions.append(r)
            continue
        g = r.geometry
        if g.is_empty:
            new_regions.append(r)
            continue
        if axis == "vertical":
            mirrored = affinity.scale(g, xfact=-1.0, yfact=1.0, origin=(coord, 0.0))
        else:
            mirrored = affinity.scale(g, xfact=1.0, yfact=-1.0, origin=(0.0, coord))
        if mode == "mirror":
            g2 = mirrored
            new_regions.append(r.replace(geometry=g2))
            changed += 1
        elif mode == "new":
            new_regions.append(r)
            rid = doc.next_id()
            new_regions.append(r.replace(id=rid, geometry=mirrored))
            added.append(rid)
            changed += 1
        else:
            try:
                g2 = clean_geometry(unary_union([g, mirrored]))
            except Exception:
                g2 = g
            new_regions.append(r.replace(geometry=g2))
            changed += 1
    if changed:
        doc.commit(regions=new_regions)
    return {"changed": changed, "added": added, "axis": axis, "mode": mode, "coordinate": coord}


# ---------------------------------------------------------------------------
# Repeated shape detection and synchronized edits
# ---------------------------------------------------------------------------

_DESCRIPTOR_BINS = 72


def _outer_ring(region: Region) -> list[tuple[float, float]] | None:
    if len(region.subpaths) != 1:
        return None
    pts: list[tuple[float, float]] = []
    for x, y in flatten_subpath(region.subpaths[0], 0.35):
        pts.append((float(x), float(y)))
    if len(pts) > 1 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-7:
        pts.pop()
    return pts if len(pts) >= 3 else None


def _shape_descriptor(region: Region, bins: int = _DESCRIPTOR_BINS) -> dict[str, Any] | None:
    if region.hole_count > 0:
        return None
    ring = _outer_ring(region)
    if not ring:
        return None
    area = abs(region.area)
    if area < 1.0:
        return None
    cx, cy = region.geometry.centroid.x, region.geometry.centroid.y
    scale = math.sqrt(area)
    sums = np.zeros(bins, dtype=np.float64)
    counts = np.zeros(bins, dtype=np.float64)
    n = len(ring)
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        seg_len = math.hypot(x2 - x1, y2 - y1)
        steps = max(1, int(seg_len / max(0.5, scale / 120.0)))
        for k in range(steps):
            t = (k + 0.5) / steps
            x = x1 + (x2 - x1) * t - cx
            y = y1 + (y2 - y1) * t - cy
            ang = math.atan2(y, x)
            b = int(((ang + math.pi) / (2 * math.pi)) * bins) % bins
            rad = math.hypot(x, y) / scale
            sums[b] += rad
            counts[b] += 1.0
    desc = np.zeros(bins, dtype=np.float64)
    for b in range(bins):
        if counts[b] > 0:
            desc[b] = sums[b] / counts[b]
        else:
            # nearest filled bin
            l = (b - 1) % bins
            while counts[l] == 0 and l != b:
                l = (l - 1) % bins
            r = (b + 1) % bins
            while counts[r] == 0 and r != b:
                r = (r + 1) % bins
            dl = (b - l) % bins
            dr = (r - b) % bins
            if counts[l] > 0 and counts[r] > 0:
                desc[b] = (desc[l] * dr + desc[r] * dl) / max(1, dl + dr)
            elif counts[l] > 0:
                desc[b] = desc[l]
            elif counts[r] > 0:
                desc[b] = desc[r]
    desc -= desc.mean()
    norm = float(np.linalg.norm(desc))
    if norm < 1e-9:
        return None
    desc /= norm
    return {
        "descriptor": desc,
        "center": (float(cx), float(cy)),
        "area": float(area),
        "scale": float(scale),
        "bbox": tuple(float(v) for v in region.bbox),
    }


def _best_shift(a: np.ndarray, b: np.ndarray) -> tuple[int, float]:
    bins = len(a)
    best_shift = 0
    best_err = float("inf")
    for shift in range(bins):
        err = float(np.mean(np.abs(a - np.roll(b, shift))))
        if err < best_err:
            best_err = err
            best_shift = shift
    return best_shift, best_err


def detect_repetitions(
    doc: VectorDocument,
    region_ids: Sequence[str] | None = None,
    tolerance: float = 0.055,
) -> list[dict[str, Any]]:
    """Detect groups of repeated (translated/rotated/scaled) solid shapes."""
    ids = _selected(doc, region_ids)
    entries: list[tuple[Region, dict[str, Any]]] = []
    for r in doc.regions:
        if ids is not None and r.id not in ids:
            continue
        if not r.visible:
            continue
        d = _shape_descriptor(r)
        if d is not None:
            entries.append((r, d))

    groups: list[dict[str, Any]] = []
    assigned: set[str] = set()
    bins = _DESCRIPTOR_BINS
    for i, (r, d) in enumerate(entries):
        if r.id in assigned:
            continue
        members: list[dict[str, Any]] = [
            {
                "region_id": r.id,
                "rotation_deg": 0.0,
                "scale": 1.0,
                "center": d["center"],
                "error": 0.0,
            }
        ]
        for j in range(i + 1, len(entries)):
            r2, d2 = entries[j]
            if r2.id in assigned:
                continue
            shift, err = _best_shift(d["descriptor"], d2["descriptor"])
            # allow small variation; normalized descriptors make err ~ RMS radial deviation
            if err <= tolerance:
                rotation = (shift / bins) * 360.0
                if rotation > 180.0:
                    rotation -= 360.0
                scale = d2["scale"] / max(d["scale"], 1e-9)
                members.append(
                    {
                        "region_id": r2.id,
                        "rotation_deg": round(rotation, 2),
                        "scale": round(scale, 4),
                        "center": d2["center"],
                        "error": round(err, 4),
                    }
                )
                assigned.add(r2.id)
        if len(members) >= 2:
            assigned.add(r.id)
            gid = f"g{len(groups)}"
            for m in members:
                m["region_id"] = m["region_id"]
            groups.append(
                {
                    "id": gid,
                    "members": [m["region_id"] for m in members],
                    "transforms": {m["region_id"]: {k: m[k] for k in ("rotation_deg", "scale", "center", "error")} for m in members},
                    "tolerance": tolerance,
                }
            )
    return groups


def sync_repeated_group(
    doc: VectorDocument,
    transforms: dict[str, dict[str, Any]],
    source_id: str,
    target_ids: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Propagate edited source geometry to its repeated-shape siblings.

    `transforms` maps each member id to its placement relative to the group's
    canonical frame (rotation, scale, center). Siblings are replaced by the source
    shape rotated/scaled by the relative transform and anchored at their original
    centroid.
    """
    src = doc.get(source_id)
    if src is None:
        raise ValueError(f"Unknown source region {source_id}")
    src_t = transforms.get(source_id)
    if src_t is None:
        raise ValueError("Source region is not a member of the repetition group")
    targets = list(target_ids) if target_ids else [rid for rid in transforms if rid != source_id]
    targets = [t for t in targets if t != source_id]
    base_geom = src.geometry
    if base_geom.is_empty:
        return {"changed": 0, "synced": []}
    src_center_cur = (base_geom.centroid.x, base_geom.centroid.y)
    src_scale = max(float(src_t.get("scale", 1.0)), 1e-9)
    src_rot = float(src_t.get("rotation_deg", 0.0))

    new_regions: list[Region] = []
    synced: list[str] = []
    for r in doc.regions:
        if r.id not in targets:
            new_regions.append(r)
            continue
        t = transforms.get(r.id)
        if t is None:
            new_regions.append(r)
            continue
        target_center = t.get("center") or (r.geometry.centroid.x, r.geometry.centroid.y)
        scale_ratio = float(t.get("scale", 1.0)) / src_scale
        rot_delta = float(t.get("rotation_deg", 0.0)) - src_rot
        # Move source current centroid to origin, scale, rotate, then move to target center.
        g = affinity.translate(base_geom, xoff=-src_center_cur[0], yoff=-src_center_cur[1])
        if abs(scale_ratio - 1.0) > 1e-9:
            g = affinity.scale(g, xfact=scale_ratio, yfact=scale_ratio, origin=(0.0, 0.0))
        if abs(rot_delta) > 1e-9:
            g = affinity.rotate(g, rot_delta, origin=(0.0, 0.0))
        g = affinity.translate(g, xoff=float(target_center[0]), yoff=float(target_center[1]))
        g = clean_geometry(g)
        if g.is_empty:
            continue
        new_regions.append(r.replace(geometry=g))
        synced.append(r.id)
    if synced:
        doc.commit(regions=new_regions)
    return {"changed": len(synced), "synced": synced, "source": source_id}

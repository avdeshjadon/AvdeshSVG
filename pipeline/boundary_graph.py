"""Topology-aware Shared Boundary Graph for gap-free, consistent region borders.

Given a list of smoothed closed contour rings (one or more per SVG region),
this module builds a spatial proximity graph using scipy.spatial.cKDTree:
1. Detects T-junctions where 3+ distinct regions meet and pins them as corners.
2. Identifies mutual nearest-neighbor boundary pairs between adjacent regions
   within `snap_tol` and snaps them to their exact canonical midpoint.
3. Ensures adjacent regions share identical boundary coordinates before cubic
   Bezier fitting, eliminating micro-gaps and double-line jitter.
"""

from __future__ import annotations

import numpy as np
from scipy.spatial import cKDTree


def _point_to_seg_proj(
    p: np.ndarray, a: np.ndarray, b: np.ndarray
) -> tuple[float, np.ndarray]:
    """Return (distance, closest_point) from point p to segment ab."""
    ab = b - a
    len2 = float(ab[0] * ab[0] + ab[1] * ab[1])
    if len2 < 1e-12:
        d = float(np.hypot(p[0] - a[0], p[1] - a[1]))
        return d, a
    t = float(((p[0] - a[0]) * ab[0] + (p[1] - a[1]) * ab[1]) / len2)
    t = max(0.0, min(1.0, t))
    proj = a + t * ab
    d = float(np.hypot(p[0] - proj[0], p[1] - proj[1]))
    return d, proj


def build_shared_boundary_graph(
    rings: list[list[tuple[float, float]]],
    corners_list: list[list[int]],
    snap_tol: float = 1.6,
    junction_tol: float = 2.4,
) -> tuple[list[list[tuple[float, float]]], list[list[int]], dict[str, int]]:
    """Canonicalize shared boundaries and T-junctions across all closed rings.

    Args:
        rings: List of closed polyline rings (each a list of (x, y) tuples).
        corners_list: Per-ring list of corner vertex indices to preserve.
        snap_tol: Max distance (px) to treat two points from different rings as
            a shared boundary pair.
        junction_tol: Max distance (px) to detect 3-way+ T-junctions.

    Returns:
        (updated_rings, updated_corners_list, stats_dict)
    """
    n_rings = len(rings)
    if n_rings < 2 or snap_tol <= 0.0:
        return rings, corners_list, {"shared_pairs": 0, "junctions": 0}

    # Flatten all vertices with (ring_id, local_idx)
    pts_chunks: list[np.ndarray] = []
    ring_ids_chunks: list[np.ndarray] = []
    local_ids_chunks: list[np.ndarray] = []
    ring_lens: list[int] = []
    offsets: list[int] = []
    total = 0

    for rid, r in enumerate(rings):
        offsets.append(total)
        m = len(r)
        ring_lens.append(m)
        if m == 0:
            continue
        pts_chunks.append(np.asarray(r, dtype=np.float64))
        ring_ids_chunks.append(np.full(m, rid, dtype=np.int32))
        local_ids_chunks.append(np.arange(m, dtype=np.int32))
        total += m

    if total < 4:
        return rings, corners_list, {"shared_pairs": 0, "junctions": 0}

    pts = np.vstack(pts_chunks)
    ring_ids = np.concatenate(ring_ids_chunks)
    local_ids = np.concatenate(local_ids_chunks)

    tree = cKDTree(pts)

    # Query up to 8 nearest neighbors within max(snap_tol, junction_tol)
    k_query = min(8, total)
    dists, nbrs = tree.query(pts, k=k_query, distance_upper_bound=max(snap_tol, junction_tol))

    new_pts = pts.copy()
    corner_sets: list[set[int]] = [set(c) for c in corners_list]
    snapped = np.zeros(total, dtype=bool)

    # Pass 1: Detect T-junctions (vertices within junction_tol of >= 2 other distinct rings)
    # and snap the entire cluster to its shared centroid + pin all cluster vertices as corners.
    junction_count = 0
    for idx in range(total):
        if snapped[idx]:
            continue
        rid = int(ring_ids[idx])
        other_rings: set[int] = set()
        cluster_indices = [idx]
        for col in range(k_query):
            nb = int(nbrs[idx, col])
            if nb >= total:
                break
            d = float(dists[idx, col])
            if d > junction_tol:
                break
            n_rid = int(ring_ids[nb])
            if n_rid != rid and n_rid not in other_rings and not snapped[nb]:
                other_rings.add(n_rid)
                cluster_indices.append(nb)
        if len(other_rings) >= 2:
            centroid = pts[cluster_indices].mean(axis=0)
            for c_idx in cluster_indices:
                new_pts[c_idx] = centroid
                snapped[c_idx] = True
                corner_sets[int(ring_ids[c_idx])].add(int(local_ids[c_idx]))
            junction_count += 1

    # Pass 2: Find best cross-ring neighbor within snap_tol for each unsnapped vertex
    best_cross = np.full(total, -1, dtype=np.int32)
    for idx in range(total):
        if snapped[idx]:
            continue
        rid = int(ring_ids[idx])
        for col in range(k_query):
            nb = int(nbrs[idx, col])
            if nb >= total:
                break
            d = float(dists[idx, col])
            if d > snap_tol:
                break
            if int(ring_ids[nb]) != rid and not snapped[nb]:
                best_cross[idx] = nb
                break

    # Mutual nearest-neighbor snapping -> canonical midpoint
    shared_pairs = 0
    for idx in range(total):
        if snapped[idx]:
            continue
        nb = int(best_cross[idx])
        if nb < 0 or snapped[nb]:
            continue
        if int(best_cross[nb]) == idx:
            mid = 0.5 * (pts[idx] + pts[nb])
            new_pts[idx] = mid
            new_pts[nb] = mid
            snapped[idx] = True
            snapped[nb] = True
            shared_pairs += 1

    # Pass 3: Segment-projection snapping for remaining unsnapped vertices near another ring
    # (eliminates double-line jitter when adjacent rings have slightly different vertex spacing)
    for idx in range(total):
        if snapped[idx]:
            continue
        nb = int(best_cross[idx])
        if nb < 0:
            continue
        n_rid = int(ring_ids[nb])
        m_nb = ring_lens[n_rid]
        if m_nb < 3:
            continue
        off_nb = offsets[n_rid]
        loc_nb = int(local_ids[nb])
        prev_nb = off_nb + (loc_nb - 1) % m_nb
        next_nb = off_nb + (loc_nb + 1) % m_nb
        p = pts[idx]
        q = new_pts[nb]
        d1, proj1 = _point_to_seg_proj(p, new_pts[prev_nb], q)
        d2, proj2 = _point_to_seg_proj(p, q, new_pts[next_nb])
        best_d, best_proj = (d1, proj1) if d1 <= d2 else (d2, proj2)
        if best_d <= snap_tol:
            new_pts[idx] = best_proj
            snapped[idx] = True
            shared_pairs += 1

    # Rebuild rings and sorted corners
    out_rings: list[list[tuple[float, float]]] = []
    out_corners: list[list[int]] = []
    for rid, r in enumerate(rings):
        m = len(r)
        if m == 0:
            out_rings.append(r)
            out_corners.append(sorted(corner_sets[rid]))
            continue
        off = offsets[rid]
        sl = new_pts[off : off + m]
        out_rings.append([(float(x), float(y)) for x, y in sl])
        out_corners.append(sorted(corner_sets[rid]))

    return out_rings, out_corners, {
        "shared_pairs": shared_pairs,
        "junctions": junction_count,
    }

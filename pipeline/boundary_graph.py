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
    offsets: list[int] = []
    total = 0

    for rid, r in enumerate(rings):
        offsets.append(total)
        m = len(r)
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

    # Query up to 6 nearest neighbors within junction_tol
    k_query = min(8, total)
    dists, nbrs = tree.query(pts, k=k_query, distance_upper_bound=max(snap_tol, junction_tol))

    new_pts = pts.copy()
    corner_sets: list[set[int]] = [set(c) for c in corners_list]

    # Pass 1: Detect T-junctions (vertices within junction_tol of >= 2 other distinct rings)
    junction_count = 0
    for idx in range(total):
        rid = int(ring_ids[idx])
        other_rings: set[int] = set()
        cluster_pts = [pts[idx]]
        for col in range(k_query):
            nb = int(nbrs[idx, col])
            if nb >= total:
                break
            d = float(dists[idx, col])
            if d > junction_tol:
                break
            n_rid = int(ring_ids[nb])
            if n_rid != rid and n_rid not in other_rings:
                other_rings.add(n_rid)
                cluster_pts.append(pts[nb])
        if len(other_rings) >= 2:
            # Pin this vertex as a corner so all 3+ regions meet cleanly
            corner_sets[rid].add(int(local_ids[idx]))
            junction_count += 1

    # Pass 2: Find best cross-ring neighbor within snap_tol for each vertex
    best_cross = np.full(total, -1, dtype=np.int32)
    best_dist = np.full(total, np.inf, dtype=np.float64)
    for idx in range(total):
        rid = int(ring_ids[idx])
        for col in range(k_query):
            nb = int(nbrs[idx, col])
            if nb >= total:
                break
            d = float(dists[idx, col])
            if d > snap_tol:
                break
            if int(ring_ids[nb]) != rid:
                best_cross[idx] = nb
                best_dist[idx] = d
                break

    # Mutual nearest-neighbor snapping -> canonical midpoint
    shared_pairs = 0
    snapped = np.zeros(total, dtype=bool)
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

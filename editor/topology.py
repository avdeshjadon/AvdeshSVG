"""Region topology: adjacency graph, shared boundaries, containment and merging."""

from __future__ import annotations

from typing import Any, Iterable, Sequence

from shapely.geometry import GeometryCollection, LineString, MultiLineString, Point
from shapely.ops import unary_union
from shapely.strtree import STRtree

from editor.document import Region, VectorDocument, clean_geometry, polygon_list
from editor.color import parse_color

DEFAULT_TOUCH_TOL = 1.0


def _geometry(region: Region) -> Any:
    return region.geometry


def _line_length(geom: Any) -> float:
    if geom is None or geom.is_empty:
        return 0.0
    if geom.geom_type in ("LineString", "LinearRing"):
        return float(geom.length)
    if hasattr(geom, "geoms"):
        return float(sum(_line_length(g) for g in geom.geoms))
    return 0.0


def _line_coords(geom: Any) -> list[list[list[float]]]:
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type in ("LineString", "LinearRing"):
        return [[[round(float(x), 2), round(float(y), 2)] for x, y in geom.coords]]
    if hasattr(geom, "geoms"):
        out: list[list[list[float]]] = []
        for g in geom.geoms:
            out.extend(_line_coords(g))
        return out
    return []


def shared_boundary(region_a: Region, region_b: Region, touch_tol: float = DEFAULT_TOUCH_TOL) -> dict[str, Any]:
    """Compute the shared boundary between two regions using exact boundary intersection."""
    ga, gb = region_a.geometry, region_b.geometry
    if ga.is_empty or gb.is_empty:
        return {"length": 0.0, "lines": []}
    ba, bb = ga.boundary, gb.boundary
    inter = ba.intersection(bb)
    length = _line_length(inter)
    lines = _line_coords(inter)
    if length <= 1e-6:
        # Near-miss boundaries (common with independent pixel tracing): overlap bands
        try:
            band = ba.buffer(max(0.05, touch_tol * 0.75), cap_style="flat", join_style="mitre")
            inter2 = band.intersection(bb)
            length2 = _line_length(inter2)
            if length2 > 0:
                return {"length": round(length2, 2), "lines": _line_coords(inter2)}
        except Exception:
            pass
        return {"length": 0.0, "lines": []}
    return {"length": round(length, 2), "lines": lines}


def _contains_geometry(outer: Any, inner: Any, tol: float = 0.5) -> bool:
    if outer.is_empty or inner.is_empty:
        return False
    try:
        if outer.contains(inner):
            return True
        if tol > 0 and outer.buffer(tol).contains(inner.representative_point()):
            # point-based containment for near-equal boundaries
            return outer.buffer(tol).contains(inner)
    except Exception:
        pass
    return False


def build_topology(regions: Sequence[Region], touch_tol: float = DEFAULT_TOUCH_TOL) -> dict[str, Any]:
    """Build adjacency graph, parent/child relations and hole metadata for all regions."""
    n = len(regions)
    ids = [r.id for r in regions]
    geoms = [r.geometry for r in regions]
    neighbors: dict[str, set[str]] = {rid: set() for rid in ids}
    parents: dict[str, list[str]] = {rid: [] for rid in ids}
    children: dict[str, list[str]] = {rid: [] for rid in ids}
    shared_lengths: dict[str, dict[str, float]] = {rid: {} for rid in ids}

    non_empty = [(i, g) for i, g in enumerate(geoms) if not g.is_empty]
    if non_empty:
        geoms_only = [g for _, g in non_empty]
        tree = STRtree(geoms_only)
        seen: set[tuple[int, int]] = set()
        for idx_pos, (i, gi) in enumerate(non_empty):
            # Candidate intersections via expanded bounds
            minx, miny, maxx, maxy = gi.bounds
            from shapely.geometry import box

            query_box = box(minx - touch_tol, miny - touch_tol, maxx + touch_tol, maxy + touch_tol)
            candidates = tree.query(query_box)
            for cpos in candidates:
                j = non_empty[int(cpos)][0]
                if j <= i:
                    continue
                key = (i, j)
                if key in seen:
                    continue
                seen.add(key)
                gj = geoms[j]
                are_neighbors = False
                shared_len = _line_length(gi.boundary.intersection(gj.boundary))
                if shared_len > 1e-6:
                    are_neighbors = True
                else:
                    try:
                        if gi.distance(gj) <= touch_tol:
                            are_neighbors = True
                    except Exception:
                        pass
                # Containment relationships (stacked tracing style)
                contains = False
                contained = False
                try:
                    if _contains_geometry(gi, gj):
                        contains = True
                    elif _contains_geometry(gj, gi):
                        contained = True
                except Exception:
                    pass
                if contains or contained:
                    are_neighbors = True
                    # Outer region (lower draw order) is parent of nested content
                    if contains and i < j:
                        parents[ids[j]].append(ids[i])
                        children[ids[i]].append(ids[j])
                    elif contained and j < i:
                        parents[ids[i]].append(ids[j])
                        children[ids[j]].append(ids[i])
                    else:
                        # Same order fallback: larger area is parent
                        if gi.area >= gj.area:
                            parents[ids[j]].append(ids[i])
                            children[ids[i]].append(ids[j])
                        else:
                            parents[ids[i]].append(ids[j])
                            children[ids[j]].append(ids[i])
                if are_neighbors:
                    neighbors[ids[i]].add(ids[j])
                    neighbors[ids[j]].add(ids[i])
                    if shared_len > 0:
                        shared_lengths[ids[i]][ids[j]] = round(shared_len, 2)
                        shared_lengths[ids[j]][ids[i]] = round(shared_len, 2)

    holes = {r.id: r.hole_count for r in regions}
    areas = {r.id: round(r.area, 2) for r in regions}
    return {
        "neighbors": {rid: sorted(v) for rid, v in neighbors.items()},
        "parents": {rid: sorted(set(v)) for rid, v in parents.items()},
        "children": {rid: sorted(set(v)) for rid, v in children.items()},
        "shared_boundary_lengths": shared_lengths,
        "holes": holes,
        "areas": areas,
        "order": ids,
    }


def neighbors_of(regions: Sequence[Region], region_id: str, depth: int = 1) -> list[str]:
    topo = build_topology(regions)
    if region_id not in topo["neighbors"]:
        return []
    current = {region_id}
    visited = {region_id}
    for _ in range(max(1, depth)):
        nxt: set[str] = set()
        for rid in current:
            for nb in topo["neighbors"].get(rid, []):
                if nb not in visited:
                    nxt.add(nb)
        visited |= nxt
        current = nxt
    visited.discard(region_id)
    return sorted(visited, key=lambda rid: topo["order"].index(rid) if rid in topo["order"] else 0)


def merge_regions(
    doc: VectorDocument,
    region_ids: Sequence[str],
    fill: str | None = None,
) -> dict[str, Any]:
    """Merge selected regions with a robust polygon union.

    Shared internal boundaries are removed by unary_union; topology is preserved.
    The merged region keeps the first selected region's stable id and is placed at
    the topmost selected position in draw order.
    """
    ids = list(dict.fromkeys(region_ids))
    if len(ids) < 2:
        raise ValueError("Select at least two regions to merge.")
    regions = list(doc.regions)
    index = {r.id: i for i, r in enumerate(regions)}
    missing = [rid for rid in ids if rid not in index]
    if missing:
        raise ValueError(f"Unknown region ids: {missing}")
    selected = sorted(ids, key=lambda rid: index[rid])
    sel_regions = [regions[index[rid]] for rid in selected]
    geoms = [r.geometry for r in sel_regions if not r.geometry.is_empty]
    if not geoms:
        raise ValueError("Selected regions have no geometry to merge.")
    try:
        merged_geom = clean_geometry(unary_union(geoms))
    except Exception as exc:
        raise ValueError(f"Merge failed: {exc}") from exc
    if merged_geom.is_empty or merged_geom.area <= 1e-6:
        raise ValueError("Merged geometry is empty.")

    top_region = sel_regions[-1]
    if fill is None:
        fills = {r.fill for r in sel_regions}
        merged_fill = top_region.fill if len(fills) > 1 else sel_regions[0].fill
    else:
        merged_fill = fill
    merged_opacity = max(r.fill_opacity for r in sel_regions) if len({r.fill_opacity for r in sel_regions}) > 1 else sel_regions[0].fill_opacity

    keep_id = sel_regions[0].id
    merged = Region.from_geometry(
        id=keep_id,
        geom=merged_geom,
        fill=merged_fill,
        fill_opacity=merged_opacity,
        stroke=top_region.stroke,
        stroke_width=top_region.stroke_width,
        stroke_opacity=top_region.stroke_opacity,
        visible=all(r.visible for r in sel_regions),
        fill_rule="evenodd",
    )
    top_index = index[top_region.id]
    remove_ids = set(ids) - {keep_id}
    new_regions: list[Region] = []
    for i, r in enumerate(regions):
        if i == top_index:
            new_regions.append(merged)
        if r.id in remove_ids or r.id == keep_id:
            continue
        new_regions.append(r)
    doc.commit(regions=new_regions)
    return {
        "merged_id": keep_id,
        "removed_ids": sorted(remove_ids),
        "area": round(merged.area, 2),
        "region": merged.to_dict(include_path=False),
    }


def remove_regions(doc: VectorDocument, region_ids: Sequence[str]) -> dict[str, Any]:
    ids = set(region_ids)
    if not ids:
        raise ValueError("No regions selected for removal.")
    existing = {r.id for r in doc.regions}
    unknown = sorted(ids - existing)
    if unknown:
        raise ValueError(f"Unknown region ids: {unknown}")
    new_regions = [r for r in doc.regions if r.id not in ids]
    doc.commit(regions=new_regions)
    return {"removed_ids": sorted(ids), "remaining": len(new_regions)}

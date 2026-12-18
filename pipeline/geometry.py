"""Modular SVG geometry refinement orchestrator.

Coordinates:
- pipeline.layer (SVG parsing, noise/sliver pruning, CIEDE2000 color unification, primitives)
- pipeline.outline (macro-corner detection, arc-length Gaussian smoothing, Bezier fitting)
- pipeline.boundary_graph (topology-aware shared edge & T-junction snapping)
- pipeline.gradients (linearGradient detection & <defs> emission)
"""

from __future__ import annotations

import re
from typing import Any

import numpy as np

from editor.curves import fit_ring_subpath
from editor.svgpath import Subpath, serialize_path
from pipeline.analyzer import ImageProfile
from pipeline.boundary_graph import build_shared_boundary_graph
from pipeline.gradients import apply_linear_gradients
from pipeline.layer import (
    FILL_ATTR_PATTERN,
    FILL_HEX_PATTERN,
    PathItem as _PathItem,
    collect_svg_paths as _collect_svg_paths,
    filter_layer_noise,
    optimize_layer_colors as _optimize_colors_ciede2000,
    parse_path_item as _parse_path_item,
    try_convert_primitive as _try_convert_primitive,
)
from pipeline.outline import (
    CORNER_ANGLE_DEG,
    FITTER_CORNER_ANGLE_DEG,
    collapse_straight_cubics as _collapse_straight_cubics,
    compute_gradient_map as _compute_gradient_map,
    lock_straight_runs as _lock_straight_runs,
    macro_corner_indices as _macro_corner_indices,
    max_deviation as _max_deviation,
    polyline_subpath as _polyline_subpath,
    refine_subpaths_adaptive as _refine_subpaths_adaptive,
    resample_closed as _resample_closed,
    ring_area_and_perim as _ring_area_and_perim,
    ring_bbox as _ring_bbox,
    smooth_ring as _smooth_ring,
    subpixel_refine_ring as _subpixel_refine_ring,
    subpath_has_self_intersection as _subpath_has_self_intersection,
    subpath_within_bbox as _subpath_within_bbox,
)

SVG_PATTERN = re.compile(r"<svg\b.*?</svg>", re.DOTALL | re.IGNORECASE)


def extract_svg(raw_output: str) -> str:
    """Extract clean <svg>...</svg> block from output."""
    match = SVG_PATTERN.search(raw_output)
    if match:
        return match.group(0).strip()
    start = raw_output.lower().find("<svg")
    if start != -1:
        return raw_output[start:].strip() + "\n</svg>"
    raise ValueError("Vectorizer output did not contain a valid <svg>...</svg> block.")


def polish_svg(
    svg: str,
    width: int,
    height: int,
    profile: ImageProfile | None = None,
    source_rgb: np.ndarray | None = None,
) -> tuple[str, list[str], int]:
    """Full SVG refinement: layer noise pruning, CIEDE2000 color optimization,
    outline smoothing, Shared Boundary Graph, cubic Bezier fitting, primitive
    recognition, and linearGradient synthesis.
    """
    svg = extract_svg(svg)

    open_end = svg.find(">")
    svg_header = svg[: open_end + 1] if open_end != -1 else f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">'
    if "viewbox=" not in svg_header.lower():
        svg_header = svg_header[:-1] + f' viewBox="0 0 {width} {height}">'
    if "shape-rendering=" not in svg_header.lower():
        svg_header = svg_header[:-1] + ' shape-rendering="geometricPrecision">'

    raw_entries = _collect_svg_paths(svg)
    if not raw_entries:
        return f"{svg_header}\n</svg>", [], 0

    parsed_items = [
        it for tag, merged_attrs in raw_entries
        if (it := _parse_path_item(tag, merged_attrs)) is not None
    ]
    if not parsed_items:
        return f"{svg_header}\n</svg>", [], 0

    min_speckle_area = profile.min_speckle_area if profile else 3.0
    contrast_de = profile.speckle_contrast_de if profile else 6.0
    delta_e_thresh = profile.delta_e_threshold if profile else 2.0
    curve_tol = profile.curve_tol if profile else 0.5
    do_primitives = profile.fit_primitives if profile else True
    smooth_sigma = getattr(profile, "smooth_sigma", 3.5) if profile else 3.5
    use_shared = getattr(profile, "use_shared_boundaries", True) if profile else True
    do_gradients = getattr(profile, "fit_gradients", True) if profile else True

    # Stage 1 & 2: Layer noise/sliver pruning + CIEDE2000 color unification
    kept = filter_layer_noise(parsed_items, width, height, min_speckle_area, contrast_de)
    color_remap = _optimize_colors_ciede2000(kept, delta_e_thresh)

    # Stage 3: Sub-pixel gradient snapping, outline smoothing & Shared Boundary Graph
    canvas_dim = max(width, height)
    scale = max(0.6, min(4.0, canvas_dim / 1000.0))
    grad_map = _compute_gradient_map(source_rgb) if source_rgb is not None else None

    item_plans: list[dict[str, Any]] = []
    graph_rings: list[list[tuple[float, float]]] = []
    graph_corners: list[list[int]] = []

    for it in kept:
        fill = color_remap.get(it.fill, it.fill)
        baked_extra = it.extra_attrs_baked if it.has_transform else it.extra_attrs

        if do_primitives and it.bakeable and len(it.subpaths) == 1 and len(it.rings) == 1:
            prim = _try_convert_primitive(it.rings[0], fill, it.area, baked_extra)
            if prim is not None:
                item_plans.append({"primitive": prim, "item": it})
                continue

        closed_flags = [bool(sp and sp[-1][0] == "Z") for sp in it.subpaths]
        if curve_tol <= 0.0 or not it.bakeable or (it.has_transform and not all(closed_flags)):
            item_plans.append({"passthrough": it, "fill": fill})
            continue

        thickness = (2.0 * it.area / it.perim) if it.perim > 1e-6 else 10.0
        base_sigma = smooth_sigma * scale
        if it.area < 200.0:
            local_tol = curve_tol * 0.55
            sigma = 1.6 * scale if it.area >= 40.0 else 0.0
        elif thickness < 3.0 * scale:
            local_tol = curve_tol * 0.85 * scale
            sigma = min(base_sigma * 0.75, max(2.2 * scale, 0.75 * thickness))
        else:
            local_tol = curve_tol * 0.95 * scale
            sigma = min(base_sigma, max(2.5 * scale, 0.75 * thickness))

        dev_limit = min(max(2.8 * scale, 0.65 * thickness), 9.0 * scale)
        straight_tol = max(0.50, 0.65 * scale)
        min_arm = min(max(0.75 * thickness, 6.0 * scale), 16.0 * scale)
        step = max(1.0, 1.35 * scale)

        sp_entries: list[dict[str, Any]] = []
        eff_sigma = sigma * 0.60 if grad_map is not None else sigma
        for sp, ring, is_closed in zip(it.subpaths, it.rings, closed_flags):
            if not is_closed or len(sp) < 4 or len(ring) < 6:
                sp_entries.append({"orig": sp})
                continue
            work_ring = (
                _subpixel_refine_ring(ring, grad_map, max_shift=min(1.35, 1.1 * scale))
                if grad_map is not None
                else ring
            )
            perim = _ring_area_and_perim(work_ring)[1]
            dstep = max(1.0, perim / 5000.0)
            dense = _resample_closed(work_ring, dstep)
            corners = _macro_corner_indices(work_ring, corner_angle=CORNER_ANGLE_DEG, min_arm=min_arm)
            smoothed: list[tuple[float, float]] | None = None
            smoothed_corners: list[int] = []
            for factor in (1.0, 0.6, 0.35, 0.0):
                cand, cand_corners = _smooth_ring(work_ring, corners, eff_sigma * factor, step)
                if len(cand) < 4:
                    continue
                if factor == 0.0 or _max_deviation(cand, dense) <= dev_limit + dstep:
                    smoothed, smoothed_corners = cand, cand_corners
                    break
            if smoothed is None:
                sp_entries.append({"orig": sp})
                continue

            g_idx = len(graph_rings)
            graph_rings.append(smoothed)
            graph_corners.append(smoothed_corners)
            sp_entries.append({
                "orig": sp,
                "g_idx": g_idx,
                "ring_box": _ring_bbox(ring),
                "margin": max(4.0 * scale, 3.0 * local_tol),
                "local_tol": local_tol,
                "straight_tol": straight_tol,
            })

        item_plans.append({"item": it, "fill": fill, "baked_extra": baked_extra, "sp_entries": sp_entries})

    if use_shared and 2 <= len(graph_rings) <= 2500:
        graph_rings, graph_corners, _ = build_shared_boundary_graph(
            graph_rings, graph_corners, snap_tol=1.4 * scale, junction_tol=2.2 * scale
        )

    # Stage 4: Cubic Bezier fitting & gradient synthesis
    elements: list[str] = []
    elem_metas: list[Any] = []
    for plan in item_plans:
        if "primitive" in plan:
            elements.append(plan["primitive"])
            elem_metas.append(plan["item"])
            continue
        if "passthrough" in plan:
            it, fill = plan["passthrough"], plan["fill"]
            elements.append(FILL_ATTR_PATTERN.sub(f'fill="{fill}"', it.tag_str, count=1) if fill != it.fill else it.tag_str)
            elem_metas.append(it)
            continue

        new_subpaths: list[Subpath] = []
        changed = False
        for ent in plan["sp_entries"]:
            g_idx = ent.get("g_idx")
            if g_idx is None:
                new_subpaths.append(ent["orig"])
                continue
            sm, sm_corners = graph_rings[g_idx], graph_corners[g_idx]
            sm, sm_corners = _lock_straight_runs(
                sm,
                sm_corners,
                line_tol=max(0.35, 0.45 * scale),
                min_len=max(16.0, 16.0 * scale),
            )
            fitted: Subpath | None = None
            for tol_mul in (1.25, 0.8, 1.8):
                cand_sp = fit_ring_subpath(
                    sm, tol=ent["local_tol"] * tol_mul, break_indices=sm_corners, corner_angle=FITTER_CORNER_ANGLE_DEG
                )
                if (
                    cand_sp
                    and _subpath_within_bbox(cand_sp, ent["ring_box"], ent["margin"])
                    and not _subpath_has_self_intersection(cand_sp)
                ):
                    fitted = _collapse_straight_cubics(cand_sp, straight_tol=ent["straight_tol"])
                    break
            if fitted is None:
                poly_sp = _polyline_subpath(sm)
                fitted = poly_sp if not _subpath_has_self_intersection(poly_sp) else ent["orig"]
            new_subpaths.append(fitted)
            changed = True

        it, fill = plan["item"], plan["fill"]
        if changed:
            elements.append(f'<path d="{serialize_path(tuple(new_subpaths))}" fill="{fill}"{plan["baked_extra"]}/>')
        elif fill != it.fill:
            elements.append(FILL_ATTR_PATTERN.sub(f'fill="{fill}"', it.tag_str, count=1))
        else:
            elements.append(it.tag_str)
        elem_metas.append(it)

    defs_xml = ""
    if do_gradients and source_rgb is not None and elements:
        elements, defs_xml = apply_linear_gradients(
            elements, elem_metas, source_rgb, min_area=max(120.0, 140.0 * scale * scale)
        )

    body = (f"{defs_xml}\n" if defs_xml else "") + "\n".join(elements)
    final_svg = f"{svg_header}\n{body}\n</svg>"

    counts: dict[str, int] = {}
    for c in FILL_HEX_PATTERN.findall(final_svg):
        low = c.lower()
        counts[low] = counts.get(low, 0) + 1
    palette = [c for c, _ in sorted(counts.items(), key=lambda kv: -kv[1])][:24]

    return final_svg, palette, len(elements)
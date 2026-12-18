"""Phase 2 SVG geometry & perceptual color refinement pipeline.

Reuses existing editor engines:
- editor.color (CIELAB & CIEDE2000 perceptual color optimization)
- editor.curves (Schneider-style cubic Bezier curve fitting)
- editor.svgpath (SVG path parsing, flattening, and serialization)
"""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any

from editor.color import delta_e_2000, normalize_hex, parse_color, rgb_to_lab
from editor.curves import fit_ring_subpath, polyline_to_ring
from editor.primitives import fit_ellipse_points
from editor.svgpath import Subpath, flatten_subpath, parse_path, serialize_path
from pipeline.analyzer import ImageProfile

SVG_PATTERN = re.compile(r"<svg\b.*?</svg>", re.DOTALL | re.IGNORECASE)
PATH_TAG_PATTERN = re.compile(r"<path\b[^>]*?/?>", re.IGNORECASE)
D_ATTR_PATTERN = re.compile(r'\bd="([^"]+)"', re.IGNORECASE)
FILL_ATTR_PATTERN = re.compile(r'\bfill="([^"]+)"', re.IGNORECASE)
TRANSFORM_ATTR_PATTERN = re.compile(r'\btransform="[^"]+"', re.IGNORECASE)
FILL_HEX_PATTERN = re.compile(r'fill="(#[0-9a-fA-F]{3,8})"', re.IGNORECASE)


def extract_svg(raw_output: str) -> str:
    """Extract clean <svg>...</svg> block from output."""
    match = SVG_PATTERN.search(raw_output)
    if match:
        return match.group(0).strip()
    start = raw_output.lower().find("<svg")
    if start != -1:
        return raw_output[start:].strip() + "\n</svg>"
    raise ValueError("Vectorizer output did not contain a valid <svg>...</svg> block.")


def _ring_area_and_perim(pts: list[tuple[float, float]]) -> tuple[float, float]:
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


def _ring_bbox(pts: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _try_convert_primitive(
    pts: list[tuple[float, float]],
    fill: str,
    area: float,
) -> str | None:
    """Convert high-confidence circular or rectangular closed subpath into <circle> or <rect>."""
    if len(pts) < 4 or area < 16.0:
        return None
    min_x, min_y, max_x, max_y = _ring_bbox(pts)
    w = max_x - min_x
    h = max_y - min_y
    if min(w, h) < 8.0:
        return None

    # Circle check (strict 3.5% radial deviation)
    if abs(w - h) / max(w, h) < 0.035:
        cx = (min_x + max_x) * 0.5
        cy = (min_y + max_y) * 0.5
        r = (w + h) * 0.25
        max_dev = max(abs(math.hypot(px - cx, py - cy) - r) for px, py in pts)
        if max_dev / r < 0.035:
            return f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r:.2f}" fill="{fill}"/>'

    # Ellipse check (high-confidence oval/wheel/headlight fit)
    if len(pts) >= 10:
        ell = fit_ellipse_points(pts)
        if ell is not None:
            cx, cy = ell["cx"], ell["cy"]
            rx, ry = ell["rx"], ell["ry"]
            rot = ell["rotation"]
            if rx >= 4.0 and ry >= 4.0:
                ell_area = math.pi * rx * ry
                area_tol = 0.05 if min(rx, ry) >= 10.0 else 0.04
                err_tol = 0.075 if min(rx, ry) >= 10.0 else 0.055
                if abs(area - ell_area) / max(ell_area, 1e-6) < area_tol:
                    ca, sa = math.cos(-rot), math.sin(-rot)
                    max_norm_err = 0.0
                    for px, py in pts:
                        dx, dy = px - cx, py - cy
                        ux = dx * ca - dy * sa
                        uy = dx * sa + dy * ca
                        rad = math.hypot(ux / rx, uy / ry)
                        err = abs(rad - 1.0)
                        if err > max_norm_err:
                            max_norm_err = err
                    if max_norm_err < err_tol:
                        deg = math.degrees(rot)
                        if abs(deg) < 0.15 or abs(rx - ry) / max(rx, ry) < 0.02:
                            return f'<ellipse cx="{cx:.2f}" cy="{cy:.2f}" rx="{rx:.2f}" ry="{ry:.2f}" fill="{fill}"/>'
                        return f'<ellipse cx="{cx:.2f}" cy="{cy:.2f}" rx="{rx:.2f}" ry="{ry:.2f}" transform="rotate({deg:.2f} {cx:.2f} {cy:.2f})" fill="{fill}"/>'

    # Axis-aligned rectangle check (strict 97% area fill & 1.5px perimeter tolerance)
    tol = max(1.5, 0.02 * min(w, h))
    on_perimeter = all(
        min(abs(px - min_x), abs(px - max_x), abs(py - min_y), abs(py - max_y)) <= tol
        for px, py in pts
    )
    if on_perimeter and area >= 0.97 * w * h:
        return f'<rect x="{min_x:.2f}" y="{min_y:.2f}" width="{w:.2f}" height="{h:.2f}" fill="{fill}"/>'

    return None


@dataclass
class _PathItem:
    tag_str: str
    d_attr: str
    fill: str
    subpaths: tuple[Subpath, ...]
    rings: list[list[tuple[float, float]]]
    area: float
    perim: float
    bbox: tuple[float, float, float, float]
    has_transform: bool
    extra_attrs: str = ""


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _format_extra_attrs(merged: dict[str, str]) -> str:
    parts: list[str] = []
    for key in ("fill-rule", "opacity", "fill-opacity", "transform"):
        val = merged.get(key)
        if val:
            parts.append(f'{key}="{val}"')
    return (" " + " ".join(parts)) if parts else ""


def _collect_svg_paths(svg: str) -> list[tuple[str, dict[str, str]]]:
    """Walk SVG tree in document order, resolving inherited <g> attributes."""
    try:
        root = ET.fromstring(svg)
    except ET.ParseError:
        return [(tag, {}) for tag in PATH_TAG_PATTERN.findall(svg)]

    collected: list[tuple[str, dict[str, str]]] = []
    inherit_keys = ("fill", "fill-rule", "opacity", "fill-opacity", "transform")

    def walk(elem: ET.Element, inherited: dict[str, str]) -> None:
        tag = _local_tag(elem.tag)
        merged = dict(inherited)
        for k in inherit_keys:
            v = elem.attrib.get(k)
            if v is not None:
                if k == "transform" and merged.get("transform"):
                    merged[k] = f'{merged["transform"]} {v}'
                else:
                    merged[k] = v

        if tag == "g":
            for child in elem:
                walk(child, merged)
            return

        if tag == "path":
            d_attr = elem.attrib.get("d", "")
            if not d_attr:
                return
            fill_val = merged.get("fill") or "#000000"
            extra = _format_extra_attrs(merged)
            tag_str = f'<path d="{d_attr}" fill="{fill_val}"{extra}/>'
            collected.append((tag_str, merged))
            return

        if tag == "rect":
            # Convert <rect> into a <path> item so it participates in color/area tracking
            try:
                x = float(elem.attrib.get("x", "0"))
                y = float(elem.attrib.get("y", "0"))
                w = float(elem.attrib.get("width", "0"))
                h = float(elem.attrib.get("height", "0"))
            except ValueError:
                return
            if w <= 0 or h <= 0:
                return
            d_attr = f"M{x:g} {y:g} L{x + w:g} {y:g} L{x + w:g} {y + h:g} L{x:g} {y + h:g} Z"
            fill_val = merged.get("fill") or "#000000"
            extra = _format_extra_attrs(merged)
            tag_str = f'<path d="{d_attr}" fill="{fill_val}"{extra}/>'
            collected.append((tag_str, merged))

    for child in root:
        walk(child, {})
    return collected


def _parse_path_item(tag_str: str, merged_attrs: dict[str, str] | None = None) -> _PathItem | None:
    d_match = D_ATTR_PATTERN.search(tag_str)
    if not d_match:
        return None
    d_attr = d_match.group(1)
    fill_match = FILL_ATTR_PATTERN.search(tag_str)
    raw_fill = fill_match.group(1) if fill_match else "#000000"
    if raw_fill.lower() == "none":
        return None
    fill = normalize_hex(raw_fill) or raw_fill
    has_transform = TRANSFORM_ATTR_PATTERN.search(tag_str) is not None
    extra_attrs = _format_extra_attrs(merged_attrs) if merged_attrs else ""

    try:
        subpaths = parse_path(d_attr)
    except Exception:
        return None
    if not subpaths:
        return None

    rings: list[list[tuple[float, float]]] = []
    areas: list[float] = []
    total_perim = 0.0
    min_x = min_y = float("inf")
    max_x = max_y = float("-inf")

    for sp in subpaths:
        flat = flatten_subpath(sp, tol=0.15)
        ring = polyline_to_ring(flat) if len(flat) >= 3 else list(flat)
        if not ring:
            continue
        rings.append(ring)
        a, per = _ring_area_and_perim(ring)
        areas.append(a)
        total_perim += per
        bx0, by0, bx1, by1 = _ring_bbox(ring)
        min_x = min(min_x, bx0)
        min_y = min(min_y, by0)
        max_x = max(max_x, bx1)
        max_y = max(max_y, by1)

    if not rings:
        return None

    # Largest ring is outer contour; subsequent rings are holes (for area estimation)
    areas_sorted = sorted(areas, reverse=True)
    net_area = max(0.0, areas_sorted[0] - sum(areas_sorted[1:])) if len(areas_sorted) > 1 else areas_sorted[0]
    if net_area <= 0.0 and len(areas_sorted) > 1:
        net_area = sum(areas_sorted)

    return _PathItem(
        tag_str=tag_str,
        d_attr=d_attr,
        fill=fill,
        subpaths=subpaths,
        rings=rings,
        area=net_area,
        perim=total_perim,
        bbox=(min_x, min_y, max_x, max_y),
        has_transform=has_transform,
        extra_attrs=extra_attrs,
    )


def _optimize_colors_ciede2000(
    items: list[_PathItem],
    delta_e_threshold: float,
) -> dict[str, str]:
    """Area-weighted greedy CIEDE2000 color unification."""
    if delta_e_threshold <= 0.0 or len(items) <= 1:
        return {}

    area_by_color: dict[str, float] = {}
    for it in items:
        area_by_color[it.fill] = area_by_color.get(it.fill, 0.0) + max(it.area, 1.0)

    # Sort descending by area so dominant colors anchor clusters
    ordered = sorted(area_by_color.keys(), key=lambda c: -area_by_color[c])
    anchors: list[tuple[str, tuple[float, float, float]]] = []
    remap: dict[str, str] = {}

    for col in ordered:
        parsed = parse_color(col)
        if parsed is None:
            continue
        lab = rgb_to_lab(parsed[:3])
        best_anchor: str | None = None
        best_de = delta_e_threshold
        for a_col, a_lab in anchors:
            de = delta_e_2000(lab, a_lab)
            if de <= best_de:
                best_de = de
                best_anchor = a_col
        if best_anchor is not None:
            remap[col] = best_anchor
        else:
            anchors.append((col, lab))
            remap[col] = col

    return remap


def _subpath_within_bbox(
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


def _macro_corner_indices(
    ring: list[tuple[float, float]],
    corner_angle: float = 38.0,
    min_arm: float = 4.5,
) -> list[int]:
    """Detect true geometric corners using >= min_arm px chord arms (ignores 1px stair-steps)."""
    n = len(ring)
    if n < 6:
        return []
    cos_thresh = math.cos(math.radians(180.0 - corner_angle))
    raw_corners: list[tuple[int, float]] = []

    for i in range(n):
        p_curr = ring[i]
        # Walk backward at least min_arm px
        acc_b = 0.0
        jb = i
        for step in range(1, n // 2):
            idx = (i - step) % n
            nxt = (i - step + 1) % n
            acc_b += math.hypot(ring[nxt][0] - ring[idx][0], ring[nxt][1] - ring[idx][1])
            jb = idx
            if acc_b >= min_arm:
                break
        # Walk forward at least min_arm px
        acc_f = 0.0
        jf = i
        for step in range(1, n // 2):
            idx = (i + step) % n
            prv = (i + step - 1) % n
            acc_f += math.hypot(ring[idx][0] - ring[prv][0], ring[idx][1] - ring[prv][1])
            jf = idx
            if acc_f >= min_arm:
                break

        v1x, v1y = ring[jb][0] - p_curr[0], ring[jb][1] - p_curr[1]
        v2x, v2y = ring[jf][0] - p_curr[0], ring[jf][1] - p_curr[1]
        l1, l2 = math.hypot(v1x, v1y), math.hypot(v2x, v2y)
        if l1 < 1e-6 or l2 < 1e-6:
            continue
        dot = (v1x * v2x + v1y * v2y) / (l1 * l2)
        if dot > cos_thresh:
            raw_corners.append((i, dot))

    if not raw_corners:
        return []
    # Non-maximum suppression within 3 vertices so each corner keeps its sharpest apex
    corners: list[int] = []
    cluster: list[tuple[int, float]] = [raw_corners[0]]
    for item in raw_corners[1:]:
        if item[0] - cluster[-1][0] <= 3:
            cluster.append(item)
        else:
            corners.append(max(cluster, key=lambda x: x[1])[0])
            cluster = [item]
    corners.append(max(cluster, key=lambda x: x[1])[0])
    return corners


def _resample_between_corners(
    ring: list[tuple[float, float]],
    corners: list[int],
    step_px: float = 2.5,
) -> tuple[list[tuple[float, float]], list[int]]:
    """Resample each smooth run between macro corners at uniform arc-length spacing."""
    n = len(ring)
    if n < 6:
        return ring, corners

    def _sample_run(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
        if len(pts) < 2:
            return pts
        cum = [0.0]
        for k in range(1, len(pts)):
            cum.append(cum[-1] + math.hypot(pts[k][0] - pts[k - 1][0], pts[k][1] - pts[k - 1][1]))
        total = cum[-1]
        if total <= step_px * 1.5:
            return pts
        m = max(2, int(round(total / step_px)))
        out: list[tuple[float, float]] = [pts[0]]
        seg_idx = 0
        for s_i in range(1, m):
            target = (s_i / m) * total
            while seg_idx + 1 < len(cum) and cum[seg_idx + 1] < target:
                seg_idx += 1
            seg_len = cum[seg_idx + 1] - cum[seg_idx]
            t = (target - cum[seg_idx]) / seg_len if seg_len > 1e-9 else 0.0
            p0, p1 = pts[seg_idx], pts[seg_idx + 1]
            out.append((p0[0] + t * (p1[0] - p0[0]), p0[1] + t * (p1[1] - p0[1])))
        out.append(pts[-1])
        return out

    if not corners:
        closed_pts = list(ring) + [ring[0]]
        sampled = _sample_run(closed_pts)
        return sampled[:-1], []

    new_ring: list[tuple[float, float]] = []
    new_corners: list[int] = []
    k_cnt = len(corners)
    for idx_c in range(k_cnt):
        c0 = corners[idx_c]
        c1 = corners[(idx_c + 1) % k_cnt]
        if c1 > c0:
            run = ring[c0 : c1 + 1]
        else:
            run = ring[c0:] + ring[: c1 + 1]
        sampled = _sample_run(run)
        new_corners.append(len(new_ring))
        new_ring.extend(sampled[:-1])
    return new_ring, new_corners


def _fair_ring_preserve_corners(
    ring: list[tuple[float, float]],
    pinned_indices: set[int],
    passes: int = 2,
) -> list[tuple[float, float]]:
    """Volume-preserving Taubin fairing on smooth contour runs; macro corners stay pinned."""
    n = len(ring)
    if n < 8 or passes <= 0:
        return ring

    pts = list(ring)
    for _ in range(passes):
        for weight in (0.50, -0.52):
            nxt = list(pts)
            for i in range(n):
                if i in pinned_indices:
                    continue
                px = 0.5 * (pts[(i - 1) % n][0] + pts[(i + 1) % n][0])
                py = 0.5 * (pts[(i - 1) % n][1] + pts[(i + 1) % n][1])
                nxt[i] = (
                    pts[i][0] + weight * (px - pts[i][0]),
                    pts[i][1] + weight * (py - pts[i][1]),
                )
            pts = nxt
    return pts


def _collapse_straight_cubics(subpath: Subpath, straight_tol: float = 0.55) -> Subpath:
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


def _refine_subpaths_adaptive(
    item: _PathItem,
    curve_tol: float,
    canvas_max_dim: int = 1024,
) -> tuple[Subpath, ...] | None:
    """Apply macro-corner Taubin fairing + Schneider cubic Bezier fitting + straight-line collapse."""
    if curve_tol <= 0.0 or item.has_transform:
        return None

    scale_boost = max(1.0, min(1.8, canvas_max_dim / 900.0))
    thickness = (2.0 * item.area / item.perim) if item.perim > 1e-6 else 10.0
    if item.area < 200.0:
        local_tol = curve_tol * 0.45
        fair_passes = 2 if item.area >= 40.0 else 0
    elif thickness < 3.0:
        local_tol = curve_tol * 0.70 * scale_boost
        fair_passes = 4
    else:
        local_tol = curve_tol * 1.10 * scale_boost
        fair_passes = 6

    straight_tol = max(0.40, 0.60 * scale_boost)
    min_arm = max(3.5, 4.5 * scale_boost)
    resample_step = max(2.0, 2.5 * scale_boost)

    new_subpaths: list[Subpath] = []
    changed = False
    for sp, ring in zip(item.subpaths, item.rings):
        is_closed = bool(sp and sp[-1][0] == "Z")
        if not is_closed or len(sp) < 8 or len(ring) < 6:
            new_subpaths.append(sp)
            continue
        ring_box = _ring_bbox(ring)
        margin = max(2.5, min(7.0, 2.5 * local_tol))
        corners = _macro_corner_indices(ring, corner_angle=38.0, min_arm=min_arm)
        uniform_ring, uniform_corners = _resample_between_corners(ring, corners, step_px=resample_step)
        faired = _fair_ring_preserve_corners(uniform_ring, set(uniform_corners), passes=fair_passes)
        fitted = fit_ring_subpath(faired, tol=local_tol, break_indices=uniform_corners, corner_angle=50.0)
        if fitted and len(fitted) <= int(len(sp) * 0.95) and _subpath_within_bbox(fitted, ring_box, margin):
            new_subpaths.append(_collapse_straight_cubics(fitted, straight_tol=straight_tol))
            changed = True
            continue
        fitted_tight = fit_ring_subpath(faired, tol=local_tol * 0.5, break_indices=uniform_corners, corner_angle=50.0)
        if fitted_tight and len(fitted_tight) <= int(len(sp) * 0.98) and _subpath_within_bbox(fitted_tight, ring_box, margin):
            new_subpaths.append(_collapse_straight_cubics(fitted_tight, straight_tol=straight_tol))
            changed = True
        else:
            new_subpaths.append(sp)

    return tuple(new_subpaths) if changed else None


def polish_svg(
    svg: str,
    width: int,
    height: int,
    profile: ImageProfile | None = None,
) -> tuple[str, list[str], int]:
    """Full Phase 2 SVG refinement: perceptual noise pruning, CIEDE2000 color
    optimization, adaptive Schneider cubic Bezier fitting, primitive recognition,
    and viewBox/palette normalization.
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
        empty_svg = f"{svg_header}\n</svg>"
        return empty_svg, [], 0

    parsed_items: list[_PathItem] = []
    for tag, merged_attrs in raw_entries:
        item = _parse_path_item(tag, merged_attrs)
        if item is not None:
            parsed_items.append(item)

    if not parsed_items:
        empty_svg = f"{svg_header}\n</svg>"
        return empty_svg, [], 0

    # Determine dominant background color for perceptual contrast check
    bg_item = max(parsed_items, key=lambda it: it.area)
    bg_parsed = parse_color(bg_item.fill)
    bg_lab = rgb_to_lab(bg_parsed[:3]) if bg_parsed else (100.0, 0.0, 0.0)

    min_speckle_area = profile.min_speckle_area if profile else 3.0
    contrast_de = profile.speckle_contrast_de if profile else 10.0
    delta_e_thresh = profile.delta_e_threshold if profile else 2.5
    curve_tol = profile.curve_tol if profile else 0.5
    do_primitives = profile.fit_primitives if profile else True

    # Stage 1: Intelligent area + perceptual-contrast noise filtering + border sliver cleanup
    kept: list[_PathItem] = []
    prune_allowed = len(parsed_items) > 4
    border_prune = len(parsed_items) > 10
    for it in parsed_items:
        span_x = it.bbox[2] - it.bbox[0]
        span_y = it.bbox[3] - it.bbox[1]
        if prune_allowed and span_x < 1.5 and span_y < 1.5:
            continue
        if border_prune and it.area < 8.0 and (
            it.bbox[0] <= 1.0 or it.bbox[1] <= 1.0 or it.bbox[2] >= width - 1.0 or it.bbox[3] >= height - 1.0
        ):
            continue
        if prune_allowed and it.area < min_speckle_area:
            c_parsed = parse_color(it.fill)
            if c_parsed is not None:
                de = delta_e_2000(rgb_to_lab(c_parsed[:3]), bg_lab)
                if de < contrast_de:
                    continue
        kept.append(it)

    if not kept:
        kept = parsed_items[:1]

    # Stage 2: CIEDE2000 perceptual color unification
    color_remap = _optimize_colors_ciede2000(kept, delta_e_thresh)

    # Stage 3 & 4: Adaptive cubic Bezier fitting + high-confidence primitive recognition
    elements: list[str] = []
    for it in kept:
        fill = color_remap.get(it.fill, it.fill)

        if do_primitives and not it.has_transform and len(it.subpaths) == 1 and len(it.rings) == 1:
            prim = _try_convert_primitive(it.rings[0], fill, it.area)
            if prim is not None:
                elements.append(prim)
                continue

        refined_sp = _refine_subpaths_adaptive(it, curve_tol, canvas_max_dim=max(width, height))
        if refined_sp is not None:
            new_d = serialize_path(refined_sp)
            elements.append(f'<path d="{new_d}" fill="{fill}"{it.extra_attrs}/>')
        else:
            # Update fill if color_remap unified it
            if fill != it.fill:
                updated_tag = FILL_ATTR_PATTERN.sub(f'fill="{fill}"', it.tag_str, count=1)
                elements.append(updated_tag)
            else:
                elements.append(it.tag_str)

    final_svg = f"{svg_header}\n" + "\n".join(elements) + "\n</svg>"

    counts: dict[str, int] = {}
    for c in FILL_HEX_PATTERN.findall(final_svg):
        low = c.lower()
        counts[low] = counts.get(low, 0) + 1
    palette = [c for c, _ in sorted(counts.items(), key=lambda kv: -kv[1])][:24]

    shape_count = len(elements)
    return final_svg, palette, shape_count

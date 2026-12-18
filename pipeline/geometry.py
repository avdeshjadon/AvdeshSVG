"""Phase 2 SVG geometry & perceptual color refinement pipeline.

Reuses existing editor engines:
- editor.color (CIELAB & CIEDE2000 perceptual color optimization)
- editor.curves (Schneider-style cubic Bezier curve fitting)
- editor.svgpath (SVG path parsing, flattening, and serialization)

Smoothing pipeline per closed contour:
    flatten -> (bake transform) -> detect REAL macro corners (multi-scale)
    -> split into corner-to-corner runs -> arc-length resample
    -> shrink-compensated Gaussian smoothing (corners pinned, deviation-checked)
    -> Schneider cubic fit -> straight-line collapse.
The result is never silently dropped back to the wobbly original path.
"""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any

import numpy as np

from editor.color import delta_e_2000, normalize_hex, parse_color, rgb_to_lab
from editor.curves import fit_ring_subpath, polyline_to_ring
from editor.primitives import fit_ellipse_points
from editor.svgpath import Subpath, flatten_subpath, parse_path, serialize_path
from pipeline.analyzer import ImageProfile
from pipeline.boundary_graph import build_shared_boundary_graph
from pipeline.gradients import apply_linear_gradients

SVG_PATTERN = re.compile(r"<svg\b.*?</svg>", re.DOTALL | re.IGNORECASE)
PATH_TAG_PATTERN = re.compile(r"<path\b[^>]*?/?>", re.IGNORECASE)
D_ATTR_PATTERN = re.compile(r'\bd="([^"]+)"', re.IGNORECASE)
FILL_ATTR_PATTERN = re.compile(r'\bfill="([^"]+)"', re.IGNORECASE)
TRANSFORM_ATTR_PATTERN = re.compile(r'\btransform="[^"]+"', re.IGNORECASE)
TRANSFORM_VALUE_PATTERN = re.compile(r'\btransform="([^"]+)"', re.IGNORECASE)
FILL_HEX_PATTERN = re.compile(r'fill="(#[0-9a-fA-F]{3,8})"', re.IGNORECASE)

_NUM_RE = re.compile(r"[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?")
_TRANSFORM_RE = re.compile(r"(matrix|translate|scale|rotate|skewX|skewY)\s*\(([^)]*)\)")

# Tunables for contour refinement
SHRINK_COMP = 0.35  # 0 = plain Gaussian (max smoothing, slight shrink), 1 = full shrink cancel
CORNER_ANGLE_DEG = 55.0  # minimum turning angle to count as a REAL corner
FITTER_CORNER_ANGLE_DEG = 65.0  # corner angle handed to the Schneider fitter


# --------------------------------------------------------------------------- #
# SVG extraction
# --------------------------------------------------------------------------- #
def extract_svg(raw_output: str) -> str:
    """Extract clean <svg>...</svg> block from output."""
    match = SVG_PATTERN.search(raw_output)
    if match:
        return match.group(0).strip()
    start = raw_output.lower().find("<svg")
    if start != -1:
        return raw_output[start:].strip() + "\n</svg>"
    raise ValueError("Vectorizer output did not contain a valid <svg>...</svg> block.")


# --------------------------------------------------------------------------- #
# Basic geometry helpers
# --------------------------------------------------------------------------- #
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


# --------------------------------------------------------------------------- #
# Affine transform baking
# --------------------------------------------------------------------------- #
_Matrix = tuple[float, float, float, float, float, float]
_IDENTITY: _Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _mat_mul(m1: _Matrix, m2: _Matrix) -> _Matrix:
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (
        a1 * a2 + c1 * b2,
        b1 * a2 + d1 * b2,
        a1 * c2 + c1 * d2,
        b1 * c2 + d1 * d2,
        a1 * e2 + c1 * f2 + e1,
        b1 * e2 + d1 * f2 + f1,
    )


def _parse_transform(text: str) -> _Matrix | None:
    """Parse an SVG transform list into one affine matrix (None if unsupported)."""
    m = _IDENTITY
    found = False
    for name, args in _TRANSFORM_RE.findall(text):
        nums = [float(v) for v in _NUM_RE.findall(args)]
        found = True
        if name == "matrix" and len(nums) == 6:
            t: _Matrix = (nums[0], nums[1], nums[2], nums[3], nums[4], nums[5])
        elif name == "translate" and nums:
            t = (1.0, 0.0, 0.0, 1.0, nums[0], nums[1] if len(nums) > 1 else 0.0)
        elif name == "scale" and nums:
            sx = nums[0]
            sy = nums[1] if len(nums) > 1 else sx
            t = (sx, 0.0, 0.0, sy, 0.0, 0.0)
        elif name == "rotate" and nums:
            ang = math.radians(nums[0])
            ca, sa = math.cos(ang), math.sin(ang)
            rot: _Matrix = (ca, sa, -sa, ca, 0.0, 0.0)
            if len(nums) >= 3:
                cx, cy = nums[1], nums[2]
                t = _mat_mul(_mat_mul((1.0, 0.0, 0.0, 1.0, cx, cy), rot), (1.0, 0.0, 0.0, 1.0, -cx, -cy))
            else:
                t = rot
        elif name == "skewX" and nums:
            t = (1.0, 0.0, math.tan(math.radians(nums[0])), 1.0, 0.0, 0.0)
        elif name == "skewY" and nums:
            t = (1.0, math.tan(math.radians(nums[0])), 0.0, 1.0, 0.0, 0.0)
        else:
            return None
        m = _mat_mul(m, t)
    return m if found else None


def _apply_matrix(pts: list[tuple[float, float]], m: _Matrix) -> list[tuple[float, float]]:
    a, b, c, d, e, f = m
    return [(a * x + c * y + e, b * x + d * y + f) for x, y in pts]


# --------------------------------------------------------------------------- #
# Primitive recognition
# --------------------------------------------------------------------------- #
def _try_convert_primitive(
    pts: list[tuple[float, float]],
    fill: str,
    area: float,
    extra: str = "",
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
            return f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r:.2f}" fill="{fill}"{extra}/>'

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
                            return f'<ellipse cx="{cx:.2f}" cy="{cy:.2f}" rx="{rx:.2f}" ry="{ry:.2f}" fill="{fill}"{extra}/>'
                        return (
                            f'<ellipse cx="{cx:.2f}" cy="{cy:.2f}" rx="{rx:.2f}" ry="{ry:.2f}" '
                            f'transform="rotate({deg:.2f} {cx:.2f} {cy:.2f})" fill="{fill}"{extra}/>'
                        )

    # Axis-aligned rectangle check (strict 97% area fill & 1.5px perimeter tolerance)
    tol = max(1.5, 0.02 * min(w, h))
    on_perimeter = all(
        min(abs(px - min_x), abs(px - max_x), abs(py - min_y), abs(py - max_y)) <= tol
        for px, py in pts
    )
    if on_perimeter and area >= 0.97 * w * h:
        return f'<rect x="{min_x:.2f}" y="{min_y:.2f}" width="{w:.2f}" height="{h:.2f}" fill="{fill}"{extra}/>'

    return None


# --------------------------------------------------------------------------- #
# SVG tree walking / path items
# --------------------------------------------------------------------------- #
@dataclass
class _PathItem:
    tag_str: str
    d_attr: str
    fill: str
    subpaths: tuple[Subpath, ...]
    rings: list[list[tuple[float, float]]]  # in FINAL coordinates (transform baked)
    area: float
    perim: float
    bbox: tuple[float, float, float, float]
    has_transform: bool
    extra_attrs: str = ""  # includes transform (for untouched fallback tags)
    extra_attrs_baked: str = ""  # without transform (for geometry rebuilt from baked rings)
    bakeable: bool = True  # False if the transform could not be parsed -> never rebuild geometry


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _format_extra_attrs(merged: dict[str, str], include_transform: bool = True) -> str:
    parts: list[str] = []
    for key in ("fill-rule", "opacity", "fill-opacity", "transform"):
        if key == "transform" and not include_transform:
            continue
        val = merged.get(key)
        if val:
            parts.append(f'{key}="{val}"')
    return (" " + " ".join(parts)) if parts else ""


def _extras_from_tag(tag_str: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for key in ("fill-rule", "opacity", "fill-opacity", "transform"):
        m = re.search(rf'\b{key}="([^"]+)"', tag_str, re.IGNORECASE)
        if m:
            out[key] = m.group(1)
    return out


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

    attrs = merged_attrs if merged_attrs else _extras_from_tag(tag_str)
    extra_attrs = _format_extra_attrs(attrs)
    extra_attrs_baked = _format_extra_attrs(attrs, include_transform=False)

    matrix: _Matrix | None = None
    bakeable = True
    if has_transform:
        tv = TRANSFORM_VALUE_PATTERN.search(tag_str)
        matrix = _parse_transform(tv.group(1)) if tv else None
        if matrix is None:
            bakeable = False  # keep element untouched (passthrough), no refinement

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
        if matrix is not None:
            ring = _apply_matrix(ring, matrix)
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
        extra_attrs_baked=extra_attrs_baked,
        bakeable=bakeable,
    )


# --------------------------------------------------------------------------- #
# Colour unification
# --------------------------------------------------------------------------- #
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


# --------------------------------------------------------------------------- #
# Contour smoothing machinery
# --------------------------------------------------------------------------- #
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


def _macro_corner_indices(
    ring: list[tuple[float, float]],
    corner_angle: float = CORNER_ANGLE_DEG,
    min_arm: float = 6.0,
) -> list[int]:
    """Detect REAL geometric corners.

    A vertex is a corner only if the turn is sharp at BOTH the base arm length and
    twice that length (a real corner persists across scales; a wobble or a curve
    bend does not). Non-maximum suppression is done in arc length.
    """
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

    t1 = _turn_angles(ext, cum, n, min_arm)
    t2 = _turn_angles(ext, cum, n, 2.0 * min_arm) if total > 8.0 * min_arm else t1
    cand = np.where((t1 >= corner_angle) & (t2 >= 0.7 * corner_angle))[0]
    if cand.size == 0:
        return []

    pos = cum[n : 2 * n]
    order = cand[np.argsort(-t1[cand])]
    chosen: list[int] = []
    for i in order:
        ok = True
        for c in chosen:
            d = abs(pos[i] - pos[c])
            d = min(d, total - d)
            if d < min_arm:
                ok = False
                break
        if ok:
            chosen.append(int(i))
    return sorted(chosen)


def _resample_closed(ring: Any, step: float) -> np.ndarray:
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
        # odd reflection keeps endpoints fixed and preserves end tangents
        p = np.pad(v, r, mode="reflect", reflect_type="odd")
    return np.convolve(p, k, "valid")


def _smooth_polyline(pts: np.ndarray, sigma: float, step: float, closed: bool) -> np.ndarray:
    """Shrink-compensated Gaussian smoothing on an arc-length uniform polyline.

    result = G(x) + SHRINK_COMP * (G(x) - G(G(x))) : partially cancels the first-order
    shrinkage of a plain Gaussian (curves stay close to their true size) while still
    strongly attenuating wobble / stair-steps.
    """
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
    if not closed:
        out[0] = pts[0]
        out[-1] = pts[-1]
    return out


def _smooth_ring(
    ring: list[tuple[float, float]],
    corners: list[int],
    sigma: float,
    step: float,
) -> tuple[list[tuple[float, float]], list[int]]:
    """Resample + smooth every corner-to-corner run; corners stay pinned exactly."""
    arr = np.asarray(ring, dtype=float)
    if not corners:
        pts = _resample_closed(arr, step)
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


def _max_deviation(pts: list[tuple[float, float]], dense: np.ndarray) -> float:
    a = np.asarray(pts, dtype=float)
    worst = 0.0
    for s in range(0, len(a), 256):
        chunk = a[s : s + 256]
        d2 = ((chunk[:, None, :] - dense[None, :, :]) ** 2).sum(axis=2).min(axis=1)
        worst = max(worst, float(d2.max()))
    return math.sqrt(worst)


def _polyline_subpath(pts: list[tuple[float, float]]) -> Subpath:
    segs: list[tuple[Any, ...]] = [("M", float(pts[0][0]), float(pts[0][1]))]
    for x, y in pts[1:]:
        segs.append(("L", float(x), float(y)))
    segs.append(("Z",))
    return tuple(segs)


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
    smooth_sigma: float = 3.5,
) -> tuple[Subpath, ...] | None:
    """Corner-pinned Gaussian smoothing + Schneider cubic fitting.

    Unlike the old version this never falls back to the wobbly original for a
    closed contour: acceptance is decided by geometric deviation (not segment count),
    and the worst case is a smoothed polyline.
    """
    if curve_tol <= 0.0 or not item.bakeable:
        return None

    closed_flags = [bool(sp and sp[-1][0] == "Z") for sp in item.subpaths]
    # Transform is baked into item.rings, so every subpath must be rebuilt from rings.
    if item.has_transform and not all(closed_flags):
        return None

    scale = max(0.6, min(4.0, canvas_max_dim / 1000.0))
    thickness = (2.0 * item.area / item.perim) if item.perim > 1e-6 else 10.0
    base_sigma = smooth_sigma * scale

    if item.area < 200.0:
        local_tol = curve_tol * 0.5
        sigma = 1.2 * scale if item.area >= 40.0 else 0.0
    elif thickness < 3.0 * scale:
        local_tol = curve_tol * 0.7 * scale
        sigma = min(base_sigma * 0.4, 0.5 * thickness)
    else:
        local_tol = curve_tol * scale
        sigma = min(base_sigma, 0.5 * thickness)

    dev_limit = min(max(2.0, 0.45 * thickness), 7.5 * scale)
    straight_tol = max(0.35, 0.45 * scale)
    min_arm = min(max(0.6 * thickness, 5.0 * scale), 14.0 * scale)
    step = max(1.0, 1.25 * scale)

    new_subpaths: list[Subpath] = []
    changed = False
    for sp, ring, is_closed in zip(item.subpaths, item.rings, closed_flags):
        if not is_closed or len(sp) < 4 or len(ring) < 6:
            new_subpaths.append(sp)
            continue

        ring_box = _ring_bbox(ring)
        margin = max(4.0 * scale, 3.0 * local_tol)
        perim = _ring_area_and_perim(ring)[1]
        dstep = max(1.0, perim / 5000.0)
        dense = _resample_closed(ring, dstep)

        corners = _macro_corner_indices(ring, corner_angle=CORNER_ANGLE_DEG, min_arm=min_arm)

        smoothed: list[tuple[float, float]] | None = None
        smoothed_corners: list[int] = []
        for factor in (1.0, 0.6, 0.35, 0.0):
            cand, cand_corners = _smooth_ring(ring, corners, sigma * factor, step)
            if len(cand) < 4:
                continue
            if factor == 0.0 or _max_deviation(cand, dense) <= dev_limit + dstep:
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
            if cand_sp and _subpath_within_bbox(cand_sp, ring_box, margin):
                fitted = _collapse_straight_cubics(cand_sp, straight_tol=straight_tol)
                break
        if fitted is None:
            fitted = _polyline_subpath(smoothed)

        new_subpaths.append(fitted)
        changed = True

    return tuple(new_subpaths) if changed else None


# --------------------------------------------------------------------------- #
# Main entry
# --------------------------------------------------------------------------- #
def polish_svg(
    svg: str,
    width: int,
    height: int,
    profile: ImageProfile | None = None,
    source_rgb: np.ndarray | None = None,
) -> tuple[str, list[str], int]:
    """Full Phase 2 SVG refinement: perceptual noise pruning, CIEDE2000 color
    optimization, adaptive smoothing + Schneider cubic Bezier fitting, primitive
    recognition, and viewBox/palette normalization.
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
    contrast_de = profile.speckle_contrast_de if profile else 6.0
    delta_e_thresh = profile.delta_e_threshold if profile else 2.0
    curve_tol = profile.curve_tol if profile else 0.5
    do_primitives = profile.fit_primitives if profile else True
    smooth_sigma = getattr(profile, "smooth_sigma", 3.5) if profile else 3.5

    # Stage 1: area + perceptual-contrast noise filtering + border sliver cleanup.
    # A shape is dropped only if it is tiny AND low-contrast against the background,
    # so small bright highlights / thin glints survive.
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

    # Stage 3 & 4: smoothing -> Shared Boundary Graph -> cubic fitting + primitive recognition
    canvas_dim = max(width, height)
    scale = max(0.6, min(4.0, canvas_dim / 1000.0))
    use_shared = getattr(profile, "use_shared_boundaries", True) if profile else True

    # Pre-resolve primitives & smooth closed rings before Shared Boundary Graph
    item_plans: list[dict[str, Any]] = []
    graph_rings: list[list[tuple[float, float]]] = []
    graph_corners: list[list[int]] = []
    graph_refs: list[tuple[int, int]] = []  # (plan_idx, sp_idx)

    for it in kept:
        fill = color_remap.get(it.fill, it.fill)
        baked_extra = it.extra_attrs_baked if it.has_transform else it.extra_attrs

        if do_primitives and it.bakeable and len(it.subpaths) == 1 and len(it.rings) == 1:
            prim = _try_convert_primitive(it.rings[0], fill, it.area, baked_extra)
            if prim is not None:
                item_plans.append({"primitive": prim, "item": it})
                continue

        if curve_tol <= 0.0 or not it.bakeable:
            item_plans.append({"passthrough": it, "fill": fill})
            continue

        closed_flags = [bool(sp and sp[-1][0] == "Z") for sp in it.subpaths]
        if it.has_transform and not all(closed_flags):
            item_plans.append({"passthrough": it, "fill": fill})
            continue

        thickness = (2.0 * it.area / it.perim) if it.perim > 1e-6 else 10.0
        base_sigma = smooth_sigma * scale
        if it.area < 200.0:
            local_tol = curve_tol * 0.5
            sigma = 1.2 * scale if it.area >= 40.0 else 0.0
        elif thickness < 3.0 * scale:
            local_tol = curve_tol * 0.7 * scale
            sigma = min(base_sigma * 0.4, 0.5 * thickness)
        else:
            local_tol = curve_tol * scale
            sigma = min(base_sigma, 0.5 * thickness)

        dev_limit = min(max(2.0, 0.45 * thickness), 7.5 * scale)
        straight_tol = max(0.35, 0.45 * scale)
        min_arm = min(max(0.6 * thickness, 5.0 * scale), 14.0 * scale)
        step = max(1.0, 1.25 * scale)

        sp_entries: list[dict[str, Any]] = []
        plan_idx = len(item_plans)
        for sp_idx, (sp, ring, is_closed) in enumerate(zip(it.subpaths, it.rings, closed_flags)):
            if not is_closed or len(sp) < 4 or len(ring) < 6:
                sp_entries.append({"orig": sp})
                continue
            perim = _ring_area_and_perim(ring)[1]
            dstep = max(1.0, perim / 5000.0)
            dense = _resample_closed(ring, dstep)
            corners = _macro_corner_indices(ring, corner_angle=CORNER_ANGLE_DEG, min_arm=min_arm)
            smoothed: list[tuple[float, float]] | None = None
            smoothed_corners: list[int] = []
            for factor in (1.0, 0.6, 0.35, 0.0):
                cand, cand_corners = _smooth_ring(ring, corners, sigma * factor, step)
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
            graph_refs.append((plan_idx, sp_idx))
            sp_entries.append({
                "orig": sp,
                "g_idx": g_idx,
                "ring_box": _ring_bbox(ring),
                "margin": max(4.0 * scale, 3.0 * local_tol),
                "local_tol": local_tol,
                "straight_tol": straight_tol,
            })

        item_plans.append({
            "item": it,
            "fill": fill,
            "baked_extra": baked_extra,
            "sp_entries": sp_entries,
        })

    # Shared Boundary Graph pass: canonicalize shared edges & T-junctions across all smoothed rings
    if use_shared and 2 <= len(graph_rings) <= 2500:
        graph_rings, graph_corners, _ = build_shared_boundary_graph(
            graph_rings,
            graph_corners,
            snap_tol=1.6 * scale,
            junction_tol=2.4 * scale,
        )

    elements: list[str] = []
    elem_metas: list[Any] = []
    for plan in item_plans:
        if "primitive" in plan:
            elements.append(plan["primitive"])
            elem_metas.append(plan["item"])
            continue
        if "passthrough" in plan:
            it = plan["passthrough"]
            fill = plan["fill"]
            if fill != it.fill:
                elements.append(FILL_ATTR_PATTERN.sub(f'fill="{fill}"', it.tag_str, count=1))
            else:
                elements.append(it.tag_str)
            elem_metas.append(it)
            continue

        new_subpaths: list[Subpath] = []
        changed = False
        for ent in plan["sp_entries"]:
            g_idx = ent.get("g_idx")
            if g_idx is None:
                new_subpaths.append(ent["orig"])
                continue
            sm = graph_rings[g_idx]
            sm_corners = graph_corners[g_idx]
            fitted: Subpath | None = None
            for tol_mul in (1.25, 0.8, 1.8):
                cand_sp = fit_ring_subpath(
                    sm,
                    tol=ent["local_tol"] * tol_mul,
                    break_indices=sm_corners,
                    corner_angle=FITTER_CORNER_ANGLE_DEG,
                )
                if cand_sp and _subpath_within_bbox(cand_sp, ent["ring_box"], ent["margin"]):
                    fitted = _collapse_straight_cubics(cand_sp, straight_tol=ent["straight_tol"])
                    break
            if fitted is None:
                fitted = _polyline_subpath(sm)
            new_subpaths.append(fitted)
            changed = True

        it = plan["item"]
        fill = plan["fill"]
        if changed:
            new_d = serialize_path(tuple(new_subpaths))
            elements.append(f'<path d="{new_d}" fill="{fill}"{plan["baked_extra"]}/>')
        elif fill != it.fill:
            elements.append(FILL_ATTR_PATTERN.sub(f'fill="{fill}"', it.tag_str, count=1))
        else:
            elements.append(it.tag_str)
        elem_metas.append(it)

    defs_xml = ""
    do_gradients = getattr(profile, "fit_gradients", True) if profile else True
    if do_gradients and source_rgb is not None and elements:
        elements, defs_xml = apply_linear_gradients(
            elements,
            elem_metas,
            source_rgb,
            min_area=max(250.0, 400.0 * scale * scale),
        )

    body = (f"{defs_xml}\n" if defs_xml else "") + "\n".join(elements)
    final_svg = f"{svg_header}\n{body}\n</svg>"

    counts: dict[str, int] = {}
    for c in FILL_HEX_PATTERN.findall(final_svg):
        low = c.lower()
        counts[low] = counts.get(low, 0) + 1
    palette = [c for c, _ in sorted(counts.items(), key=lambda kv: -kv[1])][:24]

    shape_count = len(elements)
    return final_svg, palette, shape_count
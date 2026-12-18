"""Morphological centerline (skeleton) vectorization engine for thin-stroke line art.

Uses SciPy distance transform + Zhang-Suen thinning + graph chain tracing +
cubic Bezier fitting (editor.curves._fit_cubic) to emit clean single-stroke
SVG paths with round caps/joins instead of double-walled filled outlines.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from PIL import Image
from scipy import ndimage

from editor.curves import _fit_cubic, _run_tangents
from editor.svgpath import serialize_path


def _zhang_suen_thin(binary: np.ndarray, max_iter: int = 40) -> np.ndarray:
    """Fast vectorized Zhang-Suen morphological thinning to 1px skeleton."""
    img = binary.astype(np.uint8, copy=True)
    for _ in range(max_iter):
        changed = False
        for step in (0, 1):
            p2 = img[:-2, 1:-1]
            p3 = img[:-2, 2:]
            p4 = img[1:-1, 2:]
            p5 = img[2:, 2:]
            p6 = img[2:, 1:-1]
            p7 = img[2:, :-2]
            p8 = img[1:-1, :-2]
            p9 = img[:-2, :-2]
            p1 = img[1:-1, 1:-1]

            neighbors = p2 + p3 + p4 + p5 + p6 + p7 + p8 + p9
            transitions = (
                ((p2 == 0) & (p3 == 1)).astype(np.uint8)
                + ((p3 == 0) & (p4 == 1)).astype(np.uint8)
                + ((p4 == 0) & (p5 == 1)).astype(np.uint8)
                + ((p5 == 0) & (p6 == 1)).astype(np.uint8)
                + ((p6 == 0) & (p7 == 1)).astype(np.uint8)
                + ((p7 == 0) & (p8 == 1)).astype(np.uint8)
                + ((p8 == 0) & (p9 == 1)).astype(np.uint8)
                + ((p9 == 0) & (p2 == 1)).astype(np.uint8)
            )
            if step == 0:
                cond3 = (p2 * p4 * p6) == 0
                cond4 = (p4 * p6 * p8) == 0
            else:
                cond3 = (p2 * p4 * p8) == 0
                cond4 = (p2 * p6 * p8) == 0

            remove = (p1 == 1) & (neighbors >= 2) & (neighbors <= 6) & (transitions == 1) & cond3 & cond4
            if np.any(remove):
                img[1:-1, 1:-1][remove] = 0
                changed = True
        if not changed:
            break
    return img > 0


def is_thin_centerline_candidate(rgba_img: Image.Image, upscale_factor: int = 1) -> bool:
    """Return True if image consists of uniform thin dark strokes on a light/transparent bg."""
    arr = np.asarray(rgba_img.convert("RGBA"), dtype=np.uint8)
    alpha = arr[..., 3]
    lum = 0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]
    fg = (alpha >= 128) & (lum < 150.0)
    fg_ratio = float(fg.mean())
    if fg_ratio < 0.002 or fg_ratio > 0.22:
        return False

    edt = ndimage.distance_transform_edt(fg)
    fg_radii = edt[fg]
    if fg_radii.size < 16:
        return False
    p90 = float(np.percentile(fg_radii, 90))
    # Only use centerline if strokes are genuinely thin (<= 4.5 source px half-width)
    return p90 <= 4.5 * max(1, upscale_factor)


def _trace_skeleton_chains(skel: np.ndarray) -> list[list[tuple[int, int]]]:
    """Trace 8-connected skeleton pixels into maximal non-branching chains (y, x)."""
    h, w = skel.shape
    ys, xs = np.where(skel)
    if ys.size == 0:
        return []

    nodes = set(zip(ys.tolist(), xs.tolist()))
    nbrs_map: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for y, x in nodes:
        nbs = []
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy == 0 and dx == 0:
                    continue
                ny, nx = y + dy, x + dx
                if 0 <= ny < h and 0 <= nx < w and (ny, nx) in nodes:
                    nbs.append((ny, nx))
        nbrs_map[(y, x)] = nbs

    visited_edges: set[tuple[tuple[int, int], tuple[int, int]]] = set()
    chains: list[list[tuple[int, int]]] = []

    def _edge_key(a: tuple[int, int], b: tuple[int, int]) -> tuple[tuple[int, int], tuple[int, int]]:
        return (a, b) if a <= b else (b, a)

    # Start from endpoints (deg == 1) and junctions (deg >= 3)
    terminals = [pt for pt, nbs in nbrs_map.items() if len(nbs) != 2]
    for start in terminals:
        for nb in nbrs_map[start]:
            ek = _edge_key(start, nb)
            if ek in visited_edges:
                continue
            chain = [start, nb]
            visited_edges.add(ek)
            prev, curr = start, nb
            while len(nbrs_map[curr]) == 2:
                n0, n1 = nbrs_map[curr]
                nxt = n1 if n0 == prev else n0
                ek2 = _edge_key(curr, nxt)
                if ek2 in visited_edges:
                    break
                visited_edges.add(ek2)
                chain.append(nxt)
                prev, curr = curr, nxt
                if curr == start:
                    break
            if len(chain) >= 3:
                chains.append(chain)

    # Remaining closed loops (all deg == 2)
    for start in list(nodes):
        if len(nbrs_map[start]) != 2:
            continue
        for nb in nbrs_map[start]:
            ek = _edge_key(start, nb)
            if ek in visited_edges:
                continue
            chain = [start, nb]
            visited_edges.add(ek)
            prev, curr = start, nb
            while len(nbrs_map[curr]) == 2:
                n0, n1 = nbrs_map[curr]
                nxt = n1 if n0 == prev else n0
                ek2 = _edge_key(curr, nxt)
                if ek2 in visited_edges:
                    break
                visited_edges.add(ek2)
                chain.append(nxt)
                prev, curr = curr, nxt
                if curr == start:
                    break
            if len(chain) >= 4:
                chains.append(chain)

    return chains


def vectorize_centerline(
    rgba_img: Image.Image,
    curve_tol: float = 0.6,
) -> tuple[str, list[str], int]:
    """Trace thin dark strokes into clean cubic Bezier centerline SVG paths."""
    rgba = rgba_img.convert("RGBA")
    w, h = rgba.size
    arr = np.asarray(rgba, dtype=np.uint8)
    alpha = arr[..., 3]
    lum = 0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]
    fg = (alpha >= 128) & (lum < 150.0)

    has_transparency = int(alpha.min()) < 250
    edt = ndimage.distance_transform_edt(fg)
    skel = _zhang_suen_thin(fg)
    chains = _trace_skeleton_chains(skel)

    # Dominant stroke color
    if np.any(fg):
        fg_rgb = arr[fg, :3]
        med_rgb = np.median(fg_rgb, axis=0).round().astype(np.uint8)
        stroke_hex = f"#{int(med_rgb[0]):02x}{int(med_rgb[1]):02x}{int(med_rgb[2]):02x}"
    else:
        stroke_hex = "#111827"

    elements: list[str] = []
    if not has_transparency:
        elements.append(f'<rect x="0" y="0" width="{w}" height="{h}" fill="#ffffff"/>')

    for chain in chains:
        pts_xy = [(float(x) + 0.5, float(y) + 0.5) for y, x in chain]
        radii = [float(edt[y, x]) for y, x in chain]
        stroke_w = max(1.0, 2.0 * float(np.median(radii)))

        if len(pts_xy) >= 4:
            t1, t2 = _run_tangents(pts_xy)
            cubics = _fit_cubic(pts_xy, t1, t2, max(0.35, curve_tol))
            if cubics:
                segs: list[tuple[Any, ...]] = [("M", cubics[0][0][0], cubics[0][0][1])]
                for _, c1, c2, p3 in cubics:
                    segs.append(("C", c1[0], c1[1], c2[0], c2[1], p3[0], p3[1]))
                d = serialize_path((tuple(segs),))
            else:
                d = f"M {pts_xy[0][0]:.2f} {pts_xy[0][1]:.2f} " + " ".join(f"L {x:.2f} {y:.2f}" for x, y in pts_xy[1:])
        else:
            d = f"M {pts_xy[0][0]:.2f} {pts_xy[0][1]:.2f} " + " ".join(f"L {x:.2f} {y:.2f}" for x, y in pts_xy[1:])

        elements.append(
            f'<path d="{d}" fill="none" stroke="{stroke_hex}" stroke-width="{stroke_w:.2f}" '
            'stroke-linecap="round" stroke-linejoin="round"/>'
        )

    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}" shape-rendering="geometricPrecision">\n'
        + "\n".join(elements)
        + "\n</svg>"
    )
    palette = [stroke_hex] if has_transparency else ["#ffffff", stroke_hex]
    return svg, palette, len(elements)

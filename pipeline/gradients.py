"""Linear gradient detection & SVG <linearGradient> synthesis from source raster.

For each sufficiently large vector region whose interior pixels in the source
image vary smoothly and linearly (e.g., bus door glass, roof/hood shading,
sky/metal highlights), fits an optimal 2D linear RGB gradient and emits
<linearGradient gradientUnits="userSpaceOnUse"> definitions in <defs>.
"""

from __future__ import annotations

import math
import re
from typing import Any

import numpy as np
from matplotlib.path import Path as MplPath

FILL_ATTR_RE = re.compile(r'\bfill="([^"]+)"', re.IGNORECASE)


def _sample_region_interior(
    rings: list[list[tuple[float, float]]],
    bbox: tuple[float, float, float, float],
    img_w: int,
    img_h: int,
    grid_n: int = 20,
) -> np.ndarray | None:
    """Return (N, 2) float64 interior (x, y) coordinates inside outer ring minus holes."""
    if not rings or len(rings[0]) < 3:
        return None
    x0 = max(0, int(math.floor(bbox[0])) + 1)
    y0 = max(0, int(math.floor(bbox[1])) + 1)
    x1 = min(img_w - 1, int(math.ceil(bbox[2])) - 1)
    y1 = min(img_h - 1, int(math.ceil(bbox[3])) - 1)
    if x1 <= x0 + 2 or y1 <= y0 + 2:
        return None

    nx = min(grid_n, x1 - x0 + 1)
    ny = min(grid_n, y1 - y0 + 1)
    xs = np.linspace(x0, x1, nx)
    ys = np.linspace(y0, y1, ny)
    gx, gy = np.meshgrid(xs, ys)
    cand = np.column_stack([gx.ravel(), gy.ravel()])

    outer_path = MplPath(np.asarray(rings[0], dtype=np.float64))
    mask = outer_path.contains_points(cand)
    if len(rings) > 1:
        for hole in rings[1:]:
            if len(hole) >= 3:
                hole_path = MplPath(np.asarray(hole, dtype=np.float64))
                mask &= ~hole_path.contains_points(cand)

    pts = cand[mask]
    if len(pts) < 25:
        return None
    return pts


def _fit_linear_gradient(
    pts: np.ndarray,
    rgb_arr: np.ndarray,
) -> tuple[tuple[float, float], tuple[float, float], list[tuple[float, str]]] | None:
    """Fit RGB(x, y) ~ a*x + b*y + c; return (p0, p1, stops) if gradient beats flat fill."""
    h, w = rgb_arr.shape[:2]
    ix = np.clip(np.round(pts[:, 0]).astype(np.int32), 0, w - 1)
    iy = np.clip(np.round(pts[:, 1]).astype(np.int32), 0, h - 1)
    colors = rgb_arr[iy, ix].astype(np.float64)  # (N, 3)

    mean_col = colors.mean(axis=0)
    rmse_flat = float(np.sqrt(np.mean((colors - mean_col) ** 2)))
    if rmse_flat < 3.5:
        return None

    center = pts.mean(axis=0)
    dpts = pts - center  # (N, 2)
    X = np.column_stack([dpts, np.ones(len(pts), dtype=np.float64)])  # (N, 3)
    coeff, _, _, _ = np.linalg.lstsq(X, colors, rcond=None)
    pred = X @ coeff
    rmse_lin = float(np.sqrt(np.mean((colors - pred) ** 2)))

    # Must explain the color variation substantially better than flat fill
    if rmse_lin > 0.78 * rmse_flat or rmse_lin > 20.0:
        return None

    # Dominant gradient axis in (x, y) space
    grad_mat = coeff[:2, :]  # (2, 3)
    # First left singular vector of grad_mat gives the direction of maximum RGB change
    u_mat, s_vals, _ = np.linalg.svd(grad_mat, full_matrices=False)
    if s_vals[0] < 1e-6:
        return None
    u = u_mat[:, 0]
    u = u / max(float(np.linalg.norm(u)), 1e-9)

    proj = dpts @ u
    t0 = float(np.percentile(proj, 2.0))
    t1 = float(np.percentile(proj, 98.0))
    if t1 - t0 < 4.0:
        return None

    p0 = center + t0 * u
    p1 = center + t1 * u

    def _eval_hex(p: np.ndarray) -> str:
        dp = p - center
        c = dp[0] * coeff[0] + dp[1] * coeff[1] + coeff[2]
        r, g, b = (int(np.clip(round(v), 0, 255)) for v in c)
        return f"#{r:02x}{g:02x}{b:02x}"

    c0 = np.clip((p0 - center)[0] * coeff[0] + (p0 - center)[1] * coeff[1] + coeff[2], 0, 255)
    c1 = np.clip((p1 - center)[0] * coeff[0] + (p1 - center)[1] * coeff[1] + coeff[2], 0, 255)
    if float(np.linalg.norm(c1 - c0)) < 12.0:
        return None

    stops = [
        (0.0, _eval_hex(p0)),
        (0.5, _eval_hex(0.5 * (p0 + p1))),
        (1.0, _eval_hex(p1)),
    ]
    return (float(p0[0]), float(p0[1])), (float(p1[0]), float(p1[1])), stops


def apply_linear_gradients(
    elements: list[str],
    item_meta: list[Any],
    source_rgb: np.ndarray,
    min_area: float = 400.0,
) -> tuple[list[str], str]:
    """Detect smooth linear gradients in regions and return (updated_elements, defs_xml)."""
    img_h, img_w = source_rgb.shape[:2]
    grad_defs: list[str] = []
    out_elements: list[str] = []
    grad_idx = 0

    for elem, meta in zip(elements, item_meta):
        if meta is None or meta.has_transform or meta.area < min_area or not meta.rings:
            out_elements.append(elem)
            continue
        if not elem.lstrip().startswith(("<path", "<rect", "<circle", "<ellipse")):
            out_elements.append(elem)
            continue

        pts = _sample_region_interior(meta.rings, meta.bbox, img_w, img_h)
        if pts is None:
            out_elements.append(elem)
            continue

        fit = _fit_linear_gradient(pts, source_rgb)
        if fit is None:
            out_elements.append(elem)
            continue

        p0, p1, stops = fit
        grad_idx += 1
        gid = f"grad_{grad_idx}"
        stop_tags = "".join(
            f'<stop offset="{int(round(off * 100))}%" stop-color="{col}"/>'
            for off, col in stops
        )
        grad_defs.append(
            f'<linearGradient id="{gid}" gradientUnits="userSpaceOnUse" '
            f'x1="{p0[0]:.2f}" y1="{p0[1]:.2f}" x2="{p1[0]:.2f}" y2="{p1[1]:.2f}">'
            f"{stop_tags}</linearGradient>"
        )
        if FILL_ATTR_RE.search(elem):
            updated = FILL_ATTR_RE.sub(f'fill="url(#{gid})"', elem, count=1)
        else:
            updated = elem.replace("/>", f' fill="url(#{gid})"/>', 1)
        out_elements.append(updated)

    defs_xml = ""
    if grad_defs:
        defs_xml = "<defs>\n" + "\n".join(grad_defs) + "\n</defs>"
    return out_elements, defs_xml

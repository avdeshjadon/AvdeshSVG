"""Fast vectorized SLIC Superpixels + perceptual region regularization for artwork/photos.

Uses pure NumPy + SciPy (no OpenCV/scikit-image dependency) to group
high-frequency photo textures (skin grain, fabric noise, foliage) into
coherent perceptual color regions while preserving sharp object boundaries.
"""

from __future__ import annotations

import math

import numpy as np
from PIL import Image
from scipy import ndimage


def _rgb_to_lab_array(rgb: np.ndarray) -> np.ndarray:
    """Vectorized sRGB uint8/float [0..1] -> approximate CIE Lab (H, W, 3)."""
    lin = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    r, g, b = lin[..., 0], lin[..., 1], lin[..., 2]
    x = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047
    y = 0.2126729 * r + 0.7151522 * g + 0.0721750 * b
    z = (0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883

    eps = 216.0 / 24389.0
    kap = 24389.0 / 27.0
    fx = np.where(x > eps, np.cbrt(np.maximum(x, 0.0)), (kap * x + 16.0) / 116.0)
    fy = np.where(y > eps, np.cbrt(np.maximum(y, 0.0)), (kap * y + 16.0) / 116.0)
    fz = np.where(z > eps, np.cbrt(np.maximum(z, 0.0)), (kap * z + 16.0) / 116.0)

    L = 116.0 * fy - 16.0
    a = 500.0 * (fx - fy)
    bb = 200.0 * (fy - fz)
    return np.stack([L, a, bb], axis=-1)


def slic_superpixels(
    rgb_img: Image.Image,
    n_segments: int = 800,
    compactness: float = 16.0,
    n_iter: int = 5,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute SLIC superpixels on `rgb_img` in vectorized NumPy.

    Returns:
        labels: (H, W) int32 superpixel label map (0..K-1)
        mean_rgb: (K, 3) uint8 mean RGB color per superpixel
    """
    arr = np.asarray(rgb_img.convert("RGB"), dtype=np.float32) / 255.0
    h, w = arr.shape[:2]
    lab = _rgb_to_lab_array(arr)

    step = max(6, int(math.sqrt((h * w) / max(16, n_segments))))
    gy = np.arange(step // 2, h, step, dtype=np.int32)
    gx = np.arange(step // 2, w, step, dtype=np.int32)
    if len(gy) == 0:
        gy = np.array([h // 2], dtype=np.int32)
    if len(gx) == 0:
        gx = np.array([w // 2], dtype=np.int32)

    cy_grid, cx_grid = np.meshgrid(gy, gx, indexing="ij")
    cy = cy_grid.ravel()
    cx = cx_grid.ravel()
    k = len(cy)

    # Perturb centers to lowest-gradient pixel in 3x3 neighborhood
    grad = np.zeros((h, w), dtype=np.float32)
    grad[1:-1, 1:-1] = (
        np.sum((lab[1:-1, 2:] - lab[1:-1, :-2]) ** 2, axis=-1)
        + np.sum((lab[2:, 1:-1] - lab[:-2, 1:-1]) ** 2, axis=-1)
    )
    for idx in range(k):
        y0, y1 = max(0, cy[idx] - 1), min(h, cy[idx] + 2)
        x0, x1 = max(0, cx[idx] - 1), min(w, cx[idx] + 2)
        sub = grad[y0:y1, x0:x1]
        best = int(np.argmin(sub))
        dy, dx = divmod(best, x1 - x0)
        cy[idx] = y0 + dy
        cx[idx] = x0 + dx

    centers_lab = lab[cy, cx].copy()  # (K, 3)
    centers_y = cy.astype(np.float32)
    centers_x = cx.astype(np.float32)

    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    inv_s2 = 1.0 / float(step * step)
    m2 = float(compactness * compactness)

    labels = np.zeros((h, w), dtype=np.int32)
    best_dist = np.full((h, w), np.inf, dtype=np.float32)

    search = max(step, int(1.5 * step))
    for _ in range(max(1, n_iter)):
        best_dist.fill(np.inf)
        for idx in range(k):
            y0 = max(0, int(centers_y[idx]) - search)
            y1 = min(h, int(centers_y[idx]) + search + 1)
            x0 = max(0, int(centers_x[idx]) - search)
            x1 = min(w, int(centers_x[idx]) + search + 1)
            if y1 <= y0 or x1 <= x0:
                continue
            d_lab = np.sum((lab[y0:y1, x0:x1] - centers_lab[idx]) ** 2, axis=-1)
            d_xy = (yy[y0:y1, x0:x1] - centers_y[idx]) ** 2 + (xx[y0:y1, x0:x1] - centers_x[idx]) ** 2
            d = d_lab + m2 * inv_s2 * d_xy
            mask = d < best_dist[y0:y1, x0:x1]
            best_dist[y0:y1, x0:x1][mask] = d[mask]
            labels[y0:y1, x0:x1][mask] = idx

        counts = np.bincount(labels.ravel(), minlength=k).astype(np.float32)
        valid = counts > 0
        for ch in range(3):
            sums = np.bincount(labels.ravel(), weights=lab[..., ch].ravel(), minlength=k)
            centers_lab[valid, ch] = sums[valid] / counts[valid]
        centers_y[valid] = np.bincount(labels.ravel(), weights=yy.ravel(), minlength=k)[valid] / counts[valid]
        centers_x[valid] = np.bincount(labels.ravel(), weights=xx.ravel(), minlength=k)[valid] / counts[valid]

    # Compute mean RGB per superpixel
    counts = np.bincount(labels.ravel(), minlength=k).astype(np.float32)
    valid = counts > 0
    mean_rgb = np.zeros((k, 3), dtype=np.float32)
    rgb_u8 = np.asarray(rgb_img.convert("RGB"), dtype=np.float32)
    for ch in range(3):
        mean_rgb[valid, ch] = np.bincount(labels.ravel(), weights=rgb_u8[..., ch].ravel(), minlength=k)[valid] / counts[valid]

    return labels, np.clip(mean_rgb, 0, 255).round().astype(np.uint8)


def segment_artwork_regions(
    rgb_img: Image.Image,
    n_segments: int = 900,
    blend_strength: float = 0.55,
) -> Image.Image:
    """Apply edge-preserving SLIC superpixel regularization for photos/artwork.

    Blends flat/textured interiors toward their superpixel mean color while
    preserving sharp high-contrast edges (eyes, hair strands, crisp borders).
    """
    w, h = rgb_img.size
    max_dim = max(w, h)
    if max_dim < 64:
        return rgb_img

    # Run SLIC at <= 512px working resolution for speed (< 0.15s)
    work_scale = min(1.0, 512.0 / max_dim)
    if work_scale < 0.99:
        work_img = rgb_img.resize(
            (max(1, round(w * work_scale)), max(1, round(h * work_scale))),
            resample=Image.Resampling.BILINEAR,
        )
    else:
        work_img = rgb_img

    labels, mean_rgb = slic_superpixels(work_img, n_segments=n_segments, compactness=18.0, n_iter=4)
    seg_small = mean_rgb[labels]  # (hw, ww, 3)

    if work_scale < 0.99:
        seg_img = Image.fromarray(seg_small, mode="RGB").resize((w, h), resample=Image.Resampling.NEAREST)
        seg_arr = np.asarray(seg_img, dtype=np.float32)
    else:
        seg_arr = seg_small.astype(np.float32)

    orig_arr = np.asarray(rgb_img.convert("RGB"), dtype=np.float32)

    # Edge-preserving mask: keep strong local edges sharp, regularize noisy interiors
    gray = 0.299 * orig_arr[..., 0] + 0.587 * orig_arr[..., 1] + 0.114 * orig_arr[..., 2]
    gx = ndimage.sobel(gray, axis=1)
    gy = ndimage.sobel(gray, axis=0)
    edge_mag = np.hypot(gx, gy)
    # High edge -> low blend; flat/textured interior -> blend_strength
    alpha = blend_strength * np.exp(-((edge_mag / 45.0) ** 2))
    out = orig_arr * (1.0 - alpha[..., None]) + seg_arr * alpha[..., None]
    return Image.fromarray(np.clip(out, 0, 255).round().astype(np.uint8), mode="RGB")

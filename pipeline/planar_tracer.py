"""Planar Sub-Pixel Boundary Tracer (True Topological Partition + Gradient Refinement).

Replaces VTracer with a genuine planar partition pipeline:
1. Color quantization + CIELAB color unification + connected-component label map.
2. Smart speckle absorption into dominant neighboring regions (zero gaps).
3. Planar crack-edge graph extraction: every shared boundary between region A and
   region B is extracted ONCE, bounded by exact T-junction nodes (degree != 2).
4. Per-edge sub-pixel gradient snapping on `source_rgb`, adaptive corner-pinned
   smoothing, straight-line orthogonal locking, and Newton-Raphson cubic Bezier
   fitting (shared identically by both adjacent regions).
5. Region path assembly with hole detection (`evenodd`), primitive fitting, and
   linearGradient synthesis.
"""

from __future__ import annotations

from collections import defaultdict
import math
from typing import Any, Callable

import numpy as np
from PIL import Image
from scipy import ndimage
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components

from editor.curves import (
    _fit_cubic,
    _is_straight,
    _mul,
    _run_tangents,
    _simplify_run,
    fit_ring_subpath,
)
from editor.svgpath import Segment, Subpath, serialize_path
from pipeline.analyzer import ImageProfile
from pipeline.gradients import apply_linear_gradients
from pipeline.layer import PathItem, parse_path_item, try_convert_primitive


def _rgb_to_hex(c: tuple[int, int, int]) -> str:
    return f"#{c[0]:02x}{c[1]:02x}{c[2]:02x}"
from pipeline.outline import (
    CORNER_ANGLE_DEG,
    FITTER_CORNER_ANGLE_DEG,
    _resample_open,
    _smooth_polyline,
    collapse_straight_cubics,
    compute_gradient_map,
    lock_straight_runs,
    macro_corner_indices,
    open_corner_indices,
    ring_area_and_perim,
    smooth_ring,
    subpixel_refine_ring,
)


def _rgb_to_oklab_arr(rgb: np.ndarray) -> np.ndarray:
    """Vectorized sRGB uint8 (N, 3) -> perceptual Oklab (N, 3) float32."""
    c = rgb.astype(np.float32) / 255.0
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    m_lms = np.array(
        [
            [0.4122214708, 0.5363325363, 0.0514459929],
            [0.2119034982, 0.6806995451, 0.1073969566],
            [0.0883024619, 0.2817188376, 0.6299787005],
        ],
        dtype=np.float32,
    )
    lms = np.cbrt(np.maximum(0.0, lin @ m_lms.T))
    m_ok = np.array(
        [
            [0.2104542553, 0.7936177850, -0.0040720468],
            [1.9779984951, -2.4285922050, 0.4505937099],
            [0.0259040371, 0.7827717662, -0.8086757660],
        ],
        dtype=np.float32,
    )
    return lms @ m_ok.T


def _oklab_to_rgb_arr(oklab: np.ndarray) -> np.ndarray:
    """Vectorized perceptual Oklab (N, 3) float32 -> sRGB uint8 (N, 3)."""
    m_inv_ok = np.array(
        [
            [1.0, 0.3963377774, 0.2158037573],
            [1.0, -0.1055613458, -0.0638541728],
            [1.0, -0.0894841775, -1.2914855480],
        ],
        dtype=np.float32,
    )
    lms_c = oklab @ m_inv_ok.T
    lms = lms_c * lms_c * lms_c
    m_inv_lms = np.array(
        [
            [4.0767416621, -3.3077115913, 0.2309699292],
            [-1.2684380046, 2.6097574011, -0.3413193965],
            [-0.0041960863, -0.7034186147, 1.7076147010],
        ],
        dtype=np.float32,
    )
    lin = np.clip(lms @ m_inv_lms.T, 0.0, 1.0)
    srgb = np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * np.power(lin, 1.0 / 2.4) - 0.055)
    return np.clip(np.round(srgb * 255.0), 0, 255).astype(np.uint8)


def _rgb_to_lab_arr(rgb: np.ndarray) -> np.ndarray:
    """Vectorized sRGB uint8 (N, 3) -> CIE Lab (N, 3) float32."""
    c = rgb.astype(np.float32) / 255.0
    mask = c > 0.04045
    lin = np.where(mask, ((c + 0.055) / 1.055) ** 2.4, c / 12.92)
    m = np.array(
        [
            [0.4124564, 0.3575761, 0.1804375],
            [0.2126729, 0.7151522, 0.0721750],
            [0.0193339, 0.1191920, 0.9503041],
        ],
        dtype=np.float32,
    )
    xyz = lin @ m.T
    xyz /= np.array([0.95047, 1.00000, 1.08883], dtype=np.float32)
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16.0 / 116.0)
    L = 116.0 * f[:, 1] - 16.0
    a = 500.0 * (f[:, 0] - f[:, 1])
    b = 200.0 * (f[:, 1] - f[:, 2])
    return np.stack([L, a, b], axis=-1)


def _smooth_for_quantization(rgb: np.ndarray) -> np.ndarray:
    """Edge-preserving bilateral smoothing to eliminate JPEG/gradient fragmentation."""
    try:
        import cv2
        # Two fast bilateral passes flatten flat/gradient noise while keeping sharp edges crisp
        s1 = cv2.bilateralFilter(rgb, d=7, sigmaColor=28, sigmaSpace=7)
        return cv2.bilateralFilter(s1, d=5, sigmaColor=22, sigmaSpace=5)
    except Exception:
        from PIL import ImageFilter
        return np.asarray(Image.fromarray(rgb, mode="RGB").filter(ImageFilter.MedianFilter(size=3)), dtype=np.uint8)


def _merge_color_families_rag(
    labels: np.ndarray,
    lab_img: np.ndarray,
    fg_mask: np.ndarray,
    family_de: float = 11.5,
    edge_de: float = 11.0,
) -> np.ndarray:
    """Merge adjacent regions belonging to the same color family unless separated by a sharp edge."""
    max_id = int(labels.max())
    if max_id < 2:
        return labels

    areas = np.bincount(labels.ravel(), minlength=max_id + 1)
    l_sum = np.bincount(labels.ravel(), weights=lab_img[:, :, 0].ravel(), minlength=max_id + 1)
    a_sum = np.bincount(labels.ravel(), weights=lab_img[:, :, 1].ravel(), minlength=max_id + 1)
    b_sum = np.bincount(labels.ravel(), weights=lab_img[:, :, 2].ravel(), minlength=max_id + 1)

    valid = areas > 0
    mean_lab = np.zeros((max_id + 1, 3), dtype=np.float32)
    mean_lab[valid, 0] = l_sum[valid] / areas[valid]
    mean_lab[valid, 1] = a_sum[valid] / areas[valid]
    mean_lab[valid, 2] = b_sum[valid] / areas[valid]

    # Collect adjacent foreground region pairs and their pixel-level boundary contrast
    b_h = (labels[:, 1:] != labels[:, :-1]) & (labels[:, 1:] > 0) & (labels[:, :-1] > 0)
    b_v = (labels[1:, :] != labels[:-1, :]) & (labels[1:, :] > 0) & (labels[:-1, :] > 0)

    pairs_a: list[np.ndarray] = []
    pairs_b: list[np.ndarray] = []
    pairs_de: list[np.ndarray] = []

    if np.any(b_h):
        la = labels[:, :-1][b_h]
        lb = labels[:, 1:][b_h]
        de_h = np.linalg.norm(lab_img[:, :-1][b_h] - lab_img[:, 1:][b_h], axis=1)
        pairs_a.append(np.minimum(la, lb))
        pairs_b.append(np.maximum(la, lb))
        pairs_de.append(de_h)

    if np.any(b_v):
        la = labels[:-1, :][b_v]
        lb = labels[1:, :][b_v]
        de_v = np.linalg.norm(lab_img[:-1, :][b_v] - lab_img[1:, :][b_v], axis=1)
        pairs_a.append(np.minimum(la, lb))
        pairs_b.append(np.maximum(la, lb))
        pairs_de.append(de_v)

    if not pairs_a:
        return labels

    pa = np.concatenate(pairs_a)
    pb = np.concatenate(pairs_b)
    pde = np.concatenate(pairs_de)

    # Encode unique (a, b) edge keys and compute mean boundary contrast per pair
    stride = np.int64(max_id + 1)
    keys = pa.astype(np.int64) * stride + pb.astype(np.int64)
    order = np.argsort(keys)
    s_keys = keys[order]
    s_de = pde[order]
    uniq_k, idx_start, counts_k = np.unique(s_keys, return_index=True, return_counts=True)
    sum_de = np.add.reduceat(s_de, idx_start)
    mean_bde = sum_de / np.maximum(counts_k, 1)

    # Union-Find merge for pairs in the same color family with no sharp edge
    parent = np.arange(max_id + 1, dtype=np.int32)

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = int(parent[x])
        return x

    for k_val, b_de in zip(uniq_k.tolist(), mean_bde.tolist()):
        a = int(k_val // stride)
        b = int(k_val % stride)
        if a <= 0 or b <= 0:
            continue
        reg_de = float(np.linalg.norm(mean_lab[a] - mean_lab[b]))
        # Dark near-neutral colors (outline shades) merge more generously
        both_dark = (
            mean_lab[a, 0] < 32.0
            and mean_lab[b, 0] < 32.0
            and math.hypot(float(mean_lab[a, 1]), float(mean_lab[a, 2])) < 20.0
            and math.hypot(float(mean_lab[b, 1]), float(mean_lab[b, 2])) < 20.0
        )
        eff_fam = family_de * 1.45 if both_dark else family_de
        eff_edge = edge_de * 1.35 if both_dark else edge_de
        if reg_de <= eff_fam and b_de <= eff_edge:
            ra, rb = _find(a), _find(b)
            if ra != rb:
                # Merge smaller into larger
                if areas[ra] < areas[rb]:
                    ra, rb = rb, ra
                parent[rb] = ra
                areas[ra] += areas[rb]

    # Flatten Union-Find and remap labels
    lut = np.zeros(max_id + 1, dtype=np.int32)
    for i in range(1, max_id + 1):
        lut[i] = _find(i)
    return np.where(fg_mask, lut[labels], 0)


def build_region_label_map(
    rgba: Image.Image,
    profile: ImageProfile,
    grad_map: np.ndarray | None = None,
) -> tuple[np.ndarray, dict[int, tuple[int, int, int]], dict[int, int]]:
    """Color-cube balanced MedianCut (~17-20 palette colors) + Strong Potts MRF spatial smoothing
    + thin-ribbon suppression.

    Returns:
        labels: (H, W) int32 array where 0 = transparent background, 1..K = contiguous regions.
        region_colors: dict mapping region_id -> canonical palette (r, g, b).
        region_areas: dict mapping region_id -> pixel area.
    """
    arr = np.asarray(rgba.convert("RGBA"), dtype=np.uint8)
    h, w, _ = arr.shape
    rgb = arr[:, :, :3]
    alpha = arr[:, :, 3]
    fg_mask = alpha >= 96
    if not np.any(fg_mask):
        return np.zeros((h, w), dtype=np.int32), {}, {}

    scale = max(0.6, min(4.0, max(w, h) / 1000.0))
    prof_max = int(getattr(profile, "max_colors", 48) or 48)
    max_colors = max(12, min(48, prof_max))
    delta_e_thresh = max(1.0, float(getattr(profile, "delta_e_threshold", 2.0) or 2.0))
    merge_de = max(10.0, delta_e_thresh * 6.0)

    # Edge-preserving bilateral pre-smooth before quantization
    smooth_rgb = _smooth_for_quantization(rgb)
    if grad_map is None:
        grad_map = compute_gradient_map(rgb)

    # Extract palette ONLY from flat interior pixels (ignores anti-aliased border mixtures!)
    fg_grads = grad_map[fg_mask]
    g_thresh = float(np.percentile(fg_grads, 65)) if fg_grads.size > 0 else 15.0
    interior_mask = fg_mask & (grad_map <= max(10.0, g_thresh))
    if int(interior_mask.sum()) < 64:
        interior_mask = fg_mask

    # Color-cube balanced sampling so small distinct colors (e.g. red roof lights) are preserved
    interior_pixels = smooth_rgb[interior_mask]
    buckets = (interior_pixels // 16).astype(np.int32)
    b_keys = buckets[:, 0] * 256 + buckets[:, 1] * 16 + buckets[:, 2]
    order_b = np.argsort(b_keys, kind="mergesort")
    sorted_keys = b_keys[order_b]
    sorted_pix = interior_pixels[order_b]
    _, starts, counts_k = np.unique(sorted_keys, return_index=True, return_counts=True)
    balanced_chunks: list[np.ndarray] = []
    for st, cnt_k in zip(starts.tolist(), counts_k.tolist()):
        if cnt_k < 8:
            continue
        take = min(cnt_k, 128)
        stride_k = max(1, cnt_k // take)
        balanced_chunks.append(sorted_pix[st : st + cnt_k : stride_k][:take])
    balanced_pix = np.vstack(balanced_chunks) if balanced_chunks else interior_pixels[:4096]

    side = int(math.ceil(math.sqrt(len(balanced_pix))))
    padded = np.zeros((side * side, 3), dtype=np.uint8)
    padded[: len(balanced_pix)] = balanced_pix
    if len(balanced_pix) < side * side:
        padded[len(balanced_pix) :] = balanced_pix[0]
    sample_img = Image.fromarray(padded.reshape(side, side, 3), mode="RGB")
    q_sample = sample_img.quantize(colors=max_colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    raw_pal = np.asarray(q_sample.getpalette(), dtype=np.uint8).reshape(-1, 3)
    s_idx = np.asarray(q_sample, dtype=np.int32).ravel()[: len(balanced_pix)]
    uniq_b, counts_b = np.unique(s_idx, return_counts=True)

    # Merge perceptually similar palette bins (dark outlines merge more aggressively)
    ordered = sorted(zip(uniq_b.tolist(), counts_b.tolist()), key=lambda kv: -kv[1])
    kept_labs: list[np.ndarray] = []
    kept_rgbs: list[tuple[int, int, int]] = []
    for b, cnt in ordered:
        if cnt < 2:
            continue
        c_rgb = raw_pal[b]
        lab = _rgb_to_lab_arr(c_rgb[None, :])[0]
        is_dark = float(lab[0]) < 34.0 and float(math.hypot(lab[1], lab[2])) < 22.0
        eff_de = merge_de * 1.55 if is_dark else merge_de
        if any(float(np.linalg.norm(lab - klab)) <= eff_de for klab in kept_labs):
            continue
        kept_labs.append(lab)
        kept_rgbs.append((int(c_rgb[0]), int(c_rgb[1]), int(c_rgb[2])))

    if not kept_rgbs:
        c0 = raw_pal[0]
        kept_rgbs = [(int(c0[0]), int(c0[1]), int(c0[2]))]

    # Seed K-Means in Oklab from color-cube balanced MedianCut (rastertrace quantize.js style)
    kept_ok = _rgb_to_oklab_arr(np.asarray(kept_rgbs, dtype=np.uint8))
    sample_ok = _rgb_to_oklab_arr(balanced_pix)
    for _ in range(6):
        d2_s = ((sample_ok[:, None, :] - kept_ok[None, :, :]) ** 2).sum(axis=2)
        assign = np.argmin(d2_s, axis=1)
        new_ok = kept_ok.copy()
        for ci in range(len(kept_ok)):
            m = assign == ci
            if np.any(m):
                new_ok[ci] = sample_ok[m].mean(axis=0)
        if np.allclose(new_ok, kept_ok, atol=1e-4):
            break
        kept_ok = new_ok
    refined_u8 = _oklab_to_rgb_arr(kept_ok)
    kept_rgbs = [(int(r), int(g), int(b)) for r, g, b in refined_u8.tolist()]

    # Assign every foreground pixel to its nearest kept canonical color in perceptual Oklab
    fg_ok = _rgb_to_oklab_arr(smooth_rgb[fg_mask])
    nearest = np.empty(len(fg_ok), dtype=np.int32)
    chunk = 131072
    for start in range(0, len(fg_ok), chunk):
        sl = fg_ok[start : start + chunk]
        d2 = ((sl[:, None, :] - kept_ok[None, :, :]) ** 2).sum(axis=2)
        nearest[start : start + chunk] = np.argmin(d2, axis=1) + 1

    color_ids = np.zeros((h, w), dtype=np.int32)
    color_ids[fg_mask] = nearest

    # Strong Potts / MRF spatial regularization in perceptual Oklab (0.014 in Oklab^2 ~= 1400 in RGB^2)
    lam = 0.014
    fg_ok_img = np.zeros((h, w, 3), dtype=np.float32)
    fg_ok_img[fg_mask] = fg_ok
    for _ in range(4):
        c_up = np.roll(color_ids, 1, axis=0)
        c_dn = np.roll(color_ids, -1, axis=0)
        c_lf = np.roll(color_ids, 1, axis=1)
        c_rt = np.roll(color_ids, -1, axis=1)
        cur_c = np.clip(color_ids - 1, 0, len(kept_rgbs) - 1)
        cur_ok = kept_ok[cur_c]
        cur_d2 = ((fg_ok_img - cur_ok) ** 2).sum(axis=2)
        cur_agree = (
            (c_up == color_ids).astype(np.float32)
            + (c_dn == color_ids).astype(np.float32)
            + (c_lf == color_ids).astype(np.float32)
            + (c_rt == color_ids).astype(np.float32)
        )
        best_e = cur_d2 + lam * (4.0 - cur_agree)
        best_c = color_ids.copy()
        for nbr_arr in (c_up, c_dn, c_lf, c_rt):
            cand_valid = fg_mask & (nbr_arr > 0) & (nbr_arr != best_c)
            if not np.any(cand_valid):
                continue
            nc_idx = np.clip(nbr_arr - 1, 0, len(kept_rgbs) - 1)
            nc_ok = kept_ok[nc_idx]
            nc_d2 = ((fg_ok_img - nc_ok) ** 2).sum(axis=2)
            nc_agree = (
                (c_up == nbr_arr).astype(np.float32)
                + (c_dn == nbr_arr).astype(np.float32)
                + (c_lf == nbr_arr).astype(np.float32)
                + (c_rt == nbr_arr).astype(np.float32)
            )
            nc_e = nc_d2 + lam * (4.0 - nc_agree)
            better = cand_valid & (nc_e < best_e)
            best_e = np.where(better, nc_e, best_e)
            best_c = np.where(better, nbr_arr, best_c)
        if np.array_equal(best_c, color_ids):
            break
        color_ids = best_c

    # V-tip-preserving isolated-pixel cleanup
    c_up = np.roll(color_ids, 1, axis=0)
    c_dn = np.roll(color_ids, -1, axis=0)
    c_lf = np.roll(color_ids, 1, axis=1)
    c_rt = np.roll(color_ids, -1, axis=1)
    same_nbrs = (
        (c_up == color_ids).astype(np.int32)
        + (c_dn == color_ids).astype(np.int32)
        + (c_lf == color_ids).astype(np.int32)
        + (c_rt == color_ids).astype(np.int32)
    )
    iso = fg_mask & (color_ids > 0) & (same_nbrs <= 1)
    if np.any(iso):
        iy, ix = np.where(iso)
        for y, x in zip(iy.tolist(), ix.tolist()):
            cands = [int(c_up[y, x]), int(c_dn[y, x]), int(c_lf[y, x]), int(c_rt[y, x])]
            fg_c = [c for c in cands if c > 0 and c != color_ids[y, x]]
            if fg_c:
                color_ids[y, x] = max(set(fg_c), key=fg_c.count)

    # Connected-component labeling per unique color_id (4-connectivity)
    labels = np.zeros((h, w), dtype=np.int32)
    region_color_id: dict[int, int] = {}
    next_id = 1
    struct4 = np.array([[0, 1, 0], [1, 1, 1], [0, 1, 0]], dtype=np.int32)
    for cid in np.unique(color_ids):
        if cid == 0:
            continue
        comp, num = ndimage.label(color_ids == cid, structure=struct4)
        nz = comp > 0
        labels[nz] = comp[nz] + (next_id - 1)
        for k in range(next_id, next_id + num):
            region_color_id[k] = int(cid)
        next_id += num

    if next_id <= 1:
        return labels, {}, {}

    # Absorb tiny speckles & thin 1-3px anti-aliased border ribbons
    areas = np.bincount(labels.ravel())
    base_speckle = float(getattr(profile, "min_speckle_area", 4.0) or 4.0)
    min_speckle = max(24, int(round(base_speckle * scale * scale * 9.0)))

    for pass_idx in range(6):
        is_small = np.zeros_like(labels, dtype=bool)
        small_ids = np.where((areas > 0) & (areas < min_speckle))[0]
        small_ids = small_ids[small_ids != 0]
        if small_ids.size > 0:
            is_small |= np.isin(labels, small_ids)

        if pass_idx < 2:
            b_h = labels[:, 1:] != labels[:, :-1]
            b_v = labels[1:, :] != labels[:-1, :]
            perim_arr = np.zeros(len(areas), dtype=np.int32)
            np.add.at(perim_arr, labels[:, 1:][b_h], 1)
            np.add.at(perim_arr, labels[:, :-1][b_h], 1)
            np.add.at(perim_arr, labels[1:, :][b_v], 1)
            np.add.at(perim_arr, labels[:-1, :][b_v], 1)
            max_ribbon_area = int(round(1600 * scale * scale))
            thin_mask = (
                (areas > 0)
                & (areas < max_ribbon_area)
                & (perim_arr > 0)
                & ((areas / np.maximum(perim_arr, 1)) < 1.45 * scale)
            )
            thin_ids = np.where(thin_mask)[0]
            thin_ids = thin_ids[thin_ids != 0]
            if thin_ids.size > 0:
                is_small |= np.isin(labels, thin_ids)

        if not np.any(is_small):
            break
        up = np.roll(labels, 1, axis=0)
        dn = np.roll(labels, -1, axis=0)
        lf = np.roll(labels, 1, axis=1)
        rt = np.roll(labels, -1, axis=1)
        ys, xs = np.where(is_small)
        for y, x in zip(ys.tolist(), xs.tolist()):
            cands = [int(up[y, x]), int(dn[y, x]), int(lf[y, x]), int(rt[y, x])]
            valid = [c for c in cands if c > 0 and c != labels[y, x] and areas[c] >= min_speckle]
            if valid:
                labels[y, x] = max(set(valid), key=valid.count)
            else:
                diff = [c for c in cands if c > 0 and c != labels[y, x]]
                if diff:
                    labels[y, x] = max(set(diff), key=diff.count)
        areas = np.bincount(labels.ravel())

    region_colors: dict[int, tuple[int, int, int]] = {}
    region_areas: dict[int, int] = {}
    for rid in np.unique(labels).tolist():
        if rid == 0:
            continue
        cnt = int(areas[rid])
        if cnt <= 0:
            continue
        cid = region_color_id.get(rid, 0)
        if 1 <= cid <= len(kept_rgbs):
            region_areas[rid] = cnt
            region_colors[rid] = kept_rgbs[cid - 1]

    return labels, region_colors, region_areas


def _extract_planar_chains(
    labels: np.ndarray,
) -> tuple[list[dict[str, Any]], dict[int, list[tuple[int, bool]]]]:
    """Extract maximal topological boundary chains between T-junction nodes.

    Every crack edge between two distinct labels is extracted ONCE.
    Returns:
        chains: list of {pts, left, right, closed}
        region_chains: dict[region_id -> list of (chain_idx, forward_bool)]
            where walking the chain in that direction keeps `region_id` on the RIGHT
            (matching screen-space clockwise outer / CCW hole convention).
    """
    h, w = labels.shape
    pad = np.zeros((h + 2, w + 2), dtype=np.int32)
    pad[1 : h + 1, 1 : w + 1] = labels

    # Directed unit crack segments keeping `right` region on the right side in screen coords (x right, y down):
    # Horizontal crack at y (0..h), x (0..w-1): top=pad[y, x+1], bot=pad[y+1, x+1].
    # Moving (x,y)->(x+1,y): RIGHT side is bottom (bot), LEFT side is top (top).
    # Vertical crack at y (0..h-1), x (0..w): left=pad[y+1, x], right=pad[y+1, x+1].
    # Moving (x,y)->(x,y+1): RIGHT side is left (left), LEFT side is right (right).
    adj: dict[tuple[int, int], list[tuple[tuple[int, int], int, int, int]]] = defaultdict(list)
    edges: list[tuple[tuple[int, int], tuple[int, int], int, int]] = []

    # Horizontal cracks
    top = pad[:-1, 1:-1]
    bot = pad[1:, 1:-1]
    hy, hx = np.where(top != bot)
    for y, x in zip(hy.tolist(), hx.tolist()):
        u = (x, y)
        v = (x + 1, y)
        r_left = int(top[y, x])
        r_right = int(bot[y, x])
        eid = len(edges)
        edges.append((u, v, r_left, r_right))
        adj[u].append((v, eid, r_left, r_right))
        adj[v].append((u, eid, r_right, r_left))

    # Vertical cracks
    lf = pad[1:-1, :-1]
    rt = pad[1:-1, 1:]
    vy, vx = np.where(lf != rt)
    for y, x in zip(vy.tolist(), vx.tolist()):
        u = (x, y)
        v = (x, y + 1)
        r_left = int(rt[y, x])
        r_right = int(lf[y, x])
        eid = len(edges)
        edges.append((u, v, r_left, r_right))
        adj[u].append((v, eid, r_left, r_right))
        adj[v].append((u, eid, r_right, r_left))

    if not edges:
        return [], {}

    visited = [False] * len(edges)
    nodes = {pt for pt, nbrs in adj.items() if len(nbrs) != 2}

    chains: list[dict[str, Any]] = []
    region_chains: dict[int, list[tuple[int, bool]]] = defaultdict(list)

    def _trace_chain(
        start_pt: tuple[int, int],
        first_nbr: tuple[tuple[int, int], int, int, int],
        stop_at_nodes: bool,
    ) -> None:
        v_next, eid, r_left, r_right = first_nbr
        visited[eid] = True
        pts: list[tuple[float, float]] = [(float(start_pt[0]), float(start_pt[1])), (float(v_next[0]), float(v_next[1]))]
        cur = v_next
        prev = start_pt
        closed = False

        while True:
            if stop_at_nodes and cur in nodes:
                break
            if not stop_at_nodes and cur == start_pt:
                closed = True
                break
            # Pick the unvisited continuation edge matching the same (r_left, r_right) pair
            picked = None
            for nxt, n_eid, nl, nr in adj[cur]:
                if not visited[n_eid] and nl == r_left and nr == r_right:
                    picked = (nxt, n_eid)
                    break
            if picked is None:
                if cur == start_pt:
                    closed = True
                break
            nxt, n_eid = picked
            visited[n_eid] = True
            pts.append((float(nxt[0]), float(nxt[1])))
            prev, cur = cur, nxt

        if closed and len(pts) > 2 and pts[0] == pts[-1]:
            pts.pop()

        cidx = len(chains)
        chains.append({
            "pts": pts,
            "left": r_left,
            "right": r_right,
            "closed": closed,
        })
        if r_right > 0:
            region_chains[r_right].append((cidx, True))
        if r_left > 0:
            region_chains[r_left].append((cidx, False))

    # 1. Trace all open chains starting from topological nodes (deg != 2)
    for node in sorted(nodes):
        for nbr in adj[node]:
            if not visited[nbr[1]]:
                _trace_chain(node, nbr, stop_at_nodes=True)

    # 2. Trace remaining closed loops (all vertices deg == 2)
    for pt, nbrs in adj.items():
        for nbr in nbrs:
            if not visited[nbr[1]]:
                _trace_chain(pt, nbr, stop_at_nodes=False)

    return chains, region_chains


def _fit_open_chain(
    pts: list[tuple[float, float]],
    grad_map: np.ndarray | None,
    scale: float,
    curve_tol: float,
    smooth_sigma: float,
) -> list[Segment]:
    """Sub-pixel refine + corner-pinned smooth + Bezier fit an open chain."""
    if len(pts) <= 2:
        return [("L", float(pts[-1][0]), float(pts[-1][1]))]

    p_start = pts[0]
    p_end = pts[-1]

    work = list(pts)
    min_arm = max(4.5 * scale, 5.0)
    # Detect sharp internal corners BEFORE sub-pixel shift so corners stay crisp
    internal_corners = open_corner_indices(work, corner_angle=CORNER_ANGLE_DEG, min_arm=min_arm)
    corner_set = set(internal_corners)

    if grad_map is not None and len(work) >= 4:
        # Sub-pixel refine interior non-corner vertices while pinning endpoints & corners
        refined = subpixel_refine_ring(work, grad_map, max_shift=min(1.25, 1.0 * scale))
        work = [
            work[i] if (i == 0 or i == len(work) - 1 or i in corner_set) else refined[i]
            for i in range(len(work))
        ]

    step = max(1.0, 1.35 * scale)
    # Detect soft gradient bands (low image gradient along chain) -> smooth & straighten more strongly
    is_soft_gradient = False
    if grad_map is not None and len(work) >= 4:
        gh, gw = grad_map.shape
        wy = np.clip(np.round([p[1] for p in work]).astype(np.int32), 0, gh - 1)
        wx = np.clip(np.round([p[0] for p in work]).astype(np.int32), 0, gw - 1)
        if float(grad_map[wy, wx].mean()) < 16.0:
            is_soft_gradient = True

    if is_soft_gradient:
        eff_sigma = smooth_sigma * 1.50 * scale
        tol = max(0.55, curve_tol * 1.25 * scale)
        straight_tol = max(0.75, 0.90 * scale)
    else:
        eff_sigma = (smooth_sigma * 0.85 if grad_map is not None else smooth_sigma) * scale
        tol = max(0.35, curve_tol * 0.9 * scale)
        straight_tol = max(0.45, 0.55 * scale)

    breaks = [0] + internal_corners + [len(work) - 1]
    all_segs: list[Segment] = []
    for bi in range(len(breaks) - 1):
        i0, i1 = breaks[bi], breaks[bi + 1]
        sub = work[i0 : i1 + 1]
        if len(sub) < 2:
            continue
        sub_end = sub[-1]
        if len(sub) == 2:
            all_segs.append(("L", float(sub_end[0]), float(sub_end[1])))
            continue
        arr = np.asarray(sub, dtype=np.float64)
        resamp, length = _resample_open(arr, step)
        sg = min(eff_sigma, length / 6.0)
        sm_arr = _smooth_polyline(resamp, sg, step, closed=False)
        sm = [(float(x), float(y)) for x, y in sm_arr]
        sm[0] = sub[0]
        sm[-1] = sub_end

        run = _simplify_run(sm, tol * 0.25)
        if len(run) <= 2 or _is_straight(run, tol * 0.72):
            all_segs.append(("L", float(sub_end[0]), float(sub_end[1])))
            continue

        t1, t2 = _run_tangents(run)
        cubics = _fit_cubic(run, t1, t2, tol)
        sub_segs: list[Segment] = []
        for _, c1, c2, p3 in cubics:
            sub_segs.append(("C", float(c1[0]), float(c1[1]), float(c2[0]), float(c2[1]), float(p3[0]), float(p3[1])))
        if sub_segs and sub_segs[-1][0] == "C":
            last = sub_segs[-1]
            sub_segs[-1] = ("C", last[1], last[2], last[3], last[4], float(sub_end[0]), float(sub_end[1]))
        collapsed = collapse_straight_cubics(
            (("M", float(sub[0][0]), float(sub[0][1])),) + tuple(sub_segs),
            straight_tol=straight_tol,
        )
        all_segs.extend(collapsed[1:])

    return all_segs if all_segs else [("L", float(p_end[0]), float(p_end[1]))]


def _fit_closed_chain(
    pts: list[tuple[float, float]],
    grad_map: np.ndarray | None,
    scale: float,
    curve_tol: float,
    smooth_sigma: float,
) -> Subpath:
    """Sub-pixel refine + corner-pinned smooth + straight-lock + Bezier fit a closed loop."""
    if len(pts) < 4:
        segs: list[Segment] = [("M", float(pts[0][0]), float(pts[0][1]))]
        for x, y in pts[1:]:
            segs.append(("L", float(x), float(y)))
        segs.append(("Z",))
        return tuple(segs)

    work = subpixel_refine_ring(pts, grad_map, max_shift=min(1.25, 1.0 * scale)) if grad_map is not None else pts
    step = max(1.0, 1.35 * scale)
    min_arm = max(5.0 * scale, 6.0)
    corners = macro_corner_indices(work, corner_angle=CORNER_ANGLE_DEG, min_arm=min_arm)
    eff_sigma = (smooth_sigma * 0.80 if grad_map is not None else smooth_sigma) * scale
    sm, sm_corners = smooth_ring(work, corners, eff_sigma, step)
    sm, sm_corners = lock_straight_runs(
        sm,
        sm_corners,
        line_tol=max(0.35, 0.45 * scale),
        min_len=max(16.0, 16.0 * scale),
    )
    tol = max(0.35, curve_tol * 0.9 * scale)
    sp = fit_ring_subpath(sm, tol=tol, break_indices=sm_corners, corner_angle=FITTER_CORNER_ANGLE_DEG)
    return collapse_straight_cubics(sp, straight_tol=max(0.45, 0.55 * scale))


def _reverse_segments(start_pt: tuple[float, float], segs: list[Segment]) -> tuple[tuple[float, float], list[Segment]]:
    """Return exact geometric reverse of an open segment list."""
    pts_seq: list[tuple[tuple[float, float], Segment]] = []
    cur = start_pt
    for seg in segs:
        pts_seq.append((cur, seg))
        if seg[0] == "L":
            cur = (float(seg[1]), float(seg[2]))
        elif seg[0] == "C":
            cur = (float(seg[5]), float(seg[6]))

    rev_segs: list[Segment] = []
    for prev_pt, seg in reversed(pts_seq):
        if seg[0] == "L":
            rev_segs.append(("L", float(prev_pt[0]), float(prev_pt[1])))
        elif seg[0] == "C":
            rev_segs.append((
                "C",
                float(seg[3]), float(seg[4]),
                float(seg[1]), float(seg[2]),
                float(prev_pt[0]), float(prev_pt[1]),
            ))
    return cur, rev_segs


def _reverse_subpath(sp: Subpath) -> Subpath:
    """Reverse orientation of a closed Subpath."""
    if not sp or sp[0][0] != "M":
        return sp
    start = (float(sp[0][1]), float(sp[0][2]))
    body = [s for s in sp[1:] if s[0] != "Z"]
    if not body:
        return sp
    new_start, rev_body = _reverse_segments(start, body)
    return (("M", float(new_start[0]), float(new_start[1])),) + tuple(rev_body) + (("Z",),)


def _assemble_region_subpaths(
    chain_refs: list[tuple[int, bool]],
    fitted_chains: list[dict[str, Any]],
) -> tuple[Subpath, ...]:
    """Stitch directed edge chains belonging to one region into closed Subpaths."""
    subpaths: list[Subpath] = []
    open_edges: list[tuple[tuple[float, float], tuple[float, float], list[Segment]]] = []

    for cidx, fwd in chain_refs:
        fc = fitted_chains[cidx]
        if fc["closed"]:
            if fc.get("skip"):
                continue
            sp = fc["sp_fwd"] if fwd else fc["sp_rev"]
            subpaths.append(sp)
        else:
            if fwd:
                open_edges.append((fc["start"], fc["end"], fc["segs_fwd"]))
            else:
                open_edges.append((fc["end"], fc["start"], fc["segs_rev"]))

    if open_edges:
        # Stitch open edges into closed loops by matching exact endpoint keys
        def _key(p: tuple[float, float]) -> tuple[int, int]:
            return (int(round(p[0] * 100)), int(round(p[1] * 100)))

        by_start: dict[tuple[int, int], list[int]] = defaultdict(list)
        for idx, (s, _, _) in enumerate(open_edges):
            by_start[_key(s)].append(idx)

        used = [False] * len(open_edges)
        for i in range(len(open_edges)):
            if used[i]:
                continue
            used[i] = True
            s0, cur_end, segs0 = open_edges[i]
            loop_segs: list[Segment] = [("M", float(s0[0]), float(s0[1]))] + list(segs0)
            k0 = _key(s0)
            guard = 0
            while _key(cur_end) != k0 and guard < len(open_edges) + 2:
                guard += 1
                nxt_list = by_start.get(_key(cur_end), [])
                nxt_idx = next((idx for idx in nxt_list if not used[idx]), None)
                if nxt_idx is None:
                    break
                used[nxt_idx] = True
                _, nxt_end, nxt_segs = open_edges[nxt_idx]
                loop_segs.extend(nxt_segs)
                cur_end = nxt_end
            loop_segs.append(("Z",))
            subpaths.append(tuple(loop_segs))

    return tuple(subpaths)


def vectorize_planar(
    cleaned_rgba: Image.Image,
    profile: ImageProfile,
    on_progress: Callable[[str, float], None] | None = None,
    on_path: Callable[[str], None] | None = None,
    cancel_token: Any = None,
) -> tuple[str, list[str], int]:
    """Run Planar Sub-Pixel Boundary Tracing on `cleaned_rgba`."""
    rgba = cleaned_rgba.convert("RGBA")
    w, h = rgba.size
    svg_header = f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" shape-rendering="geometricPrecision">'

    if rgba.getextrema()[3][1] == 0:
        if on_progress:
            on_progress("optimize", 1.0)
        return f"{svg_header}\n</svg>", [], 0

    if on_progress:
        on_progress("segment", 0.15)

    labels, region_colors, region_areas = build_region_label_map(rgba, profile)
    if not region_colors:
        if on_progress:
            on_progress("optimize", 1.0)
        return f"{svg_header}\n</svg>", [], 0

    if cancel_token is not None and getattr(cancel_token, "is_cancelled", lambda: False)():
        return f"{svg_header}\n</svg>", [], 0

    if on_progress:
        on_progress("trace", 0.35)

    chains, region_chains = _extract_planar_chains(labels)
    src_rgb = np.asarray(rgba.convert("RGB"), dtype=np.uint8)
    grad_map = compute_gradient_map(src_rgb)

    scale = max(0.6, min(4.0, max(w, h) / 1000.0))
    curve_tol = float(getattr(profile, "curve_tol", 0.5) or 0.5)
    smooth_sigma = float(getattr(profile, "smooth_sigma", 3.5) or 3.5)

    if on_progress:
        on_progress("fit", 0.55)

    fitted_chains: list[dict[str, Any]] = []
    min_loop_area = max(18.0, 20.0 * scale * scale)
    for ch in chains:
        if cancel_token is not None and getattr(cancel_token, "is_cancelled", lambda: False)():
            break
        pts = ch["pts"]
        if ch["closed"]:
            area_c, _ = ring_area_and_perim(pts)
            if area_c < min_loop_area:
                fitted_chains.append({"closed": True, "skip": True, "sp_fwd": (), "sp_rev": ()})
                continue
            sp_fwd = _fit_closed_chain(pts, grad_map, scale, curve_tol, smooth_sigma)
            sp_rev = _reverse_subpath(sp_fwd)
            fitted_chains.append({"closed": True, "skip": False, "sp_fwd": sp_fwd, "sp_rev": sp_rev})
        else:
            segs_fwd = _fit_open_chain(pts, grad_map, scale, curve_tol, smooth_sigma)
            end_pt, segs_rev = _reverse_segments(pts[0], segs_fwd)
            fitted_chains.append({
                "closed": False,
                "start": pts[0],
                "end": pts[-1],
                "segs_fwd": segs_fwd,
                "segs_rev": segs_rev,
            })

    # Order regions from largest area to smallest for clean painter's order
    min_emit_area = max(9, int(round(12.0 * scale * scale)))
    sorted_rids = sorted(
        (rid for rid in region_chains.keys() if region_areas.get(rid, 0) >= min_emit_area),
        key=lambda rid: -region_areas.get(rid, 0),
    )
    do_primitives = bool(getattr(profile, "fit_primitives", True))
    do_gradients = bool(getattr(profile, "fit_gradients", True))

    elements: list[str] = []
    elem_metas: list[PathItem] = []
    color_counts: dict[str, int] = {}

    total_r = max(1, len(sorted_rids))
    for idx_r, rid in enumerate(sorted_rids):
        if cancel_token is not None and getattr(cancel_token, "is_cancelled", lambda: False)():
            break
        subpaths = _assemble_region_subpaths(region_chains[rid], fitted_chains)
        if not subpaths:
            continue
        fill = _rgb_to_hex(region_colors[rid])
        color_counts[fill] = color_counts.get(fill, 0) + 1
        d_str = serialize_path(subpaths)
        extra = ' fill-rule="evenodd"' if len(subpaths) > 1 else ""
        tag = f'<path d="{d_str}" fill="{fill}"{extra}/>'

        parsed = parse_path_item(tag, {"d": d_str, "fill": fill})
        if do_primitives and parsed is not None and len(parsed.subpaths) == 1 and len(parsed.rings) == 1:
            prim = try_convert_primitive(parsed.rings[0], fill, parsed.area, "")
            if prim is not None:
                tag = prim

        elements.append(tag)
        if parsed is not None:
            elem_metas.append(parsed)
        else:
            # Dummy fallback item if needed
            elem_metas.append(parse_path_item(f'<path d="{d_str}" fill="{fill}"/>', {"d": d_str, "fill": fill}))  # type: ignore[arg-type]

        if on_path is not None:
            on_path(tag)
        if on_progress is not None and (idx_r % 8 == 0 or idx_r == total_r - 1):
            on_progress("fit", 0.55 + 0.35 * ((idx_r + 1) / total_r))

    defs_xml = ""
    if do_gradients and elements and len(elem_metas) == len(elements) and all(m is not None for m in elem_metas):
        elements, defs_xml = apply_linear_gradients(
            elements, elem_metas, src_rgb, min_area=max(120.0, 140.0 * scale * scale)
        )

    if on_progress is not None:
        on_progress("optimize", 1.0)

    body = (f"{defs_xml}\n" if defs_xml else "") + "\n".join(elements)
    final_svg = f"{svg_header}\n{body}\n</svg>"
    palette = [c for c, _ in sorted(color_counts.items(), key=lambda kv: -kv[1])][:24]
    return final_svg, palette, len(elements)

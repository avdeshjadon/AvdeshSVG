"""Automatic image complexity analyzer and configurable quality profiles."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

import numpy as np
from PIL import Image, ImageFilter


@dataclass(frozen=True)
class ImageProfile:
    """Measured visual characteristics and configurable vectorization parameters."""

    kind: str  # "logo" | "line_art" | "illustration" | "artwork"
    width: int
    height: int
    upscale_factor: int
    bilateral_passes: int
    sigma_color: float
    filter_speckle: int
    color_precision: int
    layer_difference: int
    corner_threshold: int
    length_threshold: float
    splice_threshold: int
    simplify: float | None
    max_colors: int | None
    curve_tol: float = 0.55
    delta_e_threshold: float = 3.0
    min_speckle_area: float = 4.0
    speckle_contrast_de: float = 12.0
    fit_primitives: bool = True
    # --- new smoothing controls ---
    # Gaussian sigma (px, at 1000px canvas; polish scales it with canvas size)
    # used for arc-length contour smoothing between macro corners.
    smooth_sigma: float = 3.5
    # Gaussian blur sigma applied on each colour-cluster mask BEFORE re-thresholding
    # (use it in the vectorizer step to kill raster stair-steps). 0 disables.
    mask_blur_sigma: float = 1.2
    engine_mode: str = "auto"  # "auto" | "vtracer" | "centerline" | "segmented"
    use_shared_boundaries: bool = True
    fit_gradients: bool = True


PROFILE_NAMES = ("logo", "line_art", "illustration", "artwork")


def _pick_upscale(max_dim: int) -> int:
    """Higher upscale -> smoother traced edges (stair-steps shrink with scale)."""
    if max_dim <= 700:
        return 4
    if max_dim <= 1200:
        return 3
    if max_dim <= 1600:
        return 2
    return 1


def _build_profile(
    kind: str,
    w: int,
    h: int,
    upscale_factor: int,
    is_low_res: bool,
) -> ImageProfile:
    area_scale = upscale_factor * upscale_factor

    if kind == "logo":
        return ImageProfile(
            kind="logo",
            width=w,
            height=h,
            upscale_factor=upscale_factor,
            bilateral_passes=2 if max(w, h) < 1600 else 1,
            sigma_color=0.055,
            filter_speckle=3 * area_scale,
            color_precision=7,
            layer_difference=10,
            corner_threshold=45,
            length_threshold=3.5,
            splice_threshold=45,
            simplify=None,
            max_colors=24 if is_low_res else None,
            curve_tol=0.60,
            delta_e_threshold=1.0,
            min_speckle_area=2.5 * area_scale,
            speckle_contrast_de=6.0,
            fit_primitives=True,
            smooth_sigma=6.0,
            mask_blur_sigma=1.5,
        )

    if kind == "line_art":
        return ImageProfile(
            kind="line_art",
            width=w,
            height=h,
            upscale_factor=upscale_factor,
            bilateral_passes=1,  # single, small-sigma edge-preserving pass
            sigma_color=0.03,
            filter_speckle=1 * area_scale,
            color_precision=7,
            layer_difference=12,
            corner_threshold=45,
            length_threshold=2.5,
            splice_threshold=45,
            simplify=None,
            max_colors=None,
            curve_tol=0.4,
            delta_e_threshold=2.0,
            min_speckle_area=1.0 * area_scale,
            speckle_contrast_de=4.0,
            fit_primitives=True,
            smooth_sigma=2.5,
            mask_blur_sigma=1.0,
        )

    if kind == "illustration":
        return ImageProfile(
            kind="illustration",
            width=w,
            height=h,
            upscale_factor=upscale_factor,
            bilateral_passes=2 if max(w, h) < 1600 else 1,
            sigma_color=0.05,
            filter_speckle=6 * area_scale,
            color_precision=6,
            layer_difference=13,
            corner_threshold=45,
            length_threshold=3.2,
            splice_threshold=45,
            simplify=None,
            max_colors=None,
            curve_tol=0.60,
            delta_e_threshold=1.5,
            min_speckle_area=3.0 * area_scale,
            speckle_contrast_de=10.0,
            fit_primitives=True,
            smooth_sigma=6.0,
            mask_blur_sigma=1.5,
        )

    # artwork
    return ImageProfile(
        kind="artwork",
        width=w,
        height=h,
        upscale_factor=upscale_factor,
        bilateral_passes=1 if max(w, h) < 1600 else 0,
        sigma_color=0.03,
        filter_speckle=2 * area_scale,
        color_precision=8,
        layer_difference=5,
        corner_threshold=45,
        length_threshold=2.8,
        splice_threshold=45,
        simplify=None,
        max_colors=None,
        curve_tol=0.40,
        delta_e_threshold=0.6,
        min_speckle_area=1.5 * area_scale,
        speckle_contrast_de=5.0,
        fit_primitives=False,
        smooth_sigma=4.5,
        mask_blur_sigma=1.2,
    )


def analyze_image(
    rgb: Image.Image,
    profile_name: str | None = None,
    overrides: dict[str, Any] | None = None,
) -> ImageProfile:
    """Inspect image structure and build an adaptive or user-specified profile."""
    w, h = rgb.size
    max_dim = max(w, h)

    probe = rgb.copy()
    probe.thumbnail((256, 256), resample=Image.Resampling.BILINEAR)
    probe_smooth = probe.filter(ImageFilter.MedianFilter(size=3))
    arr = np.asarray(probe_smooth, dtype=np.int16)

    dx = np.abs(arr[:, 1:, :] - arr[:, :-1, :]).max(axis=2)
    dy = np.abs(arr[1:, :, :] - arr[:-1, :, :]).max(axis=2)
    flat_ratio = float((dx <= 8).mean() + (dy <= 8).mean()) * 0.5

    quant = (arr // 24).reshape(-1, 3)
    unique_bins = int(np.unique(quant, axis=0).shape[0])

    # Detect monochrome / duotone line art (high background flatness + low chroma + thin dark strokes)
    raw_arr = np.asarray(probe, dtype=np.int16)
    chroma = raw_arr.max(axis=2) - raw_arr.min(axis=2)
    low_chroma_ratio = float((chroma <= 24).mean())
    dark_stroke_ratio = float((raw_arr.mean(axis=2) < 120).mean())

    upscale_factor = _pick_upscale(max_dim)
    is_low_res = max_dim < 600

    if profile_name and profile_name in PROFILE_NAMES:
        chosen = profile_name
    elif low_chroma_ratio >= 0.92 and 0.005 <= dark_stroke_ratio <= 0.25 and unique_bins <= 35:
        chosen = "line_art"
    elif flat_ratio >= 0.78 and unique_bins <= 55:
        chosen = "logo"
    elif flat_ratio >= 0.50 and unique_bins <= 220:
        chosen = "illustration"
    else:
        chosen = "artwork"

    prof = _build_profile(chosen, w, h, upscale_factor, is_low_res)
    if overrides:
        valid_fields = {f for f in ImageProfile.__dataclass_fields__ if f not in ("width", "height")}
        clean_overrides = {k: v for k, v in overrides.items() if k in valid_fields and v is not None}
        if clean_overrides:
            prof = replace(prof, **clean_overrides)
    return prof
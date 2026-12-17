"""Automatic image complexity analyzer for adaptive hybrid vectorization."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageFilter


@dataclass(frozen=True)
class ImageProfile:
    """Measured visual characteristics used to tune downstream stages automatically."""

    kind: str  # "logo" | "illustration" | "artwork"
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


def analyze_image(rgb: Image.Image) -> ImageProfile:
    """Inspect image resolution, flatness, and color richness without user input."""
    w, h = rgb.size
    max_dim = max(w, h)

    probe = rgb.copy()
    probe.thumbnail((256, 256), resample=Image.Resampling.BILINEAR)
    # Lightly suppress JPEG block noise before measuring true structural complexity
    probe_smooth = probe.filter(ImageFilter.MedianFilter(size=3))
    arr = np.asarray(probe_smooth, dtype=np.int16)

    dx = np.abs(arr[:, 1:, :] - arr[:, :-1, :]).max(axis=2)
    dy = np.abs(arr[1:, :, :] - arr[:-1, :, :]).max(axis=2)
    flat_ratio = float((dx <= 8).mean() + (dy <= 8).mean()) * 0.5

    quant = (arr // 24).reshape(-1, 3)
    unique_bins = int(np.unique(quant, axis=0).shape[0])

    if max_dim < 450:
        upscale_factor = 4
    elif max_dim < 700:
        upscale_factor = 3
    elif max_dim < 1000:
        upscale_factor = 2
    else:
        upscale_factor = 1

    is_low_res = max_dim < 600

    if flat_ratio >= 0.78 and unique_bins <= 55:
        return ImageProfile(
            kind="logo",
            width=w,
            height=h,
            upscale_factor=upscale_factor,
            bilateral_passes=2 if is_low_res else 1,
            sigma_color=0.06 if is_low_res else 0.035,
            filter_speckle=28 if is_low_res else 10,
            color_precision=5 if is_low_res else 6,
            layer_difference=28 if is_low_res else 22,
            corner_threshold=45,
            length_threshold=3.0,
            splice_threshold=45,
            simplify=None,
            max_colors=16 if is_low_res else 24,
        )

    if flat_ratio >= 0.50 and unique_bins <= 180:
        return ImageProfile(
            kind="illustration",
            width=w,
            height=h,
            upscale_factor=upscale_factor,
            bilateral_passes=2 if is_low_res else 1,
            sigma_color=0.06 if is_low_res else 0.035,
            filter_speckle=24 if is_low_res else 8,
            color_precision=5 if is_low_res else 6,
            layer_difference=28 if is_low_res else 20,
            corner_threshold=45,
            length_threshold=3.0,
            splice_threshold=45,
            simplify=None,
            max_colors=20 if is_low_res else 32,
        )

    return ImageProfile(
        kind="artwork",
        width=w,
        height=h,
        upscale_factor=min(2, upscale_factor),
        bilateral_passes=1,
        sigma_color=0.04,
        filter_speckle=6,
        color_precision=6,
        layer_difference=16,
        corner_threshold=50,
        length_threshold=3.5,
        splice_threshold=45,
        simplify=None,
        max_colors=48,
    )

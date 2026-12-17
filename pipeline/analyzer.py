"""Automatic image complexity analyzer for adaptive hybrid vectorization."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PIL import Image


@dataclass(frozen=True)
class ImageProfile:
    """Measured visual characteristics used to tune downstream stages automatically."""

    kind: str  # "logo" | "illustration" | "artwork"
    width: int
    height: int
    upscale_factor: int
    bilateral_passes: int
    sigma_color: float
    edge_snap_passes: int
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

    # Downsample to <= 256px for <5ms analysis
    probe = rgb.copy()
    probe.thumbnail((256, 256), resample=Image.Resampling.NEAREST)
    arr = np.asarray(probe, dtype=np.int16)

    # Measure flat-region ratio via horizontal + vertical pixel differences
    dx = np.abs(arr[:, 1:, :] - arr[:, :-1, :]).max(axis=2)
    dy = np.abs(arr[1:, :, :] - arr[:-1, :, :]).max(axis=2)
    flat_ratio = float((dx <= 4).mean() + (dy <= 4).mean()) * 0.5

    # Measure quantized color diversity (4-bit per channel = 4096 bins)
    quant = (arr // 16).reshape(-1, 3)
    unique_bins = int(np.unique(quant, axis=0).shape[0])

    if flat_ratio >= 0.80 and unique_bins <= 60:
        kind = "logo"
        upscale_factor = 2 if max_dim < 1200 else 1
        return ImageProfile(
            kind=kind,
            width=w,
            height=h,
            upscale_factor=upscale_factor,
            bilateral_passes=2,
            sigma_color=0.07,
            edge_snap_passes=2,
            filter_speckle=8,
            color_precision=6,
            layer_difference=20,
            corner_threshold=55,
            length_threshold=4.5,
            splice_threshold=45,
            simplify=0.4,
            max_colors=None,
        )

    if flat_ratio >= 0.55 and unique_bins <= 220:
        kind = "illustration"
        upscale_factor = 2 if max_dim < 1200 else 1
        return ImageProfile(
            kind=kind,
            width=w,
            height=h,
            upscale_factor=upscale_factor,
            bilateral_passes=2,
            sigma_color=0.06,
            edge_snap_passes=2,
            filter_speckle=5,
            color_precision=7,
            layer_difference=14,
            corner_threshold=60,
            length_threshold=4.0,
            splice_threshold=45,
            simplify=0.25,
            max_colors=None,
        )

    kind = "artwork"
    upscale_factor = 1
    return ImageProfile(
        kind=kind,
        width=w,
        height=h,
        upscale_factor=upscale_factor,
        bilateral_passes=1,
        sigma_color=0.05,
        edge_snap_passes=1,
        filter_speckle=3,
        color_precision=8,
        layer_difference=10,
        corner_threshold=60,
        length_threshold=3.5,
        splice_threshold=45,
        simplify=None,
        max_colors=96,
    )

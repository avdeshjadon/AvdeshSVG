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
    probe.thumbnail((256, 256), resample=Image.Resampling.NEAREST)
    arr = np.asarray(probe, dtype=np.int16)

    dx = np.abs(arr[:, 1:, :] - arr[:, :-1, :]).max(axis=2)
    dy = np.abs(arr[1:, :, :] - arr[:-1, :, :]).max(axis=2)
    flat_ratio = float((dx <= 4).mean() + (dy <= 4).mean()) * 0.5

    quant = (arr // 16).reshape(-1, 3)
    unique_bins = int(np.unique(quant, axis=0).shape[0])

    if flat_ratio >= 0.80 and unique_bins <= 60:
        return ImageProfile(
            kind="logo",
            width=w,
            height=h,
            upscale_factor=2 if max_dim < 1000 else 1,
            bilateral_passes=1,
            sigma_color=0.05,
            filter_speckle=10,
            color_precision=6,
            layer_difference=22,
            corner_threshold=60,
            length_threshold=4.5,
            splice_threshold=45,
            simplify=0.35,
            max_colors=24,
        )

    if flat_ratio >= 0.55 and unique_bins <= 220:
        return ImageProfile(
            kind="illustration",
            width=w,
            height=h,
            upscale_factor=2 if max_dim < 1000 else 1,
            bilateral_passes=1,
            sigma_color=0.04,
            filter_speckle=8,
            color_precision=6,
            layer_difference=20,
            corner_threshold=60,
            length_threshold=4.5,
            splice_threshold=45,
            simplify=0.3,
            max_colors=32,
        )

    return ImageProfile(
        kind="artwork",
        width=w,
        height=h,
        upscale_factor=1,
        bilateral_passes=1,
        sigma_color=0.04,
        filter_speckle=4,
        color_precision=7,
        layer_difference=14,
        corner_threshold=60,
        length_threshold=4.0,
        splice_threshold=45,
        simplify=None,
        max_colors=64,
    )

"""Rust VTracer Bezier spline fitting with RGBA transparency support."""

from __future__ import annotations

from PIL import Image
import vtracer

from pipeline.analyzer import ImageProfile
from pipeline.geometry import polish_svg


def vectorize_image(cleaned_rgba: Image.Image, profile: ImageProfile) -> tuple[str, list[str], int]:
    """Run Rust VTracer stacked spline fitting on the pre-cleaned RGBA image."""
    rgba = cleaned_rgba.convert("RGBA")
    config = vtracer.Config(
        hierarchical="stacked",
        mode="spline",
        filter_speckle=profile.filter_speckle,
        color_precision=profile.color_precision,
        layer_difference=profile.layer_difference,
        corner_threshold=profile.corner_threshold,
        length_threshold=profile.length_threshold,
        max_iterations=12,
        splice_threshold=profile.splice_threshold,
        simplify=profile.simplify,
        path_precision=2,
        max_colors=profile.max_colors,
        optimize=2,
    )
    raw_svg = vtracer.convert_pixels(rgba.tobytes(), rgba.width, rgba.height, config=config)
    return polish_svg(raw_svg, rgba.width, rgba.height)

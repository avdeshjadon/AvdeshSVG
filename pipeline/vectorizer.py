"""Rust VTracer Bezier spline fitting with real-time path streaming."""

from __future__ import annotations

from typing import Any, Callable

from PIL import Image
import vtracer

from pipeline.analyzer import ImageProfile
from pipeline.geometry import polish_svg


def _empty_svg(width: int, height: int) -> tuple[str, list[str], int]:
    raw_svg = f'<svg version="1.1" xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}"></svg>'
    return polish_svg(raw_svg, width, height)


def _build_config(profile: ImageProfile) -> vtracer.Config:
    return vtracer.Config(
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


def vectorize_image(cleaned_rgba: Image.Image, profile: ImageProfile) -> tuple[str, list[str], int]:
    """Run Rust VTracer stacked spline fitting on the pre-cleaned RGBA image."""
    rgba = cleaned_rgba.convert("RGBA")
    if rgba.getextrema()[3][1] == 0:
        return _empty_svg(rgba.width, rgba.height)
    raw_svg = vtracer.convert_pixels(rgba.tobytes(), rgba.width, rgba.height, config=_build_config(profile))
    return polish_svg(raw_svg, rgba.width, rgba.height, profile=profile)


def vectorize_image_stream(
    cleaned_rgba: Image.Image,
    profile: ImageProfile,
    on_progress: Callable[[str, float], None] | None = None,
    on_path: Callable[[str], None] | None = None,
    cancel_token: Any = None,
) -> tuple[str, list[str], int]:
    """Run Rust VTracer and stream each shape XML immediately as it is composed."""
    rgba = cleaned_rgba.convert("RGBA")
    if rgba.getextrema()[3][1] == 0:
        if on_progress is not None:
            on_progress("optimize", 1.0)
        return _empty_svg(rgba.width, rgba.height)
    kwargs: dict[str, Any] = {
        "config": _build_config(profile),
        "on_progress": on_progress,
        "on_path": on_path,
    }
    if cancel_token is not None:
        kwargs["cancel_token"] = cancel_token
    raw_svg = vtracer.convert_pixels_stream(
        rgba.tobytes(),
        rgba.width,
        rgba.height,
        **kwargs,
    )
    return polish_svg(raw_svg, rgba.width, rgba.height, profile=profile)

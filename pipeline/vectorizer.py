"""Rust VTracer Bezier spline fitting with real-time path streaming."""

from __future__ import annotations

from typing import Any, Callable

import numpy as np
from PIL import Image
import vtracer

from pipeline.analyzer import ImageProfile
from pipeline.centerline import is_thin_centerline_candidate, vectorize_centerline
from pipeline.geometry import polish_svg
from pipeline.segmentation import segment_artwork_regions


def _empty_svg(width: int, height: int) -> tuple[str, list[str], int]:
    raw_svg = f'<svg version="1.1" xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}"></svg>'
    return polish_svg(raw_svg, width, height)


def _prepare_multi_engine_input(rgba: Image.Image, profile: ImageProfile) -> Image.Image:
    """Apply SLIC superpixel region regularization for artwork/photos when enabled."""
    engine_mode = getattr(profile, "engine_mode", "auto")
    if engine_mode == "segmented" or (engine_mode == "auto" and profile.kind == "artwork"):
        seg_rgb = segment_artwork_regions(rgba.convert("RGB"), n_segments=900, blend_strength=0.45)
        seg_rgba = seg_rgb.convert("RGBA")
        seg_rgba.putalpha(rgba.getchannel("A"))
        return seg_rgba
    return rgba


def _should_run_centerline(rgba: Image.Image, profile: ImageProfile) -> bool:
    engine_mode = getattr(profile, "engine_mode", "auto")
    if engine_mode == "centerline":
        return True
    if engine_mode == "auto" and profile.kind == "line_art":
        return is_thin_centerline_candidate(rgba, upscale_factor=profile.upscale_factor)
    return False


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
    """Run Smart Multi-Engine vectorization (Centerline / SLIC+VTracer / VTracer) + polish."""
    rgba = cleaned_rgba.convert("RGBA")
    if rgba.getextrema()[3][1] == 0:
        return _empty_svg(rgba.width, rgba.height)
    if _should_run_centerline(rgba, profile):
        return vectorize_centerline(rgba, curve_tol=profile.curve_tol)
    prepped = _prepare_multi_engine_input(rgba, profile)
    raw_svg = vtracer.convert_pixels(prepped.tobytes(), prepped.width, prepped.height, config=_build_config(profile))
    src_rgb = np.asarray(rgba.convert("RGB"), dtype=np.uint8)
    return polish_svg(raw_svg, prepped.width, prepped.height, profile=profile, source_rgb=src_rgb)


def vectorize_image_stream(
    cleaned_rgba: Image.Image,
    profile: ImageProfile,
    on_progress: Callable[[str, float], None] | None = None,
    on_path: Callable[[str], None] | None = None,
    cancel_token: Any = None,
) -> tuple[str, list[str], int]:
    """Run Smart Multi-Engine vectorization and stream each shape XML immediately."""
    rgba = cleaned_rgba.convert("RGBA")
    if rgba.getextrema()[3][1] == 0:
        if on_progress is not None:
            on_progress("optimize", 1.0)
        return _empty_svg(rgba.width, rgba.height)
    if _should_run_centerline(rgba, profile):
        if on_progress is not None:
            on_progress("trace", 0.5)
        svg, palette, cnt = vectorize_centerline(rgba, curve_tol=profile.curve_tol)
        if on_path is not None:
            for line in svg.splitlines():
                if line.lstrip().startswith("<path") or line.lstrip().startswith("<rect"):
                    on_path(line)
        if on_progress is not None:
            on_progress("optimize", 1.0)
        return svg, palette, cnt
    prepped = _prepare_multi_engine_input(rgba, profile)
    kwargs: dict[str, Any] = {
        "config": _build_config(profile),
        "on_progress": on_progress,
        "on_path": on_path,
    }
    if cancel_token is not None:
        kwargs["cancel_token"] = cancel_token
    raw_svg = vtracer.convert_pixels_stream(
        prepped.tobytes(),
        prepped.width,
        prepped.height,
        **kwargs,
    )
    src_rgb = np.asarray(rgba.convert("RGB"), dtype=np.uint8)
    return polish_svg(raw_svg, prepped.width, prepped.height, profile=profile, source_rgb=src_rgb)

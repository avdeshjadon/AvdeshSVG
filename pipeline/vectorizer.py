"""Planar Sub-Pixel Boundary Tracer with real-time path streaming (no VTracer dependency)."""

from __future__ import annotations

from typing import Any, Callable

from PIL import Image

from pipeline.analyzer import ImageProfile
from pipeline.centerline import is_thin_centerline_candidate, vectorize_centerline
from pipeline.geometry import polish_svg
from pipeline.planar_tracer import vectorize_planar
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


def vectorize_image(cleaned_rgba: Image.Image, profile: ImageProfile) -> tuple[str, list[str], int]:
    """Run Planar Sub-Pixel Tracer (or Centerline for thin line-art)."""
    rgba = cleaned_rgba.convert("RGBA")
    if rgba.getextrema()[3][1] == 0:
        return _empty_svg(rgba.width, rgba.height)
    if _should_run_centerline(rgba, profile):
        return vectorize_centerline(rgba, curve_tol=profile.curve_tol)
    prepped = _prepare_multi_engine_input(rgba, profile)
    return vectorize_planar(prepped, profile)


def vectorize_image_stream(
    cleaned_rgba: Image.Image,
    profile: ImageProfile,
    on_progress: Callable[[str, float], None] | None = None,
    on_path: Callable[[str], None] | None = None,
    cancel_token: Any = None,
) -> tuple[str, list[str], int]:
    """Run Planar Sub-Pixel Tracer and stream each region path immediately."""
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
    return vectorize_planar(
        prepped,
        profile,
        on_progress=on_progress,
        on_path=on_path,
        cancel_token=cancel_token,
    )

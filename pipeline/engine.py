"""Unified hybrid raster-to-SVG orchestrator (single automatic mode)."""

from __future__ import annotations

import time
from io import BytesIO
from typing import Any, Iterator

from PIL import Image, ImageOps

from pipeline.analyzer import analyze_image
from pipeline.vectorizer import vectorize_image
from pipeline.vision_ai import preprocess_with_vision_ai, split_rgb_and_alpha


class VectorizePipeline:
    """Single-mode automatic hybrid pipeline:
    1) Auto-analyze image complexity & transparency
    2) PyTorch GPU/CPU edge-gated denoising + shock edge-snap + alpha preservation
    3) Rust VTracer stacked Bezier spline fitting + primitive (<circle>/<rect>) polish
    """

    def run(self, image_bytes: bytes) -> dict[str, Any]:
        t0 = time.perf_counter()
        with Image.open(BytesIO(image_bytes)) as img:
            transposed = ImageOps.exif_transpose(img)
            rgb, alpha = split_rgb_and_alpha(transposed)

        t_analyze = time.perf_counter()
        profile = analyze_image(rgb)
        analyze_ms = round((time.perf_counter() - t_analyze) * 1000)

        t_vision = time.perf_counter()
        cleaned_rgba, compute_device = preprocess_with_vision_ai(rgb, alpha, profile)
        vision_ms = round((time.perf_counter() - t_vision) * 1000)

        t_trace = time.perf_counter()
        svg, palette, shape_count = vectorize_image(cleaned_rgba, profile)
        trace_ms = round((time.perf_counter() - t_trace) * 1000)

        elapsed = round(time.perf_counter() - t0, 2)
        return {
            "svg": svg,
            "elapsed_seconds": elapsed,
            "device": f"hybrid-{profile.kind} ({compute_device} + rust)",
            "dtype": f"{shape_count} shapes",
            "palette": palette,
            "path_count": shape_count,
            "has_alpha": alpha is not None,
            "timings_ms": {
                "analyze": analyze_ms,
                "vision_ai": vision_ms,
                "rust_spline": trace_ms,
            },
        }

    def run_stream(self, image_bytes: bytes) -> Iterator[dict[str, Any]]:
        """Yield stage-by-stage progress events for the unified UI."""
        t0 = time.perf_counter()
        yield {"type": "status", "stage": "analyzing", "message": "Analyzing image structure…"}

        with Image.open(BytesIO(image_bytes)) as img:
            transposed = ImageOps.exif_transpose(img)
            rgb, alpha = split_rgb_and_alpha(transposed)
        profile = analyze_image(rgb)

        yield {
            "type": "status",
            "stage": "vision",
            "message": f"AI edge & color cleanup ({profile.kind})…",
        }
        cleaned_rgba, compute_device = preprocess_with_vision_ai(rgb, alpha, profile)

        yield {
            "type": "status",
            "stage": "tracing",
            "message": "Fitting Bezier curves & primitives…",
        }
        svg, palette, shape_count = vectorize_image(cleaned_rgba, profile)

        elapsed = round(time.perf_counter() - t0, 2)
        yield {
            "type": "done",
            "svg": svg,
            "elapsed_seconds": elapsed,
            "device": f"hybrid-{profile.kind} ({compute_device} + rust)",
            "dtype": f"{shape_count} shapes",
            "palette": palette,
            "path_count": shape_count,
            "has_alpha": alpha is not None,
        }

"""Unified hybrid raster-to-SVG orchestrator with real-time path streaming."""

from __future__ import annotations

import queue
import threading
import time
from io import BytesIO
from typing import Any, Iterator

from PIL import Image, ImageOps

from pipeline.analyzer import analyze_image
from pipeline.vectorizer import vectorize_image, vectorize_image_stream
from pipeline.vision_ai import preprocess_with_vision_ai, split_rgb_and_alpha


class VectorizePipeline:
    """Single-mode automatic hybrid pipeline with genuine Rust path-by-path streaming."""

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
        """Yield real-time init, progress, path, and done events from Rust VTracer."""
        t0 = time.perf_counter()
        yield {"type": "status", "stage": "analyzing", "message": "Analyzing image structure…"}

        with Image.open(BytesIO(image_bytes)) as img:
            transposed = ImageOps.exif_transpose(img)
            rgb, alpha = split_rgb_and_alpha(transposed)
        profile = analyze_image(rgb)

        scale = min(float(profile.upscale_factor), 2048.0 / max(rgb.size))
        view_w = max(1, round(rgb.width * scale))
        view_h = max(1, round(rgb.height * scale))
        yield {
            "type": "init",
            "width": view_w,
            "height": view_h,
            "kind": profile.kind,
        }

        yield {
            "type": "status",
            "stage": "vision",
            "message": f"AI edge & color cleanup ({profile.kind})…",
        }
        cleaned_rgba, compute_device = preprocess_with_vision_ai(rgb, alpha, profile)

        yield {
            "type": "status",
            "stage": "tracing",
            "message": "Tracing vector paths live…",
        }

        evt_queue: queue.Queue[dict[str, Any] | None] = queue.Queue()
        result_box: dict[str, Any] = {}
        err_box: list[BaseException] = []
        path_count_box = [0]

        def _on_progress(phase: str, fraction: float) -> None:
            evt_queue.put({
                "type": "progress",
                "phase": phase,
                "fraction": round(fraction, 3),
            })

        def _on_path(path_xml: str) -> None:
            path_count_box[0] += 1
            evt_queue.put({
                "type": "path",
                "xml": path_xml,
                "count": path_count_box[0],
            })

        def _worker() -> None:
            try:
                svg, palette, shape_count = vectorize_image_stream(
                    cleaned_rgba,
                    profile,
                    on_progress=_on_progress,
                    on_path=_on_path,
                )
                result_box["svg"] = svg
                result_box["palette"] = palette
                result_box["shape_count"] = shape_count
            except BaseException as exc:
                err_box.append(exc)
            finally:
                evt_queue.put(None)

        thread = threading.Thread(target=_worker, daemon=True)
        thread.start()

        pending_paths: list[str] = []
        last_flush = time.perf_counter()

        while True:
            try:
                item = evt_queue.get(timeout=0.03)
            except queue.Empty:
                if pending_paths:
                    yield {
                        "type": "paths",
                        "items": pending_paths,
                        "count": path_count_box[0],
                        "elapsed_seconds": round(time.perf_counter() - t0, 2),
                    }
                    pending_paths = []
                    last_flush = time.perf_counter()
                continue

            if item is None:
                break

            if item["type"] == "path":
                pending_paths.append(item["xml"])
                now = time.perf_counter()
                if len(pending_paths) >= 25 or (now - last_flush) >= 0.03:
                    yield {
                        "type": "paths",
                        "items": pending_paths,
                        "count": item["count"],
                        "elapsed_seconds": round(now - t0, 2),
                    }
                    pending_paths = []
                    last_flush = now
            elif item["type"] == "progress":
                yield item

        thread.join()
        if pending_paths:
            yield {
                "type": "paths",
                "items": pending_paths,
                "count": path_count_box[0],
                "elapsed_seconds": round(time.perf_counter() - t0, 2),
            }
        if err_box:
            raise err_box[0]

        elapsed = round(time.perf_counter() - t0, 2)
        yield {
            "type": "done",
            "svg": result_box["svg"],
            "elapsed_seconds": elapsed,
            "device": f"hybrid-{profile.kind} ({compute_device} + rust)",
            "dtype": f"{result_box['shape_count']} shapes",
            "palette": result_box["palette"],
            "path_count": result_box["shape_count"],
            "has_alpha": alpha is not None,
        }

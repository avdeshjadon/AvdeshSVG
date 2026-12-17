"""Hybrid Vectorizer.AI-style pipeline: PyTorch edge-preserving denoising +
perceptual color snapping + VTracer spline Bezier fitting + SVG post-processing.
"""

from __future__ import annotations

import re
import time
from io import BytesIO
from typing import Any

import numpy as np
import torch
import torch.nn.functional as F
from PIL import Image, ImageOps
import vtracer

SVG_PATTERN = re.compile(r"<svg\b.*?</svg>", re.DOTALL | re.IGNORECASE)

HYBRID_PRESETS: dict[str, dict[str, Any]] = {
    "illustration": {
        "upscale_below": 1200,
        "bilateral_passes": 2,
        "sigma_color": 0.10,
        "palette_colors": 28,
        "snap_strength": 0.85,
        "filter_speckle": 6,
        "color_precision": 6,
        "layer_difference": 16,
        "corner_threshold": 60,
        "length_threshold": 4.0,
        "splice_threshold": 45,
        "simplify": 0.35,
    },
    "logo": {
        "upscale_below": 1400,
        "bilateral_passes": 3,
        "sigma_color": 0.12,
        "palette_colors": 12,
        "snap_strength": 1.0,
        "filter_speckle": 10,
        "color_precision": 5,
        "layer_difference": 24,
        "corner_threshold": 55,
        "length_threshold": 5.0,
        "splice_threshold": 45,
        "simplify": 0.5,
    },
    "photo": {
        "upscale_below": 0,
        "bilateral_passes": 1,
        "sigma_color": 0.06,
        "palette_colors": 56,
        "snap_strength": 0.45,
        "filter_speckle": 3,
        "color_precision": 7,
        "layer_difference": 10,
        "corner_threshold": 60,
        "length_threshold": 3.5,
        "splice_threshold": 45,
        "simplify": None,
    },
}


def flatten_alpha(image: Image.Image) -> Image.Image:
    """Composite transparent images onto a solid white RGB background."""
    if image.mode not in ("RGBA", "LA", "PA") and "transparency" not in image.info:
        return image.convert("RGB")
    rgba = image.convert("RGBA")
    white = Image.new("RGB", rgba.size, (255, 255, 255))
    white.paste(rgba, mask=rgba.getchannel("A"))
    return white


def _extract_svg(raw_output: str) -> str:
    match = SVG_PATTERN.search(raw_output)
    if match:
        return match.group(0).strip()
    start = raw_output.lower().find("<svg")
    if start != -1:
        return raw_output[start:].strip() + "\n</svg>"
    raise ValueError("Vectorizer output did not contain a valid <svg>...</svg> block.")


def _bilateral_smooth(img_np: np.ndarray, passes: int, sigma_color: float) -> np.ndarray:
    """Vectorized edge-preserving bilateral filter using PyTorch (CPU/MPS)."""
    if passes <= 0:
        return img_np

    # Run on CPU float32 for predictable low-overhead latency on 2D unfold
    tensor = torch.from_numpy(img_np).permute(2, 0, 1).unsqueeze(0).float() / 255.0
    radius = 2
    kernel_size = 2 * radius + 1
    sigma_space = 1.5

    coords = torch.arange(-radius, radius + 1, dtype=torch.float32)
    yy, xx = torch.meshgrid(coords, coords, indexing="ij")
    spatial_w = torch.exp(-(xx**2 + yy**2) / (2.0 * sigma_space**2)).reshape(1, 1, -1, 1, 1)
    inv_2sigma2 = 1.0 / (2.0 * sigma_color**2)

    with torch.no_grad():
        for _ in range(passes):
            padded = F.pad(tensor, (radius, radius, radius, radius), mode="reflect")
            patches = padded.unfold(2, kernel_size, 1).unfold(3, kernel_size, 1)
            # patches: (1, 3, H, W, k, k) -> (1, 3, k*k, H, W)
            h, w = tensor.shape[2], tensor.shape[3]
            patches = patches.reshape(1, 3, h, w, -1).permute(0, 1, 4, 2, 3)
            diff_sq = ((patches - tensor.unsqueeze(2)) ** 2).sum(dim=1, keepdim=True)
            weights = spatial_w * torch.exp(-diff_sq * inv_2sigma2)
            tensor = (patches * weights).sum(dim=2) / weights.sum(dim=2).clamp_min(1e-6)

    out = (tensor.squeeze(0).permute(1, 2, 0).clamp(0.0, 1.0) * 255.0).round().byte().numpy()
    return out


def _quantize_palette(img_np: np.ndarray, k: int, snap_strength: float) -> np.ndarray:
    """Fast k-means color snapping to remove anti-aliased fringe halos."""
    if k <= 0 or snap_strength <= 0:
        return img_np

    h, w, _ = img_np.shape
    flat = torch.from_numpy(img_np.reshape(-1, 3)).float() / 255.0
    n_pixels = flat.shape[0]

    # Subsample up to 24,000 pixels for fast centroid discovery
    step = max(1, n_pixels // 24000)
    sample = flat[::step]

    # Deterministic furthest-first style initialization via strided quantiles
    gen = torch.Generator().manual_seed(42)
    idx = torch.randperm(sample.shape[0], generator=gen)[: min(k, sample.shape[0])]
    centroids = sample[idx].clone()

    with torch.no_grad():
        for _ in range(10):
            dists = torch.cdist(sample, centroids)
            labels = dists.argmin(dim=1)
            for c_idx in range(centroids.shape[0]):
                mask = labels == c_idx
                if mask.any():
                    centroids[c_idx] = sample[mask].mean(dim=0)

        # Snap full image in chunks to keep peak memory tiny
        snapped = torch.empty_like(flat)
        chunk_size = 200_000
        for start in range(0, n_pixels, chunk_size):
            end = min(start + chunk_size, n_pixels)
            chunk = flat[start:end]
            nearest_idx = torch.cdist(chunk, centroids).argmin(dim=1)
            nearest = centroids[nearest_idx]
            if snap_strength >= 0.99:
                snapped[start:end] = nearest
            else:
                snapped[start:end] = chunk * (1.0 - snap_strength) + nearest * snap_strength

    return (snapped.reshape(h, w, 3).clamp(0.0, 1.0) * 255.0).round().byte().numpy()


def _polish_svg(svg: str, width: int, height: int) -> tuple[str, list[str], int]:
    """Ensure viewBox + geometricPrecision, and extract palette colors & path count."""
    svg = _extract_svg(svg)
    open_end = svg.find(">")
    if open_end != -1:
        tag = svg[: open_end + 1]
        if "viewbox=" not in tag.lower():
            tag = tag[:-1] + f' viewBox="0 0 {width} {height}">'
        if "shape-rendering=" not in tag.lower():
            tag = tag[:-1] + ' shape-rendering="geometricPrecision">'
        svg = tag + svg[open_end + 1 :]

    colors: list[str] = []
    seen: set[str] = set()
    for c in re.findall(r'fill="(#[0-9a-fA-F]{3,8})"', svg):
        low = c.lower()
        if low not in seen:
            seen.add(low)
            colors.append(low)
    path_count = len(re.findall(r"<(path|circle|rect|ellipse|polygon)\b", svg, re.IGNORECASE))
    return svg, colors[:24], path_count


def hybrid_vectorize(image_bytes: bytes, preset: str = "illustration") -> dict[str, Any]:
    """Run the 5-stage Hybrid Vectorizer.AI-style pipeline and return SVG + metadata."""
    t0 = time.perf_counter()
    cfg = HYBRID_PRESETS.get(preset, HYBRID_PRESETS["illustration"])

    # Stage 1: Smart Resolution Normalization
    with Image.open(BytesIO(image_bytes)) as img:
        rgb = flatten_alpha(ImageOps.exif_transpose(img))
        max_dim = max(rgb.size)
        if cfg["upscale_below"] and max_dim < cfg["upscale_below"]:
            new_w = min(2048, rgb.width * 2)
            new_h = min(2048, rgb.height * 2)
            rgb = rgb.resize((new_w, new_h), resample=Image.Resampling.LANCZOS)
        elif max_dim > 2048:
            rgb.thumbnail((2048, 2048), resample=Image.Resampling.LANCZOS)

        width, height = rgb.size
        img_np = np.array(rgb, dtype=np.uint8, copy=True)

    # Stage 2: Edge-Preserving Bilateral Denoising
    cleaned_np = _bilateral_smooth(
        img_np,
        passes=cfg["bilateral_passes"],
        sigma_color=cfg["sigma_color"],
    )

    # Stage 3: Anti-Aliasing Fringe Snapping via K-Means Palette
    quantized_np = _quantize_palette(
        cleaned_np,
        k=cfg["palette_colors"],
        snap_strength=cfg["snap_strength"],
    )

    buf = BytesIO()
    Image.fromarray(quantized_np, mode="RGB").save(buf, format="PNG")
    png_bytes = buf.getvalue()

    # Stage 4: VTracer Stacked Spline Curve Fitting + Optimize=2
    config = vtracer.Config(
        hierarchical="stacked",
        mode="spline",
        filter_speckle=cfg["filter_speckle"],
        color_precision=cfg["color_precision"],
        layer_difference=cfg["layer_difference"],
        corner_threshold=cfg["corner_threshold"],
        length_threshold=cfg["length_threshold"],
        max_iterations=12,
        splice_threshold=cfg["splice_threshold"],
        simplify=cfg["simplify"],
        path_precision=2,
        max_colors=cfg["palette_colors"],
        optimize=2,
    )
    raw_svg = vtracer.convert_bytes(png_bytes, config=config, format="png")

    # Stage 5: SVG Geometry Polish & Palette Extraction
    svg, palette, path_count = _polish_svg(raw_svg, width, height)
    elapsed = round(time.perf_counter() - t0, 2)
    return {
        "svg": svg,
        "elapsed_seconds": elapsed,
        "device": f"hybrid ({preset})",
        "dtype": f"{path_count} paths",
        "palette": palette,
        "path_count": path_count,
    }

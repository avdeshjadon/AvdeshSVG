"""PyTorch GPU/CPU vision pre-processing: edge-gated bilateral denoising,
flatness-guided shock edge-snap, isolated speckle cleanup, and alpha preservation.
"""

from __future__ import annotations

import numpy as np
import torch
import torch.nn.functional as F
from PIL import Image, ImageFilter

from pipeline.analyzer import ImageProfile


def split_rgb_and_alpha(image: Image.Image) -> tuple[Image.Image, Image.Image | None]:
    """Return (RGB with unblended foreground colors, alpha channel if transparent).

    Semi-transparent pixels (0 < alpha < 255) keep their true RGB instead of
    being pre-blended onto white; only fully transparent pixels (alpha == 0)
    are filled with white so hidden background RGB does not bleed during denoising.
    """
    has_alpha = image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info
    if not has_alpha:
        return image.convert("RGB"), None

    rgba = image.convert("RGBA")
    rgba_np = np.array(rgba, dtype=np.uint8, copy=True)
    alpha_np = rgba_np[:, :, 3]
    if int(alpha_np.min()) >= 250:
        return rgba.convert("RGB"), None

    transparent_mask = alpha_np == 0
    if np.any(transparent_mask):
        rgba_np[transparent_mask, :3] = 255

    return Image.fromarray(rgba_np[:, :, :3], mode="RGB"), Image.fromarray(alpha_np, mode="L")


def _select_compute_device() -> torch.device:
    if torch.cuda.is_available():
        return torch.device("cuda")
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        return torch.device("mps")
    return torch.device("cpu")


def _edge_gated_bilateral(
    tensor: torch.Tensor,
    passes: int,
    sigma_color: float,
) -> torch.Tensor:
    """Smooth only flat/noisy regions while leaving sharp edges & small shapes untouched."""
    if passes <= 0:
        return tensor

    radius = 2
    kernel_size = 2 * radius + 1
    sigma_space = 1.3
    coords = torch.arange(-radius, radius + 1, dtype=torch.float32, device=tensor.device)
    yy, xx = torch.meshgrid(coords, coords, indexing="ij")
    spatial_w = torch.exp(-(xx**2 + yy**2) / (2.0 * sigma_space**2)).reshape(1, 1, -1, 1, 1)
    inv_2sigma2 = 1.0 / (2.0 * min(sigma_color, 0.045) ** 2)

    for _ in range(passes):
        h, w = tensor.shape[2], tensor.shape[3]
        padded = F.pad(tensor, (radius, radius, radius, radius), mode="reflect")
        patches = padded.unfold(2, kernel_size, 1).unfold(3, kernel_size, 1)
        patches = patches.reshape(1, 3, h, w, -1).permute(0, 1, 4, 2, 3)

        pad3 = F.pad(tensor, (1, 1, 1, 1), mode="reflect")
        nbr3 = pad3.unfold(2, 3, 1).unfold(3, 3, 1).reshape(1, 3, h, w, 9)
        spread = (nbr3.max(dim=4).values - nbr3.min(dim=4).values).max(dim=1, keepdim=True).values
        is_interior = spread < 0.12

        diff_sq = ((patches - tensor.unsqueeze(2)) ** 2).sum(dim=1, keepdim=True)
        weights = spatial_w * torch.exp(-diff_sq * inv_2sigma2)
        smoothed = (patches * weights).sum(dim=2) / weights.sum(dim=2).clamp_min(1e-6)
        tensor = torch.where(is_interior, smoothed, tensor)

    return tensor


def _clean_isolated_pixels(tensor: torch.Tensor) -> torch.Tensor:
    """Remove 1px isolated noise specks that differ from all 4 cardinal neighbors."""
    h, w = tensor.shape[2], tensor.shape[3]
    padded = F.pad(tensor, (1, 1, 1, 1), mode="reflect")
    up = padded[:, :, 0:h, 1 : w + 1]
    down = padded[:, :, 2 : h + 2, 1 : w + 1]
    left = padded[:, :, 1 : h + 1, 0:w]
    right = padded[:, :, 1 : h + 1, 2 : w + 2]

    cardinals = torch.stack([up, down, left, right], dim=2)
    min_dist = ((cardinals - tensor.unsqueeze(2)) ** 2).sum(dim=1).min(dim=1, keepdim=True).values
    median_val = cardinals.median(dim=2).values
    return torch.where(min_dist > 0.06, median_val, tensor)


def _shock_edge_snap(tensor: torch.Tensor, strength: float = 0.55) -> torch.Tensor:
    """Coherent shock filter that sharpens anti-aliased edge ramps without moving contours."""
    h, w = tensor.shape[2], tensor.shape[3]
    lum = 0.299 * tensor[:, 0:1] + 0.587 * tensor[:, 1:2] + 0.114 * tensor[:, 2:3]

    pad_l = F.pad(lum, (1, 1, 1, 1), mode="reflect")
    nbr_l = pad_l.unfold(2, 3, 1).unfold(3, 3, 1).reshape(1, 1, h, w, 9)

    pad_c = F.pad(tensor, (1, 1, 1, 1), mode="reflect")
    nbr_c = pad_c.unfold(2, 3, 1).unfold(3, 3, 1).reshape(1, 3, h, w, 9)

    max_idx = nbr_l.argmax(dim=4, keepdim=True)
    min_idx = nbr_l.argmin(dim=4, keepdim=True)
    rgb_max = torch.gather(nbr_c, 4, max_idx.expand(1, 3, h, w, 1)).squeeze(4)
    rgb_min = torch.gather(nbr_c, 4, min_idx.expand(1, 3, h, w, 1)).squeeze(4)

    spread = nbr_l.max(dim=4).values - nbr_l.min(dim=4).values
    lap = nbr_l.mean(dim=4) - lum
    is_aa_edge = (spread > 0.08) & (spread < 0.70)

    target = torch.where(lap < 0.0, rgb_max, rgb_min)
    snapped = tensor + strength * (target - tensor)
    return torch.where(is_aa_edge, snapped, tensor)


def _dehalo_alpha_rgb(rgb_np: np.ndarray, alpha_np: np.ndarray, passes: int = 2) -> np.ndarray:
    """Bleed opaque foreground RGB into semi-transparent edge pixels to prevent white halos."""
    out = rgb_np.astype(np.float32, copy=True)
    opaque = alpha_np >= 245
    if not np.any(opaque):
        return rgb_np
    for _ in range(passes):
        need = ~opaque
        if not np.any(need):
            break
        acc = np.zeros_like(out)
        cnt = np.zeros(alpha_np.shape, dtype=np.float32)
        h, w = alpha_np.shape
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy == 0 and dx == 0:
                    continue
                sy0, sy1 = max(0, -dy), h - max(0, dy)
                sx0, sx1 = max(0, -dx), w - max(0, dx)
                ty0, ty1 = max(0, dy), h - max(0, -dy)
                tx0, tx1 = max(0, dx), w - max(0, -dx)
                m = opaque[sy0:sy1, sx0:sx1]
                acc[ty0:ty1, tx0:tx1][m] += out[sy0:sy1, sx0:sx1][m]
                cnt[ty0:ty1, tx0:tx1][m] += 1.0
        fill_mask = need & (cnt > 0)
        if not np.any(fill_mask):
            break
        out[fill_mask] = acc[fill_mask] / cnt[fill_mask, None]
        opaque = opaque | fill_mask
    return np.clip(out, 0, 255).round().astype(np.uint8)


def preprocess_with_vision_ai(
    rgb: Image.Image,
    alpha: Image.Image | None,
    profile: ImageProfile,
) -> tuple[Image.Image, str]:
    """Run adaptive upscaling + PyTorch denoising, edge-snap, and alpha preservation."""
    is_low_res = max(rgb.size) < 600
    resample_mode = Image.Resampling.BICUBIC if is_low_res else Image.Resampling.LANCZOS

    scale = min(float(profile.upscale_factor), 2048.0 / max(rgb.size))
    target_w = max(1, round(rgb.width * scale))
    target_h = max(1, round(rgb.height * scale))
    if target_w != rgb.width or target_h != rgb.height:
        rgb = rgb.resize((target_w, target_h), resample=resample_mode)
        if alpha is not None:
            alpha = alpha.resize((target_w, target_h), resample=resample_mode)

    img_np = np.array(rgb, dtype=np.uint8, copy=True)
    if alpha is not None:
        alpha_np_raw = np.asarray(alpha, dtype=np.uint8)
        img_np = _dehalo_alpha_rgb(img_np, alpha_np_raw, passes=2)

    device = _select_compute_device()
    tensor = torch.from_numpy(img_np).permute(2, 0, 1).unsqueeze(0).float().to(device) / 255.0

    with torch.no_grad():
        if profile.bilateral_passes > 0:
            tensor = _edge_gated_bilateral(
                tensor,
                passes=profile.bilateral_passes,
                sigma_color=profile.sigma_color,
            )
        if is_low_res:
            tensor = _clean_isolated_pixels(tensor)
        if profile.kind in ("logo", "line_art", "illustration"):
            tensor = _shock_edge_snap(tensor, strength=0.50 if profile.kind == "illustration" else 0.60)

    out_np = (
        tensor.squeeze(0).permute(1, 2, 0).clamp(0.0, 1.0).cpu() * 255.0
    ).round().byte().numpy()
    cleaned_rgb = Image.fromarray(out_np, mode="RGB")

    if alpha is not None:
        alpha_np = np.asarray(alpha, dtype=np.uint8)
        max_alpha = int(alpha_np.max())
        if max_alpha <= 8:
            out_alpha = np.zeros_like(alpha_np)
        elif max_alpha >= 240:
            # 50% coverage threshold preserves 1px antialiased strokes without white haloing
            out_alpha = np.where(alpha_np >= 128, 255, 0).astype(np.uint8)
        else:
            # Purely semi-transparent image: preserve visible regions above noise floor
            out_alpha = np.where(alpha_np > 8, 255, 0).astype(np.uint8)
        cleaned_rgba = cleaned_rgb.convert("RGBA")
        cleaned_rgba.putalpha(Image.fromarray(out_alpha, mode="L"))
        return cleaned_rgba, str(device)

    return cleaned_rgb.convert("RGBA"), str(device)

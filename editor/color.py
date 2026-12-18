"""Perceptual color utilities (sRGB <-> CIELAB, Delta E 2000) for palette editing."""

from __future__ import annotations

import colorsys
import math
import re
from typing import Iterable, Sequence

RGB = tuple[int, int, int]

_NAMED = {
    "black": (0, 0, 0),
    "white": (255, 255, 255),
    "red": (255, 0, 0),
    "lime": (0, 255, 0),
    "blue": (0, 0, 255),
    "yellow": (255, 255, 0),
    "cyan": (0, 255, 255),
    "aqua": (0, 255, 255),
    "magenta": (255, 0, 255),
    "fuchsia": (255, 0, 255),
    "silver": (192, 192, 192),
    "gray": (128, 128, 128),
    "grey": (128, 128, 128),
    "maroon": (128, 0, 0),
    "olive": (128, 128, 0),
    "green": (0, 128, 0),
    "purple": (128, 0, 128),
    "teal": (0, 128, 128),
    "navy": (0, 0, 128),
    "orange": (255, 165, 0),
    "transparent": (0, 0, 0),
}

_HEX_RE = re.compile(r"^#([0-9a-fA-F]{3,8})$")
_RGB_RE = re.compile(r"^rgba?\(([^)]+)\)$", re.IGNORECASE)


def parse_color(value: str | None) -> tuple[int, int, int, float] | None:
    """Parse CSS color strings into (r, g, b, alpha in 0..1). Returns None for none/url()."""
    if value is None:
        return None
    s = value.strip().lower()
    if not s or s in ("none", "transparent", "inherit", "currentcolor"):
        if s == "transparent":
            return (0, 0, 0, 0.0)
        return None
    if s.startswith("url("):
        return None
    if s in _NAMED:
        r, g, b = _NAMED[s]
        return (r, g, b, 1.0 if s != "transparent" else 0.0)
    m = _HEX_RE.match(s)
    if m:
        h = m.group(1)
        if len(h) in (3, 4):
            h = "".join(c * 2 for c in h)
        if len(h) == 6:
            return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 1.0)
        if len(h) == 8:
            return (
                int(h[0:2], 16),
                int(h[2:4], 16),
                int(h[4:6], 16),
                int(h[6:8], 16) / 255.0,
            )
        return None
    m = _RGB_RE.match(s)
    if m:
        parts = [p.strip() for p in re.split(r"[,/\s]+", m.group(1)) if p.strip()]
        if len(parts) < 3:
            return None

        def _chan(p: str) -> int:
            if p.endswith("%"):
                return max(0, min(255, round(float(p[:-1]) * 2.55)))
            return max(0, min(255, round(float(p))))

        try:
            r, g, b = _chan(parts[0]), _chan(parts[1]), _chan(parts[2])
            a = 1.0
            if len(parts) >= 4:
                ap = parts[3]
                a = float(ap[:-1]) / 100.0 if ap.endswith("%") else float(ap)
                a = max(0.0, min(1.0, a))
            return (r, g, b, a)
        except ValueError:
            return None
    return None


def normalize_hex(value: str) -> str | None:
    """Return canonical lowercase #rrggbb or #rrggbbaa for solid colors."""
    parsed = parse_color(value)
    if parsed is None:
        return None
    r, g, b, a = parsed
    if a >= 0.9995:
        return f"#{r:02x}{g:02x}{b:02x}"
    return f"#{r:02x}{g:02x}{b:02x}{max(0, min(255, round(a * 255))):02x}"


def format_hex(rgb: Sequence[float], alpha: float | None = None) -> str:
    r, g, b = (max(0, min(255, round(float(c)))) for c in rgb[:3])
    if alpha is None or alpha >= 0.9995:
        return f"#{r:02x}{g:02x}{b:02x}"
    return f"#{r:02x}{g:02x}{b:02x}{max(0, min(255, round(alpha * 255))):02x}"


def _srgb_channel_to_linear(c: float) -> float:
    c = max(0.0, min(255.0, float(c))) / 255.0
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def _linear_to_srgb_channel(c: float) -> float:
    c = max(0.0, min(1.0, c))
    if c <= 0.0031308:
        return 12.92 * c
    return 1.055 * (c ** (1.0 / 2.4)) - 0.055


def rgb_to_lab(rgb: Sequence[float]) -> tuple[float, float, float]:
    """Convert sRGB (0..255) to CIELAB (D65 white point)."""
    r = _srgb_channel_to_linear(float(rgb[0]))
    g = _srgb_channel_to_linear(float(rgb[1]))
    b = _srgb_channel_to_linear(float(rgb[2]))
    # sRGB D65 matrix
    x = 0.4124564 * r + 0.3575761 * g + 0.1804375 * b
    y = 0.2126729 * r + 0.7151522 * g + 0.0721750 * b
    z = 0.0193339 * r + 0.1191920 * g + 0.9503041 * b
    xn, yn, zn = 0.95047, 1.0, 1.08883

    def f(t: float) -> float:
        return t ** (1.0 / 3.0) if t > 0.008856 else (7.787 * t + 16.0 / 116.0)

    fx, fy, fz = f(x / xn), f(y / yn), f(z / zn)
    L = 116.0 * fy - 16.0
    a = 500.0 * (fx - fy)
    bb = 200.0 * (fy - fz)
    return (L, a, bb)


def lab_to_rgb(lab: Sequence[float]) -> tuple[int, int, int]:
    """Convert CIELAB to sRGB (clamped 0..255)."""
    L, a, b = float(lab[0]), float(lab[1]), float(lab[2])
    fy = (L + 16.0) / 116.0
    fx = fy + a / 500.0
    fz = fy - b / 200.0
    xn, yn, zn = 0.95047, 1.0, 1.08883

    def finv(t: float) -> float:
        return t ** 3 if t > 0.2068930344 else (t - 16.0 / 116.0) / 7.787

    x = xn * finv(fx)
    y = yn * finv(fy)
    z = zn * finv(fz)
    r = 3.2404542 * x - 1.5371385 * y - 0.4985314 * z
    g = -0.9692660 * x + 1.8760108 * y + 0.0415560 * z
    bb = 0.0556434 * x - 0.2040259 * y + 1.0572252 * z
    return (
        int(round(max(0, min(1, _linear_to_srgb_channel(r))) * 255)),
        int(round(max(0, min(1, _linear_to_srgb_channel(g))) * 255)),
        int(round(max(0, min(1, _linear_to_srgb_channel(bb))) * 255)),
    )


def delta_e_76(lab1: Sequence[float], lab2: Sequence[float]) -> float:
    return math.sqrt(sum((float(a) - float(b)) ** 2 for a, b in zip(lab1, lab2)))


def delta_e_2000(
    lab1: Sequence[float], lab2: Sequence[float], k_l: float = 1.0, k_c: float = 1.0, k_h: float = 1.0
) -> float:
    """CIEDE2000 perceptual color difference."""
    L1, a1, b1 = (float(v) for v in lab1)
    L2, a2, b2 = (float(v) for v in lab2)
    C1 = math.hypot(a1, b1)
    C2 = math.hypot(a2, b2)
    C_bar = (C1 + C2) / 2.0
    G = 0.5 * (1.0 - math.sqrt((C_bar ** 7) / (C_bar ** 7 + 25.0 ** 7))) if C_bar > 0 else 0.0
    a1p = (1.0 + G) * a1
    a2p = (1.0 + G) * a2
    C1p = math.hypot(a1p, b1)
    C2p = math.hypot(a2p, b2)

    def hp(a: float, b: float) -> float:
        if a == 0.0 and b == 0.0:
            return 0.0
        h = math.degrees(math.atan2(b, a))
        return h + 360.0 if h < 0 else h

    h1p = hp(a1p, b1)
    h2p = hp(a2p, b2)
    dLp = L2 - L1
    dCp = C2p - C1p
    if C1p * C2p == 0:
        dhp = 0.0
    else:
        dh = h2p - h1p
        if dh > 180.0:
            dh -= 360.0
        elif dh < -180.0:
            dh += 360.0
        dhp = dh
    dHp = 2.0 * math.sqrt(C1p * C2p) * math.sin(math.radians(dhp / 2.0))

    Lp_bar = (L1 + L2) / 2.0
    Cp_bar = (C1p + C2p) / 2.0
    if C1p * C2p == 0:
        Hp_bar = h1p + h2p
    else:
        if abs(h1p - h2p) <= 180.0:
            Hp_bar = (h1p + h2p) / 2.0
        elif (h1p + h2p) < 360.0:
            Hp_bar = (h1p + h2p + 360.0) / 2.0
        else:
            Hp_bar = (h1p + h2p - 360.0) / 2.0

    T = (
        1.0
        - 0.17 * math.cos(math.radians(Hp_bar - 30.0))
        + 0.24 * math.cos(math.radians(2.0 * Hp_bar))
        + 0.32 * math.cos(math.radians(3.0 * Hp_bar + 6.0))
        - 0.20 * math.cos(math.radians(4.0 * Hp_bar - 63.0))
    )
    d_theta = 30.0 * math.exp(-(((Hp_bar - 275.0) / 25.0) ** 2))
    R_C = 2.0 * math.sqrt((Cp_bar ** 7) / (Cp_bar ** 7 + 25.0 ** 7)) if Cp_bar > 0 else 0.0
    S_L = 1.0 + (0.015 * (Lp_bar - 50.0) ** 2) / math.sqrt(20.0 + (Lp_bar - 50.0) ** 2)
    S_C = 1.0 + 0.045 * Cp_bar
    S_H = 1.0 + 0.015 * Cp_bar * T
    R_T = -math.sin(math.radians(2.0 * d_theta)) * R_C
    tL = dLp / (k_l * S_L)
    tC = dCp / (k_c * S_C)
    tH = dHp / (k_h * S_H)
    return math.sqrt(max(0.0, tL * tL + tC * tC + tH * tH + R_T * tC * tH))


def delta_e(rgb1: Sequence[float], rgb2: Sequence[float], method: str = "2000") -> float:
    """Perceptual distance between two sRGB colors."""
    if method == "76":
        return delta_e_76(rgb_to_lab(rgb1), rgb_to_lab(rgb2))
    return delta_e_2000(rgb_to_lab(rgb1), rgb_to_lab(rgb2))


def merge_color_values(colors: Iterable[tuple[Sequence[float], float]]) -> tuple[int, int, int]:
    """Weighted average of sRGB colors performed in CIELAB (perceptually uniform)."""
    total = 0.0
    acc = [0.0, 0.0, 0.0]
    for rgb, weight in colors:
        w = max(0.0, float(weight))
        if w <= 0:
            continue
        lab = rgb_to_lab(rgb)
        acc[0] += lab[0] * w
        acc[1] += lab[1] * w
        acc[2] += lab[2] * w
        total += w
    if total <= 0:
        return (0, 0, 0)
    return lab_to_rgb((acc[0] / total, acc[1] / total, acc[2] / total))


def color_to_lab(value: str) -> tuple[float, float, float] | None:
    parsed = parse_color(value)
    if parsed is None:
        return None
    return rgb_to_lab(parsed[:3])


def rgb_to_hsv(rgb: Sequence[float]) -> tuple[float, float, float]:
    r, g, b = (max(0.0, min(1.0, float(c) / 255.0)) for c in rgb[:3])
    return colorsys.rgb_to_hsv(r, g, b)

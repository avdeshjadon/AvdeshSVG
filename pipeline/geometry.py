"""SVG geometry post-processing: micro-speckle pruning, Douglas-Peucker +
corner-aware Catmull-Rom cubic Bezier smoothing, primitive recognition
(<circle>, <rect>), viewBox normalization, and palette extraction.
"""

from __future__ import annotations

import math
import re

SVG_PATTERN = re.compile(r"<svg\b.*?</svg>", re.DOTALL | re.IGNORECASE)
PATH_TAG_PATTERN = re.compile(r"<path\b[^>]*?/?>", re.IGNORECASE)
D_ATTR_PATTERN = re.compile(r'\bd="([^"]+)"', re.IGNORECASE)
FILL_ATTR_PATTERN = re.compile(r'\bfill="([^"]+)"', re.IGNORECASE)
TRANSFORM_ATTR_PATTERN = re.compile(r'\btransform="[^"]+"', re.IGNORECASE)
CMD_TOKEN_PATTERN = re.compile(
    r"[MmLlHhVvCcSsQqTtAaZz]|-?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?"
)
NUM_PATTERN = re.compile(r"-?(?:\d+\.?\d*|\.\d+)")
FILL_HEX_PATTERN = re.compile(r'fill="(#[0-9a-fA-F]{3,8})"', re.IGNORECASE)


def extract_svg(raw_output: str) -> str:
    """Extract clean <svg>...</svg> block from output."""
    match = SVG_PATTERN.search(raw_output)
    if match:
        return match.group(0).strip()
    start = raw_output.lower().find("<svg")
    if start != -1:
        return raw_output[start:].strip() + "\n</svg>"
    raise ValueError("Vectorizer output did not contain a valid <svg>...</svg> block.")


def _parse_subpaths(d_attr: str) -> list[tuple[list[tuple[float, float]], bool]] | None:
    """Parse d attribute into a list of (points, is_closed) subpaths.
    Returns None if unsupported commands (A, Q, S, T) are present.
    """
    tokens = CMD_TOKEN_PATTERN.findall(d_attr)
    if not tokens:
        return None

    subpaths: list[tuple[list[tuple[float, float]], bool]] = []
    pts: list[tuple[float, float]] = []
    closed = False
    cx, cy = 0.0, 0.0
    sx, sy = 0.0, 0.0
    idx = 0
    cmd = ""

    while idx < len(tokens):
        tok = tokens[idx]
        if tok.isalpha():
            cmd = tok
            idx += 1
            if cmd in ("Z", "z"):
                closed = True
                cx, cy = sx, sy
                if pts:
                    subpaths.append((pts, True))
                    pts = []
                closed = False
            continue

        if cmd == "M":
            if pts:
                subpaths.append((pts, closed))
                pts = []
                closed = False
            cx, cy = float(tokens[idx]), float(tokens[idx + 1])
            sx, sy = cx, cy
            pts.append((cx, cy))
            idx += 2
            cmd = "L"
        elif cmd == "m":
            if pts:
                subpaths.append((pts, closed))
                pts = []
                closed = False
            cx += float(tokens[idx])
            cy += float(tokens[idx + 1])
            sx, sy = cx, cy
            pts.append((cx, cy))
            idx += 2
            cmd = "l"
        elif cmd == "L":
            cx, cy = float(tokens[idx]), float(tokens[idx + 1])
            pts.append((cx, cy))
            idx += 2
        elif cmd == "l":
            cx += float(tokens[idx])
            cy += float(tokens[idx + 1])
            pts.append((cx, cy))
            idx += 2
        elif cmd == "H":
            cx = float(tokens[idx])
            pts.append((cx, cy))
            idx += 1
        elif cmd == "h":
            cx += float(tokens[idx])
            pts.append((cx, cy))
            idx += 1
        elif cmd == "V":
            cy = float(tokens[idx])
            pts.append((cx, cy))
            idx += 1
        elif cmd == "v":
            cy += float(tokens[idx])
            pts.append((cx, cy))
            idx += 1
        elif cmd == "C":
            x1, y1 = float(tokens[idx]), float(tokens[idx + 1])
            x2, y2 = float(tokens[idx + 2]), float(tokens[idx + 3])
            x3, y3 = float(tokens[idx + 4]), float(tokens[idx + 5])
            mx = 0.125 * cx + 0.375 * x1 + 0.375 * x2 + 0.125 * x3
            my = 0.125 * cy + 0.375 * y1 + 0.375 * y2 + 0.125 * y3
            pts.append((mx, my))
            pts.append((x3, y3))
            cx, cy = x3, y3
            idx += 6
        elif cmd == "c":
            x1, y1 = cx + float(tokens[idx]), cy + float(tokens[idx + 1])
            x2, y2 = cx + float(tokens[idx + 2]), cy + float(tokens[idx + 3])
            x3, y3 = cx + float(tokens[idx + 4]), cy + float(tokens[idx + 5])
            mx = 0.125 * cx + 0.375 * x1 + 0.375 * x2 + 0.125 * x3
            my = 0.125 * cy + 0.375 * y1 + 0.375 * y2 + 0.125 * y3
            pts.append((mx, my))
            pts.append((x3, y3))
            cx, cy = x3, y3
            idx += 6
        else:
            return None

    if pts:
        subpaths.append((pts, closed))
    return subpaths if subpaths else None


def _douglas_peucker(pts: list[tuple[float, float]], epsilon: float) -> list[tuple[float, float]]:
    if len(pts) <= 2:
        return pts

    x1, y1 = pts[0]
    x2, y2 = pts[-1]
    dx = x2 - x1
    dy = y2 - y1
    seg_len_sq = dx * dx + dy * dy

    max_dist_sq = -1.0
    max_idx = 0
    for i in range(1, len(pts) - 1):
        px, py = pts[i]
        if seg_len_sq < 1e-9:
            dist_sq = (px - x1) ** 2 + (py - y1) ** 2
        else:
            t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / seg_len_sq))
            proj_x = x1 + t * dx
            proj_y = y1 + t * dy
            dist_sq = (px - proj_x) ** 2 + (py - proj_y) ** 2
        if dist_sq > max_dist_sq:
            max_dist_sq = dist_sq
            max_idx = i

    if max_dist_sq > epsilon * epsilon:
        left = _douglas_peucker(pts[: max_idx + 1], epsilon)
        right = _douglas_peucker(pts[max_idx:], epsilon)
        return left[:-1] + right
    return [pts[0], pts[-1]]


def _simplify_closed(pts: list[tuple[float, float]], epsilon: float) -> list[tuple[float, float]]:
    """Simplify a closed polygon while preserving corners and removing staircase jitter."""
    # Deduplicate consecutive identical points
    dedup: list[tuple[float, float]] = []
    for p in pts:
        if not dedup or math.hypot(p[0] - dedup[-1][0], p[1] - dedup[-1][1]) > 0.25:
            dedup.append(p)
    if len(dedup) > 1 and math.hypot(dedup[0][0] - dedup[-1][0], dedup[0][1] - dedup[-1][1]) < 0.25:
        dedup.pop()
    if len(dedup) < 4:
        return dedup

    # Split at furthest point from pts[0] so DP handles closed loops cleanly
    x0, y0 = dedup[0]
    far_idx = max(range(1, len(dedup)), key=lambda i: (dedup[i][0] - x0) ** 2 + (dedup[i][1] - y0) ** 2)
    part1 = _douglas_peucker(dedup[: far_idx + 1], epsilon)
    part2 = _douglas_peucker(dedup[far_idx:] + [dedup[0]], epsilon)
    combined = part1[:-1] + part2[:-1]
    return combined if len(combined) >= 3 else dedup


def _is_sharp_corner(p_prev: tuple[float, float], p_curr: tuple[float, float], p_next: tuple[float, float]) -> bool:
    v1x, v1y = p_curr[0] - p_prev[0], p_curr[1] - p_prev[1]
    v2x, v2y = p_next[0] - p_curr[0], p_next[1] - p_curr[1]
    n1 = math.hypot(v1x, v1y)
    n2 = math.hypot(v2x, v2y)
    if n1 < 1e-6 or n2 < 1e-6:
        return False
    cos_theta = max(-1.0, min(1.0, (v1x * v2x + v1y * v2y) / (n1 * n2)))
    # Interior angle < ~115 degrees -> keep crisp corner
    return cos_theta < 0.35


def _smooth_non_corners(
    pts: list[tuple[float, float]],
    corners: list[bool],
    iterations: int = 3,
) -> list[tuple[float, float]]:
    """Apply corner-pinned Laplacian smoothing to eliminate 2-4px contour wobble."""
    n = len(pts)
    if n < 5:
        return pts
    curr = list(pts)
    for _ in range(iterations):
        nxt = list(curr)
        for i in range(n):
            if corners[i]:
                continue
            px, py = curr[(i - 1) % n]
            cx, cy = curr[i]
            nx, ny = curr[(i + 1) % n]
            nxt[i] = (0.25 * px + 0.5 * cx + 0.25 * nx, 0.25 * py + 0.5 * cy + 0.25 * ny)
        curr = nxt
    return curr


def _fit_smooth_subpath(
    pts: list[tuple[float, float]],
    closed: bool,
    epsilon: float,
) -> str:
    """Convert simplified points into corner-aware Catmull-Rom cubic Bezier SVG commands."""
    if not closed or len(pts) < 4:
        cmds = [f"M{pts[0][0]:.2f},{pts[0][1]:.2f}"]
        for x, y in pts[1:]:
            cmds.append(f"L{x:.2f},{y:.2f}")
        if closed:
            cmds.append("Z")
        return "".join(cmds)

    simp = _simplify_closed(pts, epsilon=epsilon)
    n = len(simp)
    if n < 3:
        return ""

    corners = [_is_sharp_corner(simp[(i - 1) % n], simp[i], simp[(i + 1) % n]) for i in range(n)]
    simp = _smooth_non_corners(simp, corners, iterations=3)

    cmds = [f"M{simp[0][0]:.2f},{simp[0][1]:.2f}"]
    tension = 6.0  # Standard Catmull-Rom 1/6 factor

    for i in range(n):
        p0 = simp[(i - 1) % n]
        p1 = simp[i]
        p2 = simp[(i + 1) % n]
        p3 = simp[(i + 2) % n]

        if corners[i] and corners[(i + 1) % n]:
            cmds.append(f"L{p2[0]:.2f},{p2[1]:.2f}")
            continue

        if corners[i]:
            c1x, c1y = p1[0] + (p2[0] - p1[0]) / 3.0, p1[1] + (p2[1] - p1[1]) / 3.0
        else:
            c1x = p1[0] + (p2[0] - p0[0]) / tension
            c1y = p1[1] + (p2[1] - p0[1]) / tension

        if corners[(i + 1) % n]:
            c2x, c2y = p2[0] - (p2[0] - p1[0]) / 3.0, p2[1] - (p2[1] - p1[1]) / 3.0
        else:
            c2x = p2[0] - (p3[0] - p1[0]) / tension
            c2y = p2[1] - (p3[1] - p1[1]) / tension

        cmds.append(f"C{c1x:.2f},{c1y:.2f},{c2x:.2f},{c2y:.2f},{p2[0]:.2f},{p2[1]:.2f}")

    cmds.append("Z")
    return "".join(cmds)


def _polygon_area(pts: list[tuple[float, float]]) -> float:
    area = 0.0
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        area += x1 * y2 - x2 * y1
    return abs(area) * 0.5


def _try_convert_primitive(
    pts: list[tuple[float, float]],
    fill: str,
) -> str | None:
    """Convert near-exact circular or rectangular closed subpath into <circle> or <rect>."""
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    w = max_x - min_x
    h = max_y - min_y
    if min(w, h) < 8.0:
        return None

    if abs(w - h) / max(w, h) < 0.04:
        cx = (min_x + max_x) * 0.5
        cy = (min_y + max_y) * 0.5
        r = (w + h) * 0.25
        max_dev = max(abs(math.hypot(px - cx, py - cy) - r) for px, py in pts)
        if max_dev / r < 0.045:
            return f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r:.2f}" fill="{fill}"/>'

    tol = max(1.5, 0.02 * min(w, h))
    on_perimeter = all(
        min(abs(px - min_x), abs(px - max_x), abs(py - min_y), abs(py - max_y)) <= tol
        for px, py in pts
    )
    if on_perimeter and _polygon_area(pts) >= 0.96 * w * h:
        return f'<rect x="{min_x:.2f}" y="{min_y:.2f}" width="{w:.2f}" height="{h:.2f}" fill="{fill}"/>'

    return None


def _is_micro_speckle(d_attr: str, min_span: float = 2.0) -> bool:
    """Return True if a path's coordinate bounding span is smaller than min_span."""
    nums = [float(x) for x in NUM_PATTERN.findall(d_attr)]
    if len(nums) < 4:
        return True
    xs = nums[0::2]
    ys = nums[1::2]
    if not xs or not ys:
        return True
    return (max(xs) - min(xs)) < min_span and (max(ys) - min(ys)) < min_span


def polish_svg(svg: str, width: int, height: int) -> tuple[str, list[str], int]:
    """Prune micro-paths, smooth staircases into cubic Beziers, upgrade primitives,
    normalize viewBox, and extract palette.
    """
    svg = extract_svg(svg)

    open_end = svg.find(">")
    if open_end != -1:
        tag = svg[: open_end + 1]
        if "viewbox=" not in tag.lower():
            tag = tag[:-1] + f' viewBox="0 0 {width} {height}">'
        if "shape-rendering=" not in tag.lower():
            tag = tag[:-1] + ' shape-rendering="geometricPrecision">'
        svg = tag + svg[open_end + 1 :]

    all_paths = PATH_TAG_PATTERN.findall(svg)
    prune_speckles = len(all_paths) > 4
    dp_epsilon = max(1.6, 0.002 * max(width, height))

    def _refine_path(m: re.Match[str]) -> str:
        tag_str = m.group(0)
        d_match = D_ATTR_PATTERN.search(tag_str)
        if not d_match:
            return tag_str
        d_attr = d_match.group(1)
        if prune_speckles and _is_micro_speckle(d_attr):
            return ""
        if TRANSFORM_ATTR_PATTERN.search(tag_str):
            return tag_str

        subpaths = _parse_subpaths(d_attr)
        if not subpaths:
            return tag_str

        fill_match = FILL_ATTR_PATTERN.search(tag_str)
        if len(subpaths) == 1 and subpaths[0][1] and fill_match:
            primitive = _try_convert_primitive(subpaths[0][0], fill_match.group(1))
            if primitive is not None:
                return primitive

        smoothed_d = "".join(_fit_smooth_subpath(pts, closed, dp_epsilon) for pts, closed in subpaths)
        if not smoothed_d:
            return ""
        return tag_str[: d_match.start(1)] + smoothed_d + tag_str[d_match.end(1) :]

    svg = PATH_TAG_PATTERN.sub(_refine_path, svg)
    svg = re.sub(r"\n{2,}", "\n", svg)

    counts: dict[str, int] = {}
    for c in FILL_HEX_PATTERN.findall(svg):
        low = c.lower()
        counts[low] = counts.get(low, 0) + 1
    palette = [c for c, _ in sorted(counts.items(), key=lambda kv: -kv[1])][:24]

    shape_count = len(re.findall(r"<(path|circle|rect|ellipse|polygon)\b", svg, re.IGNORECASE))
    return svg, palette, shape_count

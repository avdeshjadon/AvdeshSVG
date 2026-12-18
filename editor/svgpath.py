"""Robust SVG path parsing, flattening, transforms, and serialization.

Segments are absolute and normalized:
  ("M", x, y)
  ("L", x, y)
  ("C", x1, y1, x2, y2, x, y)
  ("Q", x1, y1, x, y)
  ("A", rx, ry, rotation, large_arc, sweep, x, y)
  ("Z",)

H/V become L, S becomes C, T becomes Q.
"""

from __future__ import annotations

import math
import re
from typing import Iterable, Sequence

Point = tuple[float, float]
Segment = tuple
Subpath = tuple[Segment, ...]
Matrix = tuple[float, float, float, float, float, float]

_CMD = set("MmLlHhVvCcSsQqTtAaZz")
_NUM_RE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_MATRIX_RE = re.compile(r"(matrix|translate|scale|rotate|skewX|skewY)\s*\(([^)]*)\)", re.IGNORECASE)
_NUMSPLIT_RE = re.compile(r"[\s,]+")


class PathParseError(ValueError):
    pass


class _Scanner:
    def __init__(self, data: str) -> None:
        self.s = data
        self.i = 0
        self.n = len(data)

    def skip(self) -> None:
        while self.i < self.n and self.s[self.i] in " \t\r\n,":
            self.i += 1

    def eof(self) -> bool:
        self.skip()
        return self.i >= self.n

    def peek_cmd(self) -> str | None:
        self.skip()
        if self.i < self.n and self.s[self.i] in _CMD:
            return self.s[self.i]
        return None

    def read_cmd(self) -> str:
        self.skip()
        if self.i < self.n and self.s[self.i] in _CMD:
            c = self.s[self.i]
            self.i += 1
            return c
        raise PathParseError(f"Expected command at {self.i}")

    def read_number(self) -> float:
        self.skip()
        m = _NUM_RE.match(self.s, self.i)
        if not m:
            raise PathParseError(f"Expected number at {self.i}: {self.s[self.i:self.i+20]!r}")
        self.i = m.end()
        return float(m.group(0))

    def read_flag(self) -> int:
        self.skip()
        if self.i < self.n and self.s[self.i] in "01":
            v = int(self.s[self.i])
            self.i += 1
            return v
        raise PathParseError(f"Expected arc flag at {self.i}")

    def has_number(self) -> bool:
        self.skip()
        return self.i < self.n and (self.s[self.i].isdigit() or self.s[self.i] in "+-.")


def _arc_to_center(
    x1: float,
    y1: float,
    rx: float,
    ry: float,
    phi_deg: float,
    large: int,
    sweep: int,
    x2: float,
    y2: float,
) -> tuple[float, float, float, float, float, float, float] | None:
    rx = abs(rx)
    ry = abs(ry)
    if rx < 1e-12 or ry < 1e-12:
        return None
    if abs(x1 - x2) < 1e-12 and abs(y1 - y2) < 1e-12:
        return None
    phi = math.radians(phi_deg % 360.0)
    cos_p, sin_p = math.cos(phi), math.sin(phi)
    dx = (x1 - x2) / 2.0
    dy = (y1 - y2) / 2.0
    x1p = cos_p * dx + sin_p * dy
    y1p = -sin_p * dx + cos_p * dy
    lam = (x1p * x1p) / (rx * rx) + (y1p * y1p) / (ry * ry)
    if lam > 1.0:
        s = math.sqrt(lam)
        rx *= s
        ry *= s
    num = rx * rx * ry * ry - rx * rx * y1p * y1p - ry * ry * x1p * x1p
    den = rx * rx * y1p * y1p + ry * ry * x1p * x1p
    if den < 1e-18:
        return None
    coef = math.sqrt(max(0.0, num / den)) * (-1.0 if large == sweep else 1.0)
    cxp = coef * rx * y1p / ry
    cyp = -coef * ry * x1p / rx
    cx = cos_p * cxp - sin_p * cyp + (x1 + x2) / 2.0
    cy = sin_p * cxp + cos_p * cyp + (y1 + y2) / 2.0
    ux, uy = (x1p - cxp) / rx, (y1p - cyp) / ry
    vx, vy = (-x1p - cxp) / rx, (-y1p - cyp) / ry
    theta1 = math.atan2(uy, ux)
    dtheta = math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)
    if sweep == 0 and dtheta > 0:
        dtheta -= 2.0 * math.pi
    elif sweep == 1 and dtheta < 0:
        dtheta += 2.0 * math.pi
    return cx, cy, rx, ry, theta1, dtheta, phi


def _flatten_arc(
    x1: float,
    y1: float,
    seg: Segment,
    tol: float,
) -> list[Point]:
    rx, ry, rot, large, sweep, x2, y2 = seg[1:]
    info = _arc_to_center(x1, y1, rx, ry, rot, int(large), int(sweep), x2, y2)
    if info is None:
        return [(x2, y2)]
    cx, cy, rx, ry, theta1, dtheta, phi = info
    r = max(rx, ry)
    step = 2.0 * math.acos(max(-1.0, min(1.0, 1.0 - tol / max(r, 1e-6))))
    steps = int(math.ceil(abs(dtheta) / max(step, 1e-4)))
    steps = max(4, min(180, steps))
    out: list[Point] = []
    cos_p, sin_p = math.cos(phi), math.sin(phi)
    for i in range(1, steps + 1):
        t = theta1 + dtheta * (i / steps)
        ct, st = math.cos(t), math.sin(t)
        x = cx + rx * ct * cos_p - ry * st * sin_p
        y = cy + rx * ct * sin_p + ry * st * cos_p
        out.append((x, y))
    out[-1] = (x2, y2)
    return out


def _flatten_cubic(p0: Point, p1: Point, p2: Point, p3: Point, tol: float, depth: int = 0) -> list[Point]:
    dx = p3[0] - p0[0]
    dy = p3[1] - p0[1]
    d = math.hypot(dx, dy)
    if d < 1e-9:
        flat = max(math.hypot(p1[0] - p0[0], p1[1] - p0[1]), math.hypot(p2[0] - p0[0], p2[1] - p0[1]))
    else:
        flat = max(abs((p1[0] - p0[0]) * dy - (p1[1] - p0[1]) * dx), abs((p2[0] - p0[0]) * dy - (p2[1] - p0[1]) * dx)) / d
    if flat <= tol or depth >= 10:
        return [p3]
    p01 = ((p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2)
    p12 = ((p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2)
    p23 = ((p2[0] + p3[0]) / 2, (p2[1] + p3[1]) / 2)
    p012 = ((p01[0] + p12[0]) / 2, (p01[1] + p12[1]) / 2)
    p123 = ((p12[0] + p23[0]) / 2, (p12[1] + p23[1]) / 2)
    mid = ((p012[0] + p123[0]) / 2, (p012[1] + p123[1]) / 2)
    return _flatten_cubic(p0, p01, p012, mid, tol, depth + 1) + _flatten_cubic(mid, p123, p23, p3, tol, depth + 1)


def parse_path(d: str) -> list[Subpath]:
    if not d or not d.strip():
        return []
    sc = _Scanner(d)
    subpaths: list[Subpath] = []
    current: list[Segment] = []
    cx = cy = sx = sy = 0.0
    prev_cmd = ""
    last_cmd = ""
    prev_c2: Point | None = None
    prev_q: Point | None = None

    def finish(closed: bool = False) -> None:
        nonlocal current
        if current:
            if closed and current[-1][0] != "Z":
                current.append(("Z",))
            subpaths.append(tuple(current))
            current = []

    def start_subpath(x: float, y: float) -> None:
        if current:
            subpaths.append(tuple(current))
        current.clear()
        current.append(("M", x, y))

    cmd = ""
    while not sc.eof():
        c = sc.peek_cmd()
        if c is not None:
            cmd = sc.read_cmd()
            if cmd in "Zz":
                if current:
                    finish(closed=True)
                cx, cy = sx, sy
                prev_cmd = cmd
                prev_c2 = None
                prev_q = None
                cmd = ""
                continue
        elif not cmd:
            break
        if not cmd:
            raise PathParseError("Unexpected token after closepath")

        try:
            if cmd in "Mm":
                x = sc.read_number()
                y = sc.read_number()
                if cmd == "m":
                    x += cx
                    y += cy
                finish()
                current.append(("M", x, y))
                cx = sx = x
                cy = sy = y
                cmd = "l" if cmd == "m" else "L"
                prev_c2 = prev_q = None
            elif cmd in "Ll":
                x = sc.read_number()
                y = sc.read_number()
                if cmd == "l":
                    x += cx
                    y += cy
                current.append(("L", x, y))
                cx, cy = x, y
                prev_c2 = prev_q = None
            elif cmd in "Hh":
                x = sc.read_number()
                if cmd == "h":
                    x += cx
                current.append(("L", x, cy))
                cx = x
                prev_c2 = prev_q = None
            elif cmd in "Vv":
                y = sc.read_number()
                if cmd == "v":
                    y += cy
                current.append(("L", cx, y))
                cy = y
                prev_c2 = prev_q = None
            elif cmd in "Cc":
                x1, y1, x2, y2, x, y = (sc.read_number() for _ in range(6))
                if cmd == "c":
                    x1 += cx
                    y1 += cy
                    x2 += cx
                    y2 += cy
                    x += cx
                    y += cy
                current.append(("C", x1, y1, x2, y2, x, y))
                prev_c2 = (x2, y2)
                prev_q = None
                cx, cy = x, y
            elif cmd in "Ss":
                x2, y2, x, y = (sc.read_number() for _ in range(4))
                if cmd == "s":
                    x2 += cx
                    y2 += cy
                    x += cx
                    y += cy
                if prev_cmd in "CcSs" and prev_c2 is not None:
                    x1, y1 = 2 * cx - prev_c2[0], 2 * cy - prev_c2[1]
                else:
                    x1, y1 = cx, cy
                current.append(("C", x1, y1, x2, y2, x, y))
                prev_c2 = (x2, y2)
                prev_q = None
                cx, cy = x, y
            elif cmd in "Qq":
                x1, y1, x, y = (sc.read_number() for _ in range(4))
                if cmd == "q":
                    x1 += cx
                    y1 += cy
                    x += cx
                    y += cy
                current.append(("Q", x1, y1, x, y))
                prev_q = (x1, y1)
                prev_c2 = None
                cx, cy = x, y
            elif cmd in "Tt":
                x, y = sc.read_number(), sc.read_number()
                if cmd == "t":
                    x += cx
                    y += cy
                if prev_cmd in "QqTt" and prev_q is not None:
                    x1, y1 = 2 * cx - prev_q[0], 2 * cy - prev_q[1]
                else:
                    x1, y1 = cx, cy
                current.append(("Q", x1, y1, x, y))
                prev_q = (x1, y1)
                prev_c2 = None
                cx, cy = x, y
            elif cmd in "Aa":
                rx, ry, rot = sc.read_number(), sc.read_number(), sc.read_number()
                large = sc.read_flag()
                sweep = sc.read_flag()
                x, y = sc.read_number(), sc.read_number()
                if cmd == "a":
                    x += cx
                    y += cy
                current.append(("A", rx, ry, rot, large, sweep, x, y))
                prev_c2 = prev_q = None
                cx, cy = x, y
            else:
                raise PathParseError(f"Unknown command {cmd}")
            prev_cmd = cmd
            last_cmd = cmd
        except PathParseError:
            raise
        except (IndexError, ValueError) as exc:
            raise PathParseError(f"Malformed path near {cmd!r}: {exc}") from exc

    finish()
    return subpaths


def _fmt(v: float, precision: int) -> str:
    if abs(v) < 0.5 * 10 ** (-precision):
        return "0"
    s = f"{v:.{precision}f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    if s == "-0":
        return "0"
    return s


def serialize_path(subpaths: Iterable[Subpath], precision: int = 2) -> str:
    parts: list[str] = []
    f = lambda v: _fmt(float(v), precision)
    for sp in subpaths:
        for seg in sp:
            c = seg[0]
            if c == "M":
                parts.append(f"M{f(seg[1])} {f(seg[2])}")
            elif c == "L":
                parts.append(f"L{f(seg[1])} {f(seg[2])}")
            elif c == "C":
                parts.append(
                    f"C{f(seg[1])} {f(seg[2])} {f(seg[3])} {f(seg[4])} {f(seg[5])} {f(seg[6])}"
                )
            elif c == "Q":
                parts.append(f"Q{f(seg[1])} {f(seg[2])} {f(seg[3])} {f(seg[4])}")
            elif c == "A":
                parts.append(
                    f"A{f(seg[1])} {f(seg[2])} {f(seg[3])} {int(seg[4])} {int(seg[5])} {f(seg[6])} {f(seg[7])}"
                )
            elif c == "Z":
                parts.append("Z")
    return " ".join(parts)


def _clean_ring(points: list[Point]) -> list[Point]:
    out: list[Point] = []
    for p in points:
        if not out or math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) > 1e-7:
            out.append(p)
    if len(out) > 1 and math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) < 1e-7:
        out.pop()
    return out


def flatten_subpath(subpath: Subpath, tol: float = 0.35) -> list[Point]:
    pts: list[Point] = []
    cx = cy = 0.0
    for seg in subpath:
        c = seg[0]
        if c == "M":
            cx, cy = seg[1], seg[2]
            if pts:
                pts.append((cx, cy))
            else:
                pts.append((cx, cy))
        elif c == "L":
            cx, cy = seg[1], seg[2]
            pts.append((cx, cy))
        elif c == "C":
            p0 = (cx, cy)
            p1 = (seg[1], seg[2])
            p2 = (seg[3], seg[4])
            p3 = (seg[5], seg[6])
            pts.extend(_flatten_cubic(p0, p1, p2, p3, tol))
            cx, cy = p3
        elif c == "Q":
            p0 = (cx, cy)
            q = (seg[1], seg[2])
            p3 = (seg[3], seg[4])
            p1 = (p0[0] + 2.0 / 3.0 * (q[0] - p0[0]), p0[1] + 2.0 / 3.0 * (q[1] - p0[1]))
            p2 = (p3[0] + 2.0 / 3.0 * (q[0] - p3[0]), p3[1] + 2.0 / 3.0 * (q[1] - p3[1]))
            pts.extend(_flatten_cubic(p0, p1, p2, p3, tol))
            cx, cy = p3
        elif c == "A":
            pts.extend(_flatten_arc(cx, cy, seg, tol))
            cx, cy = seg[6], seg[7]
        elif c == "Z":
            pass
    return _clean_ring(pts)


def flatten_rings(subpaths: Iterable[Subpath], tol: float = 0.35) -> list[list[Point]]:
    rings = []
    for sp in subpaths:
        pts = flatten_subpath(sp, tol)
        if len(pts) >= 3:
            rings.append(pts)
    return rings


def is_closed(subpath: Subpath) -> bool:
    return bool(subpath) and subpath[-1][0] == "Z"


def points_to_subpath(points: Sequence[Point], closed: bool = True, precision: int = 2) -> Subpath:
    """Convert polygon vertices into a subpath using L segments."""
    pts = [(round(float(x), precision), round(float(y), precision)) for x, y in points]
    if not pts:
        return tuple()
    out: list[Segment] = [("M", pts[0][0], pts[0][1])]
    for p in pts[1:]:
        if abs(p[0] - out[-1][1]) > 1e-9 or abs(p[1] - out[-1][2]) > 1e-9:
            out.append(("L", p[0], p[1]))
    # Drop closing duplicate vertex
    if closed and len(out) > 2 and abs(pts[-1][0] - pts[0][0]) < 1e-7 and abs(pts[-1][1] - pts[0][1]) < 1e-7:
        out.pop()
    if closed:
        out.append(("Z",))
    return tuple(out)


# --- Transforms -----------------------------------------------------------------

IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def mat_mul(m1: Matrix, m2: Matrix) -> Matrix:
    """Return m1 * m2 (apply m2 first, then m1)."""
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (
        a1 * a2 + c1 * b2,
        b1 * a2 + d1 * b2,
        a1 * c2 + c1 * d2,
        b1 * c2 + d1 * d2,
        a1 * e2 + c1 * f2 + e1,
        b1 * e2 + d1 * f2 + f1,
    )


def apply_matrix(m: Matrix, x: float, y: float) -> Point:
    a, b, c, d, e, f = m
    return (a * x + c * y + e, b * x + d * y + f)


def parse_transform(value: str | None) -> Matrix:
    if not value or not value.strip():
        return IDENTITY
    m = IDENTITY
    for match in _MATRIX_RE.finditer(value):
        name = match.group(1).lower()
        raw = match.group(2).strip()
        nums = [float(x) for x in _NUMSPLIT_RE.split(raw) if x]
        t = IDENTITY
        if name == "matrix" and len(nums) >= 6:
            t = tuple(nums[:6])  # type: ignore[assignment]
        elif name == "translate" and nums:
            t = (1.0, 0.0, 0.0, 1.0, nums[0], nums[1] if len(nums) > 1 else 0.0)
        elif name == "scale" and nums:
            sx = nums[0]
            sy = nums[1] if len(nums) > 1 else sx
            t = (sx, 0.0, 0.0, sy, 0.0, 0.0)
        elif name == "rotate" and nums:
            ang = math.radians(nums[0])
            ca, sa = math.cos(ang), math.sin(ang)
            if len(nums) >= 3:
                cx, cy = nums[1], nums[2]
                t = mat_mul(mat_mul((1, 0, 0, 1, cx, cy), (ca, sa, -sa, ca, 0, 0)), (1, 0, 0, 1, -cx, -cy))
            else:
                t = (ca, sa, -sa, ca, 0.0, 0.0)
        elif name == "skewx" and nums:
            t = (1.0, 0.0, math.tan(math.radians(nums[0])), 1.0, 0.0, 0.0)
        elif name == "skewy" and nums:
            t = (1.0, math.tan(math.radians(nums[0])), 0.0, 1.0, 0.0, 0.0)
        m = mat_mul(m, t)
    return m


def transform_subpaths(subpaths: Sequence[Subpath], matrix: Matrix, tol: float = 0.2) -> tuple[Subpath, ...]:
    if matrix == IDENTITY:
        return tuple(subpaths)
    out: list[Subpath] = []
    for sp in subpaths:
        closed = is_closed(sp)
        pts = flatten_subpath(sp, tol)
        if not pts:
            continue
        tpts = [apply_matrix(matrix, x, y) for x, y in pts]
        if len(tpts) < 2:
            continue
        out.append(points_to_subpath(tpts, closed=closed))
    return tuple(out)


def subpath_bbox(subpaths: Sequence[Subpath], tol: float = 0.35) -> tuple[float, float, float, float]:
    xs: list[float] = []
    ys: list[float] = []
    for ring in flatten_rings(subpaths, tol):
        for x, y in ring:
            xs.append(x)
            ys.append(y)
    if not xs:
        return (0.0, 0.0, 0.0, 0.0)
    return (min(xs), min(ys), max(xs), max(ys))


def polygon_signed_area(points: Sequence[Point]) -> float:
    a = 0.0
    n = len(points)
    for i in range(n):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % n]
        a += x1 * y2 - x2 * y1
    return a * 0.5


def circle_subpath(cx: float, cy: float, rx: float, ry: float = 0.0, precision: int = 3) -> Subpath:
    """Circular/elliptical subpath using four cubic Beziers."""
    if ry <= 0:
        ry = rx
    k = 0.5522847498307936
    kx, ky = rx * k, ry * k
    pts = [
        ("M", cx + rx, cy),
        ("C", cx + rx, cy + ky, cx + kx, cy + ry, cx, cy + ry),
        ("C", cx - kx, cy + ry, cx - rx, cy + ky, cx - rx, cy),
        ("C", cx - rx, cy - ky, cx - kx, cy - ry, cx, cy - ry),
        ("C", cx + kx, cy - ry, cx + rx, cy - ky, cx + rx, cy),
        ("Z",),
    ]
    return tuple(
        tuple([seg[0]] + [round(float(v), precision) for v in seg[1:]]) for seg in pts
    )


def rect_subpath(x: float, y: float, w: float, h: float) -> Subpath:
    pts = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    return points_to_subpath(pts, closed=True)

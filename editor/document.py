"""Shared editable vector document model with transactional undo/redo history."""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from shapely.geometry import GeometryCollection, MultiPolygon, Point, Polygon
from shapely.ops import unary_union
from shapely.validation import make_valid

from editor.color import normalize_hex, parse_color
from editor.svgpath import (
    IDENTITY,
    Matrix,
    PathParseError,
    Segment,
    Subpath,
    circle_subpath,
    flatten_rings,
    parse_path,
    parse_transform,
    points_to_subpath,
    rect_subpath,
    serialize_path,
    subpath_bbox,
    transform_subpaths,
)

MAX_HISTORY = 80
_DEFAULT_TOL = 0.35


# ---------------------------------------------------------------------------
# Ring -> polygon topology
# ---------------------------------------------------------------------------

def _ring_polygon(ring: Sequence[tuple[float, float]]) -> Polygon | None:
    if len(ring) < 3:
        return None
    poly = Polygon(ring)
    if poly.is_empty or abs(poly.area) < 1e-9:
        # Degenerate ring: try a tiny cleanup
        if len(ring) >= 3:
            try:
                poly = Polygon(ring).buffer(0)
            except Exception:
                return None
        if poly.is_empty:
            return None
    if not poly.is_valid:
        try:
            fixed = make_valid(poly)
            if isinstance(fixed, Polygon):
                poly = fixed
            elif isinstance(fixed, MultiPolygon) and len(fixed.geoms) > 0:
                poly = max(fixed.geoms, key=lambda g: g.area)
            else:
                poly = poly.buffer(0)
        except Exception:
            try:
                poly = poly.buffer(0)
            except Exception:
                return None
    return poly if (not poly.is_empty and poly.area > 1e-9) else None


def _sample_near_ring_interior(
    ring: Sequence[tuple[float, float]], poly: Polygon
) -> tuple[float, float]:
    """Return a point just inside the ring near its boundary (away from nested rings)."""
    n = len(ring)
    best_i = 0
    best_len = -1.0
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        d = (x2 - x1) ** 2 + (y2 - y1) ** 2
        if d > best_len:
            best_len = d
            best_i = i
    x1, y1 = ring[best_i]
    x2, y2 = ring[(best_i + 1) % n]
    length = math.sqrt(best_len)
    if length > 1e-9:
        mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        nx, ny = -(y2 - y1) / length, (x2 - x1) / length
        for eps in (min(0.02, length * 0.01), 0.005, 0.001, 0.05):
            for sign in (1.0, -1.0):
                px, py = mx + sign * nx * eps, my + sign * ny * eps
                try:
                    if poly.contains(Point(px, py)):
                        return (px, py)
                except Exception:
                    pass
    try:
        pt = poly.representative_point()
        return (pt.x, pt.y)
    except Exception:
        return (ring[0][0], ring[0][1])


def _winding_number(px: float, py: float, ring: Sequence[tuple[float, float]]) -> int:
    wn = 0
    n = len(ring)
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        if y1 <= py:
            if y2 > py:
                cross = (x2 - x1) * (py - y1) - (px - x1) * (y2 - y1)
                if cross > 0:
                    wn += 1
        else:
            if y2 <= py:
                cross = (x2 - x1) * (py - y1) - (px - x1) * (y2 - y1)
                if cross < 0:
                    wn -= 1
    return wn


def rings_to_geometry(
    rings: Sequence[Sequence[tuple[float, float]]],
    fill_rule: str = "evenodd",
) -> Any:
    """Build a valid shapely Polygon/MultiPolygon from flattened SVG subpath rings.

    Supports even-odd and nonzero fill rules, holes, and nested islands.
    """
    prepared: list[tuple[list[tuple[float, float]], Polygon]] = []
    for ring in rings:
        if len(ring) < 3:
            continue
        poly = _ring_polygon(ring)
        if poly is None:
            continue
        prepared.append((list(ring), poly))
    if not prepared:
        return Polygon()

    # Sample point just inside each ring's own boundary. A representative point can
    # fall inside nested rings and corrupt parity/winding classification.
    samples: list[tuple[float, float]] = []
    for ring, poly in prepared:
        pt = _sample_near_ring_interior(ring, poly)
        samples.append(pt)

    exteriors: list[int] = []
    holes: list[int] = []
    rule = fill_rule.lower() if fill_rule else "evenodd"
    for i, (ring, poly) in enumerate(prepared):
        px, py = samples[i]
        if rule == "nonzero":
            total_wn = 0
            for other_ring, other_poly in prepared:
                # quick bbox rejection
                minx, miny, maxx, maxy = other_poly.bounds
                if px < minx or px > maxx or py < miny or py > maxy:
                    continue
                if other_poly.contains(Point(px, py)) or other_poly.touches(Point(px, py)):
                    total_wn += _winding_number(px, py, other_ring)
            is_exterior = total_wn != 0
        else:
            inside = 0
            for other_ring, other_poly in prepared:
                minx, miny, maxx, maxy = other_poly.bounds
                if px < minx or px > maxx or py < miny or py > maxy:
                    continue
                if other_poly.contains(Point(px, py)):
                    inside += 1
            is_exterior = (inside % 2) == 1
        if is_exterior:
            exteriors.append(i)
        else:
            holes.append(i)

    if not exteriors:
        # Fallback: treat every ring as an exterior polygon
        exteriors = list(range(len(prepared)))

    hole_map: dict[int, list[int]] = {i: [] for i in exteriors}
    for hi in holes:
        hx, hy = samples[hi]
        best: int | None = None
        best_area = float("inf")
        for ei in exteriors:
            epoly = prepared[ei][1]
            if epoly.area < best_area and epoly.contains(Point(hx, hy)):
                best = ei
                best_area = epoly.area
        if best is not None:
            hole_map[best].append(hi)

    polys: list[Polygon] = []
    for ei in exteriors:
        shell = prepared[ei][0]
        hole_rings = [prepared[hi][0] for hi in hole_map.get(ei, [])]
        p = Polygon(shell, hole_rings)
        if not p.is_valid:
            try:
                p = make_valid(p)
            except Exception:
                p = p.buffer(0)
        if isinstance(p, Polygon):
            if not p.is_empty and p.area > 1e-7:
                polys.append(p)
        elif isinstance(p, MultiPolygon):
            for g in p.geoms:
                if not g.is_empty and g.area > 1e-7:
                    polys.append(g)
        elif isinstance(p, GeometryCollection):
            for g in p.geoms:
                if isinstance(g, Polygon) and not g.is_empty and g.area > 1e-7:
                    polys.append(g)
                elif isinstance(g, MultiPolygon):
                    polys.extend([x for x in g.geoms if not x.is_empty and x.area > 1e-7])

    if not polys:
        return Polygon()
    return unary_union(polys)


def clean_geometry(geom: Any) -> Any:
    """Ensure geometry is a valid Polygon/MultiPolygon (empty Polygon if nothing)."""
    if geom is None or geom.is_empty:
        return Polygon()
    if not geom.is_valid:
        try:
            geom = make_valid(geom)
        except Exception:
            geom = geom.buffer(0)
    if isinstance(geom, Polygon):
        return geom if not geom.is_empty else Polygon()
    if isinstance(geom, MultiPolygon):
        geoms = [g for g in geom.geoms if not g.is_empty and g.area > 1e-7]
        if not geoms:
            return Polygon()
        return geoms[0] if len(geoms) == 1 else MultiPolygon(geoms)
    if isinstance(geom, GeometryCollection):
        polys: list[Polygon] = []
        for g in geom.geoms:
            if isinstance(g, Polygon) and not g.is_empty and g.area > 1e-7:
                polys.append(g)
            elif isinstance(g, MultiPolygon):
                polys.extend([x for x in g.geoms if not x.is_empty and x.area > 1e-7])
        if not polys:
            return Polygon()
        return polys[0] if len(polys) == 1 else MultiPolygon(polys)
    return Polygon()


def polygon_list(geom: Any) -> list[Polygon]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom]
    if isinstance(geom, MultiPolygon):
        return [g for g in geom.geoms if not g.is_empty]
    if isinstance(geom, GeometryCollection):
        out: list[Polygon] = []
        for g in geom.geoms:
            if isinstance(g, Polygon):
                out.append(g)
            elif isinstance(g, MultiPolygon):
                out.extend(g.geoms)
        return out
    return []


def geometry_to_subpaths(geom: Any, precision: int = 2, tol: float = 0.0) -> tuple[Subpath, ...]:
    """Convert shapely polygons into closed SVG subpaths (outer + holes)."""
    if tol > 0:
        geom = geom.simplify(tol, preserve_topology=True)
    out: list[Subpath] = []
    for poly in polygon_list(clean_geometry(geom)):
        rings = [poly.exterior] + list(poly.interiors)
        for ring in rings:
            coords = [(float(x), float(y)) for x, y in ring.coords]
            # Remove duplicate closing vertex; points_to_subpath adds Z
            if len(coords) > 1 and coords[0] == coords[-1]:
                coords = coords[:-1]
            if len(coords) >= 3:
                sp = points_to_subpath(coords, closed=True, precision=precision)
                if sp:
                    out.append(sp)
    return tuple(out)


# ---------------------------------------------------------------------------
# Region and document state
# ---------------------------------------------------------------------------

class Region:
    """One editable vector region (a filled path with holes and metadata).

    Treated as immutable: editing operations construct new Region instances.
    Derived geometry is cached on the instance and shared safely across snapshots.
    """

    __slots__ = (
        "id",
        "subpaths",
        "fill",
        "fill_opacity",
        "stroke",
        "stroke_width",
        "stroke_opacity",
        "visible",
        "fill_rule",
        "primitive",
        "_geometry",
        "_bbox",
        "_geom_key",
    )

    def __init__(
        self,
        id: str,
        subpaths: Sequence[Subpath],
        fill: str = "#000000",
        fill_opacity: float = 1.0,
        stroke: str | None = None,
        stroke_width: float = 0.0,
        stroke_opacity: float = 1.0,
        visible: bool = True,
        fill_rule: str = "evenodd",
        primitive: dict[str, Any] | None = None,
    ) -> None:
        self.id = id
        self.subpaths = tuple(subpaths)
        self.fill = fill
        self.fill_opacity = max(0.0, min(1.0, float(fill_opacity)))
        self.stroke = stroke
        self.stroke_width = float(stroke_width)
        self.stroke_opacity = max(0.0, min(1.0, float(stroke_opacity)))
        self.visible = bool(visible)
        self.fill_rule = fill_rule.lower() if fill_rule else "evenodd"
        self.primitive = dict(primitive) if primitive else None
        self._geometry: Any = None
        self._bbox: tuple[float, float, float, float] | None = None
        self._geom_key = None

    @property
    def geometry(self) -> Any:
        if self._geometry is None:
            rings = flatten_rings(self.subpaths, _DEFAULT_TOL)
            self._geometry = rings_to_geometry(rings, self.fill_rule)
            self._bbox = None
        return self._geometry

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        if self._bbox is None:
            b = self.geometry.bounds if not self.geometry.is_empty else (0.0, 0.0, 0.0, 0.0)
            self._bbox = (float(b[0]), float(b[1]), float(b[2]), float(b[3]))
        return self._bbox

    @property
    def area(self) -> float:
        g = self.geometry
        return float(g.area) if not g.is_empty else 0.0

    @property
    def hole_count(self) -> int:
        return sum(len(p.interiors) for p in polygon_list(self.geometry))

    @property
    def path_d(self) -> str:
        return serialize_path(self.subpaths)

    def replace(self, **changes: Any) -> "Region":
        """Return a copy with selected fields replaced; derived caches reset if geometry changed."""
        kwargs = dict(
            id=self.id,
            subpaths=self.subpaths,
            fill=self.fill,
            fill_opacity=self.fill_opacity,
            stroke=self.stroke,
            stroke_width=self.stroke_width,
            stroke_opacity=self.stroke_opacity,
            visible=self.visible,
            fill_rule=self.fill_rule,
            primitive=self.primitive,
        )
        geom = changes.pop("geometry", None)
        if geom is not None:
            g = clean_geometry(geom)
            kwargs["subpaths"] = geometry_to_subpaths(g)
            kwargs["primitive"] = changes.pop("primitive", None)
            kwargs.update(changes)
            new = Region(**kwargs)
            new._geometry = g
            return new
        if "subpaths" in changes:
            kwargs.update(changes)
            if "primitive" not in changes:
                kwargs["primitive"] = None
            return Region(**kwargs)
        kwargs.update(changes)
        new = Region(**kwargs)
        # Share derived geometry only when geometry-affecting fields (including fill_rule) did not change
        if "fill_rule" not in changes or new.fill_rule == self.fill_rule:
            new._geometry = self._geometry
            new._bbox = self._bbox
        return new

    @classmethod
    def from_geometry(
        cls,
        id: str,
        geom: Any,
        fill: str = "#000000",
        primitive: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> "Region":
        g = clean_geometry(geom)
        subpaths = geometry_to_subpaths(g)
        reg = cls(id=id, subpaths=subpaths, fill=fill, primitive=primitive, **kwargs)
        reg._geometry = g
        return reg

    def to_dict(self, include_path: bool = True) -> dict[str, Any]:
        d: dict[str, Any] = {
            "id": self.id,
            "fill": self.fill,
            "fill_opacity": round(self.fill_opacity, 4),
            "visible": self.visible,
            "fill_rule": self.fill_rule,
            "stroke": self.stroke,
            "stroke_width": self.stroke_width,
            "primitive": self.primitive,
            "bbox": [round(v, 2) for v in self.bbox],
            "area": round(self.area, 2),
            "holes": self.hole_count,
            "subpath_count": len(self.subpaths),
        }
        if include_path:
            d["d"] = self.path_d
        return d


@dataclass(frozen=True)
class _DocState:
    regions: tuple[Region, ...]
    palette_extras: tuple[str, ...]
    defs: str


class VectorDocument:
    """Central editable vector document with history, selection and serialization."""

    def __init__(
        self,
        width: float,
        height: float,
        regions: Sequence[Region] = (),
        defs: str = "",
        palette_extras: Sequence[str] = (),
    ) -> None:
        self.width = float(width)
        self.height = float(height)
        self._state = _DocState(tuple(regions), tuple(palette_extras), defs)
        self._undo: list[_DocState] = []
        self._redo: list[_DocState] = []
        self.version = 0
        self.selection: set[str] = set()
        self._id_counter = self._compute_id_counter()

    def _compute_id_counter(self) -> int:
        m = 0
        for r in self._state.regions:
            if r.id.startswith("r") and r.id[1:].isdigit():
                m = max(m, int(r.id[1:]) + 1)
        return m

    @property
    def regions(self) -> tuple[Region, ...]:
        return self._state.regions

    @property
    def palette_extras(self) -> tuple[str, ...]:
        return self._state.palette_extras

    @property
    def defs(self) -> str:
        return self._state.defs

    @property
    def region_map(self) -> dict[str, Region]:
        return {r.id: r for r in self._state.regions}

    def get(self, region_id: str) -> Region | None:
        for r in self._state.regions:
            if r.id == region_id:
                return r
        return None

    def next_id(self) -> str:
        rid = f"r{self._id_counter}"
        self._id_counter += 1
        return rid

    def prune_selection(self) -> None:
        ids = {r.id for r in self._state.regions}
        self.selection &= ids

    def commit(
        self,
        regions: Sequence[Region] | None = None,
        palette_extras: Sequence[str] | None = None,
        defs: str | None = None,
    ) -> None:
        """Commit a new document state as one undoable transaction."""
        new_state = _DocState(
            tuple(regions) if regions is not None else self._state.regions,
            tuple(palette_extras) if palette_extras is not None else self._state.palette_extras,
            defs if defs is not None else self._state.defs,
        )
        self._undo.append(self._state)
        if len(self._undo) > MAX_HISTORY:
            self._undo.pop(0)
        self._redo.clear()
        self._state = new_state
        self.version += 1
        self.prune_selection()

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> bool:
        if not self._undo:
            return False
        self._redo.append(self._state)
        self._state = self._undo.pop()
        self.version += 1
        self.prune_selection()
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._undo.append(self._state)
        self._state = self._redo.pop()
        self.version += 1
        self.prune_selection()
        return True

    def set_regions(self, regions: Sequence[Region]) -> None:
        self.commit(regions=regions)

    # --- serialization ---------------------------------------------------

    def to_svg(self) -> str:
        w = _fmt_num(self.width)
        h = _fmt_num(self.height)
        parts = [
            f'<svg xmlns="http://www.w3.org/2000/svg" version="1.1" '
            f'width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
            f'shape-rendering="geometricPrecision">'
        ]
        if self.defs:
            parts.append(self.defs)
        for r in self._state.regions:
            if not r.visible:
                continue
            parts.append(region_to_svg_element(r))
        parts.append("</svg>")
        return "\n".join(parts)

    def to_dict(self, include_path: bool = True) -> dict[str, Any]:
        return {
            "width": self.width,
            "height": self.height,
            "version": self.version,
            "can_undo": self.can_undo(),
            "can_redo": self.can_redo(),
            "selection": sorted(self.selection),
            "regions": [r.to_dict(include_path=include_path) for r in self._state.regions],
            "palette_extras": list(self._state.palette_extras),
            "defs": self.defs,
        }


def _fmt_num(v: float) -> str:
    if abs(v - round(v)) < 1e-6:
        return str(int(round(v)))
    return f"{v:.3f}".rstrip("0").rstrip(".")


def _style_attrs(region: Region) -> str:
    fill = region.fill if region.fill else "none"
    attrs = [f'fill="{_escape_attr(fill)}"']
    if region.fill_rule and fill not in ("none",) and not fill.startswith("url("):
        attrs.append(f'fill-rule="{_escape_attr(region.fill_rule)}"')
    if region.fill_opacity < 0.9995:
        attrs.append(f'fill-opacity="{_fmt_num(region.fill_opacity)}"')
    if region.stroke and region.stroke != "none":
        attrs.append(f'stroke="{_escape_attr(region.stroke)}"')
        if region.stroke_width > 0:
            attrs.append(f'stroke-width="{_fmt_num(region.stroke_width)}"')
        if region.stroke_opacity < 0.9995:
            attrs.append(f'stroke-opacity="{_fmt_num(region.stroke_opacity)}"')
    return " ".join(attrs)


def region_to_svg_element(region: Region) -> str:
    attrs = _style_attrs(region)
    rid = f'data-region-id="{_escape_attr(region.id)}"'
    prim = region.primitive
    if prim:
        ptype = prim.get("type")
        if ptype == "circle":
            return (
                f'<circle {rid} cx="{_fmt_num(prim["cx"])}" cy="{_fmt_num(prim["cy"])}" '
                f'r="{_fmt_num(prim["r"])}" {attrs}/>'
            )
        if ptype == "ellipse":
            rot = float(prim.get("rotation", 0.0) or 0.0)
            tf = f' transform="rotate({_fmt_num(rot)} {_fmt_num(prim["cx"])} {_fmt_num(prim["cy"])})"' if abs(rot) > 1e-4 else ""
            return (
                f'<ellipse {rid} cx="{_fmt_num(prim["cx"])}" cy="{_fmt_num(prim["cy"])}" '
                f'rx="{_fmt_num(prim["rx"])}" ry="{_fmt_num(prim["ry"])}"{tf} {attrs}/>'
            )
        if ptype in ("rect", "rectangle"):
            w = float(prim["width"])
            h = float(prim["height"])
            rot = float(prim.get("rotation", 0.0) or 0.0)
            if "cx" in prim and "cy" in prim:
                cx = float(prim["cx"])
                cy = float(prim["cy"])
                x = cx - w / 2.0
                y = cy - h / 2.0
            else:
                x = float(prim["x"])
                y = float(prim["y"])
                cx = x + w / 2.0
                cy = y + h / 2.0
            extra = ""
            if prim.get("rx", 0) > 0 or prim.get("ry", 0) > 0:
                extra = f' rx="{_fmt_num(prim.get("rx", 0))}" ry="{_fmt_num(prim.get("ry", 0))}"'
            tf = f' transform="rotate({_fmt_num(rot)} {_fmt_num(cx)} {_fmt_num(cy)})"' if abs(rot) > 1e-4 else ""
            return (
                f'<rect {rid} x="{_fmt_num(x)}" y="{_fmt_num(y)}" '
                f'width="{_fmt_num(w)}" height="{_fmt_num(h)}"{extra}{tf} {attrs}/>'
            )
    d = region.path_d
    return f'<path {rid} d="{_escape_attr(d)}" {attrs}/>'


def _escape_attr(s: str) -> str:
    return (
        s.replace("&", "&amp;")
        .replace('"', "&quot;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


# ---------------------------------------------------------------------------
# SVG import
# ---------------------------------------------------------------------------

_DEFS_RE = re.compile(r"<defs\b[^>]*>.*?</defs>", re.DOTALL | re.IGNORECASE)


def _local_tag(tag: str) -> str:
    return tag.split("}", 1)[-1].lower()


def _parse_style(value: str | None, into: dict[str, str]) -> None:
    if not value:
        return
    for decl in value.split(";"):
        if ":" in decl:
            k, v = decl.split(":", 1)
            into[k.strip().lower()] = v.strip()


def _num_attr(elem: ET.Element, name: str, default: float = 0.0) -> float:
    raw = elem.attrib.get(name)
    if raw is None:
        return default
    m = re.match(r"\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)", raw)
    return float(m.group(1)) if m else default


def _parse_fill(value: str | None) -> tuple[str, float]:
    if value is None:
        return "#000000", 1.0
    s = value.strip()
    if not s:
        return "#000000", 1.0
    if s.lower() in ("none", "transparent"):
        return "none", 0.0 if s.lower() == "transparent" else 1.0
    if s.lower().startswith("url("):
        return s, 1.0
    norm = normalize_hex(s)
    if norm:
        parsed = parse_color(norm)
        a = parsed[3] if parsed else 1.0
        if a < 0.9995:
            return norm[:7], a
        return norm, 1.0
    named = parse_color(s)
    if named:
        return s, named[3]
    return s, 1.0


def _parse_points(value: str) -> list[tuple[float, float]]:
    nums = [float(x) for x in re.findall(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", value or "")]
    return [(nums[i], nums[i + 1]) for i in range(0, len(nums) - 1, 2)]


def parse_svg_document(
    svg_text: str,
    fallback_width: float = 0.0,
    fallback_height: float = 0.0,
) -> VectorDocument:
    """Parse an SVG string into a VectorDocument with regions, primitives and history."""
    defs_matches = _DEFS_RE.findall(svg_text)
    defs = "\n".join(defs_matches)

    try:
        root = ET.fromstring(svg_text)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid SVG: {exc}") from exc

    width = fallback_width
    height = fallback_height
    vb = root.attrib.get("viewBox")
    if vb:
        try:
            nums = [float(v) for v in re.split(r"[\s,]+", vb.strip()) if v]
            if len(nums) == 4:
                width = width or nums[2]
                height = height or nums[3]
        except ValueError:
            pass
    if not width:
        width = _num_attr(root, "width", 0.0)
    if not height:
        height = _num_attr(root, "height", 0.0)
    if not width or not height:
        width = width or 100.0
        height = height or 100.0

    regions: list[Region] = []
    counter = [0]

    def next_id() -> str:
        rid = f"r{counter[0]}"
        counter[0] += 1
        return rid

    def walk(
        elem: ET.Element,
        inherited_style: dict[str, str],
        matrix: Matrix,
        inherited_opacity: float,
    ) -> None:
        tag = _local_tag(elem.tag)
        style: dict[str, str] = dict(inherited_style)
        for key in (
            "fill",
            "stroke",
            "stroke-width",
            "fill-opacity",
            "stroke-opacity",
            "opacity",
            "fill-rule",
        ):
            if key in elem.attrib:
                style[key] = elem.attrib[key]
        _parse_style(elem.attrib.get("style"), style)

        local_matrix = parse_transform(elem.attrib.get("transform"))
        m = parse_transform(None)
        # compose parent * local
        from editor.svgpath import mat_mul

        m = mat_mul(matrix, local_matrix)

        try:
            elem_opacity = float(style.get("opacity", "1") or 1.0)
        except ValueError:
            elem_opacity = 1.0
        total_opacity = inherited_opacity * max(0.0, min(1.0, elem_opacity))

        if tag in ("svg", "g", "a", "switch"):
            for child in list(elem):
                walk(child, style, m, total_opacity)
            return
        if tag in ("defs", "title", "desc", "metadata", "clippath", "mask", "lineargradient", "radialgradient", "stop"):
            return

        fill_raw = style.get("fill", "#000000")
        fill, color_alpha = _parse_fill(fill_raw)
        try:
            fill_opacity_attr = float(style.get("fill-opacity", "1") or 1.0)
        except ValueError:
            fill_opacity_attr = 1.0
        fill_opacity = max(0.0, min(1.0, fill_opacity_attr * color_alpha * total_opacity))
        stroke_raw = style.get("stroke")
        stroke, stroke_alpha = _parse_fill(stroke_raw) if stroke_raw else ("none", 1.0)
        if stroke == "#000000" and stroke_raw is None:
            stroke = "none"
        try:
            stroke_width = float(style.get("stroke-width", "1") or 1.0)
        except ValueError:
            stroke_width = 1.0
        try:
            stroke_opacity_attr = float(style.get("stroke-opacity", "1") or 1.0)
        except ValueError:
            stroke_opacity_attr = 1.0
        stroke_opacity = max(0.0, min(1.0, stroke_opacity_attr * stroke_alpha * total_opacity))
        fill_rule = style.get("fill-rule", "evenodd").lower()
        if fill_rule not in ("evenodd", "nonzero"):
            fill_rule = "evenodd"

        if fill == "none" and (stroke in ("none", None) or stroke_width <= 0):
            return

        subpaths: tuple[Subpath, ...] = tuple()
        primitive: dict[str, Any] | None = None
        transformed = m != IDENTITY

        if tag == "path":
            d = elem.attrib.get("d", "")
            try:
                parsed = parse_path(d)
            except PathParseError:
                parsed = []
            subpaths = transform_subpaths(parsed, m) if transformed else tuple(parsed)
        elif tag == "rect":
            x = _num_attr(elem, "x")
            y = _num_attr(elem, "y")
            w = _num_attr(elem, "width")
            h = _num_attr(elem, "height")
            rx = _num_attr(elem, "rx", _num_attr(elem, "ry", 0.0))
            ry = _num_attr(elem, "ry", _num_attr(elem, "rx", 0.0))
            if w <= 0 or h <= 0:
                return
            if rx > 0 or ry > 0:
                rx = min(rx or ry, w / 2)
                ry = min(ry or rx, h / 2)
                subpaths = _rounded_rect_subpaths(x, y, w, h, rx, ry)
                if not transformed:
                    primitive = {"type": "rect", "x": x, "y": y, "width": w, "height": h, "rx": rx, "ry": ry}
            else:
                subpaths = (rect_subpath(x, y, w, h),)
                if not transformed:
                    primitive = {"type": "rect", "x": x, "y": y, "width": w, "height": h, "rx": 0.0, "ry": 0.0}
            if transformed:
                subpaths = transform_subpaths(subpaths, m)
        elif tag == "circle":
            cx = _num_attr(elem, "cx")
            cy = _num_attr(elem, "cy")
            r = _num_attr(elem, "r")
            if r <= 0:
                return
            subpaths = (circle_subpath(cx, cy, r),)
            if not transformed:
                primitive = {"type": "circle", "cx": cx, "cy": cy, "r": r}
            else:
                subpaths = transform_subpaths(subpaths, m)
        elif tag == "ellipse":
            cx = _num_attr(elem, "cx")
            cy = _num_attr(elem, "cy")
            rx = _num_attr(elem, "rx")
            ry = _num_attr(elem, "ry")
            if rx <= 0 or ry <= 0:
                return
            subpaths = (circle_subpath(cx, cy, rx, ry),)
            if not transformed:
                primitive = {"type": "ellipse", "cx": cx, "cy": cy, "rx": rx, "ry": ry}
            else:
                subpaths = transform_subpaths(subpaths, m)
        elif tag in ("polygon", "polyline"):
            pts = _parse_points(elem.attrib.get("points", ""))
            if len(pts) < 2:
                return
            if fill == "#000000" and "fill" not in style and tag == "polyline":
                fill = "none"
            subpaths = (points_to_subpath(pts, closed=(tag == "polygon")),)
            if transformed:
                subpaths = transform_subpaths(subpaths, m)
        else:
            return

        if not subpaths:
            return
        region = Region(
            id=next_id(),
            subpaths=subpaths,
            fill=fill,
            fill_opacity=fill_opacity,
            stroke=None if stroke in ("none", None) else stroke,
            stroke_width=stroke_width if stroke not in ("none", None) else 0.0,
            stroke_opacity=stroke_opacity,
            fill_rule=fill_rule,
            primitive=primitive,
        )
        regions.append(region)

    walk(root, {}, IDENTITY, 1.0)
    return VectorDocument(width, height, regions=regions, defs=defs)


def _rounded_rect_subpaths(x: float, y: float, w: float, h: float, rx: float, ry: float) -> tuple[Subpath, ...]:
    """Rounded rectangle using cubic arcs; rx/ry clamped to half dimensions."""
    rx = min(rx, w / 2.0)
    ry = min(ry, h / 2.0)
    if rx <= 0 or ry <= 0:
        return (rect_subpath(x, y, w, h),)
    k = 0.5522847498307936
    kx, ky = rx * k, ry * k
    x0, x1 = x, x + w
    y0, y1 = y, y + h
    segs: list[Segment] = [
        ("M", x0 + rx, y0),
        ("L", x1 - rx, y0),
        ("C", x1 - rx + kx, y0, x1, y0 + ry - ky, x1, y0 + ry),
        ("L", x1, y1 - ry),
        ("C", x1, y1 - ry + ky, x1 - rx + kx, y1, x1 - rx, y1),
        ("L", x0 + rx, y1),
        ("C", x0 + rx - kx, y1, x0, y1 - ry + ky, x0, y1 - ry),
        ("L", x0, y0 + ry),
        ("C", x0, y0 + ry - ky, x0 + rx - kx, y0, x0 + rx, y0),
        ("Z",),
    ]
    return (tuple(seg for seg in segs),)


# ---------------------------------------------------------------------------
# Convenience helpers
# ---------------------------------------------------------------------------

def offset_geometry(geom: Any, dx: float, dy: float) -> Any:
    from shapely.affinity import translate

    return translate(geom, xoff=dx, yoff=dy)


def mirrored_geometry(geom: Any, axis: str, coordinate: float) -> Any:
    from shapely.affinity import scale

    if axis == "vertical":
        # mirror across the vertical line x = coordinate
        return scale(geom, xfact=-1.0, yfact=1.0, origin=(coordinate, 0))
    # mirror across the horizontal line y = coordinate
    return scale(geom, xfact=1.0, yfact=-1.0, origin=(0, coordinate))

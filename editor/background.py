"""Background removal engine: segmentation, interactive mask edits and vector clipping."""

from __future__ import annotations

import io
from io import BytesIO
from typing import Any, Sequence

import numpy as np
from PIL import Image, ImageOps
from scipy import ndimage
from shapely.affinity import scale as affine_scale
from shapely.geometry import LineString, Polygon
from shapely.ops import unary_union

from editor.document import Region, VectorDocument, clean_geometry, geometry_to_subpaths, polygon_list


def _connectivity4() -> np.ndarray:
    return np.array([[0, 1, 0], [1, 1, 1], [0, 1, 0]], dtype=np.uint8)


def mask_to_geometry(mask: np.ndarray, min_area: float = 2.0, simplify_tol: float = 0.0) -> Any:
    """Trace a boolean mask into valid Shapely polygons (outer rings + holes)."""
    m = np.asarray(mask, dtype=bool)
    if m.ndim != 2 or not m.any():
        return Polygon()
    H, W = m.shape
    pad = np.pad(m, 1, constant_values=False)

    # Directed boundary edges with foreground on the right (screen coordinates).
    top = m & ~pad[:-2, 1:-1]
    right = m & ~pad[1:-1, 2:]
    bottom = m & ~pad[2:, 1:-1]
    left = m & ~pad[1:-1, :-2]

    def _build_edges(rows_cols: np.ndarray, kind: str) -> list[tuple[tuple[int, int], tuple[int, int]]]:
        if rows_cols.size == 0:
            return []
        res: list[tuple[tuple[int, int], tuple[int, int]]] = []
        for r, c in rows_cols:
            r = int(r)
            c = int(c)
            if kind == "top":
                res.append(((c, r), (c + 1, r)))
            elif kind == "right":
                res.append(((c + 1, r), (c + 1, r + 1)))
            elif kind == "bottom":
                res.append(((c + 1, r + 1), (c, r + 1)))
            else:
                res.append(((c, r + 1), (c, r)))
        return res

    edge_list: list[tuple[tuple[int, int], tuple[int, int]]] = []
    edge_list += _build_edges(np.argwhere(top), "top")
    edge_list += _build_edges(np.argwhere(right), "right")
    edge_list += _build_edges(np.argwhere(bottom), "bottom")
    edge_list += _build_edges(np.argwhere(left), "left")
    if not edge_list:
        return Polygon()

    edge_set = set(edge_list)
    outs: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for a, b in edge_list:
        outs.setdefault(a, []).append(b)

    def _dircode(a: tuple[int, int], b: tuple[int, int]) -> int:
        dx, dy = b[0] - a[0], b[1] - a[1]
        if dx > 0:
            return 0  # east
        if dy > 0:
            return 1  # south (y down)
        if dx < 0:
            return 2  # west
        return 3  # north

    loops: list[list[tuple[float, float]]] = []
    while edge_set:
        a, b = edge_set.pop()
        # find a start that still has outgoing edges
        loop = [a, b]
        start = a
        cur = b
        guard = 0
        while cur != start and guard < max(1000, len(edge_list) + 10):
            guard += 1
            candidates = [v for v in outs.get(cur, []) if (cur, v) in edge_set]
            if not candidates:
                break
            if len(candidates) == 1:
                nxt = candidates[0]
            else:
                in_dir = _dircode((loop[-2] if len(loop) >= 2 else a), cur)
                # Prefer right turn, then straight, then left, never U-turn first.
                ordered = sorted(
                    candidates,
                    key=lambda v: ((_dircode(cur, v) - in_dir) % 4, 4 if _dircode(cur, v) == (in_dir + 2) % 4 else 0),
                )
                nxt = ordered[0]
            edge_set.discard((cur, nxt))
            loop.append(nxt)
            cur = nxt
        if len(loop) >= 4:
            # remove closing duplicate
            pts = loop[:-1] if loop[0] == loop[-1] else loop
            loops.append([(float(x), float(y)) for x, y in pts])

    outers: list[tuple[float, Polygon, list[list[tuple[float, float]]]]] = []
    holes: list[tuple[float, list[tuple[float, float]]]] = []

    def _area(ring: Sequence[tuple[float, float]]) -> float:
        s = 0.0
        n = len(ring)
        for i in range(n):
            x1, y1 = ring[i]
            x2, y2 = ring[(i + 1) % n]
            s += x1 * y2 - x2 * y1
        return s / 2.0

    for loop in loops:
        area = _area(loop)
        if abs(area) < max(0.5, min_area):
            continue
        if simplify_tol > 0:
            try:
                simp = LineString(loop + [loop[0]]).simplify(simplify_tol, preserve_topology=False)
                pts = [(float(x), float(y)) for x, y in simp.coords]
                if len(pts) > 1 and pts[0] == pts[-1]:
                    pts = pts[:-1]
                if len(pts) >= 3:
                    loop = pts
                    area = _area(loop)
            except Exception:
                pass
        if area > 0:
            try:
                p = Polygon(loop)
                if not p.is_valid:
                    p = p.buffer(0)
                if isinstance(p, Polygon) and not p.is_empty:
                    outers.append((float(p.area), p, []))
            except Exception:
                pass
        else:
            holes.append((abs(area), loop))

    if not outers:
        return Polygon()
    # assign holes to smallest containing outer
    outers_sorted = sorted(range(len(outers)), key=lambda i: outers[i][0])
    for h_area, hring in holes:
        try:
            hp = Polygon(hring)
            pt = hp.representative_point()
        except Exception:
            continue
        for idx in outers_sorted:
            _, op, hlist = outers[idx]
            try:
                if op.contains(pt) or op.buffer(1e-6).contains(pt):
                    hlist.append(hring)
                    break
            except Exception:
                continue

    polys: list[Polygon] = []
    for _, op, hlist in outers:
        try:
            p = Polygon(op.exterior.coords, hlist)
            p = clean_geometry(p)
            if isinstance(p, Polygon) and not p.is_empty and p.area > 1e-6:
                polys.append(p)
            elif hasattr(p, "geoms"):
                polys.extend([g for g in p.geoms if isinstance(g, Polygon) and not g.is_empty])
        except Exception:
            pass
    if not polys:
        return Polygon()
    try:
        return clean_geometry(unary_union(polys))
    except Exception:
        return clean_geometry(polys[0])


class BackgroundEngine:
    """Per-session background analysis and editable subject mask."""

    def __init__(self, source_bytes: bytes, doc_width: float, doc_height: float) -> None:
        with Image.open(BytesIO(source_bytes)) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode not in ("RGB", "RGBA"):
                im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
            self.image = im.copy()
        self.rgba = np.asarray(self.image.convert("RGBA"), dtype=np.float32)
        self.height, self.width = self.rgba.shape[0], self.rgba.shape[1]
        self.doc_width = float(doc_width)
        self.doc_height = float(doc_height)
        self.mask = np.ones((self.height, self.width), dtype=bool)
        self.labels: np.ndarray | None = None
        self.border_labels: set[int] = set()
        self.n_components = 0
        self.tolerance = 28.0
        self.background_colors: list[list[int]] = []
        self.alpha_mode = bool((self.rgba[..., 3] < 250).any())
        self.analyzed = False
        self.applied = False
        self.version = 0
        self.last_apply: dict[str, Any] = {}

    # --- analysis ---------------------------------------------------------
    def analyze(self, tolerance: float | None = None, background_colors: list[str] | None = None) -> dict[str, Any]:
        if tolerance is not None:
            self.tolerance = max(1.0, min(150.0, float(tolerance)))
        rgb = self.rgba[..., :3]
        alpha = self.rgba[..., 3]
        self.alpha_mode = bool((alpha < 250).any())
        self.version += 1
        if self.alpha_mode:
            # Respect existing transparency; transparent pixels are background.
            self.mask = alpha >= 128.0
            self.labels = None
            self.border_labels = set()
            self.n_components = 0
            self.background_colors = []
            self.analyzed = True
            self.applied = False
            return self.status()

        border = np.concatenate(
            [rgb[0, :, :], rgb[-1, :, :], rgb[1:-1, 0, :], rgb[1:-1, -1, :]], axis=0
        )
        # Deterministic subsample for border color clustering.
        if len(border) > 4000:
            idx = np.linspace(0, len(border) - 1, 4000).astype(int)
            border = border[idx]
        centers: np.ndarray
        if background_colors:
            from editor.color import parse_color

            parsed = []
            for c in background_colors:
                rgbv = parse_color(c)
                if rgbv:
                    parsed.append(rgbv[:3])
            centers = np.array(parsed, dtype=np.float32) if parsed else border[:1]
        else:
            # Deterministic dominant border-color clustering (no random k-means).
            q = np.clip(np.round(border / 16.0), 0, 16).astype(np.int32)
            keys = q[:, 0] * 289 + q[:, 1] * 17 + q[:, 2]
            unique_keys, counts = np.unique(keys, return_counts=True)
            order = np.argsort(-counts)[:8]
            centers_list: list[np.ndarray] = []
            for idx in order:
                key = unique_keys[idx]
                mask_k = keys == key
                mean_col = border[mask_k].mean(axis=0).astype(np.float32)
                if not any(float(np.linalg.norm(mean_col - c)) < 10.0 for c in centers_list):
                    centers_list.append(mean_col)
            centers = np.array(centers_list if centers_list else [border[0]], dtype=np.float32)

        flat = rgb.reshape(-1, 3)
        # chunked nearest-center distance to bound memory usage
        best = np.full(flat.shape[0], np.inf, dtype=np.float32)
        step = 250_000
        for i in range(0, flat.shape[0], step):
            chunk = flat[i : i + step]
            d = np.sqrt(((chunk[:, None, :] - centers[None, :, :]) ** 2).sum(axis=2)).min(axis=1)
            best[i : i + step] = d
        candidate = (best.reshape(self.height, self.width) <= self.tolerance)
        self.labels, ncomp = ndimage.label(candidate, structure=_connectivity4())
        self.n_components = int(ncomp)
        border_ids = set()
        if ncomp:
            border_ids.update(int(v) for v in np.unique(np.concatenate([self.labels[0, :], self.labels[-1, :], self.labels[:, 0], self.labels[:, -1]])) if v != 0)
        self.border_labels = border_ids
        bg = np.isin(self.labels, list(border_ids)) if border_ids else np.zeros_like(self.mask)
        self.mask = ~bg
        self.background_colors = [[int(round(v)) for v in c] for c in centers]
        self.analyzed = True
        self.applied = False
        return self.status()

    def reset(self) -> dict[str, Any]:
        self.mask = np.ones((self.height, self.width), dtype=bool)
        self.labels = None
        self.border_labels = set()
        self.n_components = 0
        self.background_colors = []
        self.analyzed = False
        self.applied = False
        self.last_apply = {}
        self.version += 1
        return self.status()

    # --- interactive edits ------------------------------------------------
    def toggle_component(self, component_id: int, keep: bool | None = None) -> dict[str, Any]:
        if self.labels is None:
            raise ValueError("No color components available (analyze the image first).")
        cid = int(component_id)
        if cid <= 0 or cid > self.n_components:
            raise ValueError(f"Unknown background component {cid}.")
        pixels = self.labels == cid
        if not pixels.any():
            raise ValueError(f"Component {cid} has no pixels.")
        if keep is None:
            current = bool(self.mask[pixels].mean() >= 0.5)
            keep = not current
        self.mask[pixels] = bool(keep)
        self.version += 1
        return self.status()

    def brush(self, strokes: list[dict[str, Any]]) -> dict[str, Any]:
        """Paint subject (value=true) or background (value=false) strokes.

        Stroke points are normalized [0..1] source coordinates; radius is pixels.
        """
        yy, xx = np.ogrid[: self.height, : self.width]
        for st in strokes:
            value = bool(st.get("value", True))
            radius = max(1.0, float(st.get("radius", 12.0)))
            pts = st.get("points") or []
            for p in pts:
                if isinstance(p, dict):
                    nx, ny = float(p.get("x", 0.0)), float(p.get("y", 0.0))
                else:
                    nx, ny = float(p[0]), float(p[1])
                cx = nx * self.width if nx <= 1.5 and ny <= 1.5 else nx
                cy = ny * self.height if nx <= 1.5 and ny <= 1.5 else ny
                x0 = max(0, int(cx - radius - 1))
                x1 = min(self.width, int(cx + radius + 2))
                y0 = max(0, int(cy - radius - 1))
                y1 = min(self.height, int(cy + radius + 2))
                if x1 <= x0 or y1 <= y0:
                    continue
                sub_y = np.arange(y0, y1)[:, None]
                sub_x = np.arange(x0, x1)[None, :]
                disk = (sub_x - cx) ** 2 + (sub_y - cy) ** 2 <= radius * radius
                self.mask[y0:y1, x0:x1][disk] = value
        self.version += 1
        return self.status()

    # --- rendering / applying --------------------------------------------
    def status(self) -> dict[str, Any]:
        fg = float(self.mask.mean()) if self.mask.size else 0.0
        return {
            "width": self.width,
            "height": self.height,
            "analyzed": self.analyzed,
            "alpha_mode": self.alpha_mode,
            "tolerance": self.tolerance,
            "background_colors": self.background_colors,
            "foreground_ratio": round(fg, 4),
            "component_count": self.n_components,
            "border_components": sorted(self.border_labels),
            "version": self.version,
            "applied": self.applied,
            "last_apply": self.last_apply,
            "mask_url": f"/api/sessions/__SID__/background/mask.png?v={self.version}",
            "cutout_url": f"/api/sessions/__SID__/background/cutout.png?v={self.version}",
        }

    def mask_png(self) -> bytes:
        arr = np.where(self.mask, 255, 0).astype(np.uint8)
        buf = io.BytesIO()
        Image.fromarray(arr, mode="L").save(buf, format="PNG")
        return buf.getvalue()

    def cutout_png(self) -> bytes:
        arr = np.asarray(self.image.convert("RGBA")).copy()
        arr[..., 3] = np.minimum(arr[..., 3], np.where(self.mask, 255, 0).astype(np.uint8))
        buf = io.BytesIO()
        Image.fromarray(arr, mode="RGBA").save(buf, format="PNG")
        return buf.getvalue()

    def apply(self, doc: VectorDocument, simplify_tol: float = 0.8) -> dict[str, Any]:
        if not self.mask.any():
            raise ValueError("The subject mask is empty; restore some of the image before applying.")
        if self.mask.all():
            return {"changed": 0, "removed": 0, "total": len(doc.regions), "mask_coverage": 1.0}
        geom = mask_to_geometry(self.mask, min_area=2.0, simplify_tol=simplify_tol)
        if geom.is_empty:
            raise ValueError("Could not trace a valid subject boundary from the mask.")
        sx = self.doc_width / max(1, self.width)
        sy = self.doc_height / max(1, self.height)
        subject = clean_geometry(affine_scale(geom, xfact=sx, yfact=sy, origin=(0, 0)))
        new_regions: list[Region] = []
        changed = 0
        removed = 0
        for r in doc.regions:
            try:
                clipped = clean_geometry(r.geometry.intersection(subject))
            except Exception:
                clipped = r.geometry
            if clipped.is_empty:
                removed += 1
                continue
            # Preserve exactly if fully inside subject (avoid needless re-encoding)
            try:
                if clipped.equals(r.geometry) or abs(clipped.area - r.area) <= 1e-4:
                    new_regions.append(r)
                    continue
            except Exception:
                pass
            new_regions.append(r.replace(geometry=clipped))
            changed += 1
        doc.commit(regions=new_regions)
        self.applied = True
        self.last_apply = {
            "changed": changed,
            "removed": removed,
            "total_before": len(doc.regions),
            "total_after": len(new_regions),
            "mask_coverage": round(float(self.mask.mean()), 4),
        }
        return dict(self.last_apply)

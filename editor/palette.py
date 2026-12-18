"""Palette detection and color management using CIELAB / CIEDE2000."""

from __future__ import annotations

from typing import Any, Sequence

from editor.color import (
    delta_e_2000,
    format_hex,
    lab_to_rgb,
    normalize_hex,
    parse_color,
    rgb_to_lab,
)
from editor.document import Region, VectorDocument


def _solid_hex(fill: str) -> str | None:
    """Return normalized solid hex for a fill, or None for none/gradients."""
    if not fill:
        return None
    s = fill.strip()
    if s.lower() in ("none", "transparent") or s.lower().startswith("url("):
        return None
    return normalize_hex(s)


def palette_entries(doc: VectorDocument, include_extras: bool = True) -> list[dict[str, Any]]:
    """Detect all solid colors used by the vector document with usage statistics."""
    groups: dict[str, dict[str, Any]] = {}
    gradient_count = 0
    for r in doc.regions:
        hx = _solid_hex(r.fill)
        if hx is None:
            if r.fill and r.fill.lower().startswith("url("):
                gradient_count += 1
            continue
        entry = groups.setdefault(
            hx, {"color": hx, "count": 0, "area": 0.0, "regions": []}
        )
        entry["count"] += 1
        entry["area"] += r.area
        entry["regions"].append(r.id)
    if include_extras:
        for raw in doc.palette_extras:
            hx = normalize_hex(raw)
            if hx and hx not in groups:
                groups[hx] = {"color": hx, "count": 0, "area": 0.0, "regions": [], "unused": True}
    entries = list(groups.values())
    entries.sort(key=lambda e: (-e["area"], -e["count"], e["color"]))
    for e in entries:
        e["area"] = round(e["area"], 2)
        e["rgb"] = list(parse_color(e["color"])[:3]) if parse_color(e["color"]) else [0, 0, 0]
        e["lab"] = [round(v, 2) for v in rgb_to_lab(e["rgb"])]
    if gradient_count:
        # Report gradient fill usage without treating it as an editable solid color
        entries.append(
            {
                "color": "gradient",
                "count": gradient_count,
                "area": 0.0,
                "regions": [],
                "is_gradient": True,
                "rgb": None,
                "lab": None,
            }
        )
    return entries


def _apply_fill(region: Region, new_color: str) -> Region:
    parsed = parse_color(new_color)
    if parsed is None:
        raise ValueError(f"Invalid color: {new_color}")
    r, g, b, a = parsed
    fill = format_hex((r, g, b))
    opacity = region.fill_opacity * a
    return region.replace(fill=fill, fill_opacity=opacity, primitive=region.primitive)


def recolor_color(doc: VectorDocument, old_color: str, new_color: str) -> dict[str, Any]:
    old_hex = normalize_hex(old_color)
    new_hex = normalize_hex(new_color)
    if not old_hex or not new_hex:
        raise ValueError("Both source and target colors must be solid colors.")
    changed = 0
    new_regions: list[Region] = []
    for r in doc.regions:
        if _solid_hex(r.fill) == old_hex:
            new_regions.append(_apply_fill(r, new_hex))
            changed += 1
        else:
            new_regions.append(r)
    if changed == 0:
        raise ValueError(f"No regions use color {old_hex}.")
    doc.commit(regions=new_regions)
    return {"changed": changed, "from": old_hex, "to": new_hex}


def recolor_regions(doc: VectorDocument, region_ids: Sequence[str], new_color: str) -> dict[str, Any]:
    ids = set(region_ids)
    if not ids:
        raise ValueError("No regions selected.")
    existing = {r.id for r in doc.regions}
    missing = sorted(ids - existing)
    if missing:
        raise ValueError(f"Unknown region ids: {missing}")
    new_regions: list[Region] = []
    changed = 0
    for r in doc.regions:
        if r.id in ids:
            new_regions.append(_apply_fill(r, new_color))
            changed += 1
        else:
            new_regions.append(r)
    doc.commit(regions=new_regions)
    return {"changed": changed, "color": normalize_hex(new_color)}


def select_by_color(
    doc: VectorDocument,
    color: str,
    tolerance: float = 0.0,
    method: str = "2000",
) -> list[str]:
    target = parse_color(color)
    if target is None:
        raise ValueError(f"Invalid color: {color}")
    target_hex = normalize_hex(color)
    target_lab = rgb_to_lab(target[:3])
    out: list[str] = []
    for r in doc.regions:
        hx = _solid_hex(r.fill)
        if hx is None:
            continue
        if tolerance <= 0.0 and hx == target_hex:
            out.append(r.id)
            continue
        rgb = parse_color(hx)[:3]  # type: ignore[index]
        if tolerance <= 0.0:
            continue
        lab = rgb_to_lab(rgb)
        dist = delta_e_2000(lab, target_lab) if method != "76" else sum(
            (a - b) ** 2 for a, b in zip(lab, target_lab)
        ) ** 0.5
        if dist <= tolerance:
            out.append(r.id)
    return out


def merge_colors_into(
    doc: VectorDocument,
    sources: Sequence[str],
    target: str,
) -> dict[str, Any]:
    """Recolor all listed source colors to a target color."""
    target_hex = normalize_hex(target)
    if not target_hex:
        raise ValueError(f"Invalid target color: {target}")
    source_hexes = set()
    for s in sources:
        hx = normalize_hex(s)
        if hx:
            source_hexes.add(hx)
    source_hexes.discard(target_hex)
    if not source_hexes:
        raise ValueError("No source colors to merge.")
    new_regions: list[Region] = []
    changed = 0
    for r in doc.regions:
        hx = _solid_hex(r.fill)
        if hx in source_hexes:
            new_regions.append(_apply_fill(r, target_hex))
            changed += 1
        else:
            new_regions.append(r)
    if changed == 0:
        raise ValueError("None of the selected colors are used in regions.")
    extras = [c for c in doc.palette_extras if normalize_hex(c) not in source_hexes]
    doc.commit(regions=new_regions, palette_extras=extras)
    return {
        "changed": changed,
        "target": target_hex,
        "merged": sorted(source_hexes),
    }


def _cluster_colors(
    entries: Sequence[dict[str, Any]],
    max_delta_e: float,
    max_colors: int | None,
) -> list[dict[str, Any]]:
    """Agglomerative clustering in CIELAB. Returns clusters {lab, weight, colors}."""
    clusters: list[dict[str, Any]] = []
    for e in entries:
        if e["color"] == "gradient":
            continue
        rgb = e["rgb"]
        clusters.append(
            {
                "lab": list(rgb_to_lab(rgb)),
                "weight": max(1.0, float(e["area"])) if e["area"] > 0 else float(e["count"]),
                "colors": [e["color"]],
            }
        )
    if len(clusters) <= 1:
        return clusters

    while len(clusters) > 1:
        if max_colors is not None and len(clusters) <= max_colors:
            break
        best_pair: tuple[int, int] | None = None
        best_dist = float("inf")
        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                d = delta_e_2000(clusters[i]["lab"], clusters[j]["lab"])
                if d < best_dist:
                    best_dist = d
                    best_pair = (i, j)
        if best_pair is None:
            break
        if max_colors is None and best_dist > max_delta_e:
            break
        i, j = best_pair
        a, b = clusters[i], clusters[j]
        wa, wb = a["weight"], b["weight"]
        w = wa + wb
        merged = {
            "lab": [
                (a["lab"][k] * wa + b["lab"][k] * wb) / w for k in range(3)
            ],
            "weight": w,
            "colors": a["colors"] + b["colors"],
        }
        clusters[i] = merged
        clusters.pop(j)
    return clusters


def merge_similar(
    doc: VectorDocument,
    threshold: float = 8.0,
    max_colors: int | None = None,
) -> dict[str, Any]:
    """Merge perceptually similar colors (Delta E 2000) and optionally cap palette size."""
    entries = [e for e in palette_entries(doc, include_extras=False) if e["color"] != "gradient"]
    if len(entries) <= 1:
        return {"mapping": {}, "changed": 0, "palette_size": len(entries)}
    clusters = _cluster_colors(entries, threshold, max_colors)
    mapping: dict[str, str] = {}
    for c in clusters:
        rgb = lab_to_rgb(c["lab"])
        target = format_hex(rgb)
        for src in c["colors"]:
            if src != target:
                mapping[src] = target
    if not mapping:
        return {"mapping": {}, "changed": 0, "palette_size": len(entries)}

    new_regions: list[Region] = []
    changed = 0
    for r in doc.regions:
        hx = _solid_hex(r.fill)
        if hx and hx in mapping:
            new_regions.append(_apply_fill(r, mapping[hx]))
            changed += 1
        else:
            new_regions.append(r)
    doc.commit(regions=new_regions)
    remaining = len([e for e in palette_entries(doc, include_extras=False) if e["color"] != "gradient"])
    return {"mapping": mapping, "changed": changed, "palette_size": remaining}


def add_color(doc: VectorDocument, color: str) -> dict[str, Any]:
    hx = normalize_hex(color)
    if not hx:
        raise ValueError(f"Invalid color: {color}")
    existing = {_solid_hex(r.fill) for r in doc.regions}
    extras = [normalize_hex(c) for c in doc.palette_extras]
    if hx in existing or hx in extras:
        return {"color": hx, "added": False}
    doc.commit(palette_extras=tuple(extras) + (hx,))
    return {"color": hx, "added": True}


def remove_color(doc: VectorDocument, color: str, mode: str = "delete") -> dict[str, Any]:
    """Remove a color from the palette.

    mode='delete' removes regions using it; mode='reassign' requires reassign_to.
    """
    hx = normalize_hex(color)
    if not hx:
        raise ValueError(f"Invalid color: {color}")
    extras = [c for c in doc.palette_extras if normalize_hex(c) != hx]
    ids = [r.id for r in doc.regions if _solid_hex(r.fill) == hx]
    if not ids:
        if len(extras) != len(doc.palette_extras):
            doc.commit(palette_extras=tuple(extras))
            return {"removed_regions": 0, "removed_palette_entry": True}
        raise ValueError(f"Color {hx} is not in use.")
    if mode == "delete":
        new_regions = [r for r in doc.regions if r.id not in set(ids)]
        doc.commit(regions=new_regions, palette_extras=tuple(extras))
        return {"removed_regions": len(ids), "removed_palette_entry": True}
    raise ValueError("Unsupported remove mode; use 'delete' or recolor selected regions.")


def reduce_palette(doc: VectorDocument, max_colors: int, threshold: float = 100.0) -> dict[str, Any]:
    if max_colors < 1:
        raise ValueError("max_colors must be >= 1")
    return merge_similar(doc, threshold=threshold, max_colors=max_colors)

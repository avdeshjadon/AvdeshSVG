import math
from io import BytesIO

import numpy as np
import pytest
from PIL import Image, ImageDraw
from shapely.geometry import Polygon

from editor.background import BackgroundEngine, mask_to_geometry
from editor.color import delta_e_2000, format_hex, lab_to_rgb, normalize_hex, parse_color, rgb_to_lab
from editor.corners import analyze_corners, detect_region_corners, set_corner_style, set_single_corner
from editor.curves import polyline_to_ring
from editor.document import Region, VectorDocument, _rounded_rect_subpaths, parse_svg_document
from editor.geometry_ops import (
    detect_repetitions,
    simplify_regions,
    symmetrize_regions,
    sync_repeated_group,
    transform_regions,
)
from editor.palette import (
    add_color,
    merge_colors_into,
    merge_similar,
    palette_entries,
    recolor_color,
    recolor_regions,
    reduce_palette,
    remove_color,
    select_by_color,
)
from editor.primitives import fit_primitives
from editor.svgpath import (
    circle_subpath,
    flatten_subpath,
    parse_path,
    parse_transform,
    rect_subpath,
    serialize_path,
    subpath_bbox,
    transform_subpaths,
)
from editor.topology import build_topology, merge_regions, neighbors_of, shared_boundary


def doc_with(*regions, w=200, h=200):
    return VectorDocument(w, h, list(regions))


def test_color_roundtrip_and_delta_e():
    assert normalize_hex("#ABC") == "#aabbcc"
    assert normalize_hex("rgb(255, 0, 0)") == "#ff0000"
    assert parse_color("bad") is None
    rgb = parse_color("#3366cc")[:3]
    back = lab_to_rgb(rgb_to_lab(rgb))
    assert all(abs(a - b) <= 1 for a, b in zip(rgb, back))
    assert format_hex(back) == "#3366cc"
    assert delta_e_2000(rgb_to_lab((255, 0, 0)), rgb_to_lab((255, 0, 0))) == pytest.approx(0, abs=1e-6)
    assert delta_e_2000(rgb_to_lab((255, 0, 0)), rgb_to_lab((0, 0, 255))) > 20


def test_svgpath_parse_serialize_roundtrip():
    d = "M 10 10 L 50 10 Q 60 20 50 30 C 40 40 20 40 10 30 A 10 10 0 0 0 10 10 Z"
    sps = parse_path(d)
    assert len(sps) == 1
    out = serialize_path(sps)
    sps2 = parse_path(out)
    assert len(sps2) == 1
    pts = flatten_subpath(sps2[0], 0.2)
    assert len(pts) > 8
    x0, y0, x1, y1 = subpath_bbox(sps2)
    assert x0 == pytest.approx(10, abs=0.2) and x1 == pytest.approx(55, abs=0.2)
    assert y0 == pytest.approx(10, abs=0.2) and y1 == pytest.approx(37.5, abs=0.2)


def test_svg_transform_and_circle_rect():
    c = circle_subpath(50, 50, 20, 10)
    assert c[0][0] == "M"
    t = transform_subpaths([c], parse_transform("translate(10 5) scale(2)"))[0]
    x0, y0, x1, y1 = subpath_bbox([t])
    assert x0 == pytest.approx(70, abs=0.5) and x1 == pytest.approx(150, abs=0.5)
    assert y0 == pytest.approx(85, abs=0.5) and y1 == pytest.approx(125, abs=0.5)
    r = rect_subpath(0, 0, 30, 20)
    x0, y0, x1, y1 = subpath_bbox([r])
    assert (x0, y0, x1, y1) == pytest.approx((0, 0, 30, 20))


def test_document_roundtrip_with_hole_and_undo_redo():
    outer = rect_subpath(10, 10, 100, 100)
    hole = rect_subpath(40, 40, 40, 40)
    reg = Region("r0", [outer, hole], fill="#112233", fill_rule="evenodd")
    doc = doc_with(reg)
    assert reg.area == pytest.approx(10000 - 1600, abs=2)
    assert reg.hole_count == 1
    svg = doc.to_svg()
    doc2 = parse_svg_document(svg)
    assert len(doc2.regions) == 1
    assert doc2.regions[0].area == pytest.approx(reg.area, abs=5)
    assert doc2.regions[0].hole_count == 1
    doc.regions[0]
    doc.commit(regions=[reg.replace(fill="#ff0000")])
    assert doc.get("r0").fill == "#ff0000"
    assert doc.undo() and doc.get("r0").fill == "#112233"
    assert doc.redo() and doc.get("r0").fill == "#ff0000"


def test_document_parse_primitives_and_selection():
    svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 80">
      <rect x="5" y="5" width="30" height="20" fill="#ff0000"/>
      <circle cx="70" cy="30" r="15" fill="#00ff00" fill-opacity="0.5"/>
      <g transform="translate(10 40)"><path d="M0 0 L20 0 L10 20 Z" fill="#0000ff"/></g>
    </svg>"""
    doc = parse_svg_document(svg)
    assert len(doc.regions) == 3
    assert doc.width == 120 and doc.height == 80
    assert doc.regions[0].primitive["type"] == "rect"
    assert doc.regions[1].primitive["type"] == "circle"
    assert doc.regions[1].fill_opacity == pytest.approx(0.5)
    assert doc.regions[2].area == pytest.approx(200, abs=5)


def test_palette_operations():
    r1 = Region("r1", [rect_subpath(0, 0, 10, 10)], fill="#ff0000")
    r2 = Region("r2", [rect_subpath(20, 0, 10, 10)], fill="#fe0101")
    r3 = Region("r3", [rect_subpath(40, 0, 10, 10)], fill="#0000ff")
    doc = doc_with(r1, r2, r3)
    assert {e["color"] for e in palette_entries(doc)} == {"#ff0000", "#fe0101", "#0000ff"}
    ids = select_by_color(doc, "#ff0000", tolerance=0)
    assert ids == ["r1"]
    ids2 = select_by_color(doc, "#ff0000", tolerance=5)
    assert set(ids2) == {"r1", "r2"}
    recolor_regions(doc, ["r1"], "#00ff00")
    assert doc.get("r1").fill == "#00ff00"
    recolor_color(doc, "#0000ff", "#111111")
    assert doc.get("r3").fill == "#111111"
    merge_colors_into(doc, ["#fe0101"], "#00ff00")
    assert doc.get("r2").fill == "#00ff00"
    doc2 = doc_with(
        Region("a", [rect_subpath(0, 0, 10, 10)], fill="#ff0000"),
        Region("b", [rect_subpath(20, 0, 10, 10)], fill="#fdfdfd"),
    )
    res = merge_similar(doc2, threshold=20, max_colors=1)
    assert res["palette_size"] == 1
    add_color(doc2, "#123456")
    assert any(e["color"] == "#123456" for e in palette_entries(doc2))
    remove_color(doc2, "#123456", "delete")
    assert not any(e["color"] == "#123456" for e in palette_entries(doc2))
    res2 = reduce_palette(doc_with(
        Region("a", [rect_subpath(0, 0, 10, 10)], fill="#ff0000"),
        Region("b", [rect_subpath(20, 0, 10, 10)], fill="#00ff00"),
    ), 1, 200)
    assert res2["palette_size"] == 1


def test_topology_adjacency_merge_shared_boundary():
    a = Region("a", [rect_subpath(0, 0, 50, 50)], fill="#f00")
    b = Region("b", [rect_subpath(50, 0, 50, 50)], fill="#0f0")
    doc = doc_with(a, b)
    topo = build_topology([a, b])
    assert "b" in topo["neighbors"]["a"] and "a" in topo["neighbors"]["b"]
    assert topo["shared_boundary_lengths"]["a"]["b"] == pytest.approx(50, abs=1.0)
    sb = shared_boundary(a, b)
    assert sb["length"] == pytest.approx(50, abs=1.0)
    assert neighbors_of([a, b], "a") == ["b"]
    res = merge_regions(doc, ["a", "b"])
    assert len(doc.regions) == 1
    assert doc.regions[0].area == pytest.approx(5000, abs=2)
    assert res["merged_id"] == "a"


def test_corners_rectangle_rounded_circle_ellipse_and_edits():
    rect = Region("r", [rect_subpath(20, 20, 160, 100)], fill="#a33")
    s = analyze_corners(doc_with(rect))["summary"]
    assert s["total"] == 4 and s["sharp"] == 4

    rounded = Region("r", _rounded_rect_subpaths(20, 20, 160, 100, 20, 20), fill="#a33")
    s2 = analyze_corners(doc_with(rounded))["summary"]
    assert s2["total"] == 4 and s2["rounded"] == 4

    circle = Region("r", [circle_subpath(100, 100, 60)])
    assert analyze_corners(doc_with(circle))["summary"]["total"] == 0
    ellipse = Region("r", [circle_subpath(100, 100, 80, 40)])
    assert analyze_corners(doc_with(ellipse))["summary"]["total"] == 0

    d = doc_with(Region("r", [rect_subpath(20, 20, 160, 100)], fill="#a33"))
    res = set_corner_style(d, "round", radius=15)
    assert res["changed_corners"] == 4
    assert d.regions[0].geometry.is_valid
    assert d.regions[0].area < 16000
    res2 = set_corner_style(d, "sharp")
    assert res2["changed_corners"] == 4
    assert d.regions[0].geometry.is_valid
    assert d.regions[0].area == pytest.approx(16000, abs=2)
    assert analyze_corners(d)["summary"]["sharp"] == 4

    d2 = doc_with(Region("r", [rect_subpath(20, 20, 160, 100)], fill="#a33"))
    set_corner_style(d2, "round", radius=15)
    cid = analyze_corners(d2)["corners"][0]["id"]
    set_single_corner(d2, cid, "sharp")
    assert analyze_corners(d2)["summary"]["sharp"] == 1


def test_primitives_fit_and_reject_arbitrary_shape():
    cases = [
        ("circle", [circle_subpath(100, 100, 50)], "circle"),
        ("ellipse", [circle_subpath(100, 100, 80, 40)], "ellipse"),
        ("rect", [rect_subpath(20, 20, 160, 100)], "rectangle"),
    ]
    for _, sp, kind in cases:
        d = doc_with(Region("r", sp, fill="#f00"))
        res = fit_primitives(d)
        assert res["changed"] == 1
        assert d.regions[0].primitive["type"] == kind
    tri = Region("r", [(("M", 20, 20), ("L", 180, 20), ("L", 100, 120), ("Z",))])
    d = doc_with(tri)
    assert fit_primitives(d)["changed"] == 0


def test_geometry_transforms_simplify_symmetry_repetitions():
    d = doc_with(
        Region("r0", [rect_subpath(20, 20, 60, 40)], fill="#f00"),
        Region("r1", [rect_subpath(150, 50, 60, 40)], fill="#0f0"),
        Region("r2", [rect_subpath(250, 150, 60, 40)], fill="#00f"),
    )
    transform_regions(d, ["r0"], translate=(5, 7))
    assert d.get("r0").bbox == pytest.approx((25, 27, 85, 67), abs=0.2)
    transform_regions(d, ["r0"], rotate=90, origin=(55, 47))
    assert d.get("r0").geometry.is_valid
    groups = detect_repetitions(d)
    assert groups and set(groups[0]["members"]) == {"r0", "r1", "r2"}
    tr = groups[0]["transforms"]
    res = sync_repeated_group(d, tr, "r0", ["r1", "r2"])
    assert res["changed"] == 2
    d2 = doc_with(Region("a", [rect_subpath(0, 0, 10, 10)], fill="#f00"), Region("b", [rect_subpath(50, 0, 10, 10)], fill="#0f0"))
    simplify_regions(d2, 0.5)
    sym = symmetrize_regions(d2, axis="vertical", mode="new", region_ids=["a"])
    assert sym["added"] and len(d2.regions) == 3
    sym2 = symmetrize_regions(d2, axis="vertical", mode="union", region_ids=["a"])
    assert sym2["changed"] == 1
    # Rotated repeated square should still group
    d3 = doc_with(
        Region("a", [rect_subpath(0, 0, 20, 20)], fill="#f00"),
        Region("b", [rect_subpath(40, 0, 20, 20)], fill="#0f0"),
    )
    transform_regions(d3, ["b"], rotate=90, origin=(50, 10))
    groups3 = detect_repetitions(d3)
    assert groups3 and set(groups3[0]["members"]) == {"a", "b"}


def _png_bytes(img):
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_background_mask_tracing_holes_and_apply():
    m = np.zeros((20, 20), dtype=bool)
    m[2:18, 2:18] = True
    m[7:13, 7:13] = False
    geom = mask_to_geometry(m)
    assert geom.geom_type == "Polygon"
    assert geom.area == pytest.approx(220.0, abs=1.0)
    assert len(geom.interiors) == 1

    img = Image.new("RGB", (100, 80), "white")
    draw = ImageDraw.Draw(img)
    draw.ellipse((20, 10, 80, 70), fill=(200, 50, 50))
    raw = _png_bytes(img)
    doc = doc_with(
        Region("bg", [rect_subpath(0, 0, 5, 5)], fill="#ffffff"),
        Region("fg", [rect_subpath(20, 10, 60, 60)], fill="#cc3333"),
        w=100, h=80,
    )
    bg = BackgroundEngine(raw, 100, 80)
    st = bg.analyze(tolerance=25)
    assert st["foreground_ratio"] < 0.5
    assert st["foreground_ratio"] > 0.2
    assert not st["alpha_mode"]
    assert len(bg.mask_png()) > 20
    assert len(bg.cutout_png()) > 20
    res = bg.apply(doc)
    assert res["removed"] == 1
    assert res["changed"] == 1
    assert len(doc.regions) == 1
    assert doc.regions[0].area < 2900 and doc.regions[0].area > 2600

    # Transparent PNG respects source alpha.
    rgba = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
    d2 = ImageDraw.Draw(rgba)
    d2.rectangle((10, 10, 29, 29), fill=(200, 30, 30, 255))
    bg2 = BackgroundEngine(_png_bytes(rgba), 40, 40)
    st2 = bg2.analyze()
    assert st2["alpha_mode"] is True
    assert st2["foreground_ratio"] == pytest.approx(0.25, abs=0.02)


def test_corner_helpers_ring_cleanup():
    pts = polyline_to_ring([(0, 0), (10, 0), (10, 0), (10, 10), (0, 10), (0, 0)])
    assert len(pts) == 4

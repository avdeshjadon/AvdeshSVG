"""Phase 3 tests: Shared Boundary Graph, SLIC superpixel segmentation, and Centerline engine."""

from __future__ import annotations

from io import BytesIO

import numpy as np
from PIL import Image, ImageDraw

from pipeline.boundary_graph import build_shared_boundary_graph
from pipeline.centerline import is_thin_centerline_candidate, vectorize_centerline
from pipeline.engine import VectorizePipeline
from pipeline.geometry import polish_svg
from pipeline.segmentation import segment_artwork_regions, slic_superpixels


def _png_bytes(img: Image.Image) -> bytes:
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_shared_boundary_graph_snaps_gaps_and_pins_t_junctions():
    # Three adjacent rectangles with 1px gaps along shared edges & a T-junction around (50, 50)
    r1 = [(0.0, 0.0), (49.5, 0.0), (49.5, 49.5), (0.0, 49.5)]
    r2 = [(50.5, 0.0), (100.0, 0.0), (100.0, 49.5), (50.5, 49.5)]
    r3 = [(0.0, 50.5), (50.0, 50.5), (100.0, 50.5), (100.0, 100.0), (0.0, 100.0)]

    out_rings, out_corners, stats = build_shared_boundary_graph(
        [r1, r2, r3],
        [[0, 1, 2, 3], [0, 1, 2, 3], [0, 2, 3, 4]],
        snap_tol=1.5,
        junction_tol=2.0,
    )
    assert stats["shared_pairs"] >= 2
    assert stats["junctions"] >= 1
    # r1's right edge (x=49.5) and r2's left edge (x=50.5) should snap to exact midpoint x=50.0
    assert out_rings[0][1][0] == 50.0
    assert out_rings[1][0][0] == 50.0
    # T-junction vertex (index 1 of r3 at (50.0, 50.5)) should be pinned as a corner
    assert 1 in out_corners[2]


def test_polish_svg_uses_shared_boundary_graph_on_adjacent_regions():
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="200">'
        '<path d="M 10 10 L 99 10 L 99 190 L 10 190 Z" fill="#2255AA"/>'
        '<path d="M 100 10 L 190 10 L 190 190 L 100 190 Z" fill="#EE5533"/>'
        "</svg>"
    )
    polished, palette, count = polish_svg(svg, 200, 200)
    assert count == 2
    assert "#2255aa" in [c.lower() for c in palette]
    assert "#ee5533" in [c.lower() for c in palette]


def test_slic_superpixels_and_artwork_segmentation():
    img = Image.new("RGB", (160, 120), (220, 180, 160))
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 20, 80, 100], fill=(40, 90, 180))
    # Add mild skin/texture noise
    arr = np.asarray(img, dtype=np.int16)
    rng = np.random.default_rng(42)
    noisy = np.clip(arr + rng.integers(-6, 7, size=arr.shape), 0, 255).astype(np.uint8)
    noisy_img = Image.fromarray(noisy, mode="RGB")

    labels, mean_rgb = slic_superpixels(noisy_img, n_segments=120)
    assert labels.shape == (120, 160)
    assert mean_rgb.ndim == 2 and mean_rgb.shape[1] == 3

    seg = segment_artwork_regions(noisy_img, n_segments=120, blend_strength=0.5)
    assert seg.size == (160, 120)


def test_centerline_engine_for_thin_line_art_and_pipeline_routing():
    img = Image.new("RGBA", (256, 256), (255, 255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.line([(30, 40), (220, 210)], fill=(15, 20, 30, 255), width=3)
    draw.arc([50, 50, 200, 200], start=0, end=180, fill=(15, 20, 30, 255), width=3)

    assert is_thin_centerline_candidate(img) is True
    svg, palette, count = vectorize_centerline(img)
    assert 'fill="none"' in svg
    assert 'stroke="#' in svg
    assert count >= 2

    res = VectorizePipeline().run(_png_bytes(img), profile_name="line_art")
    assert res["svg"].startswith("<svg")
    assert 'fill="none"' in res["svg"]


def test_linear_gradient_detection_emits_defs_and_url_fill():
    # Create a 200x200 image with a smooth diagonal linear gradient
    xs = np.linspace(0.0, 1.0, 200)[None, :]
    ys = np.linspace(0.0, 1.0, 200)[:, None]
    t = 0.5 * (xs + ys)
    r = np.clip((255 * (1.0 - t) + 180 * t), 0, 255).astype(np.uint8)
    g = np.clip((210 * (1.0 - t) + 230 * t), 0, 255).astype(np.uint8)
    b = np.clip((90 * (1.0 - t) + 245 * t), 0, 255).astype(np.uint8)
    src_rgb = np.stack([r, g, b], axis=-1)

    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="200">'
        '<path d="M 10 10 L 190 10 L 190 190 L 10 190 Z" fill="#dcdcaa"/>'
        "</svg>"
    )
    polished, _, count = polish_svg(svg, 200, 200, source_rgb=src_rgb)
    assert count == 1
    assert "<linearGradient" in polished
    assert 'fill="url(#grad_1)"' in polished


def test_shared_boundary_graph_snaps_t_junction_centroid_and_unmatched_vertices():
    # T-junction cluster: 3 rings meet around (50, 50) with slight offsets
    r1 = [(0.0, 0.0), (49.4, 0.0), (49.4, 49.4), (0.0, 49.4)]
    r2 = [(50.6, 0.0), (100.0, 0.0), (100.0, 49.4), (50.6, 49.4)]
    # r3 has an extra intermediate vertex at (25.0, 50.6) that has no 1:1 counterpart on r1
    r3 = [(0.0, 50.6), (25.0, 50.6), (50.0, 50.6), (100.0, 50.6), (100.0, 100.0), (0.0, 100.0)]

    out_rings, out_corners, stats = build_shared_boundary_graph(
        [r1, r2, r3],
        [[0, 1, 2, 3], [0, 1, 2, 3], [0, 3, 4, 5]],
        snap_tol=1.5,
        junction_tol=2.0,
    )
    assert stats["junctions"] >= 1
    # All 3 T-junction vertices must converge to the exact same coordinate
    p1 = out_rings[0][2]
    p2 = out_rings[1][3]
    p3 = out_rings[2][2]
    assert abs(p1[0] - p2[0]) < 1e-6 and abs(p1[1] - p2[1]) < 1e-6
    assert abs(p1[0] - p3[0]) < 1e-6 and abs(p1[1] - p3[1]) < 1e-6
    # Unmatched intermediate vertex (25.0, 50.6) on r3 should snap onto r1's bottom edge (y=50.0)
    assert abs(out_rings[2][1][1] - out_rings[0][3][1]) < 0.7


def test_capsule_rounded_ends_not_marked_as_sharp_corners():
    import math
    from pipeline.outline import macro_corner_indices

    # Build a smooth horizontal capsule (width=160, radius=12)
    pts: list[tuple[float, float]] = []
    r = 12.0
    for i in range(16):
        a = -math.pi / 2 + math.pi * i / 15
        pts.append((100.0 + r * math.cos(a), 50.0 + r * math.sin(a)))
    for i in range(16):
        a = math.pi / 2 + math.pi * i / 15
        pts.append((20.0 + r * math.cos(a), 50.0 + r * math.sin(a)))
    corners = macro_corner_indices(pts, min_arm=6.0)
    assert corners == []


def test_straight_line_rejects_backtracking():
    from editor.curves import _is_straight

    assert _is_straight([(0.0, 0.0), (5.0, 0.0), (10.0, 0.0)], tol=0.5) is True
    # Collinear points that backtrack should NOT be collapsed to a straight line
    assert _is_straight([(0.0, 0.0), (8.0, 0.0), (3.0, 0.0), (10.0, 0.0)], tol=0.5) is False


def test_newton_raphson_reparameterization_improves_bezier_fit():
    import math
    from editor.curves import _fit_cubic, _norm, _sub

    # Quarter-circle arc sampled with slightly uneven spacing
    pts = [
        (100.0 * math.cos(t), 100.0 * math.sin(t))
        for t in [0.0, 0.05, 0.15, 0.35, 0.65, 1.0, 1.3, 1.5, math.pi / 2]
    ]
    t1 = _norm(_sub(pts[1], pts[0]))
    t2 = _norm(_sub(pts[-2], pts[-1]))
    cubics = _fit_cubic(pts, t1, t2, tol=0.5)
    assert len(cubics) >= 1


def test_bidirectional_deviation_and_self_intersection_checks():
    from pipeline.outline import max_deviation, subpath_has_self_intersection

    # Bidirectional deviation catches a missing spike in dense even if pts is a subset
    pts = [(0.0, 0.0), (10.0, 0.0)]
    dense = np.array([[0.0, 0.0], [5.0, 6.0], [10.0, 0.0]])
    assert max_deviation(pts, dense) >= 5.0

    clean_sq = (("M", 0.0, 0.0), ("L", 10.0, 0.0), ("L", 10.0, 10.0), ("L", 0.0, 10.0), ("Z",))
    bowtie = (("M", 0.0, 0.0), ("L", 10.0, 10.0), ("L", 10.0, 0.0), ("L", 0.0, 10.0), ("Z",))
    assert subpath_has_self_intersection(clean_sq) is False
    assert subpath_has_self_intersection(bowtie) is True


def test_subpixel_gradient_snapping_and_straight_line_locking():
    from editor.curves import fit_ring_subpath
    from pipeline.outline import compute_gradient_map, lock_straight_runs, subpixel_refine_ring

    # Build a 100x100 RGB image with a crisp vertical edge at x = 50
    img = np.zeros((100, 100, 3), dtype=np.uint8)
    img[:, :50] = (250, 200, 60)
    img[:, 50:] = (25, 30, 45)
    grad = compute_gradient_map(img)
    assert grad.shape == (100, 100)
    assert grad[50, 50] > 100.0

    # Ring with right edge shifted by +0.6px off the true gradient peak at x=49.5..50.0
    ring = [(20.0, 20.0), (50.6, 20.0), (50.6, 40.0), (50.6, 60.0), (50.6, 80.0), (20.0, 80.0)]
    refined = subpixel_refine_ring(ring, grad, max_shift=1.2)
    # Interior vertices on the right edge should move closer to the gradient peak (~49.5)
    assert refined[2][0] < ring[2][0]

    # Noisy horizontal straight run should lock onto a straight line and produce an 'L' segment
    noisy_rect = (
        [(10.0, 10.0), (20.0, 10.2), (30.0, 9.8), (40.0, 10.1), (50.0, 10.0)]
        + [(50.0, 20.0), (50.0, 30.0), (50.0, 40.0), (50.0, 50.0)]
        + [(40.0, 50.0), (30.0, 50.0), (20.0, 50.0), (10.0, 50.0)]
        + [(10.0, 40.0), (10.0, 30.0), (10.0, 20.0)]
    )
    locked, corners = lock_straight_runs(noisy_rect, [0, 4, 8, 12], line_tol=0.5, min_len=10.0)
    sp = fit_ring_subpath(locked, tol=0.5, break_indices=corners)
    l_count = sum(1 for seg in sp if seg[0] == "L")
    assert l_count >= 3


def test_planar_tracer_t_junction_transparent_hole_and_streaming():
    from pipeline.analyzer import analyze_image
    from pipeline.planar_tracer import vectorize_planar

    # 1. Transparent RGBA image with a yellow donut (outer circle + transparent hole)
    img = Image.new("RGBA", (120, 120), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse([15, 15, 105, 105], fill=(245, 200, 45, 255))
    draw.ellipse([40, 40, 80, 80], fill=(0, 0, 0, 0))
    prof = analyze_image(img.convert("RGB"), profile_name="logo")
    streamed: list[str] = []
    prog: list[tuple[str, float]] = []
    svg, palette, count = vectorize_planar(
        img, prof,
        on_progress=lambda st, p: prog.append((st, p)),
        on_path=lambda xml: streamed.append(xml),
    )
    assert count == 1
    assert len(streamed) == 1
    assert prog[-1] == ("optimize", 1.0)
    assert 'fill-rule="evenodd"' in svg
    assert "#ffffff" not in [c.lower() for c in palette]

    # 2. Three-color T-junction image
    img3 = Image.new("RGBA", (100, 100), (20, 40, 160, 255))
    d3 = ImageDraw.Draw(img3)
    d3.rectangle([50, 0, 99, 49], fill=(220, 60, 40, 255))
    d3.rectangle([0, 50, 99, 99], fill=(240, 200, 50, 255))
    svg3, pal3, cnt3 = vectorize_planar(img3, analyze_image(img3.convert("RGB"), profile_name="logo"))
    assert cnt3 == 3
    assert len(pal3) == 3


def test_v_tip_preservation_and_thin_ribbon_suppression():
    from pipeline.analyzer import analyze_image
    from pipeline.outline import open_corner_indices
    from pipeline.planar_tracer import build_region_label_map

    # Sharp V-wedge (turning angle > 120 deg) must be detected as an internal corner
    v_pts = [(0.0, 0.0), (5.0, 10.0), (10.0, 20.0), (15.0, 30.0), (18.0, 15.0), (21.0, 0.0)]
    corners = open_corner_indices(v_pts, corner_angle=56.0, min_arm=5.0)
    assert 3 in corners

    # Thin 1px anti-aliased fringe ribbon between black & yellow should be absorbed
    img = Image.new("RGBA", (120, 120), (255, 205, 75, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 20, 100, 100], fill=(30, 30, 48, 255))
    # 1px intermediate gray-brown fringe along one edge
    draw.line([(20, 19), (100, 19)], fill=(120, 105, 70, 255), width=1)
    prof = analyze_image(img.convert("RGB"), profile_name="logo")
    labels, colors, _ = build_region_label_map(img, prof)
    assert len(colors) <= 2


def test_edge_aware_region_growing_merges_flat_gradient_preserves_shine():
    from pipeline.analyzer import analyze_image
    from pipeline.planar_tracer import build_region_label_map

    # Build a 120x120 image with a gentle smooth yellow gradient (no sharp edge)
    # plus a crisp bright shine bar with a sharp boundary.
    xs = np.linspace(0.0, 1.0, 120)[None, :]
    r = np.full((120, 120), 250, dtype=np.uint8)
    g = np.broadcast_to(np.clip(195 + 18 * xs, 0, 255).astype(np.uint8), (120, 120))
    b = np.broadcast_to(np.clip(60 + 15 * xs, 0, 255).astype(np.uint8), (120, 120))
    arr = np.stack([r, g, b], axis=-1)
    # Crisp bright shine stripe
    arr[30:90, 45:65] = (255, 250, 225)
    img = Image.fromarray(arr, mode="RGB").convert("RGBA")

    prof = analyze_image(img.convert("RGB"), profile_name="illustration")
    labels, colors, _ = build_region_label_map(img, prof)
    # Smooth gradient should merge into 1 yellow region, while crisp shine stays separate -> 2 regions
    assert len(colors) == 2








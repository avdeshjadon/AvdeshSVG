"""Phase 2 regression and quality-profile tests."""

from __future__ import annotations

import json
import math
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app import app
from pipeline.analyzer import PROFILE_NAMES, analyze_image
from pipeline.engine import VectorizePipeline
from pipeline.geometry import polish_svg


def _png_bytes(img: Image.Image) -> bytes:
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_quality_profiles_and_overrides():
    img = Image.new("RGB", (256, 256), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([32, 32, 224, 224], fill=(30, 120, 220))

    for name in PROFILE_NAMES:
        prof = analyze_image(img, profile_name=name)
        assert prof.kind == name
        assert prof.curve_tol > 0
        assert prof.delta_e_threshold > 0

    overridden = analyze_image(
        img,
        profile_name="illustration",
        overrides={"curve_tol": 0.25, "fit_primitives": False, "color_precision": 8},
    )
    assert overridden.kind == "illustration"
    assert overridden.curve_tol == pytest.approx(0.25)
    assert overridden.fit_primitives is False
    assert overridden.color_precision == 8


def test_polish_svg_inherits_group_fill_and_preserves_rect():
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="200">'
        '<rect x="0" y="0" width="200" height="200" fill="#FEFEFE"/>'
        '<g fill="#112233">'
        '<path d="M 20 20 L 80 20 L 80 80 L 20 80 Z"/>'
        "</g>"
        "</svg>"
    )
    polished, palette, count = polish_svg(svg, 200, 200)
    assert count == 2
    assert "#112233" in polished.lower()
    assert "#fefefe" in [c.lower() for c in palette]


def test_polish_svg_ciede2000_unifies_near_identical_colors():
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="200">'
        '<path d="M 0 0 L 200 0 L 200 200 L 0 200 Z" fill="#FFFFFF"/>'
        '<path d="M 20 20 L 80 20 L 80 80 L 20 80 Z" fill="#204080"/>'
        '<path d="M 100 20 L 140 20 L 140 80 L 100 80 Z" fill="#214181"/>'
        '<path d="M 150 20 L 180 20 L 180 80 L 150 80 Z" fill="#E03030"/>'
        "</svg>"
    )
    prof = analyze_image(Image.new("RGB", (200, 200), (255, 255, 255)), profile_name="logo")
    polished, palette, _ = polish_svg(svg, 200, 200, profile=prof)
    low_pal = [c.lower() for c in palette]
    assert "#204080" in low_pal
    assert "#214181" not in low_pal
    assert "#e03030" in low_pal


def test_polish_svg_perceptual_speckle_preserves_high_contrast_detail():
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="200">'
        '<path d="M 0 0 L 200 0 L 200 200 L 0 200 Z" fill="#FFFFFF"/>'
        '<path d="M 10 10 L 13 10 L 13 13 L 10 13 Z" fill="#FCFCFC"/>'  # low-contrast speckle (area=9)
        '<path d="M 50 50 L 53 50 L 53 53 L 50 53 Z" fill="#000000"/>'  # high-contrast eye/dot (area=9)
        '<path d="M 70 70 L 140 70 L 140 140 L 70 140 Z" fill="#224488"/>'
        '<path d="M 150 70 L 180 70 L 180 140 L 150 140 Z" fill="#CC4422"/>'
        '<path d="M 10 150 L 60 150 L 60 180 L 10 180 Z" fill="#228844"/>'
        "</svg>"
    )
    prof = analyze_image(
        Image.new("RGB", (200, 200), (255, 255, 255)),
        profile_name="illustration",
        overrides={"min_speckle_area": 12.0, "speckle_contrast_de": 10.0},
    )
    polished, _, _ = polish_svg(svg, 200, 200, profile=prof)
    assert "#fcfcfc" not in polished.lower()
    assert "#000000" in polished.lower()


def test_polish_svg_bezier_fitting_reduces_dense_circle_and_guards_overshoot():
    pts = [
        (100.0 + 50.0 * math.cos(2 * math.pi * i / 48), 100.0 + 50.0 * math.sin(2 * math.pi * i / 48))
        for i in range(48)
    ]
    d = "M " + " L ".join(f"{x:.2f} {y:.2f}" for x, y in pts) + " Z"
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="200">'
        f'<path d="{d}" fill="#2255AA"/>'
        "</svg>"
    )
    # Disable primitives to test Bezier curve fitting specifically
    prof = analyze_image(
        Image.new("RGB", (200, 200), (255, 255, 255)),
        profile_name="illustration",
        overrides={"fit_primitives": False},
    )
    polished, _, count = polish_svg(svg, 200, 200, profile=prof)
    assert count == 1
    assert " C" in polished or "C" in polished

    # With primitives enabled, clean circle becomes <circle>
    prof_prim = analyze_image(
        Image.new("RGB", (200, 200), (255, 255, 255)),
        profile_name="illustration",
        overrides={"fit_primitives": True},
    )
    polished_prim, _, count_prim = polish_svg(svg, 200, 200, profile=prof_prim)
    assert count_prim == 1
    assert "<circle" in polished_prim


def test_api_convert_accepts_profile_and_overrides():
    img = Image.new("RGB", (128, 128), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.ellipse([24, 24, 104, 104], fill=(20, 100, 200))

    client = TestClient(app)
    resp = client.post(
        "/api/convert",
        files={"file": ("circle.png", _png_bytes(img), "image/png")},
        data={
            "profile": "logo",
            "overrides": json.dumps({"fit_primitives": True}),
        },
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["svg"].startswith("<svg")
    assert payload["path_count"] >= 1
    assert "hybrid-logo" in payload["device"]


def test_ellipse_primitive_conversion():
    pts = []
    ang = math.radians(20.0)
    ca, sa = math.cos(ang), math.sin(ang)
    for i in range(48):
        t = 2.0 * math.pi * i / 48.0
        ex, ey = 60.0 * math.cos(t), 35.0 * math.sin(t)
        pts.append((150.0 + ex * ca - ey * sa, 120.0 + ex * sa + ey * ca))
    d = "M " + " L ".join(f"{x:.2f} {y:.2f}" for x, y in pts) + " Z"
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="240">'
        f'<path d="{d}" fill="#2E3444"/>'
        "</svg>"
    )
    prof = analyze_image(Image.new("RGB", (300, 240), (255, 255, 255)), profile_name="logo")
    polished, _, count = polish_svg(svg, 300, 240, profile=prof)
    assert count == 1
    assert "<ellipse" in polished
    assert "rotate(" in polished


def test_transparent_alpha_dehalo_preserves_transparency_without_white_halo():
    # Dark ring on transparent background with white-blended semi-transparent edge pixels
    img = Image.new("RGBA", (128, 128), (255, 255, 255, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse([24, 24, 104, 104], fill=(25, 30, 45, 255))
    # Simulate 1px white-blended anti-aliased halo at alpha=160
    draw.ellipse([23, 23, 105, 105], outline=(160, 165, 175, 160), width=1)

    res = VectorizePipeline().run(_png_bytes(img), profile_name="logo")
    assert res["has_alpha"] is True
    svg = res["svg"].lower()
    assert "#ffffff" not in svg
    assert "#fefefe" not in svg


def test_api_profiles_endpoint_returns_analyzer_defaults():
    client = TestClient(app)
    resp = client.get("/api/profiles")
    assert resp.status_code == 200
    data = resp.json()
    assert set(PROFILE_NAMES).issubset(set(data["names"]))
    for name in PROFILE_NAMES:
        p = data["profiles"][name]
        assert "smooth_sigma" in p
        assert "curve_tol" in p
        assert "layer_difference" in p
        assert "color_precision" in p


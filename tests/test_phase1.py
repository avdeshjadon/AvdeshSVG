"""Phase 1 regression & integration tests: correctness, transparency, streaming, safety."""

from __future__ import annotations

import json
import math
import time
import xml.etree.ElementTree as ET
from io import BytesIO

import pytest

pytest.importorskip("httpx2")
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
import vtracer

import app as app_module
from editor.document import Region, VectorDocument, parse_svg_document
from editor.primitives import fit_primitives
from editor.session import SessionStore
from editor.svgpath import circle_subpath, rect_subpath
from editor.topology import build_topology
from pipeline import VectorizePipeline


def _img_bytes(img: Image.Image, fmt: str = "PNG") -> bytes:
    buf = BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 1A. Fill-rule cache invalidation & undo/redo
# ---------------------------------------------------------------------------


def test_fill_rule_cache_invalidation_and_undo_redo():
    # Two concentric squares with the SAME clockwise winding:
    # - evenodd treats inner as a hole (area = 100*100 - 40*40 = 8400, hole_count = 1)
    # - nonzero treats both as filled (area = 100*100 = 10000, hole_count = 0)
    outer = rect_subpath(0, 0, 100, 100)
    inner = rect_subpath(30, 30, 40, 40)
    r_even = Region("r0", [outer, inner], fill="#112233", fill_rule="evenodd")
    assert r_even.hole_count == 1
    assert r_even.area == pytest.approx(8400.0, abs=1.0)
    assert r_even.bbox == pytest.approx((0.0, 0.0, 100.0, 100.0), abs=0.1)

    r_nonzero = r_even.replace(fill_rule="nonzero")
    assert r_nonzero.fill_rule == "nonzero"
    assert r_nonzero.hole_count == 0
    assert r_nonzero.area == pytest.approx(10000.0, abs=1.0)

    # Topology uses updated geometry
    island = Region("r1", [rect_subpath(40, 40, 20, 20)], fill="#ff0000")
    topo_even = build_topology([r_even, island])
    topo_nz = build_topology([r_nonzero, island])
    assert "r0" not in topo_even["parents"].get("r1", [])
    assert "r0" in topo_nz["parents"].get("r1", [])

    # Undo/redo restores exact fill_rule and geometry
    doc = VectorDocument(100, 100, [r_even])
    doc.commit(regions=[r_even.replace(fill_rule="nonzero")])
    assert doc.get("r0").hole_count == 0
    assert doc.get("r0").area == pytest.approx(10000.0, abs=1.0)
    assert doc.undo() is True
    assert doc.get("r0").fill_rule == "evenodd"
    assert doc.get("r0").hole_count == 1
    assert doc.get("r0").area == pytest.approx(8400.0, abs=1.0)
    assert doc.redo() is True
    assert doc.get("r0").fill_rule == "nonzero"
    assert doc.get("r0").hole_count == 0


# ---------------------------------------------------------------------------
# 1B. Primitive export consistency & SVG round-trip
# ---------------------------------------------------------------------------


def _rotated_rect_subpath(cx: float, cy: float, w: float, h: float, deg: float):
    rad = math.radians(deg)
    ca, sa = math.cos(rad), math.sin(rad)
    hw, hh = w / 2.0, h / 2.0
    corners = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
    pts = [(cx + x * ca - y * sa, cy + x * sa + y * ca) for x, y in corners]
    return (("M", pts[0][0], pts[0][1]), ("L", pts[1][0], pts[1][1]), ("L", pts[2][0], pts[2][1]), ("L", pts[3][0], pts[3][1]), ("Z",))


def test_primitive_export_all_types_and_roundtrip():
    # Axis-aligned rectangle, rotated rectangle, circle, and ellipse
    r_rect = Region("r0", [rect_subpath(10, 20, 80, 40)], fill="#aa2222")
    r_rot = Region("r1", [_rotated_rect_subpath(150, 100, 60, 30, 30.0)], fill="#22aa22")
    r_circ = Region("r2", [circle_subpath(60, 150, 25)], fill="#2222aa")
    r_ell = Region("r3", [circle_subpath(160, 180, 35, 18)], fill="#aaaa22")

    doc = VectorDocument(250, 250, [r_rect, r_rot, r_circ, r_ell])
    res = fit_primitives(doc)
    assert res["changed"] == 4

    svg = doc.to_svg()
    root = ET.fromstring(svg)
    tags = [el.tag.split("}")[-1] for el in root]
    assert tags == ["rect", "rect", "circle", "ellipse"]

    # Rotated rect must include rotate(...) transform
    rot_el = root[1]
    assert "transform" in rot_el.attrib and "rotate(" in rot_el.attrib["transform"]

    # Round-trip back into VectorDocument preserves areas & bounding boxes
    doc2 = parse_svg_document(svg)
    assert len(doc2.regions) == 4
    for orig, rt in zip(doc.regions, doc2.regions):
        assert rt.area == pytest.approx(orig.area, rel=0.03)
        assert rt.bbox == pytest.approx(orig.bbox, abs=1.0)


# ---------------------------------------------------------------------------
# 1C. Transparent, semi-transparent, and opaque image processing
# ---------------------------------------------------------------------------


def test_transparent_semi_transparent_and_opaque_pipeline():
    p = VectorizePipeline()

    # 1) Fully transparent PNG must not panic VTracer and must produce valid empty SVG
    empty_rgba = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    res_empty = p.run(_img_bytes(empty_rgba, "PNG"))
    root_empty = ET.fromstring(res_empty["svg"])
    assert len(list(root_empty)) == 0
    assert res_empty["has_alpha"] is True

    # 2) Transparent PNG with opaque red circle must NOT emit white background rect
    trans_rgba = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
    ImageDraw.Draw(trans_rgba).ellipse([24, 24, 104, 104], fill=(220, 40, 40, 255))
    res_trans = p.run(_img_bytes(trans_rgba, "PNG"))
    root_trans = ET.fromstring(res_trans["svg"])
    fills = [el.attrib.get("fill", "").lower() for el in root_trans]
    assert "#ffffff" not in fills and "#fefefe" not in fills
    assert len(fills) >= 1

    # 3) Semi-transparent PNG (alpha=128) must preserve true RGB color (not washed out to pastel)
    semi_rgba = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
    ImageDraw.Draw(semi_rgba).rectangle([24, 24, 104, 104], fill=(40, 100, 220, 128))
    res_semi = p.run(_img_bytes(semi_rgba, "PNG"))
    root_semi = ET.fromstring(res_semi["svg"])
    assert len(list(root_semi)) >= 1
    # Check RGB wasn't blended with white (red channel should stay low, ~40 not ~147)
    fill_hex = list(root_semi)[0].attrib["fill"].lstrip("#")
    r_val = int(fill_hex[0:2], 16)
    assert r_val < 70

    # 4) Opaque WebP
    opaque_img = Image.new("RGB", (128, 128), (250, 245, 235))
    ImageDraw.Draw(opaque_img).rectangle([20, 20, 100, 100], fill=(30, 120, 200))
    res_webp = p.run(_img_bytes(opaque_img, "WEBP"))
    assert res_webp["has_alpha"] is False
    assert res_webp["path_count"] >= 2


# ---------------------------------------------------------------------------
# 1D. Streamed vs finalized output consistency & cancellation
# ---------------------------------------------------------------------------


def test_stream_reconciliation_and_cancellation():
    p = VectorizePipeline()
    img = Image.new("RGB", (200, 200), (255, 255, 255))
    ImageDraw.Draw(img).rectangle([40, 40, 160, 160], fill=(220, 60, 60))
    raw = _img_bytes(img, "PNG")

    events = list(p.run_stream(raw))
    types = [e["type"] for e in events]
    assert "init" in types
    assert "paths" in types
    assert "reconcile" in types  # <rect> upgrade triggers reconcile event
    assert types[-1] == "done"

    done_evt = events[-1]
    reconcile_evt = [e for e in events if e["type"] == "reconcile"][-1]
    assert reconcile_evt["svg"] == done_evt["svg"]
    assert done_evt["svg"] == p.run(raw)["svg"]

    # CancelToken aborts cleanly before done
    tok = vtracer.CancelToken()
    tok.cancel()
    cancelled = list(p.run_stream(raw, cancel_token=tok))
    assert not any(e["type"] == "done" for e in cancelled)


# ---------------------------------------------------------------------------
# 2. Upload limits & Session TTL cleanup
# ---------------------------------------------------------------------------


def test_upload_limits_and_session_ttl(monkeypatch):
    # Test SessionStore TTL expiry
    store = SessionStore(max_sessions=4, ttl_seconds=0.05)
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20"><rect x="0" y="0" width="20" height="20" fill="#ff0000"/></svg>'
    raw = _img_bytes(Image.new("RGB", (20, 20), "red"), "PNG")
    s1 = store.create(svg, raw, "image/png", "a.png")
    assert store.get(s1.id).id == s1.id
    time.sleep(0.08)
    with pytest.raises(KeyError):
        store.get(s1.id)

    # Test API upload size & dimension limits
    monkeypatch.setattr(app_module, "MAX_UPLOAD_BYTES", 500)
    with TestClient(app_module.app) as client:
        big_raw = _img_bytes(Image.new("RGB", (400, 400), "blue"), "PNG")
        if len(big_raw) <= 500:
            big_raw = big_raw + b"\x00" * 600
        r_big = client.post("/api/convert", files={"file": ("big.png", big_raw, "image/png")})
        assert r_big.status_code == 413

    monkeypatch.setattr(app_module, "MAX_UPLOAD_BYTES", 20 * 1024 * 1024)
    monkeypatch.setattr(app_module, "MAX_IMAGE_DIM", 100)
    with TestClient(app_module.app) as client:
        wide_raw = _img_bytes(Image.new("RGB", (150, 50), "green"), "PNG")
        r_wide = client.post("/api/convert/stream", files={"file": ("wide.png", wide_raw, "image/png")})
        assert r_wide.status_code == 413

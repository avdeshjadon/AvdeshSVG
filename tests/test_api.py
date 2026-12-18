from io import BytesIO

import pytest

pytest.importorskip("httpx2")
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

import app as app_module
from editor.session import STORE


def _png_bytes():
    img = Image.new("RGB", (100, 80), "white")
    d = ImageDraw.Draw(img)
    d.rectangle((20, 15, 79, 64), fill=(210, 50, 50))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_session(svg: str):
    raw = _png_bytes()
    sess = STORE.create(svg, raw, "image/png", "test.png")
    return sess


@pytest.fixture()
def client():
    with TestClient(app_module.app) as c:
        yield c


BASE_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 80">
  <rect x="0" y="0" width="100" height="80" fill="#ffffff"/>
  <rect x="20" y="15" width="60" height="50" rx="8" ry="8" fill="#d23232"/>
  <circle cx="50" cy="40" r="10" fill="#1d4ed8"/>
  <rect x="5" y="60" width="20" height="12" fill="#1d4ed8"/>
</svg>"""


def test_session_endpoints_editing_flow(client):
    sess = _make_session(BASE_SVG)
    sid = sess.id
    r = client.get(f"/api/sessions/{sid}")
    assert r.status_code == 200
    snap = r.json()
    assert len(snap["regions"]) == 4
    assert snap["width"] == 100 and snap["height"] == 80
    colors = {e["color"] for e in snap["palette"]}
    assert "#d23232" in colors

    # selection + style + recolor
    r = client.post(f"/api/sessions/{sid}/palette/select", json={"color": "#1d4ed8"})
    assert r.status_code == 200
    ids = r.json()["result"]["region_ids"]
    assert len(ids) == 2
    r = client.post(f"/api/sessions/{sid}/regions/recolor", json={"region_ids": ids, "color": "#16a34a"})
    assert r.status_code == 200
    assert {e["color"] for e in r.json()["state"]["palette"]} >= {"#16a34a"}

    r = client.post(f"/api/sessions/{sid}/regions/style", json={"region_ids": [ids[0]], "fill": "#000000", "fill_opacity": 0.5})
    assert r.status_code == 200
    reg = [x for x in r.json()["state"]["regions"] if x["id"] == ids[0]][0]
    assert reg["fill"] == "#000000" and reg["fill_opacity"] == 0.5

    # corners analyze and single edit
    r = client.get(f"/api/sessions/{sid}/corners")
    assert r.status_code == 200
    assert r.json()["summary"]["total"] >= 4
    corner = r.json()["corners"][0]
    r = client.post(f"/api/sessions/{sid}/corners/style", json={"action": "round", "radius": 4})
    assert r.status_code == 200
    assert r.json()["result"]["changed_corners"] >= 1

    # transform + primitive fit + symmetry + simplify
    r = client.post(f"/api/sessions/{sid}/regions/transform", json={"region_ids": [ids[0]], "translate": [5, 0]})
    assert r.status_code == 200
    r = client.post(f"/api/sessions/{sid}/regions/primitives", json={})
    assert r.status_code == 200
    assert r.json()["result"]["changed"] >= 1
    r = client.post(f"/api/sessions/{sid}/regions/simplify", json={"tolerance": 0.5})
    assert r.status_code == 200
    r = client.post(f"/api/sessions/{sid}/regions/symmetrize", json={"axis": "vertical", "mode": "union"})
    assert r.status_code == 200

    # palette merge/reduce/add/remove
    r = client.post(f"/api/sessions/{sid}/palette/similar", json={"threshold": 10})
    assert r.status_code == 200
    r = client.post(f"/api/sessions/{sid}/palette/add", json={"color": "#abcdef"})
    assert r.status_code == 200
    r = client.post(f"/api/sessions/{sid}/palette/remove", json={"color": "#abcdef"})
    assert r.status_code == 200
    r = client.post(f"/api/sessions/{sid}/palette/reduce", json={"max_colors": 2, "threshold": 100})
    assert r.status_code == 200
    assert r.json()["result"]["palette_size"] <= 2

    # undo / redo
    r = client.post(f"/api/sessions/{sid}/undo")
    assert r.status_code == 200 and r.json()["result"]["undone"] is True
    r = client.post(f"/api/sessions/{sid}/redo")
    assert r.status_code == 200 and r.json()["result"]["redone"] is True

    # svg export
    r = client.get(f"/api/sessions/{sid}/svg")
    assert r.status_code == 200
    assert r.text.startswith("<svg") and "</svg>" in r.text


def test_background_and_topology_endpoints(client):
    sess = _make_session(BASE_SVG)
    sid = sess.id
    r = client.get(f"/api/sessions/{sid}/background")
    assert r.status_code == 200 and r.json()["available"] is True
    r = client.post(f"/api/sessions/{sid}/background/analyze", json={"tolerance": 25})
    assert r.status_code == 200
    bg = r.json()["background"]
    assert bg["analyzed"] is True
    assert 0.1 < bg["foreground_ratio"] < 0.8
    r = client.get(f"/api/sessions/{sid}/background/mask.png")
    assert r.status_code == 200 and r.content.startswith(b"\x89PNG")
    r = client.get(f"/api/sessions/{sid}/background/cutout.png")
    assert r.status_code == 200 and r.content.startswith(b"\x89PNG")
    # brush restore, reset, reanalyze, apply
    r = client.post(f"/api/sessions/{sid}/background/brush", json={"strokes": [{"value": True, "radius": 5, "points": [{"x": 0.5, "y": 0.5}]}]})
    assert r.status_code == 200
    r = client.post(f"/api/sessions/{sid}/background/reset")
    assert r.status_code == 200 and r.json()["background"]["analyzed"] is False
    r = client.post(f"/api/sessions/{sid}/background/analyze", json={"tolerance": 25})
    assert r.status_code == 200
    r = client.post(f"/api/sessions/{sid}/background/apply", json={"simplify_tol": 0.8})
    assert r.status_code == 200
    assert r.json()["result"]["total_after"] >= 1
    assert len(r.json()["state"]["regions"]) >= 1

    r = client.get(f"/api/sessions/{sid}/topology")
    assert r.status_code == 200
    assert "neighbors" in r.json()
    r = client.post(f"/api/sessions/{sid}/topology/shared-boundary", json={"a": "r0", "b": "r1"})
    assert r.status_code == 200 and "length" in r.json()
    r = client.post(f"/api/sessions/{sid}/topology/neighbors", json={"region_id": "r0"})
    assert r.status_code == 200 and "neighbors" in r.json()["result"]


def test_repetitions_sync_and_merge_delete(client):
    svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 120">
      <rect x="10" y="10" width="40" height="30" fill="#ff0000"/>
      <rect x="80" y="10" width="40" height="30" fill="#00ff00"/>
      <rect x="140" y="70" width="40" height="30" fill="#0000ff"/>
    </svg>"""
    sess = _make_session(svg)
    sid = sess.id
    r = client.get(f"/api/sessions/{sid}/repetitions")
    assert r.status_code == 200
    groups = r.json()["result"]["groups"]
    assert groups and len(groups[0]["members"]) == 3
    source = groups[0]["members"][0]
    targets = groups[0]["members"][1:]
    r = client.post(f"/api/sessions/{sid}/repetitions/sync", json={"source_id": source, "target_ids": targets})
    assert r.status_code == 200 and r.json()["result"]["changed"] == 2
    # touch selected region so merge can use geometry
    r = client.post(f"/api/sessions/{sid}/regions/merge", json={"region_ids": [source, targets[0]]})
    assert r.status_code == 200
    remaining = len(r.json()["state"]["regions"])
    assert remaining == 2
    r = client.post(f"/api/sessions/{sid}/regions/delete", json={"region_ids": [targets[1]]})
    assert r.status_code == 200 and len(r.json()["state"]["regions"]) == 1

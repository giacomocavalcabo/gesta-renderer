"""Tests for the clickable-canvas backend (ADR 0016): /api/render-svg + /api/apply-ops.

Both are deterministic (no AI). render-svg carries per-layer <g id>; apply-ops
applies typed operations a canvas gesture constructs (it knows the layer id).
"""

from __future__ import annotations

import os
import sys
import textwrap
from pathlib import Path

import pytest
import yaml

os.environ.setdefault("MPLBACKEND", "Agg")

pytest.importorskip("fastapi")
pytest.importorskip("google.genai")
from fastapi.testclient import TestClient  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "studio"))
from backend.main import app  # noqa: E402

client = TestClient(app)

DOC = textwrap.dedent("""\
    gesta_version: "1.0"
    format_type: map
    id: test-canvas
    class: gesta-core/continental-narrative@1.0
    metadata:
      title: "T"
      authors: ["x"]
      publication_date: "2024-01-01"
      language: "it"
      temporal_reference: {type: instant, value: "2024-01-01"}
    map_region:
      basemap:
        projection: {type: mercator, centered_on: [26.0, 52.0]}
        extent: {bbox: [14.0, 44.0, 38.0, 60.0]}
      layers:
        - id: z1
          type: zone
          subtype: influence-sphere
          label: "Flank"
          members:
            - entity_ref: "entity:POL"
            - entity_ref: "entity:LTU"
""")


def test_render_svg_has_layer_gid_and_metadata():
    r = client.post("/api/render-svg", json={"yaml_text": DOC})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["error_message"] is None
    assert "<svg" in body["svg"][:600]
    assert 'id="z1"' in body["svg"]            # the AST layer id is in the SVG
    # layer index drives the canvas menu (remove member, etc.)
    z1 = next(L for L in body["layers"] if L["id"] == "z1")
    assert z1["type"] == "zone"
    assert z1["members"] == ["entity:POL", "entity:LTU"]


def test_apply_ops_delete_layer_deterministic():
    r = client.post("/api/apply-ops", json={
        "yaml_text": DOC,
        "ops": [{"op": "delete_layer", "layer_id": "z1"}],
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["error_message"] is None
    assert len(body["ops_applied"]) == 1
    assert "<svg" in body["svg"][:600]              # /api/apply-ops returns SVG, not PNG
    out = yaml.safe_load(body["yaml_text"])
    assert "z1" not in [L["id"] for L in out["map_region"]["layers"]]


def test_apply_ops_remove_member_deterministic():
    r = client.post("/api/apply-ops", json={
        "yaml_text": DOC,
        "ops": [{"op": "remove_member", "layer_id": "z1", "entity_ref": "entity:LTU"}],
    })
    body = r.json()
    assert len(body["ops_applied"]) == 1
    out = yaml.safe_load(body["yaml_text"])
    refs = [m["entity_ref"] for m in out["map_region"]["layers"][0]["members"]]
    assert refs == ["entity:POL"]


def test_apply_ops_bad_op_reported_not_crash():
    r = client.post("/api/apply-ops", json={
        "yaml_text": DOC,
        "ops": [{"op": "delete_layer", "layer_id": "ghost"}],
    })
    assert r.status_code == 200
    body = r.json()
    assert len(body["ops_rejected"]) == 1 and "not found" in body["ops_rejected"][0]["reason"]

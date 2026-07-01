"""Tests for /api/edit — the typed-operation edit loop (ADR 0015).

The headline gate: a MANUAL edit in the document survives an AI turn, because the
AI emits typed operations applied to the persistent doc instead of regenerating
it. AI is mocked (no network).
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
from unittest.mock import MagicMock, patch  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "studio"))

from backend.gemini_client import GeminiResponse  # noqa: E402
from backend.main import app  # noqa: E402

client = TestClient(app)

# A valid map with a zone of 4 members AND a hand-set style (the "manual edit").
MANUAL_FILL = 0.9
DOC = textwrap.dedent(f"""\
    gesta_version: "1.0"
    format_type: map
    id: test-edit
    class: gesta-core/continental-narrative@1.0
    metadata:
      title: "NATO Eastern Flank"
      authors: ["Gesta Studio"]
      publication_date: "2024-01-01"
      language: "it"
      temporal_reference:
        type: instant
        value: "2024-01-01"
    map_region:
      basemap:
        projection:
          type: mercator
          centered_on: [26.0, 52.0]
        extent:
          bbox: [14.0, 44.0, 38.0, 60.0]
      layers:
        - id: z1
          type: zone
          subtype: influence-sphere
          label: "NATO Eastern Flank"
          members:
            - entity_ref: "entity:POL"
            - entity_ref: "entity:EST"
            - entity_ref: "entity:LVA"
            - entity_ref: "entity:LTU"
          style:
            fill_opacity: {MANUAL_FILL}
""")


def _mock_client(text: str) -> MagicMock:
    # Gemini-contract client: ONLY `generate` (no `generate_ops`). A bare MagicMock
    # would auto-vivify `generate_ops`, making /api/edit take the Claude tool-calling
    # branch instead of the Gemini text-extraction path this mock actually feeds.
    m = MagicMock(spec=["generate"])
    m.generate.return_value = GeminiResponse(text=text, model_used="mock", tokens_input=10, tokens_output=20)
    return m


def _zone(doc):
    return next(L for L in doc["map_region"]["layers"] if L["id"] == "z1")


def test_manual_edit_survives_ai_turn():
    """THE gate: AI removes EST via a typed op; the hand-set fill_opacity stays."""
    ops_json = '[{"op": "remove_member", "layer_id": "z1", "entity_ref": "entity:EST"}]'
    with patch("backend.main.get_client_from_env", return_value=_mock_client(ops_json)):
        resp = client.post("/api/edit", json={"yaml_text": DOC, "message": "togli l'Estonia dalla zona"})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["error_message"] is None
    assert len(data["ops_applied"]) == 1 and len(data["ops_rejected"]) == 0
    assert data["png_base64"]

    out = yaml.safe_load(data["yaml_text"])
    zone = _zone(out)
    refs = [m["entity_ref"] for m in zone["members"]]
    assert "entity:EST" not in refs                     # AI op applied
    assert refs == ["entity:POL", "entity:LVA", "entity:LTU"]
    assert zone["style"]["fill_opacity"] == MANUAL_FILL  # ← manual edit SURVIVED


def test_rejected_op_reported_not_crash():
    """AI targets a non-existent member → op rejected, doc unchanged, no 500."""
    ops_json = '[{"op": "remove_member", "layer_id": "z1", "entity_ref": "entity:FRA"}]'
    with patch("backend.main.get_client_from_env", return_value=_mock_client(ops_json)):
        resp = client.post("/api/edit", json={"yaml_text": DOC, "message": "togli la Francia"})
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["ops_rejected"]) == 1
    assert "not a member" in data["ops_rejected"][0]["reason"]
    # document unchanged (still 4 members) but still renders
    assert len(_zone(yaml.safe_load(data["yaml_text"]))["members"]) == 4


def test_unparseable_ai_output_is_error_not_crash():
    with patch("backend.main.get_client_from_env", return_value=_mock_client("non ci sono operazioni qui")):
        resp = client.post("/api/edit", json={"yaml_text": DOC, "message": "fai qualcosa"})
    assert resp.status_code == 200
    assert resp.json()["error_message"]


def test_ops_extracted_from_fenced_output():
    """Tolerant extraction: ops inside a ```json fence with prose around it."""
    fenced = 'Ecco le operazioni:\n```json\n[{"op":"remove_member","layer_id":"z1","entity_ref":"entity:LVA"}]\n```\n'
    with patch("backend.main.get_client_from_env", return_value=_mock_client(fenced)):
        resp = client.post("/api/edit", json={"yaml_text": DOC, "message": "togli la Lettonia"})
    data = resp.json()
    assert len(data["ops_applied"]) == 1
    assert "entity:LVA" not in [m["entity_ref"] for m in _zone(yaml.safe_load(data["yaml_text"]))["members"]]

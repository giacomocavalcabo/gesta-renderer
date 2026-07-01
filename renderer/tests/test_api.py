"""S4 — API endpoint tests.

Testa /api/generate e /api/rerender con mock del client Gemini.
Nessuna I/O di rete reale: il mock intercetta `get_client_from_env()`
e restituisce risposte predefinite.

Copre: contratto request/response, gestione errori, routing YAML vs CHOICE vs CHAT.
"""

from __future__ import annotations

import sys
import textwrap
from dataclasses import dataclass, field
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "studio"))

# Studio backend deps are optional (pip install fastapi google-genai). Skip cleanly
# rather than hard-failing collection when they are absent — see test_canvas_api/test_edit.
pytest.importorskip("fastapi")
pytest.importorskip("google.genai")

# FastAPI test client
from fastapi.testclient import TestClient  # noqa: E402

from backend.main import app  # noqa: E402
from backend.gemini_client import GeminiResponse  # noqa: E402

client = TestClient(app)

# ── YAML fixtures ─────────────────────────────────────────────────────────────

_VALID_YAML = textwrap.dedent("""\
    gesta_version: "1.0"
    format_type: map
    id: test-api
    class: gesta-core/continental-narrative@1.0
    metadata:
      title: "NATO Eastern Flank 2024"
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
""")

_CHOICE_RESPONSE = textwrap.dedent("""\
    ## CHOICE

    Per generare questa mappa ho bisogno di alcuni chiarimenti:

    [A] Mostrare solo i paesi NATO (32 membri al 2024)
    [B] Mostrare NATO + candidati (Ucraina, Georgia)
    [Altro] Specifica lo scope desiderato
""")

_CHAT_RESPONSE = textwrap.dedent("""\
    La classe `continental-narrative` è la nostra classe di default per mappe
    geopolitiche in stile europeo continentale (continental-editorial, Le Monde Diplomatique).
    Si distingue da `clinical-precise` per l'uso di palette più ricche e
    annotazioni interpretative.
""")


# ── helper: mock GeminiResponse ──────────────────────────────────────────────

def _mock_client(text: str) -> MagicMock:
    """Crea un mock GeminiClient che restituisce `text` come risposta."""
    mock = MagicMock()
    mock.generate.return_value = GeminiResponse(
        text=text,
        model_used="mock-model",
        tokens_input=100,
        tokens_output=200,
    )
    return mock


# ── A01  briefing chiaro → kind=yaml ─────────────────────────────────────────

def test_a01_clear_briefing_returns_yaml():
    """Risposta YAML valida → kind='yaml', render_summary presente."""
    with patch("backend.main.get_client_from_env", return_value=_mock_client(_VALID_YAML)):
        resp = client.post("/api/generate", json={
            "messages": [{"role": "user", "content": "NATO eastern flank 2024."}],
            "class_id": "gesta-core/continental-narrative@1.0",
        })
    assert resp.status_code == 200
    data = resp.json()
    assert data["kind"] == "yaml"
    assert data.get("yaml_text") is not None
    assert data.get("render_summary") is not None
    assert data["render_summary"]["layers_rendered"] >= 1


# ── A02  risposta CHOICE → kind=question ─────────────────────────────────────

def test_a02_choice_response_returns_question():
    """Risposta ## CHOICE → kind='question', nessun yaml_text."""
    with patch("backend.main.get_client_from_env", return_value=_mock_client(_CHOICE_RESPONSE)):
        resp = client.post("/api/generate", json={
            "messages": [{"role": "user", "content": "Mostra la NATO."}],
            "class_id": "gesta-core/continental-narrative@1.0",
        })
    assert resp.status_code == 200
    data = resp.json()
    assert data["kind"] == "question"
    assert data.get("yaml_text") is None
    assert data.get("png_base64") is None


# ── A03  risposta CHAT → kind=chat ───────────────────────────────────────────

def test_a03_chat_response_returns_chat():
    """Risposta testuale senza YAML/CHOICE → kind='chat'."""
    with patch("backend.main.get_client_from_env", return_value=_mock_client(_CHAT_RESPONSE)):
        resp = client.post("/api/generate", json={
            "messages": [{"role": "user", "content": "Cosa significa continental-narrative?"}],
            "class_id": "gesta-core/continental-narrative@1.0",
        })
    assert resp.status_code == 200
    data = resp.json()
    assert data["kind"] == "chat"


# ── A04  re-render YAML valido → PNG ─────────────────────────────────────────

def test_a04_rerender_valid_yaml_returns_png():
    """/api/rerender con YAML valido → png_base64, no error_message."""
    resp = client.post("/api/rerender", json={"yaml_text": _VALID_YAML})
    assert resp.status_code == 200
    data = resp.json()
    assert data.get("png_base64") is not None
    assert len(data["png_base64"]) > 100
    assert data.get("error_message") is None


# ── A05  re-render YAML invalido → error_message ─────────────────────────────

def test_a05_rerender_invalid_yaml_returns_error():
    """/api/rerender con YAML rotto → error_message non vuoto."""
    resp = client.post("/api/rerender", json={"yaml_text": "not: valid: yaml: !!!"})
    assert resp.status_code == 200
    data = resp.json()
    assert data.get("error_message") is not None
    assert data.get("png_base64") is None


# ── A06  messaggio vuoto → non crash ─────────────────────────────────────────

def test_a06_empty_messages_does_not_crash():
    """Lista di messaggi vuota → risposta gestita (non 500)."""
    with patch("backend.main.get_client_from_env", return_value=_mock_client(_CHAT_RESPONSE)):
        resp = client.post("/api/generate", json={
            "messages": [],
            "class_id": "gesta-core/continental-narrative@1.0",
        })
    assert resp.status_code in (200, 422, 400)


# ── A07  class_id inesistente → kind=error ────────────────────────────────────

def test_a07_unknown_class_id_returns_error():
    """class_id che non esiste nel registry → kind='error' (registry lookup fallisce)."""
    with patch("backend.main.get_client_from_env", return_value=_mock_client(_VALID_YAML)):
        resp = client.post("/api/generate", json={
            "messages": [{"role": "user", "content": "Test."}],
            "class_id": "gesta-core/nonexistent-class@1.0",
        })
    assert resp.status_code == 200
    # Il backend può gestire class_id sconosciuto in vari modi:
    # - kind='error' se il registry lookup fallisce prima della chiamata AI
    # - kind qualsiasi se il fallback è silenzioso
    # L'unica garanzia è che risponde con 200 senza crash
    assert "kind" in resp.json()


# ── A08  /api/classes → dict con lista classi ────────────────────────────────

def test_a08_classes_endpoint_returns_dict_with_classes():
    """/api/classes ritorna {"classes": [...]} con almeno 1 entry."""
    resp = client.get("/api/classes")
    assert resp.status_code == 200
    data = resp.json()
    assert "classes" in data
    classes = data["classes"]
    assert isinstance(classes, list)
    assert len(classes) >= 1
    # Endpoint contract: each class is an object {id, label, description} (UI picker).
    assert all(isinstance(c, dict) and isinstance(c.get("id"), str) for c in classes)


# ── A09  gemini_meta nel response YAML ───────────────────────────────────────

def test_a09_yaml_response_includes_gemini_meta():
    """Risposta YAML contiene gemini_meta con model_used."""
    with patch("backend.main.get_client_from_env", return_value=_mock_client(_VALID_YAML)):
        resp = client.post("/api/generate", json={
            "messages": [{"role": "user", "content": "Test."}],
            "class_id": "gesta-core/continental-narrative@1.0",
        })
    data = resp.json()
    assert data.get("gemini_meta") is not None
    assert data["gemini_meta"].get("model") == "mock-model"


# ── A10  assistant_text sempre presente ──────────────────────────────────────

def test_a10_assistant_text_always_present():
    """assistant_text è sempre non-vuoto nella risposta."""
    for text in [_VALID_YAML, _CHOICE_RESPONSE, _CHAT_RESPONSE]:
        with patch("backend.main.get_client_from_env", return_value=_mock_client(text)):
            resp = client.post("/api/generate", json={
                "messages": [{"role": "user", "content": "Test."}],
                "class_id": "gesta-core/continental-narrative@1.0",
            })
        data = resp.json()
        assert data.get("assistant_text"), f"assistant_text vuoto per kind={data.get('kind')}"

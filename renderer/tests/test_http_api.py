"""Tests for the headless HTTP API (ADR 0014, Step 1).

Gate G1.x: /render returns a real image, /validate reports bad DSL as data
(never 500), /healthz works. Uses FastAPI TestClient — no network, no server.
"""

from __future__ import annotations

import base64
import os
from pathlib import Path

import pytest

os.environ.setdefault("MPLBACKEND", "Agg")

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from gesta_renderer.http_api import app  # noqa: E402
from gesta_renderer.loader import load_yaml  # noqa: E402

client = TestClient(app)

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
EXAMPLE_DOC = load_yaml(EXAMPLES / "russian-sphere-2022.gesta.yaml")


def test_healthz():
    r = client.get("/healthz")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["renderer_version"]


def test_render_png():
    r = client.post("/render", json={"doc": EXAMPLE_DOC, "format": "png"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["mime"] == "image/png"
    raw = base64.b64decode(body["image_base64"])
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"  # PNG magic
    assert body["summary"]["layers_rendered"] >= 1


def test_render_svg():
    r = client.post("/render", json={"doc": EXAMPLE_DOC, "format": "svg"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["mime"] == "image/svg+xml"
    svg = base64.b64decode(body["image_base64"]).decode("utf-8", "ignore")
    assert "<svg" in svg[:600]


def test_render_invalid_doc_returns_422_not_500():
    r = client.post("/render", json={"doc": {"format_type": "map"}})
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert "stage" in detail and "messages" in detail


def test_validate_good_doc():
    r = client.post("/validate", json={"doc": EXAMPLE_DOC})
    assert r.status_code == 200
    assert r.json()["valid"] is True


def test_validate_bad_doc_is_data_not_error():
    r = client.post("/validate", json={"doc": {"format_type": "map"}})
    assert r.status_code == 200  # never 500 on bad DSL
    body = r.json()
    assert body["valid"] is False
    assert len(body["errors"]) >= 1

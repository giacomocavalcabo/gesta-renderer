"""C2 — /api/extract endpoint: prose → editable DSL draft (Studio wiring)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("MPLBACKEND", "Agg")

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("google.genai")
from fastapi.testclient import TestClient  # noqa: E402
from unittest.mock import patch  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "studio"))
from backend.main import app  # noqa: E402

client = TestClient(app)


def test_extract_falls_back_to_heuristic_and_returns_draft():
    """With the AI client unavailable, /api/extract still returns a valid DSL draft
    via the offline heuristic (the endpoint must never hard-depend on Gemini)."""
    prose = "Una rotta collega Tartus a Sebastopoli. Tehran sostiene Damasco."
    with patch("backend.main.get_client_from_env", side_effect=RuntimeError("no AI")):
        r = client.post("/api/extract", json={"prose": prose})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["extractor"] == "heuristic"
    assert data["n_nodes"] >= 3                      # markers + the Tehran→Damasco line
    assert data["yaml_text"] and "format_type: map" in data["yaml_text"]
    # the draft is the editable starting point — places are named, not coordinates
    assert "entity:geo:name:" in data["yaml_text"]


def test_source_upload_then_extract_from_source_id():
    """A source is uploaded (primary data), then a draft is extracted from it by id."""
    up = client.post("/api/sources", json={
        "project_id": "p-test", "text": "Mosca attacca Kiev. Una base a Tartus.", "title": "scenario"})
    assert up.status_code == 200, up.text
    meta = up.json()
    assert meta["hash"].startswith("sha256:") and meta["char_count"] > 0
    src_id = meta["id"]
    # listing returns metadata without content
    lst = client.get("/api/sources", params={"project_id": "p-test"}).json()
    assert any(s["id"] == src_id for s in lst) and "content" not in lst[0]
    # extract from the stored source (heuristic fallback, no AI)
    with patch("backend.main.get_client_from_env", side_effect=RuntimeError("no AI")):
        r = client.post("/api/extract", json={"source_id": src_id})
    data = r.json()
    assert data["extractor"] == "heuristic" and data["n_nodes"] >= 2
    # provenance carries the source hash
    assert meta["hash"] in data["yaml_text"]


def test_extract_uses_llm_when_available():
    """When the AI returns JSON nodes, the endpoint uses them (extractor='llm')."""
    fake = type("R", (), {"text": '[{"kind":"marker","place":"Kiev","confidence":0.9,"span":"x"}]'})()
    fake_client = type("C", (), {"generate": lambda self, s, m: fake})()
    with patch("backend.main.get_client_from_env", return_value=fake_client):
        r = client.post("/api/extract", json={"prose": "Kiev.", "historical": False})
    data = r.json()
    assert data["extractor"] == "llm"
    assert data["n_nodes"] == 1


def _minimal_pdf(text: str) -> bytes:
    """A hand-built one-page PDF with a Tj text operator (pypdf can extract it)."""
    content = f"BT /F1 14 Tf 40 760 Td ({text}) Tj ET".encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    pdf, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, start=1):
        offsets.append(len(pdf))
        pdf += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(pdf)
    pdf += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        pdf += b"%010d 00000 n \n" % off
    pdf += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objs) + 1, xref)
    return pdf


def test_parse_file_extracts_text_from_pdf():
    """A PDF upload is parsed server-side into plain text (pypdf), ready for /api/extract."""
    body = "Mosca sostiene Damasco. Una base navale a Tartus."
    r = client.post(
        "/api/extract/parse-file",
        files={"file": ("fonte.pdf", _minimal_pdf(body), "application/pdf")},
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["error_message"] is None
    assert "Damasco" in data["text"] and "Tartus" in data["text"]
    assert data["char_count"] > 0 and data["truncated"] is False


def test_parse_file_reports_image_only_pdf():
    """A PDF with no extractable text (scanned/image) yields a clear error, not a crash."""
    no_text = (
        b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] >>\nendobj\n"
    )
    # well-formed but text-free → either "nessun testo" or a parse error, never 500
    r = client.post(
        "/api/extract/parse-file",
        files={"file": ("scan.pdf", no_text, "application/pdf")},
    )
    assert r.status_code == 200, r.text
    assert r.json()["error_message"]


def test_parse_file_decodes_plain_text():
    """A .txt upload is decoded as-is (no server parsing needed)."""
    r = client.post(
        "/api/extract/parse-file",
        files={"file": ("fonte.txt", "Tehran sostiene Damasco.".encode("utf-8"), "text/plain")},
    )
    data = r.json()
    assert data["error_message"] is None
    assert data["text"] == "Tehran sostiene Damasco."


def test_geocode_materializes_geo_name_refs_and_renders():
    """The /api/geocode snapshot resolves entity:geo:name: refs into coordinates and
    re-renders. Only the network call is stubbed — the real materialization, ruamel
    round-trip serialization and render run, so this guards the full Studio wiring."""
    # 1. a valid draft with online geo:name markers (heuristic, no AI)
    with patch("backend.main.get_client_from_env", side_effect=RuntimeError("no AI")):
        ex = client.post("/api/extract", json={"prose": "Mosca sostiene Damasco. Una base a Tartus."})
    draft = ex.json()["yaml_text"]
    assert "entity:geo:name:" in draft

    # 2. geocode with Nominatim's HTTP layer stubbed (no network)
    canned = [{"lon": "37.6", "lat": "55.7", "display_name": "Stub", "importance": 0.6}]
    with patch("gesta_renderer.geocoding_providers._http_get_json", return_value=canned):
        r = client.post("/api/geocode", json={"yaml_text": draft})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["error_message"] is None
    assert data["n_resolved"] >= 1 and data["n_resolved"] == data["n_total"]
    # coordinates materialized into the DSL; no online ref left → renderer stays offline-pure
    assert "coordinates" in data["yaml_text"]
    assert "entity:geo:name:" not in data["yaml_text"]
    assert data["png_base64"]


def test_source_file_upload_keeps_text_and_original_binary():
    """Uploading a PDF source stores the extracted text (cited, hashed) AND the
    original binary (re-downloadable) — ADR 0019 'testo + PDF originale'."""
    pdf = _minimal_pdf("Mosca sostiene Damasco. Una base a Tartus.")
    up = client.post(
        "/api/sources/upload",
        files={"file": ("brief.pdf", pdf, "application/pdf")},
        data={"project_id": "p-up", "title": "Brief"},
    )
    assert up.status_code == 200, up.text
    meta = up.json()
    sid = meta["id"]
    assert meta["orig_filename"] == "brief.pdf" and meta["orig_size"] > 0
    assert meta["char_count"] > 0 and meta["hash"].startswith("sha256:")

    # listing exposes the original's metadata but never the text content
    row = next(s for s in client.get("/api/sources", params={"project_id": "p-up"}).json() if s["id"] == sid)
    assert row["orig_filename"] == "brief.pdf" and "content" not in row

    # the original binary comes back byte-for-byte
    dl = client.get(f"/api/sources/{sid}/file")
    assert dl.status_code == 200 and dl.content[:5] == b"%PDF-"

    assert client.delete(f"/api/sources/{sid}").json()["deleted"] is True


def test_source_upload_returns_text_and_extract_records_lineage():
    """Unified flow: the upload returns the extracted text (so the modal can preview
    it) AND extracting from that source stamps document lineage (metadata.sources)."""
    import yaml as _yaml

    pdf = _minimal_pdf("Mosca sostiene Damasco. Una base a Tartus.")
    up = client.post(
        "/api/sources/upload",
        files={"file": ("brief.pdf", pdf, "application/pdf")},
        data={"project_id": "p-lin"},
    )
    meta = up.json()
    assert meta["text"] and "Damasco" in meta["text"]      # upload returns text (modal preview)

    with patch("backend.main.get_client_from_env", side_effect=RuntimeError("no AI")):
        r = client.post("/api/extract", json={"source_id": meta["id"]})
    doc = _yaml.safe_load(r.json()["yaml_text"])
    assert doc["metadata"]["sources"][0]["name"] == "brief.pdf"  # lineage 'da brief.pdf'


def test_geocode_reports_when_nothing_to_resolve():
    """A doc with no geo:name refs yields a clear message, not a crash."""
    canned = []  # provider finds nothing
    minimal = (
        "format_type: map\n"
        "class: gesta-core/continental-narrative@1.0\n"
        "metadata:\n  title: vuota\n  temporal_reference: '2026-01-01'\n"
        "map_region:\n  layers: []\n"
    )
    with patch("gesta_renderer.geocoding_providers._http_get_json", return_value=canned):
        r = client.post("/api/geocode", json={"yaml_text": minimal})
    assert r.status_code == 200, r.text
    assert r.json()["n_resolved"] == 0
    assert r.json()["error_message"]

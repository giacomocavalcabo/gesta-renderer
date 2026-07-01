"""Gaps #5 (projection fallback surfaced) + #7 (how_to covers core features)."""
from __future__ import annotations

import os

os.environ.setdefault("MPLBACKEND", "Agg")

import tempfile
from pathlib import Path

import yaml

from gesta_renderer.capabilities import how_to
from gesta_renderer._render_projection import projection_fallback_note
from gesta_renderer.pipeline import render_map


# --- #5: projection fallback is no longer silent ----------------------------

def test_projection_note_for_approximated_and_unknown():
    assert "Robinson" in (projection_fallback_note("winkel-tripel") or "")
    assert "Azimuthal" in (projection_fallback_note("local-tangent-plane") or "")
    assert projection_fallback_note("robinson") is None
    assert "non supportata" in (projection_fallback_note("banana") or "")


def test_render_surfaces_projection_fallback_warning(tmp_path):
    doc = {
        "gesta_version": "1.0", "format_type": "map", "id": "proj-note-test",
        "class": "gesta-core/continental-narrative@1.0",
        "metadata": {"title": "T", "authors": ["t"], "language": "it",
                     "publication_date": "2026-06-17",
                     "temporal_reference": {"type": "instant", "value": "2024-01-01"}},
        "map_region": {
            "basemap": {"extent": {"bbox": [6, 36, 19, 47]},
                        "projection": {"type": "winkel-tripel", "centered_on": [12, 41]}},
            "layers": [{"id": "zone1", "type": "zone", "subtype": "influence-sphere",
                        "label": "X", "members": [{"entity_ref": "entity:ITA"}]}],
        },
    }
    p = tmp_path / "m.gesta.yaml"
    p.write_text(yaml.safe_dump(doc), encoding="utf-8")
    res = render_map(p, input_mode="ai")
    assert any("PROIEZIONE" in w and "winkel-tripel" in w for w in res.summary["warnings"])


# --- #7: how_to covers the core feature surface, not just historical/byo ----

def test_how_to_covers_core_features():
    feats = set(how_to()["features"])
    for f in ("historical", "byo", "zone", "control", "choropleth",
              "disambiguation", "projection", "export"):
        assert f in feats, f"how_to missing core feature {f!r}"


def test_how_to_projection_lists_supported_and_approximated():
    g = how_to("projection")
    assert "robinson" in g["supported"]
    assert "winkel-tripel" in g["approximated"]


def test_how_to_export_lists_pdf():
    assert "pdf" in how_to("export")["formats"]

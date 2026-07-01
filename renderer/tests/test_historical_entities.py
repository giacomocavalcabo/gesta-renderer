"""E2 — historical polities via `entity:historical:<id>`.

The geometries (Roman Empire, Ottoman 1914, etc.) ship in
`registry/substrates/historical/` and resolve via HistoricalSubstrate, but the AI
sanitizer's member entity-ref allowlist dropped `entity:historical:*` (only osm /
disputed-territories were allowed) → historical zones silently vanished (c43/c46).
"""
from __future__ import annotations

import os

os.environ.setdefault("MPLBACKEND", "Agg")

from gesta_renderer.ai_input import _sanitize_ai_output
from gesta_renderer.pipeline import render_map


def _doc_with_member(ref: str) -> dict:
    return {
        "gesta_version": "1.0",
        "format_type": "map",
        "id": "hist-test",
        "class": "gesta-core/continental-narrative@1.0",
        "metadata": {
            "title": "T", "authors": ["t"], "language": "it",
            "publication_date": "2026-06-15",
            "temporal_reference": {"type": "instant", "value": "0117-01-01"},
        },
        "map_region": {
            "basemap": {
                "extent": {"bbox": [-12, 22, 50, 58]},
                "projection": {"type": "robinson", "centered_on": [20, 40]},
            },
            "layers": [{
                "id": "rome", "type": "zone", "subtype": "influence-sphere",
                "label": "Roma", "members": [{"entity_ref": ref}],
            }],
        },
    }


def test_sanitizer_keeps_historical_member():
    doc = _doc_with_member("entity:historical:awmc-roman-empire-ce-117-extent")
    _sanitize_ai_output(doc)
    members = doc["map_region"]["layers"][0].get("members")
    assert members and members[0]["entity_ref"].startswith("entity:historical:")


def test_historical_zone_renders_end_to_end(tmp_path):
    import yaml
    doc = _doc_with_member("entity:historical:awmc-roman-empire-ce-117-extent")
    p = tmp_path / "h.gesta.yaml"
    p.write_text(yaml.safe_dump(doc), encoding="utf-8")
    res = render_map(p, input_mode="ai")
    assert res.result.layers_rendered == 1
    assert not any(t == "zone" for (_id, t, _why) in res.result.layers_skipped)

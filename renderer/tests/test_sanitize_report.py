"""Tests for non-silent AI-sanitizer reporting (Blocker 3).

The sanitizer drops malformed layers/members; previously that loss only hit the
logs. Now render_map(input_mode="ai") surfaces it in summary["sanitize_actions"]
and as a warning, and RenderMapError no longer truncates silently.
"""

from __future__ import annotations

import os

os.environ.setdefault("MPLBACKEND", "Agg")

from gesta_renderer.pipeline import (
    RenderMapError,
    _layer_signatures,
    _sanitize_actions,
)


def test_sanitize_actions_detects_removed_layer():
    before = [
        {"id": "z1", "type": "zone", "members": 2, "operands": 0, "waypoints": 0},
        {"id": "z2", "type": "zone", "members": 1, "operands": 0, "waypoints": 0},
    ]
    after = [before[0]]
    actions = _sanitize_actions(before, after)
    assert {"action": "removed_layer", "layer_id": "z2", "layer_type": "zone"} in actions


def test_sanitize_actions_detects_dropped_members():
    before = [{"id": "z1", "type": "zone", "members": 5, "operands": 0, "waypoints": 0}]
    after = [{"id": "z1", "type": "zone", "members": 2, "operands": 0, "waypoints": 0}]
    actions = _sanitize_actions(before, after)
    assert {"action": "dropped_members", "layer_id": "z1", "count": 3} in actions


def test_sanitize_actions_anonymous_layer_removal():
    before = [
        {"id": None, "type": "zone", "members": 0, "operands": 0, "waypoints": 0},
        {"id": None, "type": "zone", "members": 0, "operands": 0, "waypoints": 0},
    ]
    after = [before[0]]
    actions = _sanitize_actions(before, after)
    assert {"action": "removed_layer", "layer_id": None, "count": 1} in actions


def test_layer_signatures_counts():
    doc = {"map_region": {"layers": [
        {"id": "z1", "type": "zone", "members": [{"entity_ref": "entity:ITA"}]},
        {"id": "l1", "type": "line", "geometry": {"waypoints": [1, 2, 3]}},
    ]}}
    sigs = _layer_signatures(doc)
    assert sigs[0]["members"] == 1
    assert sigs[1]["waypoints"] == 3


def test_render_map_ai_reports_dropped_members():
    """End-to-end: AI doc with one bad member → reported, not silent."""
    from gesta_renderer.pipeline import render_map

    doc = {
        "gesta_version": "1.0",
        "format_type": "map",
        "id": "sanitize-report-test",
        "class": "gesta-core/bare@1.0",
        "metadata": {"title": "t", "authors": ["x"], "publication_date": "2026-06-10",
                     "language": "en", "temporal_reference": {"type": "instant", "value": "2024"}},
        "map_region": {
            "basemap": {"extent": {"bbox": [-12, 35, 30, 60]}, "projection": {"type": "mercator"},
                        "substrate": {"base": "natural-earth-110m"}},
            "layers": [
                {"id": "z1", "type": "zone", "subtype": "political-de-facto", "label": "X",
                 "members": [
                     {"entity_ref": "entity:FRA"},
                     {"entity_ref": "entity:Slovenia"},  # invalid form → sanitizer drops it
                 ]},
            ],
        },
    }
    rm = render_map(doc, input_mode="ai", scan=False)
    actions = rm.summary["sanitize_actions"]
    assert any(a["action"] == "dropped_members" and a["layer_id"] == "z1" for a in actions)
    assert any("Sanitizer AI" in w for w in rm.summary["warnings"])


def test_render_map_error_truncation_is_not_silent():
    err = RenderMapError("validate", [f"err {i}" for i in range(25)])
    msg = str(err)
    assert "altri 15" in msg
    assert "totale 25" in msg

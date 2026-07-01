"""Round-A coverage-test fixes: capability layers that the renderer cannot yet
draw must WARN loudly instead of vanishing silently, and DataLayer must accept a
`status` field instead of being dropped.

Regression for two findings of the 100-case stress test:
- `network` / `inset` / cartouche `scale-and-north` were skipped silently → a
  two-panel "X vs Y" map whose `inset` dropped still rendered one panel under a
  misleading title (c79/c80/c81/c87/c100).
- `DataLayer` had no `status` field, so `status: schematic` on a data-layer made
  the whole layer fail validation and get dropped (c66).
"""
from __future__ import annotations

import os

os.environ.setdefault("MPLBACKEND", "Agg")

from gesta_renderer.pipeline import render_map

_HEAD = (
    'gesta_version: "1.0"\nformat_type: map\nid: cap-test\n'
    "class: gesta-core/continental-narrative@1.0\n"
    'metadata:\n  title: "T"\n  authors: ["t"]\n  language: "it"\n'
    '  publication_date: "2026-06-15"\n'
    '  temporal_reference: {type: instant, value: "2024-01-01"}\n'
    "map_region:\n  basemap:\n    extent: {bbox: [0, 40, 30, 60]}\n"
    "    projection: {type: robinson, centered_on: [15, 50]}\n  layers:\n"
)


def test_unimplemented_layer_type_warns(tmp_path):
    """A schema-valid but un-rendered layer type (network) emits a visible warning."""
    doc = tmp_path / "net.gesta.yaml"
    doc.write_text(
        _HEAD
        + "    - id: net1\n      type: network\n"
        + "      nodes: [{id: a, anchor: \"entity:DEU\"},"
        + " {id: b, anchor: \"entity:FRA\"}]\n"
        + "      edges: [{from: a, to: b}]\n",
        encoding="utf-8",
    )
    res = render_map(doc, input_mode="ai")
    warns = res.summary.get("warnings") or []
    assert any("net1" in w and "omesso" in w for w in warns), warns


def test_datalayer_status_validates(tmp_path):
    """DataLayer with `status: schematic` validates and renders (was dropped)."""
    doc = tmp_path / "dl.gesta.yaml"
    doc.write_text(
        _HEAD
        + "    - id: flows\n      type: data-layer\n      mark: line\n"
        + "      status: schematic\n"
        + "      data:\n        values:\n"
        + "          - {from: \"entity:DEU\", to: \"entity:FRA\"}\n"
        + "      encoding:\n        from: {field: from}\n        to: {field: to}\n",
        encoding="utf-8",
    )
    res = render_map(doc, input_mode="strict", scan=False)
    # The layer validated (no schema drop) and produced at least one feature.
    assert res.result.layers_rendered >= 1

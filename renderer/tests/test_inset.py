"""Tests for the `inset` layer — real nested second panel (before/after comparison).

Regression for c79/c80/c81: `inset` validated but was skipped silently, so a
two-panel "X vs Y" map rendered only ONE panel under a misleading title.
"""
from __future__ import annotations

import os

os.environ.setdefault("MPLBACKEND", "Agg")

from gesta_renderer.pipeline import render_map

_HEAD = (
    'gesta_version: "1.0"\nformat_type: map\nid: inset-test\n'
    "class: gesta-core/continental-narrative@1.0\n"
    'metadata:\n  title: "Prima/Dopo"\n  authors: ["t"]\n  language: "it"\n'
    '  publication_date: "2026-06-15"\n'
    '  temporal_reference: {type: instant, value: "2024-01-01"}\n'
    "map_region:\n  basemap:\n    extent: {viewport_template: middle-east}\n"
    "    projection: {type: robinson, centered_on: [40, 30]}\n  layers:\n"
)

_MAIN = (
    "    - id: main\n      type: zone\n      subtype: influence-sphere\n"
    "      label: \"2024\"\n      members: [{entity_ref: \"entity:IRQ\"}, {entity_ref: \"entity:SYR\"}]\n"
)

_INSET = (
    "    - id: panel-2015\n      type: inset\n      subtype: comparison\n"
    "      title: \"2015\"\n      position: bottom-left\n      size_percent: 32\n"
    "      inset_map_region:\n        basemap:\n"
    "          extent: {viewport_template: middle-east}\n"
    "          projection: {type: robinson, centered_on: [40, 30]}\n        layers:\n"
    "          - id: old\n            type: zone\n            subtype: influence-sphere\n"
    "            label: \"2015\"\n            members: [{entity_ref: \"entity:SYR\"}]\n"
)


def test_inset_renders_second_panel(tmp_path):
    """A doc with main panel + inset renders BOTH and adds a nested axes to the figure."""
    doc = tmp_path / "i.gesta.yaml"
    doc.write_text(_HEAD + _MAIN + _INSET, encoding="utf-8")
    res = render_map(doc, input_mode="strict", scan=False)
    # main zone + inset both counted
    assert res.result.layers_rendered == 2
    # the parent figure gained a second axes for the inset panel
    assert len(res.result.figure.axes) >= 2
    # not silently skipped
    assert not any(t == "inset" for (_id, t, _why) in res.result.layers_skipped)


def test_nested_inset_warns_not_crashes(tmp_path):
    """An inset inside an inset is rejected with a warning, not infinite recursion."""
    nested = (
        "    - id: outer\n      type: inset\n      subtype: comparison\n"
        "      position: bottom-right\n      size_percent: 40\n"
        "      inset_map_region:\n        basemap:\n"
        "          extent: {viewport_template: middle-east}\n"
        "          projection: {type: robinson, centered_on: [40, 30]}\n        layers:\n"
        "          - id: inner\n            type: inset\n            subtype: comparison\n"
        "            position: top-left\n            size_percent: 30\n"
        "            inset_map_region:\n              basemap:\n"
        "                extent: {viewport_template: middle-east}\n"
        "                projection: {type: robinson, centered_on: [40, 30]}\n              layers: []\n"
    )
    doc = tmp_path / "n.gesta.yaml"
    doc.write_text(_HEAD + _MAIN + nested, encoding="utf-8")
    res = render_map(doc, input_mode="ai")  # ai mode → graceful, won't raise
    warns = " ".join(res.summary.get("warnings") or [])
    assert "annidato" in warns

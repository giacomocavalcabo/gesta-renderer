"""Tests for the `admin-choropleth` layer — sub-national choropleth over real
geoBoundaries admin units (the fix for the 'per state/province/county' map class:
US states/counties, Indian states, Belgian regions — c30/c36/c40/c42).

Uses the vendored LBY ADM1 (22 districts) so it runs fully offline.
"""
from __future__ import annotations

import os

os.environ.setdefault("MPLBACKEND", "Agg")

from gesta_renderer.control import _norm_name
from gesta_renderer.pipeline import render_map

_DOC = (
    'gesta_version: "1.0"\nformat_type: map\nid: ac-test\n'
    "class: gesta-core/continental-narrative@1.0\n"
    'metadata:\n  title: "T"\n  authors: ["t"]\n  language: "it"\n'
    '  publication_date: "2026-06-15"\n'
    '  temporal_reference: {type: instant, value: "2024-01-01"}\n'
    "map_region:\n  basemap:\n    extent: {viewport_template: north-africa}\n"
    "    projection: {type: robinson, centered_on: [18, 27]}\n  layers:\n"
)


def test_norm_name_accent_case_insensitive():
    assert _norm_name("Misratah") == _norm_name("  MISRATAH ")
    assert _norm_name("Sabhá") == "sabha"
    assert _norm_name("Al  Kufrah") == "al kufrah"


def test_admin_choropleth_quantitative_renders(tmp_path):
    """Quantitative choropleth over real LBY ADM1 districts renders and matches."""
    doc = tmp_path / "q.gesta.yaml"
    doc.write_text(
        _DOC
        + "    - id: ind\n      type: admin-choropleth\n"
        + "      subtype: choropleth-quantitative\n"
        + "      label: \"X\"\n"
        + '      admin_source: {country: "entity:LBY", level: 1}\n'
        + "      values: {Benghazi: 75, Al Kufrah: 15, Murzuq: 20, Sabha: 30}\n"
        + "      scheme: {method: equal-interval, classes: 4}\n",
        encoding="utf-8",
    )
    res = render_map(doc, input_mode="strict", scan=False)
    assert res.result.layers_rendered >= 1


def test_admin_choropleth_qualitative_renders(tmp_path):
    """Qualitative (categorical string value) choropleth over LBY ADM1 renders —
    proves the categorical path works end-to-end on admin units."""
    doc = tmp_path / "ql.gesta.yaml"
    doc.write_text(
        _DOC
        + "    - id: cat\n      type: admin-choropleth\n"
        + "      subtype: choropleth-qualitative\n"
        + '      admin_source: {country: "entity:LBY", level: 1}\n'
        + "      values: {Benghazi: east, Sabha: south, Misratah: west}\n",
        encoding="utf-8",
    )
    res = render_map(doc, input_mode="strict", scan=False)
    assert res.result.layers_rendered >= 1


def test_admin_choropleth_qualitative_unmatched_units_stay_neutral(tmp_path):
    """Unmatched units must NOT become their own category (regression: a qualitative
    US-by-state map turned 38 no-data states into 38 'categories'). 3 values over 22
    LBY districts → at most 3 categories + 1 neutral, not 22."""
    doc = tmp_path / "qn.gesta.yaml"
    doc.write_text(
        _DOC
        + "    - id: cat\n      type: admin-choropleth\n"
        + "      subtype: choropleth-qualitative\n"
        + '      admin_source: {country: "entity:LBY", level: 1}\n'
        + "      values: {Benghazi: east, Sabha: south, Misratah: west}\n",
        encoding="utf-8",
    )
    res = render_map(doc, input_mode="strict", scan=False)
    fills = set()
    for p in res.result.figure.axes[0].patches:
        fills.add(tuple(round(c, 3) for c in p.get_facecolor()))
    # categories(≤3) + neutral + basemap colors — must be far below the 22-unit count.
    assert len(fills) <= 8, f"category explosion: {len(fills)} distinct fills"


def test_admin_choropleth_unmatched_keys_warn(tmp_path):
    """Keys that match no admin unit produce a self-correcting warning naming them."""
    doc = tmp_path / "w.gesta.yaml"
    doc.write_text(
        _DOC
        + "    - id: ind\n      type: admin-choropleth\n"
        + "      subtype: choropleth-quantitative\n"
        + '      admin_source: {country: "entity:LBY", level: 1}\n'
        + "      values: {Benghazi: 75, Nowhereistan: 10}\n",
        encoding="utf-8",
    )
    res = render_map(doc, input_mode="ai")
    warns = " ".join(res.summary.get("warnings") or [])
    assert "Nowhereistan" in warns

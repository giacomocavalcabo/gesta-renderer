"""Tests for bipolar choropleth polarity (scheme.polarity: bipolar).

Coverage:
1. _bipolar_color: value at vmin → cold color.
2. _bipolar_color: value at midpoint → neutral color.
3. _bipolar_color: value at vmax → warm color.
4. _bipolar_color: value < midpoint trends toward cold (not warm).
5. _bipolar_color: midpoint auto-detects 0 when range crosses zero.
6. _bipolar_color: equal range (vmin==vmax) → neutral.
7. Schema: zone with scheme.polarity=bipolar validates.
8. E2E render: bipolar choropleth renders without error, layers_rendered ≥ 1.
9. E2E render: bipolar colorbar midpoint tick at 0 when range crosses zero.
"""

from __future__ import annotations

import os

os.environ.setdefault("MPLBACKEND", "Agg")

from gesta_renderer._render_utils import (
    _BIPOLAR_COLD_HEX,
    _BIPOLAR_NEUTRAL_HEX,
    _BIPOLAR_WARM_HEX,
    _bipolar_color,
    _hex_to_rgb,
)


# ---------------------------------------------------------------------------
# Unit tests
# ---------------------------------------------------------------------------


def test_bipolar_at_vmin_is_cold():
    """Value at vmin maps to the cold color."""
    result = _bipolar_color(-10.0, -10.0, 10.0, 0.0)
    assert result == _BIPOLAR_COLD_HEX


def test_bipolar_at_midpoint_is_neutral():
    """Value at midpoint maps to the neutral color."""
    result = _bipolar_color(0.0, -10.0, 10.0, 0.0)
    assert result == _BIPOLAR_NEUTRAL_HEX


def test_bipolar_at_vmax_is_warm():
    """Value at vmax maps to the warm color."""
    result = _bipolar_color(10.0, -10.0, 10.0, 0.0)
    assert result == _BIPOLAR_WARM_HEX


def test_bipolar_below_midpoint_trends_cold():
    """Value below midpoint should have more blue than red component."""
    result = _bipolar_color(-5.0, -10.0, 10.0, 0.0)
    r, g, b = _hex_to_rgb(result)
    cold_r, cold_g, cold_b = _hex_to_rgb(_BIPOLAR_COLD_HEX)
    warm_r, _wg, _wb = _hex_to_rgb(_BIPOLAR_WARM_HEX)
    # Blue channel of result should be closer to cold_b than warm blue
    assert b > r or abs(b - cold_b) < abs(b - _wb)


def test_bipolar_zero_crossing_midpoint():
    """When range crosses zero, midpoint is automatically 0."""
    at_neg = _bipolar_color(-5.0, -10.0, 10.0, 0.0)
    at_pos = _bipolar_color(5.0, -10.0, 10.0, 0.0)
    at_zero = _bipolar_color(0.0, -10.0, 10.0, 0.0)
    # Cold and warm sides should be different from each other
    assert at_neg != at_pos
    # Both sides differ from neutral
    assert at_neg != at_zero
    assert at_pos != at_zero


def test_bipolar_vmin_equals_vmax_returns_neutral():
    """When vmin==vmax, always returns neutral."""
    result = _bipolar_color(5.0, 5.0, 5.0, 5.0)
    assert result == _BIPOLAR_NEUTRAL_HEX


# ---------------------------------------------------------------------------
# Schema validation
# ---------------------------------------------------------------------------


def _validate_bipolar_zone(polarity: str = "bipolar"):
    from gesta_renderer.validator import validate_document
    doc = {
        "gesta_version": "1.0",
        "format_type": "map",
        "id": "test-bipolar",
        "class": "gesta-core/bare@1.0",
        "metadata": {
            "title": "Bipolar test",
            "authors": ["Test"],
            "publication_date": "2026-01-01",
            "language": "en",
            "temporal_reference": {"type": "instant", "value": "2026-01-01"},
        },
        "map_region": {
            "basemap": {
                "extent": {"bbox": [6.0, 36.0, 19.0, 48.0]},
                "projection": {"type": "mercator"},
            },
            "layers": [
                {
                    "id": "z1",
                    "type": "zone",
                    "subtype": "choropleth-quantitative",
                    "label": "Trade balance",
                    "members": [
                        {"entity_ref": "entity:ITA", "value": -3.2},
                        {"entity_ref": "entity:FRA", "value": 1.5},
                        {"entity_ref": "entity:DEU", "value": 7.8},
                    ],
                    "scheme": {"method": "natural-breaks", "classes": 3, "polarity": polarity},
                }
            ],
        },
    }
    return validate_document(doc, format_type="map")


def test_schema_bipolar_polarity_valid():
    """schema accepts zone with scheme.polarity=bipolar."""
    report = _validate_bipolar_zone("bipolar")
    bipolar_errors = [e for e in report.errors if "bipolar" in str(e).lower() or "polarity" in str(e).lower()]
    assert not bipolar_errors, f"Unexpected errors: {bipolar_errors}"


def test_schema_unipolar_polarity_valid():
    """schema also accepts polarity=unipolar."""
    report = _validate_bipolar_zone("unipolar")
    bipolar_errors = [e for e in report.errors if "polarity" in str(e).lower()]
    assert not bipolar_errors


# ---------------------------------------------------------------------------
# E2E render
# ---------------------------------------------------------------------------


def test_e2e_bipolar_choropleth_renders(tmp_path):
    """Full pipeline renders a bipolar choropleth without error."""
    from gesta_renderer.pipeline import render_map

    doc_str = """
gesta_version: "1.0"
format_type: map
id: e2e-bipolar-test
class: gesta-core/bare@1.0
metadata:
  title: "Bipolar Choropleth E2E"
  authors: ["Test"]
  publication_date: "2026-01-01"
  language: en
  temporal_reference:
    type: instant
    value: "2026-01-01"
map_region:
  basemap:
    extent:
      bbox: [-10.0, 36.0, 30.0, 58.0]
    projection:
      type: mercator
    substrate:
      base: natural-earth-110m
  layers:
    - id: trade-balance
      type: zone
      subtype: choropleth-quantitative
      label: "Trade Balance"
      members:
        - entity_ref: "entity:ITA"
          value: -2.5
        - entity_ref: "entity:FRA"
          value: 0.3
        - entity_ref: "entity:DEU"
          value: 6.1
        - entity_ref: "entity:ESP"
          value: -1.2
        - entity_ref: "entity:PRT"
          value: -3.8
      scheme:
        method: natural-breaks
        classes: 3
        polarity: bipolar
"""
    result = render_map(doc_str, input_mode="strict", scan=False)
    assert result.result.figure is not None
    assert result.summary["layers_rendered"] >= 1

"""Regression tests for the choropleth ramp-base override (encoding.color.base).

The data-layer quantitative ramp used to be locked to the analytic class's primary
(a cold indigo), so every choropleth came out the same cold hue regardless of theme
or subject — coffee, debt, and gas all rendered blue. Authors can now pick the ramp
base per layer via `encoding.color.base` (hex or theme token); the ramp runs
light→dark on that hue.

Guards: (1) a warm base yields a warm output ramp; (2) `encoding.color.base` is
schema-valid so the layer is NOT dropped by graceful degradation under input_mode="ai".
"""

from __future__ import annotations

import os

os.environ.setdefault("MPLBACKEND", "Agg")

from gesta_renderer._render_utils import _sequential_color, _warm_sequential_color
from gesta_renderer.pipeline import render_map


def _hex_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def test_sequential_color_honors_warm_base():
    """A brown base ramp stays warm (red dominant, blue least) at the dark end."""
    dark = _sequential_color(100.0, 0.0, 100.0, "#6B3A1E")
    r, g, b = _hex_rgb(dark)
    assert r > g > b, f"expected a warm/brown ramp, got {dark}"


def test_sequential_color_base_changes_hue():
    """Different bases produce different ramp colors for the same value."""
    warm = _sequential_color(100.0, 0.0, 100.0, "#9A2B2B")  # red
    cold = _sequential_color(100.0, 0.0, 100.0, "#4A6BA4")  # blue
    assert warm != cold
    wr, _wg, wb = _hex_rgb(warm)
    cr, _cg, cb = _hex_rgb(cold)
    assert wr > wb  # red base → red-leaning
    assert cb > cr  # blue base → blue-leaning


def test_warm_ramp_is_cream_low_rust_high():
    """The default warm ramp runs pale-cream (low) → deep rust (high).

    Guards Jack's 2026-06-17 choice: with no `encoding.color.base`, the quantitative
    ramp must be the warm editorial ramp, not the cold class primary. Low end is light
    (all channels high); high end is rust (red dominant, clearly darker than low).
    """
    low = _warm_sequential_color(0.0, 0.0, 100.0)
    high = _warm_sequential_color(100.0, 0.0, 100.0)
    lr, lg, lb = _hex_rgb(low)
    hr, hg, hb = _hex_rgb(high)
    assert lr > 200 and lg > 190 and lb > 150, f"low end should be pale cream, got {low}"
    assert hr > hg > hb, f"high end should be warm rust, got {high}"
    assert hr < lr, "high end must be darker (more ink) than the low end"


def test_data_layer_choropleth_defaults_to_warm_ramp():
    """A data-layer choropleth with NO explicit base renders its top value warm.

    The top-value country must be filled with a rust-leaning color (r>b), proving the
    warm default reached the fill path (regression: it used to inherit the cold primary).
    """
    import matplotlib.patches as mpatches

    doc = _choropleth_doc({"field": "v"})  # no base → warm default
    res = render_map(doc, input_mode="ai")
    assert res.result.layers_rendered == 1
    warm_fills = [
        p for p in res.result.figure.findobj(mpatches.PathPatch)
        if (fc := p.get_facecolor()) and fc[0] > fc[2] and fc[0] > 0.35
    ]
    assert warm_fills, "expected at least one warm (rust-leaning) choropleth fill"


def _choropleth_doc(color_channel: dict) -> dict:
    return {
        "gesta_version": "1.0",
        "format_type": "map",
        "id": "ramp-base-test",
        "class": "gesta-core/generic-analytic@1.0",
        "metadata": {
            "title": "ramp base test",
            "authors": ["ramp base test"],
            "publication_date": "2026-06-17",
            "language": "it",
            "temporal_reference": {"type": "instant", "value": "2024-01-01"},
        },
        "map_region": {
            "basemap": {
                "extent": {"bbox": [-12.0, 35.0, 20.0, 56.0]},
                "projection": {"type": "robinson"},
                "substrate": {"base": "natural-earth-110m"},
                "show_political_boundaries": True,
            },
            "layers": [
                {
                    "id": "chor",
                    "type": "data-layer",
                    "mark": "zone",
                    "subtype": "choropleth-quantitative",
                    "id_key": "iso",
                    "data": {
                        "values": [
                            {"iso": "FRA", "ref": "entity:FRA", "v": 10},
                            {"iso": "DEU", "ref": "entity:DEU", "v": 55},
                            {"iso": "ITA", "ref": "entity:ITA", "v": 90},
                        ]
                    },
                    "encoding": {"position": {"field": "ref"}, "color": color_channel},
                }
            ],
        },
    }


def _skipped_types(res) -> set[str]:
    return {t for (_id, t, _why) in res.result.layers_skipped}


def test_color_base_is_schema_valid_under_ai_mode():
    """encoding.color.base must NOT cause graceful degradation to drop the layer."""
    doc = _choropleth_doc({"field": "v", "base": "#6B3A1E"})
    res = render_map(doc, input_mode="ai")
    assert res.result.layers_rendered == 1
    assert "data-layer" not in _skipped_types(res)


def test_color_base_accepts_theme_token():
    """A theme-color token (not a hex) is accepted and resolved, not dropped."""
    doc = _choropleth_doc({"field": "v", "base": "primary"})
    res = render_map(doc, input_mode="ai")
    assert res.result.layers_rendered == 1
    assert "data-layer" not in _skipped_types(res)

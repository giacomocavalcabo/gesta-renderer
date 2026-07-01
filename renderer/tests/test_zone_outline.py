"""Regression tests for zone outline styling (#5 — overlay misalignment).

Composition / free-geometry zones used to ignore the author's ZoneStyle
outline fields (outline / outline_color / outline_width / outline_dash) and
got only a thin theme-default edge that inherited the fill's semi-transparent
alpha — so they read as faint sprawling blobs. The fix:

1. honors the author outline style (color, width, dash, linestyle);
2. draws synthetic zones' outline in a separate full-opacity pass so the
   perimeter is crisp regardless of fill_opacity.

These tests drive the geometry_source path (no entity resolver needed) with a
fake axes that records the matplotlib patches.
"""
from __future__ import annotations

import json
import os

os.environ.setdefault("MPLBACKEND", "Agg")

import matplotlib.colors as mcolors
import pytest
from shapely.geometry import Polygon

from gesta_renderer._render_zone import _render_zone

SIMPLE_POLYGON = {
    "type": "Polygon",
    "coordinates": [[[10.0, 40.0], [20.0, 40.0], [20.0, 50.0], [10.0, 50.0], [10.0, 40.0]]],
}


class _FakeAx:
    """Records every PathPatch handed to add_patch; ignores text/annotate."""

    def __init__(self):
        self.patches = []

    def add_patch(self, patch):
        self.patches.append(patch)

    def text(self, *a, **k):
        pass

    def annotate(self, *a, **k):
        pass


class _FakeTheme:
    """Minimal Theme stand-in: passthrough hex colors, empty hints."""

    palette: dict = {}
    background = "#f5ecd9"
    typography: dict = {"sizes": {}, "family": {}}

    def render_hint(self, kind, subtype):  # noqa: ARG002
        return {}

    def color(self, c):
        if isinstance(c, str) and c.startswith("#"):
            return c
        return "#333333"


@pytest.fixture()
def geojson_file(tmp_path):
    p = tmp_path / "zone.geojson"
    p.write_text(json.dumps(SIMPLE_POLYGON), encoding="utf-8")
    return str(p)


def _render(layer, geojson_file):
    ax = _FakeAx()
    layer = {**layer, "geometry_source": {"path": geojson_file}}
    _render_zone(ax, layer, _FakeTheme(), resolver=None, projection=None)
    return ax.patches


def test_synthetic_zone_honors_author_outline(geojson_file):
    """Author outline_color / outline_width / outline_dash reach a crisp stroke."""
    patches = _render(
        {
            "id": "z", "type": "zone", "subtype": "influence-sphere",
            "style": {
                "fill": "#2E8B57", "fill_opacity": 0.3,
                "outline": "dash-dot", "outline_color": "#1E5C3A",
                "outline_width": 1.2, "outline_dash": [6, 3],
            },
        },
        geojson_file,
    )
    # Crisp stroke = facecolor none + full opacity (alpha=1), distinct from fill.
    strokes = [
        p for p in patches
        if mcolors.to_rgba(p.get_facecolor())[3] == 0.0 and p.get_alpha() == 1.0
    ]
    assert strokes, "synthetic zone must draw a full-opacity outline pass"
    stroke = strokes[0]
    assert mcolors.to_rgba(stroke.get_edgecolor()) == mcolors.to_rgba("#1E5C3A")
    assert stroke.get_linewidth() == pytest.approx(1.2)


def test_synthetic_zone_fill_is_translucent_and_edgeless(geojson_file):
    """The fill pass keeps fill_opacity and delegates the edge to the stroke pass."""
    patches = _render(
        {
            "id": "z", "type": "zone", "subtype": "influence-sphere",
            "style": {"fill": "#2E8B57", "fill_opacity": 0.3},
        },
        geojson_file,
    )
    fills = [p for p in patches if p.get_alpha() == pytest.approx(0.3)]
    assert fills, "expected a translucent fill pass at fill_opacity"
    # get_facecolor folds the patch alpha into the RGBA — compare RGB only.
    assert mcolors.to_rgba(fills[0].get_facecolor())[:3] == mcolors.to_rgba("#2E8B57")[:3]
    # Fill carries no edge — the crisp stroke pass owns the perimeter.
    assert mcolors.to_rgba(fills[0].get_edgecolor())[3] == 0.0


def test_synthetic_zone_default_outline_anchors_blob(geojson_file):
    """With no author outline, the zone still gets a crisp edge in its fill color."""
    patches = _render(
        {
            "id": "z", "type": "zone", "subtype": "influence-sphere",
            "style": {"fill": "#8B2E3F", "fill_opacity": 0.4},
        },
        geojson_file,
    )
    strokes = [
        p for p in patches
        if mcolors.to_rgba(p.get_facecolor())[3] == 0.0 and p.get_alpha() == 1.0
    ]
    assert strokes, "default synthetic zone must still be anchored by an outline"
    stroke = strokes[0]
    # Default edge color = the zone's own fill; default width is the stronger 1.6.
    assert mcolors.to_rgba(stroke.get_edgecolor()) == mcolors.to_rgba("#8B2E3F")
    assert stroke.get_linewidth() == pytest.approx(1.6)


def test_outline_none_suppresses_stroke(geojson_file):
    """outline: none → no edge drawn (neither fill edge nor stroke pass)."""
    patches = _render(
        {
            "id": "z", "type": "zone", "subtype": "influence-sphere",
            "style": {"fill": "#8B2E3F", "fill_opacity": 0.4, "outline": "none"},
        },
        geojson_file,
    )
    for p in patches:
        assert mcolors.to_rgba(p.get_edgecolor())[3] == 0.0, "outline:none must draw no edge"

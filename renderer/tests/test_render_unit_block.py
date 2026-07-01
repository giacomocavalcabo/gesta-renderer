"""Regression tests for the unit-block marker (#3b — battle formation density).

A `subtype: unit-block` marker draws a NATO-style rectangle with an optional
branch symbol inside (infantry=X, cavalry=diagonal, armor=oval) instead of a
bare point glyph, so battle maps can show formations ("i plotoni") rather than
isolated stars. Drawn as a scatter custom-Path marker → zoom-invariant.
"""
from __future__ import annotations

import os

os.environ.setdefault("MPLBACKEND", "Agg")

import matplotlib.colors as mcolors
from matplotlib.path import Path as MplPath

from gesta_renderer._render_marker import (
    _render_unit_block,
    _unit_block_marker_path,
)


class _FakeAx:
    def __init__(self):
        self.scatter_calls = []

    def scatter(self, *a, **k):
        self.scatter_calls.append((a, k))


class _FakeTheme:
    typography: dict = {"sizes": {}, "family": {}}

    def color(self, c):
        return c if isinstance(c, str) and c.startswith("#") else "#333333"


def test_plain_block_is_just_a_frame():
    """No icon → a closed rectangle (5 vertices, ending in CLOSEPOLY)."""
    path = _unit_block_marker_path("")
    assert isinstance(path, MplPath)
    assert len(path.vertices) == 5
    assert path.codes[-1] == MplPath.CLOSEPOLY


def test_infantry_adds_an_x():
    """Infantry adds two diagonals on top of the frame (4 extra vertices)."""
    plain = _unit_block_marker_path("")
    inf = _unit_block_marker_path("infantry")
    assert len(inf.vertices) == len(plain.vertices) + 4


def test_cavalry_adds_single_diagonal():
    """Cavalry adds exactly one diagonal (2 extra vertices)."""
    plain = _unit_block_marker_path("")
    cav = _unit_block_marker_path("cavalry")
    assert len(cav.vertices) == len(plain.vertices) + 2


def test_armor_adds_an_oval():
    """Armor adds a many-vertex inscribed ellipse subpath."""
    plain = _unit_block_marker_path("")
    arm = _unit_block_marker_path("armor")
    assert len(arm.vertices) > len(plain.vertices) + 8


def test_render_unit_block_scatters_a_path_marker():
    """_render_unit_block emits one scatter with a Path marker, tinted fill, crisp edge."""
    ax = _FakeAx()
    _render_unit_block(
        ax, _FakeTheme(), 43.2, 36.4,
        {"icon": "infantry", "size": "large", "color": "#1a4f8a"}, {},
    )
    assert len(ax.scatter_calls) == 1
    _args, kw = ax.scatter_calls[0]
    assert isinstance(kw["marker"], MplPath)
    # Edge is the full-opacity side color; fill is the same hue at low alpha.
    assert mcolors.to_rgba(kw["edgecolor"]) == mcolors.to_rgba("#1a4f8a")
    facecolor = kw["facecolor"][0]
    assert mcolors.to_rgba(facecolor)[:3] == mcolors.to_rgba("#1a4f8a")[:3]
    assert mcolors.to_rgba(facecolor)[3] < 0.5


def test_unit_block_subtype_validates():
    """Schema advertises unit-block as a marker subtype."""
    from gesta_renderer.validator import validate_document
    doc = {
        "gesta_version": "1.0",
        "class": "classical-didactic",
        "metadata": {"title": "T", "temporal_reference": {"type": "instant", "value": "2024-01-01"}},
        "map_region": {
            "basemap": {"extent": {"bbox": [0, 30, 40, 60]}, "projection": {"type": "mercator"}},
            "layers": [
                {
                    "id": "u1", "type": "marker", "subtype": "unit-block",
                    "label": "Infantry", "position": {"coordinates": [20.0, 45.0]},
                    "style": {"icon": "infantry", "size": "large", "color": "#1a4f8a"},
                }
            ],
        },
    }
    report = validate_document(doc, format_type="map")
    bad = [e for e in report.errors if "unit-block" in str(e) or "subtype" in str(e).lower()]
    assert not bad, f"unit-block should validate, got: {bad}"

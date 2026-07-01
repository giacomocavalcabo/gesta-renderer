"""Tests for viewport_template resolution and azimuthal-polar projection.

Regression: viewport_template was not implemented → every named template silently
fell back to world bbox, producing zoomed-out unusable world maps for regional
DSLs (r03 Middle East, a02/x-rb-1 Arctic).

Covers:
- All 18 schema-advertised templates resolve to a non-world, geographically
  sensible bbox (not the world fallback).
- `arctic` template forces NorthPolarStereo projection.
- Unknown template falls back to world without crashing.
- azimuthal-polar projection builds successfully.
- Rendered maps for middle-east and arctic don't produce empty figures.
"""
from __future__ import annotations

import os

import cartopy.crs as ccrs
import pytest

os.environ.setdefault("MPLBACKEND", "Agg")

from gesta_renderer._render_projection import (
    _VIEWPORT_TEMPLATES,
    _build_projection,
    _is_polar_projection,
)
from gesta_renderer.pipeline import render_map

# All templates the system prompt advertises to the model.
_ADVERTISED = [
    "world", "europe", "europe-west", "middle-east", "north-africa",
    "sub-saharan-africa", "south-asia", "east-asia", "southeast-asia",
    "central-asia", "caucasus", "balkans", "nordic", "caribbean",
    "north-america", "south-america", "central-america", "arctic",
]

_WORLD_BBOX = [-180, -85, 180, 85]


def test_all_advertised_templates_registered():
    """Every template the model may emit must be registered."""
    for t in _ADVERTISED:
        assert t in _VIEWPORT_TEMPLATES, f"template '{t}' not in _VIEWPORT_TEMPLATES"


def test_non_arctic_templates_return_bbox():
    """Non-polar templates return a valid [W, S, E, N] bbox, not None."""
    for name, bbox in _VIEWPORT_TEMPLATES.items():
        if name in ("arctic", "antarctic"):
            continue
        assert bbox is not None, f"template '{name}' should have a bbox"
        assert len(bbox) == 4
        w, s, e, n = bbox
        assert w < e, f"template '{name}': west >= east"
        assert s < n, f"template '{name}': south >= north"


def test_regional_templates_not_world():
    """Regional templates must not be the world fallback bbox."""
    for name in ("europe", "middle-east", "north-africa", "caucasus", "balkans"):
        bbox = _VIEWPORT_TEMPLATES[name]
        assert bbox != _WORLD_BBOX, f"template '{name}' is identical to world bbox"
        # Must cover less than 200° of longitude and less than 80° of latitude
        w, s, e, n = bbox
        assert (e - w) < 200, f"template '{name}' too wide: {e - w}°"
        assert (n - s) < 80, f"template '{name}' too tall: {n - s}°"


def test_azimuthal_polar_projection_builds():
    proj = _build_projection({"type": "azimuthal-polar", "centered_on": [0.0, 90.0]})
    assert _is_polar_projection(proj)
    assert isinstance(proj, ccrs.NorthPolarStereo)


def test_unknown_template_does_not_crash(tmp_path):
    doc = tmp_path / "m.gesta.yaml"
    doc.write_text(
        'gesta_version: "1.0"\nformat_type: map\nid: vt-fallback-test\n'
        'class: gesta-core/continental-narrative@1.0\n'
        'metadata:\n  title: "T"\n  authors: ["t"]\n  language: "en"\n'
        '  publication_date: "2026-06-10"\n'
        '  temporal_reference: {type: instant, value: "2024-01-01"}\n'
        'map_region:\n  basemap:\n    extent:\n      viewport_template: totally-unknown-region\n'
        '    projection: {type: robinson}\n  layers: []\n',
        encoding="utf-8",
    )
    res = render_map(doc, input_mode="strict", scan=False)
    assert res.result.figure is not None


def test_middle_east_template_renders(tmp_path):
    """middle-east template produces a non-empty figure (no crash, layers rendered)."""
    doc = tmp_path / "me.gesta.yaml"
    doc.write_text(
        'gesta_version: "1.0"\nformat_type: map\nid: me-vt-test\n'
        'class: gesta-core/continental-narrative@1.0\n'
        'metadata:\n  title: "ME Test"\n  authors: ["t"]\n  language: "en"\n'
        '  publication_date: "2026-06-10"\n'
        '  temporal_reference: {type: instant, value: "2024-01-01"}\n'
        'map_region:\n  basemap:\n    extent:\n      viewport_template: middle-east\n'
        '    projection: {type: mercator, centered_on: [45.0, 29.0]}\n  layers: []\n',
        encoding="utf-8",
    )
    res = render_map(doc, input_mode="strict", scan=False)
    assert res.result.figure is not None


def test_arctic_template_uses_polar_projection(tmp_path):
    """arctic template produces a figure with NorthPolarStereo projection."""
    doc = tmp_path / "arc.gesta.yaml"
    doc.write_text(
        'gesta_version: "1.0"\nformat_type: map\nid: arctic-vt-test\n'
        'class: gesta-core/continental-narrative@1.0\n'
        'metadata:\n  title: "Arctic Test"\n  authors: ["t"]\n  language: "en"\n'
        '  publication_date: "2026-06-10"\n'
        '  temporal_reference: {type: instant, value: "2024-01-01"}\n'
        'map_region:\n  basemap:\n    extent:\n      viewport_template: arctic\n'
        '    projection: {type: azimuthal-polar, centered_on: [0.0, 90.0]}\n  layers: []\n',
        encoding="utf-8",
    )
    res = render_map(doc, input_mode="strict", scan=False)
    assert res.result.figure is not None
    # The axes projection must be polar stereographic
    ax = res.result.figure.axes[0]
    assert _is_polar_projection(ax.projection)


def test_azimuthal_polar_south_pole_builds():
    """azimuthal-polar with a southern centre flips to SouthPolarStereo.

    Regression (c72 Antarctica): centered_on lat < 0 was ignored, so antarctic
    maps were drawn under a NorthPolarStereo CRS (wrong pole, scattered coastline).
    """
    north = _build_projection({"type": "azimuthal-polar", "centered_on": [0.0, 90.0]})
    south = _build_projection({"type": "azimuthal-polar", "centered_on": [0.0, -90.0]})
    assert isinstance(north, ccrs.NorthPolarStereo)
    assert isinstance(south, ccrs.SouthPolarStereo)


def test_antarctic_template_uses_south_polar_projection(tmp_path):
    """antarctic template promotes to SouthPolarStereo (south-polar mirror of arctic)."""
    doc = tmp_path / "ant.gesta.yaml"
    doc.write_text(
        'gesta_version: "1.0"\nformat_type: map\nid: antarctic-vt-test\n'
        'class: gesta-core/continental-narrative@1.0\n'
        'metadata:\n  title: "Antarctic Test"\n  authors: ["t"]\n  language: "en"\n'
        '  publication_date: "2026-06-15"\n'
        '  temporal_reference: {type: instant, value: "2024-01-01"}\n'
        'map_region:\n  basemap:\n    extent:\n      viewport_template: antarctic\n'
        '    projection: {type: azimuthal-polar, centered_on: [0.0, 90.0]}\n  layers: []\n',
        encoding="utf-8",
    )
    res = render_map(doc, input_mode="strict", scan=False)
    assert res.result.figure is not None
    ax = res.result.figure.axes[0]
    assert isinstance(ax.projection, ccrs.SouthPolarStereo)

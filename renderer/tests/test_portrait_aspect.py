"""D1 — portrait subjects (Chile, Norway) get a portrait canvas instead of being
letterboxed into a narrow strip with ~60% dead margins (c97).
"""
from __future__ import annotations

import os

os.environ.setdefault("MPLBACKEND", "Agg")

import cartopy.crs as ccrs

from gesta_renderer._render_projection import _projected_aspect
from gesta_renderer.pipeline import render_map

_HEAD = (
    'gesta_version: "1.0"\nformat_type: map\nid: portrait-aspect-test\n'
    "class: gesta-core/continental-narrative@1.0\n"
    'metadata:\n  title: "T"\n  authors: ["t"]\n  language: "it"\n'
    '  publication_date: "2026-06-15"\n'
    '  temporal_reference: {type: instant, value: "2024-01-01"}\n'
    "map_region:\n  basemap:\n"
)


def test_projected_aspect_portrait_vs_landscape():
    proj = ccrs.Robinson(central_longitude=0)
    tall = _projected_aspect([-76, -56, -66, -17], proj)   # Chile: tall & narrow
    wide = _projected_aspect([-25, 34, 50, 72], proj)       # Europe: wide
    assert tall is not None and wide is not None
    assert tall > 1.3, tall
    assert wide < 1.0, wide


def test_portrait_doc_gets_portrait_canvas(tmp_path):
    """A tall extent yields a figure taller than wide; a wide extent stays landscape."""
    portrait = tmp_path / "p.gesta.yaml"
    portrait.write_text(
        _HEAD
        + "    extent: {bbox: [-76, -56, -66, -17]}\n"
        + "    projection: {type: robinson, centered_on: [-71, -36]}\n  layers: []\n",
        encoding="utf-8",
    )
    res = render_map(portrait, input_mode="strict", scan=False)
    w, h = res.result.figure.get_size_inches()
    assert h > w, f"portrait subject should give a taller-than-wide canvas, got {w}x{h}"

    landscape = tmp_path / "l.gesta.yaml"
    landscape.write_text(
        _HEAD
        + "    extent: {viewport_template: europe}\n"
        + "    projection: {type: robinson, centered_on: [15, 50]}\n  layers: []\n",
        encoding="utf-8",
    )
    res2 = render_map(landscape, input_mode="strict", scan=False)
    w2, h2 = res2.result.figure.get_size_inches()
    assert w2 > h2, f"landscape subject should stay wider-than-tall, got {w2}x{h2}"

"""Regression tests for zone clip-to-border (focus / clip).

A control/influence zone must not spill past the focus country's border or into
the sea. `map_region.focus` (or a per-zone `clip`) intersects every areal zone
with that boundary so every pixel stays inside the declared country/land.
"""
from __future__ import annotations

import os

os.environ.setdefault("MPLBACKEND", "Agg")

from shapely.geometry import box, Point

from gesta_renderer._render_zone import (
    _clip_geoms,
    _clip_one,
    _resolve_clip_geometry,
)


def test_clip_none_is_passthrough():
    geoms = [box(0, 0, 10, 10)]
    assert _clip_geoms(geoms, None) is geoms


def test_clip_to_box_stays_within():
    big = box(0, 0, 10, 10)
    bound = box(2, 2, 5, 5)
    out = _clip_geoms([big], bound)
    assert out and bound.buffer(1e-9).contains(out[0])
    assert out[0].area < big.area


def test_clip_disjoint_drops_geometry():
    assert _clip_geoms([box(0, 0, 1, 1)], box(5, 5, 6, 6)) == []


def test_clip_one_keeps_only_polygons():
    # A box touching the clip only along an edge → degenerate (line/point) → empty.
    res = _clip_one(box(0, 0, 1, 1), box(1, 0, 2, 1))
    assert res.is_empty or res.geom_type in ("Polygon", "MultiPolygon")


def test_resolve_clip_none():
    assert _resolve_clip_geometry(None, resolver=None) is None


def test_clip_to_entity_trims_spill_to_border():
    """A zone covering Syria + neighbours + sea, clipped to entity:SYR, ends up
    entirely inside Syria's national polygon (no spill)."""
    from gesta_renderer.substrate_loader import get_natural_earth
    from gesta_renderer.entity_resolver import EntityResolver

    ne = get_natural_earth("110m")
    resolver = EntityResolver(ne)
    syria = _resolve_clip_geometry("entity:SYR", resolver)
    assert syria is not None and not syria.is_empty

    spilling = box(30.0, 30.0, 45.0, 40.0)  # well beyond Syria, into sea + neighbours
    clipped = _clip_geoms([spilling], syria)
    assert clipped, "expected non-empty clip"
    merged = clipped[0]
    assert syria.buffer(1e-6).contains(merged), "clipped zone must stay inside Syria"
    assert merged.area < spilling.area


def test_clip_land_excludes_ocean():
    """`clip: land` keeps land, drops open ocean."""
    from gesta_renderer.substrate_loader import get_natural_earth
    from gesta_renderer.entity_resolver import EntityResolver

    ne = get_natural_earth("110m")
    resolver = EntityResolver(ne)
    land = _resolve_clip_geometry("land", resolver)
    assert land is not None and not land.is_empty
    assert land.contains(Point(13.4, 23.0))      # deep Sahara — land
    assert not land.contains(Point(-30.0, 35.0))  # mid-Atlantic — ocean

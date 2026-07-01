"""Test suite for composition: buffer (V2 — radial zone around entity).

Coverage:
1. resolve_buffer_entity: buffered area strictly larger than original.
2. resolve_buffer_entity: original geometry contained within buffered result.
3. resolve_buffer_entity: zero-distance buffer returns geometry without expansion.
4. resolve_buffer_entity: result is MultiPolygon.
5. Schema: zone with composition buffer + 1 operand + distance_m validates OK.
6. Schema: zone with composition buffer missing distance_m rejected.
7. Schema: zone with composition buffer 0 operands rejected (minItems:1).
8. Schema: zone with composition buffer 2 operands rejected (maxItems:1).
9. LayerResolver: buffer operation on entity:ITA resolves to non-empty MultiPolygon.
10. LayerResolver: buffer error when operand count != 1 (belt-and-suspenders).
11. LayerResolver: buffer error when distance_m missing.
12. End-to-end render: document with composition buffer renders at least one layer.
"""

from __future__ import annotations

import os

os.environ.setdefault("MPLBACKEND", "Agg")

import pytest
from shapely.geometry import MultiPolygon, Polygon

from gesta_renderer.entity_resolver import EntityResolver
from gesta_renderer.geometry.composition import resolve_buffer_entity
from gesta_renderer.geometry.resolution import GeometryResolutionError, LayerResolver

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

SMALL_POLYGON = Polygon([(10.0, 40.0), (11.0, 40.0), (11.0, 41.0), (10.0, 41.0)])

SCHEMA_VALID_BUFFER_ZONE = {
    "id": "buffer-zone",
    "type": "zone",
    "subtype": "influence-sphere",
    "label": "Buffer Zone",
    "composition": {
        "operation": "buffer",
        "distance_m": 50000,
        "operands": [{"entity_ref": "entity:ITA"}],
    },
}


# ---------------------------------------------------------------------------
# 1-4. Unit tests for resolve_buffer_entity
# ---------------------------------------------------------------------------


def test_buffer_increases_area():
    """Buffered geometry has strictly larger area than the original."""
    result = resolve_buffer_entity(SMALL_POLYGON, 50_000)
    assert result.area > SMALL_POLYGON.area


def test_original_contained_in_buffer():
    """Original geometry is fully contained in (or equal to) buffered result."""
    result = resolve_buffer_entity(SMALL_POLYGON, 50_000)
    assert result.contains(SMALL_POLYGON) or result.covers(SMALL_POLYGON)


def test_zero_distance_buffer_no_expansion():
    """Zero-distance buffer returns a result with area ≈ original."""
    result = resolve_buffer_entity(SMALL_POLYGON, 0.0)
    # Allow tiny floating-point differences
    assert abs(result.area - SMALL_POLYGON.area) < 1e-6


def test_buffer_returns_multipolygon():
    """Result is always a MultiPolygon."""
    result = resolve_buffer_entity(SMALL_POLYGON, 100_000)
    assert isinstance(result, MultiPolygon)


# ---------------------------------------------------------------------------
# 5-8. Schema validation
# ---------------------------------------------------------------------------


def _validate(zone_layer: dict):
    """Validate a minimal document containing zone_layer. Returns ValidationReport."""
    from gesta_renderer.validator import validate_document
    doc = {
        "gesta_version": "1.0",
        "format_type": "map",
        "id": "test-buffer",
        "class": "gesta-core/bare@1.0",
        "metadata": {
            "title": "Test",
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
            "layers": [zone_layer],
        },
    }
    return validate_document(doc, format_type="map")


def test_schema_buffer_valid():
    """Schema accepts composition buffer with 1 operand + distance_m."""
    report = _validate(SCHEMA_VALID_BUFFER_ZONE)
    # Filter out only errors that mention this specific composition — ignore
    # unrelated structural errors from the minimal doc skeleton.
    comp_errors = [e for e in report.errors if "buffer" in str(e).lower() or "operands" in str(e).lower()]
    assert not comp_errors, f"Unexpected buffer schema errors: {comp_errors}"


def test_schema_buffer_missing_distance_m():
    """Schema rejects composition buffer without distance_m."""
    zone = {
        "id": "buf",
        "type": "zone",
        "subtype": "influence-sphere",
        "label": "L",
        "composition": {
            "operation": "buffer",
            "operands": [{"entity_ref": "entity:ITA"}],
        },
    }
    report = _validate(zone)
    assert not report.valid, "Expected schema validation error for missing distance_m"


def test_schema_buffer_zero_operands_rejected():
    """Schema rejects composition buffer with 0 operands (minItems:1)."""
    zone = {
        "id": "buf",
        "type": "zone",
        "subtype": "influence-sphere",
        "label": "L",
        "composition": {
            "operation": "buffer",
            "distance_m": 50000,
            "operands": [],
        },
    }
    report = _validate(zone)
    assert not report.valid, "Expected schema validation error for 0 operands"


def test_schema_buffer_two_operands_rejected():
    """Schema rejects composition buffer with 2 operands (maxItems:1)."""
    zone = {
        "id": "buf",
        "type": "zone",
        "subtype": "influence-sphere",
        "label": "L",
        "composition": {
            "operation": "buffer",
            "distance_m": 50000,
            "operands": [
                {"entity_ref": "entity:ITA"},
                {"entity_ref": "entity:FRA"},
            ],
        },
    }
    report = _validate(zone)
    assert not report.valid, "Expected schema validation error for 2 operands"


# ---------------------------------------------------------------------------
# 9-11. LayerResolver dispatch
# ---------------------------------------------------------------------------


def _make_resolver() -> EntityResolver:
    return EntityResolver()


def test_layer_resolver_buffer_resolves_multipolygon():
    """LayerResolver resolves buffer:entity:ITA to non-empty MultiPolygon."""
    resolver = _make_resolver()
    lr = LayerResolver([], resolver)
    zone = {
        "id": "z1",
        "type": "zone",
        "label": "L",
        "composition": {
            "operation": "buffer",
            "distance_m": 50000,
            "operands": [{"entity_ref": "entity:ITA"}],
        },
    }
    geoms = lr.resolve_zone_layer(zone)
    assert len(geoms) == 1
    result = geoms[0]
    assert not result.is_empty
    assert isinstance(result, MultiPolygon)


def test_layer_resolver_buffer_coordinate_operand():
    """v1.10: buffer around a raw [lon,lat] point operand (ring around an
    open-sea / unnamed point — drone range, carrier at sea). Regression for the
    'buffer operand must be a curated entity_ref' limit found in the coverage test."""
    resolver = _make_resolver()
    lr = LayerResolver([], resolver)
    zone = {
        "id": "ring",
        "type": "zone",
        "label": "L",
        "composition": {
            "operation": "buffer",
            "distance_m": 400000,
            "operands": [{"coordinates": [56.0, 26.5]}],  # open sea near Hormuz
        },
    }
    geoms = lr.resolve_zone_layer(zone)
    assert len(geoms) == 1
    assert not geoms[0].is_empty
    assert isinstance(geoms[0], MultiPolygon)


def test_layer_resolver_convex_hull_coordinate_operands():
    """v1.10: convex-hull of raw coordinate points → a free filled area when the
    region is not a named substrate entity (EEZ, no-fly, sub-national mosaic)."""
    resolver = _make_resolver()
    lr = LayerResolver([], resolver)
    zone = {
        "id": "blob",
        "type": "zone",
        "label": "L",
        "composition": {
            "operation": "convex-hull",
            "operands": [
                {"coordinates": [45.0, 14.0]},
                {"coordinates": [48.0, 16.0]},
                {"coordinates": [44.0, 18.0]},
                {"coordinates": [46.0, 13.0]},
            ],
        },
    }
    geoms = lr.resolve_zone_layer(zone)
    assert len(geoms) == 1
    assert not geoms[0].is_empty
    assert geoms[0].area > 0  # a real 2-D area, not a degenerate point/line


def test_layer_resolver_buffer_wrong_operand_count():
    """LayerResolver raises GeometryResolutionError when buffer has 2 operands."""
    resolver = _make_resolver()
    lr = LayerResolver([], resolver)
    zone = {
        "id": "z1",
        "type": "zone",
        "label": "L",
        "composition": {
            "operation": "buffer",
            "distance_m": 50000,
            "operands": [
                {"entity_ref": "entity:ITA"},
                {"entity_ref": "entity:FRA"},
            ],
        },
    }
    with pytest.raises(GeometryResolutionError, match="exactly 1 operand"):
        lr.resolve_zone_layer(zone)


def test_layer_resolver_buffer_missing_distance_m():
    """LayerResolver raises GeometryResolutionError when distance_m absent."""
    resolver = _make_resolver()
    lr = LayerResolver([], resolver)
    zone = {
        "id": "z1",
        "type": "zone",
        "label": "L",
        "composition": {
            "operation": "buffer",
            "operands": [{"entity_ref": "entity:ITA"}],
        },
    }
    with pytest.raises(GeometryResolutionError, match="distance_m"):
        lr.resolve_zone_layer(zone)


# ---------------------------------------------------------------------------
# 12. End-to-end render
# ---------------------------------------------------------------------------


def test_e2e_render_buffer_zone(tmp_path):
    """Full pipeline renders a document with composition:buffer without error."""
    import yaml
    from gesta_renderer.pipeline import render_map

    doc_str = """
gesta_version: "1.0"
format_type: map
id: e2e-buffer-test
class: gesta-core/bare@1.0
metadata:
  title: "Buffer E2E Test"
  authors: ["Test"]
  publication_date: "2026-01-01"
  language: en
  temporal_reference:
    type: instant
    value: "2026-01-01"
map_region:
  basemap:
    extent:
      bbox: [6.0, 36.0, 19.0, 48.0]
    projection:
      type: mercator
    substrate:
      base: natural-earth-110m
  layers:
    - id: italy-buffer
      type: zone
      subtype: influence-sphere
      label: "Italy + 50km"
      composition:
        operation: buffer
        distance_m: 50000
        operands:
          - entity_ref: "entity:ITA"
      style:
        fill: "#cc4444"
        fill_opacity: 0.3
"""
    result = render_map(doc_str, input_mode="strict", scan=False)
    assert result.result.figure is not None
    assert result.summary["layers_rendered"] >= 1

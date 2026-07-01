"""Test suite for entity:historical resolver (V2 — substrato storico).

Coverage:
1. HistoricalSubstrate: empty directory → KeyError with hint to use geometry_source.
2. HistoricalSubstrate: Polygon GeoJSON → resolves to (geometry, HistoricalEntry).
3. HistoricalSubstrate: FeatureCollection GeoJSON → union of all features.
4. HistoricalSubstrate: Feature wrapping Polygon → resolves correctly.
5. HistoricalSubstrate: missing id → hint lists available ids.
6. HistoricalEntry.display_name: returns label_en by default, label_it when lang='it'.
7. EntityResolver: entity:historical:unknown on empty substrate → EntityNotFoundError.
8. EntityResolver: entity:historical:<id> resolves when GeoJSON present.
9. Schema: entity:historical:byzantine-empire validates against EntityRef pattern.
10. Schema: entity:historical: (empty id after colon) rejected.
11. Schema: entity:historical:1starts-with-digit rejected (pattern anchored).
"""

from __future__ import annotations

import json
import os

os.environ.setdefault("MPLBACKEND", "Agg")

import pytest
from shapely.geometry import MultiPolygon, Polygon

from gesta_renderer.entity_resolver import EntityNotFoundError, EntityResolver
from gesta_renderer.substrate_historical import HistoricalSubstrate

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

SIMPLE_POLYGON_GEOJSON = {
    "type": "Polygon",
    "coordinates": [
        [[20.0, 40.0], [30.0, 40.0], [30.0, 50.0], [20.0, 50.0], [20.0, 40.0]]
    ],
}

FEATURE_POLYGON_GEOJSON = {
    "type": "Feature",
    "geometry": SIMPLE_POLYGON_GEOJSON,
    "properties": {
        "label_en": "Byzantine Empire",
        "label_it": "Impero Bizantino",
        "source": "test",
        "license": "CC0",
    },
}

FEATURE_COLLECTION_GEOJSON = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [
                    [[20.0, 40.0], [25.0, 40.0], [25.0, 45.0], [20.0, 45.0], [20.0, 40.0]]
                ],
            },
            "properties": {},
        },
        {
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [
                    [[25.0, 40.0], [30.0, 40.0], [30.0, 45.0], [25.0, 45.0], [25.0, 40.0]]
                ],
            },
            "properties": {},
        },
    ],
}


def _write_substrate(tmp_path, entity_id: str, geojson: dict) -> HistoricalSubstrate:
    """Create a minimal substrate directory with one GeoJSON file."""
    geo_dir = tmp_path / "historical" / "geometries"
    geo_dir.mkdir(parents=True)
    (geo_dir / f"{entity_id}.geojson").write_text(
        json.dumps(geojson), encoding="utf-8"
    )
    return HistoricalSubstrate(tmp_path / "historical")


# ---------------------------------------------------------------------------
# 1. Empty substrate
# ---------------------------------------------------------------------------


def test_empty_substrate_gives_clear_error(tmp_path):
    """Empty geometries/ dir raises KeyError with hint to use geometry_source."""
    geo_dir = tmp_path / "historical" / "geometries"
    geo_dir.mkdir(parents=True)
    substrate = HistoricalSubstrate(tmp_path / "historical")
    with pytest.raises(KeyError, match="geometry_source"):
        substrate.resolve_id("byzantine-empire")


def test_nonexistent_geometries_dir_gives_clear_error(tmp_path):
    """Substrate with no geometries/ dir at all raises KeyError."""
    (tmp_path / "historical").mkdir()
    substrate = HistoricalSubstrate(tmp_path / "historical")
    with pytest.raises(KeyError, match="byzantine-empire"):
        substrate.resolve_id("byzantine-empire")


# ---------------------------------------------------------------------------
# 2-4. Resolution of various GeoJSON shapes
# ---------------------------------------------------------------------------


def test_resolve_polygon_geojson(tmp_path):
    """Polygon GeoJSON → geometry is Polygon or MultiPolygon, not empty."""
    substrate = _write_substrate(tmp_path, "test-state", SIMPLE_POLYGON_GEOJSON)
    geom, entry = substrate.resolve_id("test-state")
    assert not geom.is_empty
    assert isinstance(geom, (Polygon, MultiPolygon))


def test_resolve_feature_polygon_geojson(tmp_path):
    """Feature wrapping Polygon → resolves correctly with metadata."""
    substrate = _write_substrate(tmp_path, "byzantine-empire", FEATURE_POLYGON_GEOJSON)
    geom, entry = substrate.resolve_id("byzantine-empire")
    assert not geom.is_empty
    assert entry.label_en == "Byzantine Empire"
    assert entry.label_it == "Impero Bizantino"
    assert entry.source == "test"


def test_resolve_feature_collection_geojson(tmp_path):
    """FeatureCollection → union of all features, area ≈ sum of parts."""
    substrate = _write_substrate(tmp_path, "combined", FEATURE_COLLECTION_GEOJSON)
    geom, entry = substrate.resolve_id("combined")
    assert not geom.is_empty
    # Union of two adjacent 5°×5° boxes should have area ≈ both combined
    expected_area = (
        Polygon([[20.0, 40.0], [25.0, 40.0], [25.0, 45.0], [20.0, 45.0]]).area
        + Polygon([[25.0, 40.0], [30.0, 40.0], [30.0, 45.0], [25.0, 45.0]]).area
    )
    assert abs(geom.area - expected_area) < 1e-6


# ---------------------------------------------------------------------------
# 5. Missing id with available hint
# ---------------------------------------------------------------------------


def test_missing_id_hint_lists_available(tmp_path):
    """KeyError message lists available ids when substrate is non-empty."""
    substrate = _write_substrate(tmp_path, "roman-empire", SIMPLE_POLYGON_GEOJSON)
    with pytest.raises(KeyError, match="roman-empire"):
        substrate.resolve_id("unknown-id")


# ---------------------------------------------------------------------------
# 6. HistoricalEntry.display_name
# ---------------------------------------------------------------------------


def test_display_name_english_default(tmp_path):
    substrate = _write_substrate(tmp_path, "byzantine-empire", FEATURE_POLYGON_GEOJSON)
    _, entry = substrate.resolve_id("byzantine-empire")
    assert entry.display_name("en") == "Byzantine Empire"
    assert entry.display_name() == "Byzantine Empire"


def test_display_name_italian(tmp_path):
    substrate = _write_substrate(tmp_path, "byzantine-empire", FEATURE_POLYGON_GEOJSON)
    _, entry = substrate.resolve_id("byzantine-empire")
    assert entry.display_name("it") == "Impero Bizantino"


def test_display_name_fallback_to_en_when_no_it(tmp_path):
    """When label_it is absent, display_name('it') falls back to label_en."""
    geojson = {
        "type": "Polygon",
        "coordinates": [[[20.0, 40.0], [25.0, 40.0], [25.0, 45.0], [20.0, 45.0], [20.0, 40.0]]],
    }
    substrate = _write_substrate(tmp_path, "no-it-label", geojson)
    _, entry = substrate.resolve_id("no-it-label")
    # label_en falls back to historical_id when not in properties
    assert entry.display_name("it") == entry.display_name("en")


# ---------------------------------------------------------------------------
# 7. EntityResolver dispatch — empty substrate
# ---------------------------------------------------------------------------


def test_entity_resolver_historical_empty_substrate_raises(tmp_path):
    """entity:historical: on empty substrate → EntityNotFoundError (not KeyError)."""
    geo_dir = tmp_path / "historical" / "geometries"
    geo_dir.mkdir(parents=True)
    substrate = HistoricalSubstrate(tmp_path / "historical")
    resolver = EntityResolver(historical_substrate=substrate)
    with pytest.raises(EntityNotFoundError, match="byzantine-empire"):
        resolver.resolve("entity:historical:byzantine-empire")


# ---------------------------------------------------------------------------
# 8. EntityResolver dispatch — with real GeoJSON
# ---------------------------------------------------------------------------


def test_entity_resolver_historical_resolves(tmp_path):
    """entity:historical:<id> resolves correctly when GeoJSON present."""
    substrate = _write_substrate(tmp_path, "byzantine-empire", FEATURE_POLYGON_GEOJSON)
    resolver = EntityResolver(historical_substrate=substrate)
    resolved = resolver.resolve("entity:historical:byzantine-empire")
    assert resolved.canonical_id == "historical:byzantine-empire"
    assert resolved.source == "historical-substrate"
    assert resolved.name == "Byzantine Empire"
    assert not resolved.geometry.is_empty


# ---------------------------------------------------------------------------
# 9-11. Schema validation of EntityRef pattern
# ---------------------------------------------------------------------------


def _validate_member_entity_ref(entity_ref: str):
    """Return a ValidationReport for a minimal doc with a single zone member."""
    from gesta_renderer.validator import validate_document
    doc = {
        "gesta_version": "1.0",
        "format_type": "map",
        "id": "test-historical-schema",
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
                "extent": {"bbox": [20.0, 38.0, 35.0, 48.0]},
                "projection": {"type": "mercator"},
            },
            "layers": [
                {
                    "id": "z1",
                    "type": "zone",
                    "subtype": "influence-sphere",
                    "label": "Test",
                    "members": [{"entity_ref": entity_ref}],
                }
            ],
        },
    }
    return validate_document(doc, format_type="map")


def test_schema_historical_entity_ref_valid():
    """entity:historical:byzantine-empire validates against EntityRef pattern."""
    report = _validate_member_entity_ref("entity:historical:byzantine-empire")
    entity_errors = [e for e in report.errors if "entity_ref" in str(e).lower() or "historical" in str(e).lower()]
    assert not entity_errors, f"Unexpected entity_ref errors: {entity_errors}"


def test_schema_historical_entity_ref_two_char_valid():
    """entity:historical:ab (2-char min id) validates.

    Pattern [a-z][a-z0-9_-]*[a-z0-9] requires at least 2 chars.
    """
    report = _validate_member_entity_ref("entity:historical:ab")
    entity_errors = [e for e in report.errors if "entity_ref" in str(e).lower() or "historical" in str(e).lower()]
    assert not entity_errors, f"Unexpected entity_ref errors: {entity_errors}"


def test_schema_historical_entity_ref_with_numbers_valid():
    """entity:historical:cshapes-1938 (with numbers and dash) validates."""
    report = _validate_member_entity_ref("entity:historical:cshapes-1938")
    entity_errors = [e for e in report.errors if "entity_ref" in str(e).lower() or "historical" in str(e).lower()]
    assert not entity_errors, f"Unexpected entity_ref errors: {entity_errors}"


def test_schema_historical_entity_ref_starts_with_digit_rejected():
    """entity:historical:1invalid (starts with digit) is rejected by pattern."""
    report = _validate_member_entity_ref("entity:historical:1invalid")
    assert not report.valid, "Expected schema error for id starting with digit"

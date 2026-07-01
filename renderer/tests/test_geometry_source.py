"""Test suite for geometry_source (V2 — Livello A architettura storica).

Coverage:
1. load_geojson_geometry with path — Polygon GeoJSON file.
2. load_geojson_geometry with path — FeatureCollection, multiple features unioned.
3. load_geojson_geometry with path — Feature wrapping a MultiPolygon.
4. load_geojson_geometry with path — missing file → GeometrySourceError.
5. load_geojson_geometry with session stub → GeometrySourceError (not available standalone).
6. load_geojson_geometry with non-polygon geometry → GeometrySourceError.
7. Schema validation: zone with geometry_source validates OK.
8. Schema validation: zone with members + geometry_source rejected.
9. Schema validation: zone with no geometry field rejected with human-readable message.
10. End-to-end render: document with geometry_source.path renders without error.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

os.environ.setdefault("MPLBACKEND", "Agg")

import pytest

from gesta_renderer.geometry.geosource import GeometrySourceError, load_geojson_geometry

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

SIMPLE_POLYGON = {
    "type": "Polygon",
    "coordinates": [[[10.0, 40.0], [20.0, 40.0], [20.0, 50.0], [10.0, 50.0], [10.0, 40.0]]],
}

FEATURE_COLLECTION_TWO_POLYS = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[10.0, 40.0], [15.0, 40.0], [15.0, 45.0], [10.0, 45.0], [10.0, 40.0]]],
            },
            "properties": {},
        },
        {
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[20.0, 40.0], [25.0, 40.0], [25.0, 45.0], [20.0, 45.0], [20.0, 40.0]]],
            },
            "properties": {},
        },
    ],
}

FEATURE_MULTIPOLYGON = {
    "type": "Feature",
    "geometry": {
        "type": "MultiPolygon",
        "coordinates": [
            [[[10.0, 40.0], [15.0, 40.0], [15.0, 45.0], [10.0, 45.0], [10.0, 40.0]]],
            [[[20.0, 40.0], [25.0, 40.0], [25.0, 45.0], [20.0, 45.0], [20.0, 40.0]]],
        ],
    },
    "properties": {},
}

LINESTRING_ONLY = {
    "type": "Feature",
    "geometry": {
        "type": "LineString",
        "coordinates": [[10.0, 40.0], [20.0, 50.0]],
    },
    "properties": {},
}

FEATURE_COLLECTION_NO_POLYS = {
    "type": "FeatureCollection",
    "features": [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [15.0, 42.0]}, "properties": {}},
    ],
}


@pytest.fixture()
def tmp_geojson(tmp_path):
    """Helper: write a GeoJSON dict to a temp file and return its path."""
    def _write(data: dict, name: str = "test.geojson") -> Path:
        p = tmp_path / name
        p.write_text(json.dumps(data), encoding="utf-8")
        return p
    return _write


# ---------------------------------------------------------------------------
# Unit tests — load_geojson_geometry
# ---------------------------------------------------------------------------


def test_load_polygon_from_path(tmp_geojson):
    """1 — simple Polygon GeoJSON file → Shapely Polygon."""
    p = tmp_geojson(SIMPLE_POLYGON)
    from shapely.geometry import Polygon
    geom = load_geojson_geometry({"path": str(p)})
    assert isinstance(geom, Polygon)
    assert geom.area > 0


def test_load_feature_collection_union(tmp_geojson):
    """2 — FeatureCollection with two Polygons → unioned geometry covering both."""
    from shapely.geometry import Point
    p = tmp_geojson(FEATURE_COLLECTION_TWO_POLYS)
    geom = load_geojson_geometry({"path": str(p)})
    assert geom.area > 0
    assert geom.contains(Point(12.0, 42.0))
    assert geom.contains(Point(22.0, 42.0))


def test_load_feature_multipolygon(tmp_geojson):
    """3 — Feature wrapping a MultiPolygon → Shapely MultiPolygon."""
    from shapely.geometry import MultiPolygon
    p = tmp_geojson(FEATURE_MULTIPOLYGON)
    geom = load_geojson_geometry({"path": str(p)})
    assert isinstance(geom, MultiPolygon)


def test_missing_file_raises(tmp_path):
    """4 — path to non-existent file → GeometrySourceError."""
    missing = str(tmp_path / "does-not-exist.geojson")
    with pytest.raises(GeometrySourceError, match="not found"):
        load_geojson_geometry({"path": missing})


def test_session_without_store_raises():
    """5 — session source with no session_store → actionable GeometrySourceError (V3)."""
    with pytest.raises(GeometrySourceError, match="session_store"):
        load_geojson_geometry({"session": "my-upload.geojson"})


def test_session_with_store_resolves():
    """5b — session key present in the host-supplied store → resolves the geometry."""
    geojson = {"type": "Polygon",
               "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]]}
    geom = load_geojson_geometry(
        {"session": "up"}, session_store={"up": geojson}
    )
    assert not geom.is_empty


def test_session_missing_key_raises():
    """5c — session key absent from a non-empty store → clear error naming the key."""
    with pytest.raises(GeometrySourceError, match="not in session_store"):
        load_geojson_geometry({"session": "missing"}, session_store={"other": {}})


# ---------------------------------------------------------------------------
# URL loader (mocked — no real network)
# ---------------------------------------------------------------------------


class _FakeResponse:
    """Minimal context-manager stand-in for urllib's HTTPResponse."""

    def __init__(self, payload: bytes):
        self._payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self._payload


def test_load_polygon_from_url(monkeypatch):
    """11 — geometry_source.url fetches GeoJSON over HTTP (mocked) → Polygon."""
    from shapely.geometry import Polygon
    import urllib.request

    captured = {}

    def fake_urlopen(url, timeout=None):
        captured["url"] = url
        captured["timeout"] = timeout
        return _FakeResponse(json.dumps(SIMPLE_POLYGON).encode("utf-8"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    geom = load_geojson_geometry({"url": "https://example.org/zone.geojson"})
    assert isinstance(geom, Polygon)
    assert geom.area > 0
    assert captured["url"] == "https://example.org/zone.geojson"
    assert captured["timeout"] == 15


def test_load_feature_collection_from_url(monkeypatch):
    """11b — URL returning a FeatureCollection is unioned like the path loader."""
    from shapely.geometry import Point
    import urllib.request

    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda url, timeout=None: _FakeResponse(
            json.dumps(FEATURE_COLLECTION_TWO_POLYS).encode("utf-8")
        ),
    )
    geom = load_geojson_geometry({"url": "https://example.org/fc.geojson"})
    assert geom.contains(Point(12.0, 42.0))
    assert geom.contains(Point(22.0, 42.0))


def test_url_network_error_raises(monkeypatch):
    """11c — network failure → GeometrySourceError (no silent failure)."""
    import urllib.error
    import urllib.request

    def boom(url, timeout=None):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", boom)
    with pytest.raises(GeometrySourceError, match="fetch failed"):
        load_geojson_geometry({"url": "https://example.org/down.geojson"})


def test_url_invalid_json_raises(monkeypatch):
    """11d — URL returning non-JSON → GeometrySourceError."""
    import urllib.request

    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda url, timeout=None: _FakeResponse(b"<html>not geojson</html>"),
    )
    with pytest.raises(GeometrySourceError, match="not valid JSON"):
        load_geojson_geometry({"url": "https://example.org/bad.geojson"})


def test_empty_source_raises():
    """no path/url/session key → GeometrySourceError listing the options."""
    with pytest.raises(GeometrySourceError, match="exactly one of"):
        load_geojson_geometry({})


def test_non_polygon_feature_raises(tmp_geojson):
    """6 — Feature with LineString → GeometrySourceError (not areale)."""
    p = tmp_geojson(LINESTRING_ONLY)
    with pytest.raises(GeometrySourceError, match="not Polygon/MultiPolygon"):
        load_geojson_geometry({"path": str(p)})


def test_feature_collection_no_polys_raises(tmp_geojson):
    """6b — FeatureCollection with only Point features → GeometrySourceError."""
    p = tmp_geojson(FEATURE_COLLECTION_NO_POLYS)
    with pytest.raises(GeometrySourceError, match="no Polygon/MultiPolygon"):
        load_geojson_geometry({"path": str(p)})


def test_relative_path_resolves_with_base_dir(tmp_geojson):
    """path relative to base_dir resolves correctly."""
    p = tmp_geojson(SIMPLE_POLYGON, name="relative.geojson")
    from shapely.geometry import Polygon
    geom = load_geojson_geometry({"path": "relative.geojson"}, base_dir=str(p.parent))
    assert isinstance(geom, Polygon)


# ---------------------------------------------------------------------------
# Schema validation
# ---------------------------------------------------------------------------


def test_schema_accepts_geometry_source():
    """7 — zone with geometry_source.path validates against schema."""
    from gesta_renderer.validator import validate_document
    doc = {
        "gesta_version": "1.0",
        "class": "generic-analytic",
        "metadata": {"title": "Test", "temporal_reference": {"type": "approximate", "value": "2024"}},
        "map_region": {
            "basemap": {
                "extent": {"bbox": [0, 30, 40, 60]},
                "projection": {"type": "mercator"},
            },
            "layers": [
                {
                    "id": "zone-test",
                    "type": "zone",
                    "subtype": "political-de-facto",
                    "label": "Test zone",
                    "geometry_source": {"path": "/tmp/test.geojson"},
                }
            ],
        },
    }
    report = validate_document(doc, format_type="map")
    # Schema should not produce a oneOf error for geometry_source
    oneOf_errors = [e for e in report.errors if "geometry_source" in str(e) or "oneOf" in str(e).lower()]
    assert not oneOf_errors, f"Unexpected schema errors: {oneOf_errors}"


def test_schema_rejects_members_and_geometry_source():
    """8 — zone with both members and geometry_source → validation error."""
    from gesta_renderer.validator import validate_document
    doc = {
        "gesta_version": "1.0",
        "class": "generic-analytic",
        "metadata": {"title": "Test", "temporal_reference": {"type": "approximate", "value": "2024"}},
        "map_region": {
            "basemap": {
                "extent": {"bbox": [0, 30, 40, 60]},
                "projection": {"type": "mercator"},
            },
            "layers": [
                {
                    "id": "zone-test",
                    "type": "zone",
                    "subtype": "political-de-facto",
                    "members": [{"entity_ref": "entity:ITA"}],
                    "geometry_source": {"path": "/tmp/test.geojson"},
                }
            ],
        },
    }
    report = validate_document(doc, format_type="map")
    assert not report.valid
    assert any("zone-test" in str(e) for e in report.errors)


def test_validator_message_includes_geometry_source():
    """9 — zone with no geometry field → human-readable message mentions geometry_source."""
    from gesta_renderer.validator import validate_document
    doc = {
        "gesta_version": "1.0",
        "class": "generic-analytic",
        "metadata": {"title": "Test", "temporal_reference": {"type": "approximate", "value": "2024"}},
        "map_region": {
            "basemap": {
                "extent": {"bbox": [0, 30, 40, 60]},
                "projection": {"type": "mercator"},
            },
            "layers": [
                {
                    "id": "zone-no-geom",
                    "type": "zone",
                    "subtype": "political-de-facto",
                }
            ],
        },
    }
    report = validate_document(doc, format_type="map")
    assert not report.valid
    combined = " ".join(str(e) for e in report.errors)
    assert "geometry_source" in combined


# ---------------------------------------------------------------------------
# End-to-end render
# ---------------------------------------------------------------------------


def test_render_with_geometry_source_path(tmp_geojson):
    """10 — full pipeline render with geometry_source.path (simple Polygon zone)."""
    import yaml
    from gesta_renderer.pipeline import render_map

    geojson_path = tmp_geojson(SIMPLE_POLYGON, name="zone-geom.geojson")

    doc_str = f"""
gesta_version: "1.0"
format_type: map
id: geosource-test-doc
class: gesta-core/bare@1.0
metadata:
  title: "Geometry Source Test"
  authors: ["test"]
  publication_date: "2026-06-09"
  language: "en"
  temporal_reference:
    type: instant
    value: "2024-01-01"
map_region:
  basemap:
    extent:
      bbox: [0.0, 35.0, 30.0, 55.0]
    projection:
      type: mercator
    substrate:
      base: natural-earth-110m
  layers:
    - id: zone-geosource
      type: zone
      subtype: influence-sphere
      label: "Test Zone"
      geometry_source:
        path: "{geojson_path}"
      style:
        fill: "#4a90d9"
        fill_opacity: 0.4
"""
    result = render_map(doc_str, input_mode="strict", scan=False)
    assert result.result.figure is not None
    assert result.summary["layers_rendered"] >= 1

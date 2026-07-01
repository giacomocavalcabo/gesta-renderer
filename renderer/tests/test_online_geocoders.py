"""Tests for the online geocoding providers (Nominatim / Pelias).

Network-free: urllib.request.urlopen is monkeypatched. These providers are
SNAPSHOT-ONLY (never wired into the render-time cascade) — they resolve
entity:geo:name:<query> into a Point for the `gesta geocode` snapshot step.
"""

from __future__ import annotations

import json
import os

os.environ.setdefault("MPLBACKEND", "Agg")

import pytest

from gesta_renderer.geocoding_providers import (
    NominatimProvider,
    PeliasProvider,
    parse_geo_query,
)


class _FakeResp:
    def __init__(self, payload: bytes):
        self._p = payload

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._p


def _patch_urlopen(monkeypatch, payload: dict, capture: dict | None = None):
    import urllib.request

    def fake(req, timeout=None, **kwargs):  # **kwargs absorbs context= (SSL)
        if capture is not None:
            capture["url"] = req.full_url if hasattr(req, "full_url") else req
            capture["ua"] = req.headers.get("User-agent") if hasattr(req, "headers") else None
            capture["timeout"] = timeout
        return _FakeResp(json.dumps(payload).encode("utf-8"))

    monkeypatch.setattr(urllib.request, "urlopen", fake)


# ---------------------------------------------------------------------------
# parse_geo_query
# ---------------------------------------------------------------------------


def test_parse_geo_query():
    assert parse_geo_query("entity:geo:name:Timbuktu") == "Timbuktu"
    assert parse_geo_query("entity:geo:Timbuktu") == "Timbuktu"
    assert parse_geo_query("entity:ITA") is None
    assert parse_geo_query("entity:geonames:name:Paris") is None
    assert parse_geo_query("entity:geo:name:   ") is None


# ---------------------------------------------------------------------------
# Nominatim
# ---------------------------------------------------------------------------


def test_nominatim_resolves_point(monkeypatch):
    from shapely.geometry import Point

    capture: dict = {}
    _patch_urlopen(monkeypatch, [
        {"lon": "-3.0074", "lat": "16.7666", "display_name": "Timbuktu, Mali",
         "importance": 0.72},
    ], capture)
    prov = NominatimProvider()
    res = prov.resolve("entity:geo:name:Timbuktu")
    assert res is not None
    assert isinstance(res.geometry, Point)
    assert round(res.geometry.x, 3) == -3.007
    assert round(res.geometry.y, 3) == 16.767
    assert res.source == "nominatim"
    assert res.confidence == pytest.approx(0.72)
    assert "Timbuktu" in res.name
    # request carried an identifying User-Agent (Nominatim policy)
    assert capture["ua"] and "GestaMaps" in capture["ua"]


def test_nominatim_skips_non_geo_ref(monkeypatch):
    # Should not even hit the network for a non-geo ref.
    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no network")))
    assert NominatimProvider().resolve("entity:ITA") is None


def test_nominatim_empty_result(monkeypatch):
    _patch_urlopen(monkeypatch, [])
    assert NominatimProvider().resolve("entity:geo:name:Nowhereville") is None


# ---------------------------------------------------------------------------
# Pelias
# ---------------------------------------------------------------------------


def test_pelias_resolves_point(monkeypatch):
    _patch_urlopen(monkeypatch, {
        "features": [
            {
                "geometry": {"type": "Point", "coordinates": [2.3514, 48.8575]},
                "properties": {"label": "Paris, France", "confidence": 0.95},
            }
        ]
    })
    res = PeliasProvider(api_key="x").resolve("entity:geo:name:Paris")
    assert res is not None
    assert round(res.geometry.x, 3) == 2.351
    assert res.source == "pelias"
    assert res.confidence == pytest.approx(0.95)


def test_pelias_no_features(monkeypatch):
    _patch_urlopen(monkeypatch, {"features": []})
    assert PeliasProvider().resolve("entity:geo:name:Nowhere") is None


# ---------------------------------------------------------------------------
# Registry + isolation from render-time cascade
# ---------------------------------------------------------------------------


def test_providers_registered():
    from gesta_renderer.geocoding_providers import create_geocoding_provider
    assert create_geocoding_provider("nominatim").name == "nominatim"
    assert create_geocoding_provider("pelias", api_key="k").name == "pelias"


def test_online_providers_not_in_default_cascade(tmp_path):
    """Online geocoders must NOT be auto-wired into render-time resolution."""
    from gesta_renderer.geocoding_providers import default_geocoding_providers
    provs = default_geocoding_providers(substrates_root=tmp_path)
    names = {p.name for p in provs}
    assert "nominatim" not in names
    assert "pelias" not in names


def test_unsnapshotted_geo_ref_gives_actionable_error():
    """A render-time entity:geo: ref (no online provider wired) → clear hint."""
    from gesta_renderer.entity_resolver import EntityNotFoundError, EntityResolver

    resolver = EntityResolver()  # offline default cascade, no online provider
    with pytest.raises(EntityNotFoundError, match="gesta geocode"):
        resolver.resolve("entity:geo:name:Timbuktu")


def test_geo_ref_still_resolves_when_online_provider_wired(monkeypatch):
    """If an online provider IS explicitly wired into the cascade, geo: resolves."""
    from gesta_renderer.entity_resolver import EntityResolver

    _patch_urlopen(monkeypatch, [
        {"lon": "-3.0", "lat": "16.77", "display_name": "Timbuktu, Mali", "importance": 0.7},
    ])
    resolver = EntityResolver(fallback_providers=[NominatimProvider()])
    res = resolver.resolve("entity:geo:name:Timbuktu")
    assert res.provider_name == "nominatim"
    assert round(res.geometry.y, 2) == 16.77


def test_schema_accepts_geo_ref():
    from gesta_renderer.validator import validate_document
    import yaml
    doc = yaml.safe_load("""
gesta_version: "1.0"
format_type: map
id: geo-ref-test
class: gesta-core/bare@1.0
metadata:
  title: "Geo ref"
  authors: ["t"]
  publication_date: "2026-06-10"
  language: "en"
  temporal_reference: {type: instant, value: "2024-01-01"}
map_region:
  basemap:
    extent: {bbox: [-12, 35, 30, 60]}
    projection: {type: mercator}
  layers:
    - id: m1
      type: marker
      subtype: city-other
      label: "Timbuktu"
      position: {entity_ref: "entity:geo:name:Timbuktu"}
""")
    report = validate_document(doc, format_type="map")
    assert report.valid, f"unexpected errors: {list(report.errors)}"

"""Tests for the geocoding snapshot (DSL rewrite). Network-free: a fake provider.

Verifies that online toponyms are materialised into explicit coordinates + per-node
source, that only point anchors (not zone members) are touched, that auto-discovery
respects the offline resolver, and that low-confidence hits are gated.
"""

from __future__ import annotations

import os

os.environ.setdefault("MPLBACKEND", "Agg")

from shapely.geometry import Point

from gesta_renderer.entity_resolver import ResolvedEntity
from gesta_renderer.geocode_snapshot import geocode_document
from gesta_renderer.geocoding_providers import parse_geo_query


class _FakeProvider:
    """Resolves entity:geo:name:<q> from a fixed table; records calls."""
    name = "fake"

    def __init__(self, table, confidence=0.9):
        self.table = table
        self.confidence = confidence
        self.calls = []

    def resolve(self, entity_ref):
        q = parse_geo_query(entity_ref)
        self.calls.append(q)
        if q is None or q not in self.table:
            return None
        lon, lat = self.table[q]
        return ResolvedEntity(
            entity_ref=entity_ref, canonical_id=f"geo:{q}", source=self.name,
            geometry=Point(lon, lat), name=f"{q} (resolved)",
            provider_name=self.name, confidence=self.confidence,
        )


def _doc(layers):
    return {
        "gesta_version": "1.0",
        "format_type": "map",
        "id": "snap-test",
        "class": "gesta-core/bare@1.0",
        "metadata": {"title": "t", "temporal_reference": {"type": "instant", "value": "2024"}},
        "map_region": {
            "basemap": {"extent": {"bbox": [0, 0, 10, 10]}, "projection": {"type": "mercator"}},
            "layers": layers,
        },
    }


def test_marker_geo_ref_is_materialised():
    doc = _doc([
        {"id": "m1", "type": "marker", "subtype": "city-other", "label": "Timbuktu",
         "position": {"entity_ref": "entity:geo:name:Timbuktu"}},
    ])
    prov = _FakeProvider({"Timbuktu": (-3.0, 16.77)})
    new_doc, report = geocode_document(doc, prov, accessed="2026-06-10")

    m = new_doc["map_region"]["layers"][0]
    assert m["position"] == {"coordinates": [-3.0, 16.77]}
    assert m["source"]["name"] == "Timbuktu (resolved)"
    assert m["source"]["accessed"] == "2026-06-10"
    assert "fake" in m["source"]["note"]
    assert len(report.applied) == 1
    # input doc is untouched
    assert doc["map_region"]["layers"][0]["position"] == {"entity_ref": "entity:geo:name:Timbuktu"}


def test_line_anchors_materialised():
    doc = _doc([
        {"id": "l1", "type": "line", "subtype": "movement-arrow",
         "geometry": {
             "anchor_start": "entity:geo:name:Tehran",
             "anchor_end": "entity:geo:name:Damascus",
             "shape": "curved",
         }},
    ])
    prov = _FakeProvider({"Tehran": (51.4, 35.7), "Damascus": (36.3, 33.5)})
    new_doc, report = geocode_document(doc, prov)
    geom = new_doc["map_region"]["layers"][0]["geometry"]
    assert geom["anchor_start"] == {"coordinates": [51.4, 35.7]}
    assert geom["anchor_end"] == {"coordinates": [36.3, 33.5]}
    assert len(report.applied) == 2


def test_zone_members_never_geocoded():
    """A point can't fill an area — zone members must be left untouched."""
    doc = _doc([
        {"id": "z1", "type": "zone", "subtype": "political-de-facto", "label": "X",
         "members": [{"entity_ref": "entity:geo:name:Atlantis"}]},
    ])
    prov = _FakeProvider({"Atlantis": (0.0, 0.0)})
    new_doc, report = geocode_document(doc, prov)
    assert new_doc["map_region"]["layers"][0]["members"][0] == {"entity_ref": "entity:geo:name:Atlantis"}
    assert report.proposals == []
    assert prov.calls == []  # provider never even consulted for zone members


def test_not_found_reported_not_applied():
    doc = _doc([
        {"id": "m1", "type": "marker", "subtype": "city-other",
         "position": {"entity_ref": "entity:geo:name:Nowhereville"}},
    ])
    prov = _FakeProvider({})  # empty table → None
    new_doc, report = geocode_document(doc, prov)
    assert report.applied == []
    assert report.not_found == [("m1", "entity:geo:name:Nowhereville")]
    # anchor left as-is
    assert new_doc["map_region"]["layers"][0]["position"] == {"entity_ref": "entity:geo:name:Nowhereville"}


def test_low_confidence_is_gated():
    doc = _doc([
        {"id": "m1", "type": "marker", "subtype": "city-other",
         "position": {"entity_ref": "entity:geo:name:Springfield"}},
    ])
    prov = _FakeProvider({"Springfield": (-89.6, 39.8)}, confidence=0.3)
    new_doc, report = geocode_document(doc, prov, min_confidence=0.6)
    assert len(report.proposals) == 1
    assert report.applied == []  # below threshold → reported but not written
    assert "confidence" in report.proposals[0].reason
    assert new_doc["map_region"]["layers"][0]["position"] == {"entity_ref": "entity:geo:name:Springfield"}


def test_explicit_ref_needs_no_resolver():
    """entity:geo: refs are geocoded even without a resolver (explicit opt-in)."""
    doc = _doc([
        {"id": "m1", "type": "marker", "subtype": "city-other",
         "position": {"entity_ref": "entity:geo:name:Oslo"}},
    ])
    prov = _FakeProvider({"Oslo": (10.7, 59.9)})
    _new, report = geocode_document(doc, prov, resolver=None)
    assert len(report.applied) == 1


def test_auto_discovery_skips_offline_resolvable():
    """In auto mode, a name-ref that resolves offline is NOT geocoded online."""
    class _Resolver:
        def resolve(self, ref):
            if "Paris" in ref:
                return ResolvedEntity(ref, "FR-75", "geonames-local", Point(2.35, 48.85))
            from gesta_renderer.entity_resolver import EntityNotFoundError
            raise EntityNotFoundError(ref)

    doc = _doc([
        {"id": "m1", "type": "marker", "subtype": "city-other",
         "position": {"entity_ref": "entity:geonames:name:Paris"}},
        {"id": "m2", "type": "marker", "subtype": "city-other",
         "position": {"entity_ref": "entity:geonames:name:Carthage"}},
    ])
    prov = _FakeProvider({"Carthage": (10.32, 36.85)})
    new_doc, report = geocode_document(doc, prov, resolver=_Resolver())
    # Paris resolves offline → untouched; Carthage doesn't → geocoded online.
    assert new_doc["map_region"]["layers"][0]["position"] == {"entity_ref": "entity:geonames:name:Paris"}
    assert new_doc["map_region"]["layers"][1]["position"] == {"coordinates": [10.32, 36.85]}
    assert [p.layer_id for p in report.applied] == ["m2"]


def test_no_resolver_means_only_explicit():
    """Without a resolver, name-bearing non-geo refs are left alone."""
    doc = _doc([
        {"id": "m1", "type": "marker", "subtype": "city-other",
         "position": {"entity_ref": "entity:geonames:name:Carthage"}},
    ])
    prov = _FakeProvider({"Carthage": (10.32, 36.85)})
    new_doc, report = geocode_document(doc, prov, resolver=None)
    assert report.proposals == []
    assert new_doc["map_region"]["layers"][0]["position"] == {"entity_ref": "entity:geonames:name:Carthage"}


class _KindProvider:
    """Resolver that also carries OSM-style feature_kind, and supports a retry list."""
    name = "fake-kind"

    def __init__(self, table):  # table: query -> (lon, lat, kind)
        self.table = table
        self.calls = []

    def resolve(self, entity_ref):
        q = parse_geo_query(entity_ref)
        self.calls.append(q)
        if q is None or q not in self.table:
            return None
        lon, lat, kind = self.table[q]
        return ResolvedEntity(
            entity_ref=entity_ref, canonical_id=f"geo:{q}", source=self.name,
            geometry=Point(lon, lat), name=f"{q} (resolved)", provider_name=self.name,
            confidence=0.9, feature_kind=kind,
        )


def test_drop_area_features_removes_area_markers():
    """A marker resolving to a country/sea is removed (false-positive), a city kept."""
    doc = _doc([
        {"id": "m1", "type": "marker", "subtype": "city-other", "label": "Damasco",
         "position": {"entity_ref": "entity:geo:name:Damasco"}},
        {"id": "m2", "type": "marker", "subtype": "city-other", "label": "Russia",
         "position": {"entity_ref": "entity:geo:name:Russia"}},
        {"id": "m3", "type": "marker", "subtype": "city-other", "label": "Mar Nero",
         "position": {"entity_ref": "entity:geo:name:Mar Nero"}},
    ])
    prov = _KindProvider({
        "Damasco": (36.3, 33.5, "city"),
        "Russia": (97.7, 64.7, "country"),
        "Mar Nero": (34.0, 43.9, "sea"),
    })
    new_doc, report = geocode_document(doc, prov, drop_area_features=True)
    labels = [L["label"] for L in new_doc["map_region"]["layers"]]
    assert labels == ["Damasco"]                       # the two areas removed
    assert {n for _id, n, _k in report.dropped_areas} == {"Russia", "Mar Nero"}
    # default (off) keeps them
    keep_doc, _ = geocode_document(doc, _KindProvider(prov.table))
    assert len(keep_doc["map_region"]["layers"]) == 3


def test_simplify_retry_resolves_verbose_name():
    """When the full toponym misses, a simplified retry resolves it (kept as a point)."""
    doc = _doc([
        {"id": "m1", "type": "marker", "subtype": "city-other", "label": "Bosforo",
         "position": {"entity_ref": "entity:geo:name:Stretti del Bosforo"}},
    ])
    prov = _KindProvider({"Bosforo": (29.0, 41.1, "strait")})  # only the short form resolves
    new_doc, report = geocode_document(doc, prov, drop_area_features=True)
    assert "Stretti del Bosforo" in prov.calls and "Bosforo" in prov.calls  # retried
    assert new_doc["map_region"]["layers"][0]["position"]["coordinates"]    # materialised
    assert report.not_found == []


def test_lines_with_area_endpoint_not_dropped():
    """Only markers are dropped — a line keeps its anchors even if one is an area."""
    doc = _doc([
        {"id": "l1", "type": "line", "subtype": "movement-arrow",
         "geometry": {"anchor_start": {"entity_ref": "entity:geo:name:Russia"},
                      "anchor_end": {"entity_ref": "entity:geo:name:Teheran"}}},
    ])
    prov = _KindProvider({"Russia": (97.7, 64.7, "country"), "Teheran": (51.4, 35.7, "city")})
    new_doc, report = geocode_document(doc, prov, drop_area_features=True)
    assert len(new_doc["map_region"]["layers"]) == 1   # line survives
    assert report.dropped_areas == []

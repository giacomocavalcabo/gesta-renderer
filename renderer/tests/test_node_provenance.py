"""Tests for per-node authorial provenance (§B.11 / Blocker 3).

A `source` field on zone/marker/line lets the DSL attribute the data/geometry of
an individual feature, distinct from document-level metadata.sources. The renderer
collects declared sources into result.node_sources, surfaced in the pipeline
summary under "node_sources".
"""

from __future__ import annotations

import os

os.environ.setdefault("MPLBACKEND", "Agg")


_HEADER = """
gesta_version: "1.0"
format_type: map
id: node-provenance-test
class: gesta-core/bare@1.0
metadata:
  title: "Node Provenance"
  authors: ["test"]
  publication_date: "2026-06-10"
  language: "en"
  temporal_reference:
    type: instant
    value: "2024-01-01"
map_region:
  basemap:
    extent:
      bbox: [-12.0, 35.0, 30.0, 60.0]
    projection:
      type: mercator
    substrate:
      base: natural-earth-110m
  layers:
"""


def test_schema_accepts_node_source_string_and_object():
    """A string source and a structured-object source both validate."""
    from gesta_renderer.validator import validate_document
    import yaml

    doc = yaml.safe_load(_HEADER + """
    - id: z1
      type: zone
      subtype: political-de-facto
      label: "A"
      members:
        - {entity_ref: "entity:FRA"}
      source: "CIA World Factbook 2024"
    - id: m1
      type: marker
      subtype: city-capital
      label: "Paris"
      position: {entity_ref: "entity:FRA"}
      source:
        name: "GeoNames"
        url: "https://www.geonames.org/"
        accessed: "2026-06-10"
    """)
    report = validate_document(doc, format_type="map")
    assert report.valid, f"unexpected schema errors: {list(report.errors)}"


def test_node_sources_collected_in_summary():
    """Declared per-node sources appear in the pipeline summary."""
    from gesta_renderer.pipeline import render_map

    doc = _HEADER + """
    - id: z1
      type: zone
      subtype: political-de-facto
      label: "France"
      members:
        - {entity_ref: "entity:FRA"}
      source: "Natural Earth + author estimate"
    - id: z2
      type: zone
      subtype: political-de-facto
      label: "Germany"
      members:
        - {entity_ref: "entity:DEU"}
    """
    result = render_map(doc, input_mode="strict", scan=False)
    node_sources = result.summary.get("node_sources", [])
    # Only z1 declared a source.
    assert len(node_sources) == 1
    assert node_sources[0]["layer_id"] == "z1"
    assert "Natural Earth" in node_sources[0]["source"]


def test_hand_authored_layers_emit_substrate_provenance():
    """Zone members + markers (not just data-layer) now record per-node substrate
    provenance in summary["provenance"] (§B.11 / Blocker 3, A2)."""
    from gesta_renderer.pipeline import render_map

    doc = _HEADER + """
    - id: z1
      type: zone
      subtype: political-de-facto
      label: "Bloc"
      members:
        - {entity_ref: "entity:FRA"}
        - {entity_ref: "entity:DEU"}
    - id: m1
      type: marker
      subtype: city-capital
      label: "Paris"
      position: {entity_ref: "entity:FRA"}
    """
    result = render_map(doc, input_mode="strict", scan=False)
    prov = result.summary["provenance"]
    refs = {(p["layer_id"], p["entity_ref"]) for p in prov}
    assert ("z1", "entity:FRA") in refs
    assert ("z1", "entity:DEU") in refs
    assert ("m1", "entity:FRA") in refs
    # every record names a substrate/provider
    for p in prov:
        assert p["source"] and p["provider"]


def test_geometry_source_zone_records_external_provenance(tmp_path):
    """A geometry_source zone records the external source, not a substrate."""
    import json
    from gesta_renderer.pipeline import render_map

    gj = tmp_path / "zone.geojson"
    gj.write_text(json.dumps({
        "type": "Polygon",
        "coordinates": [[[0, 40], [10, 40], [10, 50], [0, 50], [0, 40]]],
    }), encoding="utf-8")

    doc = _HEADER + f"""
    - id: zext
      type: zone
      subtype: influence-sphere
      label: "External"
      geometry_source:
        path: "{gj}"
    """
    result = render_map(doc, input_mode="strict", scan=False)
    prov = [p for p in result.summary["provenance"] if p["layer_id"] == "zext"]
    assert len(prov) == 1
    assert prov[0]["provider"] == "geometry_source"
    assert str(gj) in prov[0]["source"]


def test_no_source_means_empty_node_sources():
    """A doc with no per-node source yields an empty list, not an error."""
    from gesta_renderer.pipeline import render_map

    doc = _HEADER + """
    - id: z1
      type: zone
      subtype: political-de-facto
      label: "France"
      members:
        - {entity_ref: "entity:FRA"}
    """
    result = render_map(doc, input_mode="strict", scan=False)
    assert result.summary.get("node_sources", []) == []

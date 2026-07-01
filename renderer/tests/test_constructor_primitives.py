"""D5 — Test suite formale per Constructor Primitives (Linea 3).

15 test acceptance: 12 da MD §4 D5 + 3 per il pattern auto-detect
intermediate layers (D4-PoC-2). Copertura delle 4 nuove operations
(convex-hull, concave-hull, buffer-along-line, intersect) + DAG
ref:intra-doc (cycle detection, missing ref, memoization).

Pattern simmetrico a `test_geometry_construction.py` (Linea 1 D5) e
`test_entity_resolver_v03.py` (Linea 2 D4).
"""

from __future__ import annotations

import os

# Headless backend
os.environ.setdefault("MPLBACKEND", "Agg")

import jsonschema  # noqa: E402
import json  # noqa: E402
from pathlib import Path  # noqa: E402

import pyproj  # noqa: E402
import pytest  # noqa: E402
from shapely.geometry import LineString, MultiPolygon, Point, Polygon  # noqa: E402

from gesta_renderer.entity_resolver import (  # noqa: E402
    EntityResolutionError,
    EntityResolver,
)
from gesta_renderer.geometry import (  # noqa: E402
    CompositionError,
    GeometryResolutionError,
    LayerResolver,
    resolve_buffer_along_line,
    resolve_concave_hull,
    resolve_convex_hull,
)

GEOD = pyproj.Geod(ellps="WGS84")
_SCHEMA_PATH = (
    Path(__file__).resolve().parent.parent.parent
    / "format-spec" / "v1" / "map.schema.json"
)


@pytest.fixture(scope="module")
def schema_validator():
    with _SCHEMA_PATH.open() as f:
        schema = json.load(f)
    return jsonschema.Draft202012Validator(schema)


@pytest.fixture(scope="module")
def entity_resolver():
    return EntityResolver()


def _base_doc(layers):
    """Documento map base per i test schema-validation."""
    return {
        "gesta_version": "1.0", "format_type": "map", "id": "test-l3-d5",
        "class": "gesta-core/bare@1.0",
        "metadata": {
            "title": "T", "authors": ["A"], "publication_date": "2026-06-02",
            "language": "it",
            "temporal_reference": {"type": "instant", "value": "2026-06-02"},
        },
        "map_region": {
            "basemap": {"extent": {"viewport_template": "europe"}},
            "layers": layers,
        },
    }


# ===========================================================================
# Test 1-3 — Convex hull / Concave hull primitives
# ===========================================================================

def test_convex_hull_three_points_triangle():
    """MD §4 D5 #1: convex_hull(3 punti) produce polygon triangolare."""
    pts = [Point(0, 0), Point(10, 0), Point(5, 5)]
    hull = resolve_convex_hull(pts)
    assert isinstance(hull, MultiPolygon)
    # Triangolo con base 10, altezza 5 → area 25
    assert hull.area == pytest.approx(25.0, abs=1e-6)
    # I 3 punti sono sui vertici dell'hull
    for p in pts:
        assert hull.touches(p) or hull.contains(p)


def test_convex_hull_degenerate_collinear():
    """MD §4 D5 #2: 2 punti collineari → caso degenere, errore esplicito."""
    with pytest.raises(CompositionError) as exc_info:
        resolve_convex_hull([Point(0, 0), Point(10, 0)])
    assert "non areale" in str(exc_info.value) or "collineari" in str(exc_info.value)


def test_concave_hull_alpha_intermediate():
    """MD §4 D5 #3: concave_hull con N anchor + alpha 0.5 → geometria valida."""
    # Cluster a U
    pts = [
        Point(0, 0), Point(2, 0), Point(4, 0),
        Point(4, 2), Point(0, 2),
        Point(0, 4), Point(4, 4),
    ]
    hull = resolve_concave_hull(pts, alpha=0.5)
    assert isinstance(hull, MultiPolygon)
    assert hull.area > 0
    # Concave deve essere ≤ convex hull (rectangle bounding 4×4 = 16)
    convex = resolve_convex_hull(pts)
    assert hull.area <= convex.area + 1e-6


# ===========================================================================
# Test 4-5 — Buffer along line
# ===========================================================================

def test_buffer_along_line_both_symmetric():
    """MD §4 D5 #4: buffer 'both' produce MultiPolygon ~2× distance wide."""
    # Line dritta NS, lunga ~1° in lat (~111 km)
    line = LineString([(35.0, 49.0), (35.0, 48.0)])
    buf = resolve_buffer_along_line(line, 50_000.0, side="both")
    assert isinstance(buf, MultiPolygon)
    # Verifica width approssimativa: bbox dovrebbe estendersi ~±0.7° lon
    # (50km / 111km cos(48.5°) ≈ 0.68° at lat ~48.5°)
    minx, miny, maxx, maxy = buf.bounds
    width_deg = maxx - minx
    assert 1.0 < width_deg < 2.0, f"width {width_deg}° fuori range atteso"


def test_buffer_along_line_left_right_asymmetric():
    """MD §4 D5 #5: buffer 'left' / 'right' asimmetrico vs 'both' simmetrico."""
    line = LineString([(35.0, 49.0), (35.0, 48.0)])
    buf_both = resolve_buffer_along_line(line, 50_000.0, side="both")
    buf_left = resolve_buffer_along_line(line, 50_000.0, side="left")
    buf_right = resolve_buffer_along_line(line, 50_000.0, side="right")
    # Left e right sono entrambi < both (sono "metà" del buffer simmetrico,
    # senza cap rotondi ai capi della line)
    assert buf_left.area < buf_both.area
    assert buf_right.area < buf_both.area
    # Per line dritta NS, left e right hanno aree quasi uguali (simmetria)
    assert abs(buf_left.area - buf_right.area) < buf_both.area * 0.02
    # Left + right ≈ both meno i cap rotondi (≈40% in più nello 'both' per
    # 2 semicircles di raggio 50km ai capi). Sanity: somma left+right è
    # ~50-65% di both (tipico shapely single_sided).
    sum_ratio = (buf_left.area + buf_right.area) / buf_both.area
    assert 0.4 < sum_ratio < 0.85, (
        f"left+right ratio {sum_ratio:.2f} fuori range atteso (line dritta)"
    )


# ===========================================================================
# Test 6 — Intersect via LayerResolver
# ===========================================================================

def test_intersect_via_layer_resolver(entity_resolver):
    """MD §4 D5 #6: intersect via composition produce intersezione corretta."""
    # Intersect ITA + FRA — paesi confinanti, intersezione ≈ 0 (solo confine)
    # Test alternativo: intersect UKR + zone-buffer (entità diversa).
    # Per il test isolato uso 2 entity diretti con overlap forte (overlap with self)
    zone = {
        "id": "z-int", "type": "zone", "subtype": "control-contested",
        "composition": {"operation": "intersect", "operands": [
            {"entity_ref": "entity:ITA"},
            {"entity_ref": "entity:ITA"},
        ]},
    }
    lr = LayerResolver([zone], entity_resolver)
    geoms = lr.resolve_zone_layer(zone)
    assert len(geoms) == 1
    # Intersect di X con se stesso = X
    ita = entity_resolver.resolve("entity:ITA").geometry
    assert abs(geoms[0].area - ita.area) < 1e-6


# ===========================================================================
# Test 7-8 — Ref intra-doc errors
# ===========================================================================

def test_ref_missing_layer_raises_explicit(entity_resolver):
    """MD §4 D5 #7: ref a layer non esistente → errore esplicito."""
    zone = {
        "id": "z-bad", "type": "zone",
        "composition": {"operation": "union", "operands": [
            {"entity_ref": "entity:RUS"}, {"ref": "ref:nonexistent"},
        ]},
    }
    lr = LayerResolver([zone], entity_resolver)
    with pytest.raises(GeometryResolutionError) as exc_info:
        lr.resolve_zone_layer(zone)
    assert "nonexistent" in str(exc_info.value)


def test_ref_cycle_detection_raises(entity_resolver):
    """MD §4 D5 #8: cycle A→B→A nei refs → errore esplicito con chain."""
    a = {"id": "z-a", "type": "zone",
         "composition": {"operation": "union", "operands": [
             {"entity_ref": "entity:RUS"}, {"ref": "ref:z-b"}]}}
    b = {"id": "z-b", "type": "zone",
         "composition": {"operation": "union", "operands": [
             {"entity_ref": "entity:BLR"}, {"ref": "ref:z-a"}]}}
    lr = LayerResolver([a, b], entity_resolver)
    with pytest.raises(GeometryResolutionError) as exc_info:
        lr.resolve_zone_layer(a)
    assert "Cycle" in str(exc_info.value) or "cycle" in str(exc_info.value).lower()


# ===========================================================================
# Test 9 — DAG topological order (memoization)
# ===========================================================================

def test_dag_topological_memoization(entity_resolver):
    """MD §4 D5 #9: 3 layer in dipendenza A ref B ref C — risoluzione
    avviene in topological order + memoization cache."""
    # C = base (line)
    # B = buffer ref:C
    # A = intersect entity:UKR + ref:B
    layer_c = {
        "id": "c-line", "type": "line", "subtype": "border-de-facto",
        "geometry": {"points": [[37.0, 49.0], [37.0, 48.0]]},
    }
    layer_b = {
        "id": "b-buffer", "type": "zone",
        "composition": {
            "operation": "buffer-along-line", "line_ref": "ref:c-line",
            "distance_m": 30000, "side": "right",
        },
    }
    layer_a = {
        "id": "a-intersect", "type": "zone",
        "composition": {"operation": "intersect", "operands": [
            {"entity_ref": "entity:UKR"}, {"ref": "ref:b-buffer"},
        ]},
    }
    lr = LayerResolver([layer_c, layer_b, layer_a], entity_resolver)
    geoms = lr.resolve_zone_layer(layer_a)
    assert len(geoms) == 1
    assert geoms[0].area > 0
    # Memoization: c-line e b-buffer entrambi nel cache dopo resolve di A
    assert "c-line" in lr._cache
    assert "b-buffer" in lr._cache


# ===========================================================================
# Test 10 — Pipeline end-to-end (buffer + intersect)
# ===========================================================================

def test_pipeline_buffer_intersect_end_to_end(entity_resolver):
    """MD §4 D5 #10: pipe buffer-along-line + intersect produce MultiPolygon."""
    line = {
        "id": "donbass-loc", "type": "line", "subtype": "border-de-facto",
        "geometry": {"points": [
            [37.6155, 49.7104], [37.9999, 48.5949], [37.7457, 48.1383],
        ]},
    }
    buffer = {
        "id": "donbass-buffer", "type": "zone",
        "composition": {
            "operation": "buffer-along-line", "line_ref": "ref:donbass-loc",
            "distance_m": 50000, "side": "right",
        },
    }
    effective = {
        "id": "donbass-effective", "type": "zone",
        "composition": {"operation": "intersect", "operands": [
            {"entity_ref": "entity:UKR"}, {"ref": "ref:donbass-buffer"},
        ]},
    }
    lr = LayerResolver([line, buffer, effective], entity_resolver)
    result = lr.resolve_zone_layer(effective)
    assert len(result) == 1
    assert result[0].area > 0
    # Effective control deve essere sottoinsieme di UKR
    ukr = entity_resolver.resolve("entity:UKR").geometry
    assert ukr.contains(result[0].representative_point())


# ===========================================================================
# Test 11-12 — Schema validation
# ===========================================================================

def test_schema_rejects_convex_hull_single_operand(schema_validator):
    """MD §4 D5 #11: convex-hull con 1 solo operand → fallisce schema (minItems 2)."""
    doc = _base_doc([{
        "id": "z-hull-1", "type": "zone", "subtype": "influence-sphere",
        "composition": {"operation": "convex-hull", "operands": [
            {"entity_ref": "entity:osm:warsaw"},
        ]},
    }])
    errs = list(schema_validator.iter_errors(doc))
    assert len(errs) > 0


def test_schema_rejects_buffer_along_line_without_line_ref(schema_validator):
    """MD §4 D5 #12: buffer-along-line senza line_ref → fallisce schema."""
    doc = _base_doc([{
        "id": "z-bal-bad", "type": "zone", "subtype": "control-contested",
        "composition": {
            "operation": "buffer-along-line",
            "distance_m": 1000,  # missing line_ref
        },
    }])
    errs = list(schema_validator.iter_errors(doc))
    assert len(errs) > 0


# ===========================================================================
# Test 13-15 — Auto-detect intermediate layers (D4-PoC-2)
# ===========================================================================

def test_collect_ref_targets_detects_line_ref():
    """D4-PoC-2: _collect_ref_targets identifica layer ref-targeted via line_ref."""
    from gesta_renderer.renderer import _collect_ref_targets
    layers = [
        {"id": "line-a", "type": "line", "geometry": {"points": []}},
        {"id": "zone-b", "type": "zone", "composition": {
            "operation": "buffer-along-line", "line_ref": "ref:line-a",
            "distance_m": 1000,
        }},
    ]
    refs = _collect_ref_targets(layers)
    assert "line-a" in refs
    assert "zone-b" not in refs  # zone-b is finale, non ref-targeted


def test_collect_ref_targets_detects_operand_ref():
    """D4-PoC-2: detect operand.ref via composition.operands."""
    from gesta_renderer.renderer import _collect_ref_targets
    layers = [
        {"id": "z-buffer", "type": "zone", "composition": {
            "operation": "union", "operands": [{"entity_ref": "entity:RUS"}],
        }},
        {"id": "z-final", "type": "zone", "composition": {
            "operation": "intersect", "operands": [
                {"entity_ref": "entity:UKR"}, {"ref": "ref:z-buffer"},
            ],
        }},
    ]
    refs = _collect_ref_targets(layers)
    assert "z-buffer" in refs
    assert "z-final" not in refs


def test_donbass_russian_control_fixture_renders():
    """D7 acceptance: pipeline line → buffer → intersect."""
    from gesta_renderer.loader import load_yaml
    from gesta_renderer.registry import Registry, ne_resolution_to_detail_level
    from gesta_renderer.renderer import render_document
    from gesta_renderer.theme_resolver import resolve_theme
    from gesta_renderer.disambiguation import resolve_disambiguation
    examples = Path(__file__).resolve().parent.parent.parent / "examples"
    doc = load_yaml(examples / "donbass-russian-control-2026-03.gesta.yaml")
    registry = Registry()
    class_doc = registry.resolve_class(doc["class"])
    theme = resolve_theme(class_doc, overrides=doc.get("overrides"))
    disambig_report = resolve_disambiguation(doc, class_doc, registry)
    substrate_base = (
        doc.get("map_region", {}).get("basemap", {}).get("substrate") or {}
    ).get("base", "natural-earth-50m")
    ne_resolution = substrate_base.removeprefix("natural-earth-")
    detail_level = ne_resolution_to_detail_level(ne_resolution)
    territories_data = registry.load_substrate_disputed_territories(
        detail_level=detail_level
    )
    result = render_document(
        doc, class_doc, theme,
        disambiguation_report=disambig_report,
        territories_data=territories_data,
    )
    # Almeno 8 layer renderizzati (LOC + zone finale + 3 marker + title +
    # legend + source-credit). zone-buffer-50km-east è intermediate skip.
    assert result.layers_rendered >= 8
    # 1 skip atteso: intermediate
    intermediates = [
        s for s in result.layers_skipped if "intermediate" in s[2]
    ]
    assert len(intermediates) >= 1


def test_nato_eastern_flank_hull_fixture_renders():
    """D8 acceptance: convex-hull di 6 OSM capitali, niente intermediates."""
    from gesta_renderer.loader import load_yaml
    from gesta_renderer.registry import Registry, ne_resolution_to_detail_level
    from gesta_renderer.renderer import render_document
    from gesta_renderer.theme_resolver import resolve_theme
    from gesta_renderer.disambiguation import resolve_disambiguation
    examples = Path(__file__).resolve().parent.parent.parent / "examples"
    doc = load_yaml(examples / "nato-eastern-flank-hull.gesta.yaml")
    registry = Registry()
    class_doc = registry.resolve_class(doc["class"])
    theme = resolve_theme(class_doc, overrides=doc.get("overrides"))
    disambig_report = resolve_disambiguation(doc, class_doc, registry)
    substrate_base = (
        doc.get("map_region", {}).get("basemap", {}).get("substrate") or {}
    ).get("base", "natural-earth-50m")
    ne_resolution = substrate_base.removeprefix("natural-earth-")
    detail_level = ne_resolution_to_detail_level(ne_resolution)
    territories_data = registry.load_substrate_disputed_territories(
        detail_level=detail_level
    )
    result = render_document(
        doc, class_doc, theme,
        disambiguation_report=disambig_report,
        territories_data=territories_data,
    )
    # 1 zone + 6 marker + title + legend + source-credit = 10 layer.
    assert result.layers_rendered >= 10
    # Niente intermediate (no ref intra-doc — solo entity_ref)
    intermediates = [
        s for s in result.layers_skipped if "intermediate" in s[2]
    ]
    assert len(intermediates) == 0


def test_visible_override_explicit_in_schema(schema_validator):
    """D4-PoC-2: schema accetta visible:bool su ZoneLayer e LineLayer."""
    doc_zone = _base_doc([{
        "id": "z1", "type": "zone", "subtype": "influence-sphere",
        "visible": True,
        "members": [{"entity_ref": "entity:RUS"}],
    }])
    assert not list(schema_validator.iter_errors(doc_zone))

    doc_line = _base_doc([{
        "id": "l1", "type": "line", "subtype": "border-de-facto",
        "visible": False,
        "geometry": {"points": [[0, 0], [1, 1]]},
    }])
    assert not list(schema_validator.iter_errors(doc_line))

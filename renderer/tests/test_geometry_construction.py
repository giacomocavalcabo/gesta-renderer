"""D5 — Test suite formale per Geometry Construction Layer (Linea 1).

Otto test acceptance dal MD §4 D5:

1. Marker `anchor + bearing + distance_m` risolve a coord verificate via Vincenty.
2. Line `waypoints` misti (anchor + bearing) → polyline geodeticamente corretta.
3. Zone `composition: union` → MultiPolygon che contiene rep-point degli operandi.
4. Zone `composition: difference` → MultiPolygon coerente con shapely.difference.
5. Composition con operando non risolvibile → `EntityResolutionError` esplicito
   (no silent failure, pattern ADR 0005).
6. Validation: zone con `members` E `composition` insieme → rifiutata con messaggio
   human-readable (D4.4 belt-and-suspenders).
7. Fixture Waterloo schematic (forme A+B+C in un solo doc) renderizza end-to-end.
8. Fixture Russian sphere 2022 (composition union, proxy ISO-only) renderizza.

I sanity check di D4.1-D4.5 erano inline; questi sono i pytest formali della
suite. Criterio §1 chiusura Linea 1: ≥53 test verde (45 preesistenti + 8 nuovi).
"""

from __future__ import annotations

import os
from pathlib import Path

# Headless backend per CI — coerente con test_renderer.py
os.environ.setdefault("MPLBACKEND", "Agg")

import pyproj  # noqa: E402
import pytest  # noqa: E402
from shapely.geometry import MultiPolygon, Point  # noqa: E402

from gesta_renderer.entity_resolver import (  # noqa: E402
    EntityResolutionError,
    EntityResolver,
    ResolvedEntity,
)
from gesta_renderer.geometry import (  # noqa: E402
    GeometryResolutionError,
    resolve_line_geometry,
    resolve_marker_position,
    resolve_zone_geometry,
)
from gesta_renderer.loader import load_yaml  # noqa: E402
from gesta_renderer.registry import Registry  # noqa: E402
from gesta_renderer.renderer import render_document  # noqa: E402
from gesta_renderer.theme_resolver import resolve_theme  # noqa: E402
from gesta_renderer.validator import validate_document  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures" / "geometry-construction"
GEOD = pyproj.Geod(ellps="WGS84")


@pytest.fixture(scope="module")
def resolver():
    return EntityResolver()


def _rep_point(geom):
    """Replica logic interno di _representative_point per le verifiche."""
    if hasattr(geom, "geoms"):
        largest = max(geom.geoms, key=lambda p: p.area)
        return largest.representative_point()
    return geom.representative_point()


# ---------------------------------------------------------------------------
# Test 1 — Marker anchor + bearing + distance
# ---------------------------------------------------------------------------

def test_marker_anchor_bearing_distance_geodesy(resolver):
    """Capacità A: anchor + bearing + distance → coord verificate Vincenty."""
    position = {
        "anchor": {"entity_ref": "entity:ITA"},
        "bearing": 90.0,  # est
        "distance_m": 100_000.0,
    }
    lon, lat = resolve_marker_position(position, resolver)

    ita_rep = _rep_point(resolver.resolve("entity:ITA").geometry)
    fwd_az, _, dist = GEOD.inv(float(ita_rep.x), float(ita_rep.y), lon, lat)

    assert dist == pytest.approx(100_000.0, abs=1e-6)
    assert fwd_az == pytest.approx(90.0, abs=0.5)


# ---------------------------------------------------------------------------
# Test 2 — Line uniform waypoints, mixed anchor + bearing
# ---------------------------------------------------------------------------

class _MockOSMResolver:
    """Resolver mock per `entity:osm:*` non ancora wired in V0.2.

    Linea 1 §7 scoperte aperte: OSM substrate è scope post-Linea 1.
    """

    POINTS = {
        "entity:osm:kupiansk": (37.6155, 49.7104),
        "entity:osm:bakhmut": (37.9999, 48.5949),
        "entity:osm:avdiivka": (37.7456, 48.1383),
    }

    def __init__(self, fallback: EntityResolver):
        self._fallback = fallback

    def resolve(self, ref: str) -> ResolvedEntity:
        if ref in self.POINTS:
            lon, lat = self.POINTS[ref]
            return ResolvedEntity(
                entity_ref=ref,
                canonical_id=ref,
                source="mock-osm",
                geometry=Point(lon, lat),
                name=None,
            )
        return self._fallback.resolve(ref)


def test_line_uniform_waypoints_mixed(resolver):
    """Capacità B: line.geometry.waypoints eterogenei (anchor + bearing)."""
    mock = _MockOSMResolver(resolver)
    geometry = {
        "waypoints": [
            {"anchor": {"entity_ref": "entity:osm:kupiansk"}},
            {"bearing_from_previous": 165.0, "distance_m": 45_000.0},
            {"anchor": {"entity_ref": "entity:osm:bakhmut"}},
            {"bearing_from_previous": 195.0, "distance_m": 30_000.0},
            {"anchor": {"entity_ref": "entity:osm:avdiivka"}},
        ],
        "shape": "stylized",
    }
    pts = resolve_line_geometry(geometry, mock)

    assert len(pts) == 5
    assert pts[0] == _MockOSMResolver.POINTS["entity:osm:kupiansk"]
    assert pts[2] == _MockOSMResolver.POINTS["entity:osm:bakhmut"]
    assert pts[4] == _MockOSMResolver.POINTS["entity:osm:avdiivka"]

    _, _, d01 = GEOD.inv(pts[0][0], pts[0][1], pts[1][0], pts[1][1])
    _, _, d23 = GEOD.inv(pts[2][0], pts[2][1], pts[3][0], pts[3][1])
    assert d01 == pytest.approx(45_000.0, abs=1e-6)
    assert d23 == pytest.approx(30_000.0, abs=1e-6)


def test_line_first_waypoint_must_be_anchor(resolver):
    """Vincolo runtime Linea 1: primo waypoint MUST anchor-based."""
    geometry = {
        "waypoints": [
            {"bearing_from_previous": 90.0, "distance_m": 1_000.0},
            {"anchor": {"entity_ref": "entity:ITA"}},
        ],
    }
    with pytest.raises(GeometryResolutionError) as exc_info:
        resolve_line_geometry(geometry, resolver)
    assert "first waypoint" in str(exc_info.value).lower()
    assert "no previous point" in str(exc_info.value).lower()


# ---------------------------------------------------------------------------
# Test 2b — AnchorPoint a coordinate dirette (schema v1.1, fix D25)
# ---------------------------------------------------------------------------

def test_line_coord_anchor_end(resolver):
    """anchor_start entity + anchor_end {coordinates} (es. freccia verso punto non nominato)."""
    geometry = {
        "anchor_start": "entity:ITA",
        "anchor_end": {"coordinates": [12.60, 35.50]},  # ~Lampedusa, non in curated
    }
    pts = resolve_line_geometry(geometry, resolver)
    assert len(pts) == 2
    assert pts[1] == (12.60, 35.50)
    ita_rep = _rep_point(resolver.resolve("entity:ITA").geometry)
    assert pts[0] == (float(ita_rep.x), float(ita_rep.y))


def test_line_both_coord_anchors(resolver):
    """Entrambi gli anchor a coordinate dirette → polyline esatta."""
    geometry = {
        "anchor_start": {"coordinates": [10.0, 34.0]},
        "anchor_end": {"coordinates": [12.6, 35.5]},
    }
    pts = resolve_line_geometry(geometry, resolver)
    assert pts == [(10.0, 34.0), (12.6, 35.5)]


def test_line_coord_anchor_start_with_bearing_waypoints(resolver):
    """anchor_start a coordinate come origine geodetica per waypoint bearing-based."""
    geometry = {
        "anchor_start": {"coordinates": [12.0, 42.0]},
        "waypoints": [{"bearing_from_previous": 90.0, "distance_m": 100_000.0}],
    }
    pts = resolve_line_geometry(geometry, resolver)
    assert len(pts) == 2
    assert pts[0] == (12.0, 42.0)
    _, _, d = GEOD.inv(pts[0][0], pts[0][1], pts[1][0], pts[1][1])
    assert d == pytest.approx(100_000.0, abs=1e-3)


# ---------------------------------------------------------------------------
# Test 3 — Zone composition union
# ---------------------------------------------------------------------------

def test_zone_composition_union(resolver):
    """Capacità C union: MultiPolygon contiene rep-point di tutti gli operandi."""
    zone = {
        "id": "zone-union",
        "type": "zone",
        "subtype": "influence-sphere",
        "composition": {
            "operation": "union",
            "operands": [
                {"entity_ref": "entity:RUS"},
                {"entity_ref": "entity:BLR"},
            ],
        },
    }
    geoms = resolve_zone_geometry(zone, resolver)
    assert len(geoms) == 1
    assert isinstance(geoms[0], MultiPolygon)
    assert geoms[0].area > 0

    rus_rep = _rep_point(resolver.resolve("entity:RUS").geometry)
    blr_rep = _rep_point(resolver.resolve("entity:BLR").geometry)
    assert geoms[0].contains(rus_rep)
    assert geoms[0].contains(blr_rep)


# ---------------------------------------------------------------------------
# Test 4 — Zone composition difference
# ---------------------------------------------------------------------------

def test_zone_composition_difference(resolver):
    """Capacità C difference: primo operando meno gli altri."""
    zone = {
        "id": "zone-diff",
        "type": "zone",
        "subtype": "control-contested",
        "composition": {
            "operation": "difference",
            "operands": [
                {"entity_ref": "entity:FRA"},
                {"entity_ref": "entity:DEU"},
            ],
        },
    }
    geoms = resolve_zone_geometry(zone, resolver)
    assert len(geoms) == 1
    assert isinstance(geoms[0], MultiPolygon)

    # FRA e DEU confinano ma non si sovrappongono: diff ≈ FRA in area.
    fra = resolver.resolve("entity:FRA").geometry
    assert geoms[0].area == pytest.approx(fra.area, abs=1.0)


# ---------------------------------------------------------------------------
# Test 5 — Composition operand non risolvibile → no silent failure
# ---------------------------------------------------------------------------

def test_composition_operand_non_resolvable_raises(resolver):
    """Pattern ADR 0005: operando non risolto → eccezione esplicita propagata."""
    zone = {
        "id": "zone-bad",
        "type": "zone",
        "subtype": "influence-sphere",
        "composition": {
            "operation": "union",
            "operands": [
                {"entity_ref": "entity:RUS"},
                {"entity_ref": "entity:XYZ-nonexistent"},
            ],
        },
    }
    with pytest.raises(EntityResolutionError):
        resolve_zone_geometry(zone, resolver)


# ---------------------------------------------------------------------------
# Test 6 — Validation: zone XOR members/composition
# ---------------------------------------------------------------------------

def _make_doc(layer: dict) -> dict:
    return {
        "gesta_version": "1.0",
        "format_type": "map",
        "id": "test-xor-doc",
        "class": "gesta-core/bare@1.0",
        "metadata": {
            "title": "T",
            "authors": ["A"],
            "publication_date": "2026-05-18",
            "language": "it",
            "temporal_reference": {"type": "instant", "value": "2026-05-18"},
        },
        "map_region": {
            "basemap": {"extent": {"viewport_template": "europe"}},
            "layers": [layer],
        },
    }


def test_validation_zone_with_both_members_and_composition_rejected():
    """D4.4 belt-and-suspenders: zone con entrambi i campi → rifiutata + human msg."""
    doc = _make_doc({
        "id": "zone-both-fields",
        "type": "zone",
        "subtype": "influence-sphere",
        "members": [{"entity_ref": "entity:RUS"}],
        "composition": {
            "operation": "union",
            "operands": [
                {"entity_ref": "entity:RUS"},
                {"entity_ref": "entity:BLR"},
            ],
        },
    })
    report = validate_document(doc)
    assert not report.valid
    app_msgs = [i for i in report.errors if "mutually exclusive" in i.message]
    assert len(app_msgs) == 1
    assert "zone-both-fields" in app_msgs[0].message


# ---------------------------------------------------------------------------
# Test 7 — Waterloo schematic fixture renders end-to-end
# ---------------------------------------------------------------------------

def _render_fixture(name: str):
    """Helper: carica + valida + renderizza una fixture geometry-construction."""
    doc = load_yaml(FIXTURES / name)
    report = validate_document(doc)
    assert report.valid, f"validation failed: {[str(e) for e in report.errors]}"
    registry = Registry()
    class_doc = registry.resolve_class(doc["class"])
    theme = resolve_theme(class_doc, overrides=doc.get("overrides"))
    return render_document(doc, class_doc, theme)


def test_waterloo_schematic_renders_end_to_end():
    """Fixture Waterloo: tutte e 3 le forme nuove in un solo doc, render pulito."""
    result = _render_fixture("waterloo-schematic-test.gesta.yaml")
    assert result.layers_rendered >= 4
    assert len(result.layers_skipped) == 0


# ---------------------------------------------------------------------------
# Test 8 — Russian sphere 2022 fixture (composition union proxy ISO)
# ---------------------------------------------------------------------------

def test_russian_sphere_2022_renders_end_to_end():
    """Fixture Russian sphere 2022 (composition union proxy ISO) renderizza."""
    result = _render_fixture("russian-sphere-2022-test.gesta.yaml")
    assert result.layers_rendered >= 1
    assert len(result.layers_skipped) == 0

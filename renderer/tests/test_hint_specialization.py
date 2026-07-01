"""D8 — Test acceptance per hint specialization (Phase 3 Linea 2).

I 3 hint selezionati in D7 dopo rivisione 2026-06-02 D8.1:

- D8.1: `tri-partition-with-loc` (Kashmir LOC, 3 fasce lon-based)
- D8.2: `oslo-zones-detailed` (Palestine, A/B/C areas) — pending
- D8.3: `berm-line-partition` (Western Sahara, berm + zone est/ovest) — pending

Pattern: per ogni hint specialized, verifica
1. La mappa `_RENDER_HINT_FAMILY` non mappa più l'hint a "pattern" generico.
2. L'helper di partizione (`_split_polygon_n_ways` per tri-partition, ecc.)
   ritorna le parti attese.
3. La fixture acceptance corrispondente renderizza con 0 skip + 0 warning.
"""

from __future__ import annotations

import os
from pathlib import Path

# Headless backend
os.environ.setdefault("MPLBACKEND", "Agg")

import pytest  # noqa: E402
from shapely.geometry import Polygon  # noqa: E402

from gesta_renderer.disambiguation import resolve_disambiguation  # noqa: E402
from gesta_renderer.loader import load_yaml  # noqa: E402
from gesta_renderer.registry import Registry, ne_resolution_to_detail_level  # noqa: E402
from gesta_renderer.renderer import (  # noqa: E402
    _RENDER_HINT_FAMILY,
    _split_polygon_n_ways,
    render_document,
)
from gesta_renderer.theme_resolver import resolve_theme  # noqa: E402

EXAMPLES = Path(__file__).resolve().parent.parent.parent / "examples"


# ===========================================================================
# D8.1 — tri-partition-with-loc (Kashmir LOC)
# ===========================================================================

def test_tri_partition_with_loc_hint_is_specialized():
    """Linea 2 D8.1: l'hint non cade più su Family B 'pattern' generico."""
    assert _RENDER_HINT_FAMILY["tri-partition-with-loc"] == "tri-partition"


def test_split_polygon_n_ways_vertical_3():
    """Helper di partizione: divide un polygon in 3 fasce ordinate ovest→est."""
    # Square polygon [0,0]-[3,1] diviso in 3 fasce verticali
    poly = Polygon([(0, 0), (3, 0), (3, 1), (0, 1)])
    parts = _split_polygon_n_ways(poly, 3, axis="vertical")
    assert parts is not None
    assert len(parts) == 3
    # Verifica ordinamento: centroid.x ascendente
    centroids_x = [p.centroid.x for p in parts]
    assert centroids_x == sorted(centroids_x)
    # Verifica fasce: prima centroid.x ~ 0.5, mid ~ 1.5, last ~ 2.5
    assert parts[0].centroid.x == pytest.approx(0.5, abs=1e-6)
    assert parts[1].centroid.x == pytest.approx(1.5, abs=1e-6)
    assert parts[2].centroid.x == pytest.approx(2.5, abs=1e-6)
    # Aree approssimativamente uguali per polygon rettangolare
    for p in parts:
        assert p.area == pytest.approx(1.0, abs=1e-6)


def test_split_polygon_n_ways_horizontal_3():
    """Helper di partizione: split orizzontale sud→nord."""
    poly = Polygon([(0, 0), (1, 0), (1, 3), (0, 3)])
    parts = _split_polygon_n_ways(poly, 3, axis="horizontal")
    assert parts is not None
    assert len(parts) == 3
    centroids_y = [p.centroid.y for p in parts]
    assert centroids_y == sorted(centroids_y)


def test_split_polygon_n_ways_n_less_than_2():
    """Edge: n<2 ritorna None."""
    poly = Polygon([(0, 0), (1, 0), (1, 1), (0, 1)])
    assert _split_polygon_n_ways(poly, 1, axis="vertical") is None
    assert _split_polygon_n_ways(poly, 0, axis="vertical") is None


def test_split_polygon_n_ways_invalid_axis():
    """Edge: asse non riconosciuto ritorna None."""
    poly = Polygon([(0, 0), (1, 0), (1, 1), (0, 1)])
    assert _split_polygon_n_ways(poly, 3, axis="diagonal") is None


def test_berm_line_partition_hint_is_specialized():
    """Linea 2 D8.3: berm-line-partition riusa family 'tri-partition'."""
    assert _RENDER_HINT_FAMILY["berm-line-partition"] == "tri-partition"


def test_western_sahara_berm_fixture_renders():
    """Acceptance: western-sahara-berm.gesta.yaml renderizza con 0 skip."""
    doc = load_yaml(EXAMPLES / "western-sahara-berm.gesta.yaml")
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
    assert result.layers_rendered >= 6
    assert len(result.layers_skipped) == 0


def test_oslo_zones_detailed_hint_is_specialized():
    """Linea 2 D8.2: oslo-zones-detailed riusa family 'tri-partition'.
    Pattern hint-aware: stessa family geometric, varianti per render hint
    (skip LOC line per Oslo zones amministrative)."""
    assert _RENDER_HINT_FAMILY["oslo-zones-detailed"] == "tri-partition"


def test_palestine_oslo_zones_fixture_renders():
    """Acceptance: palestine-oslo-zones.gesta.yaml renderizza con 0 skip."""
    doc = load_yaml(EXAMPLES / "palestine-oslo-zones.gesta.yaml")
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
    # 4 city marker + title + legend + source-credit = 7 layer
    assert result.layers_rendered >= 7
    assert len(result.layers_skipped) == 0


def test_kashmir_loc_fixture_renders():
    """Acceptance: kashmir-loc-2026.gesta.yaml renderizza con 0 skip."""
    doc = load_yaml(EXAMPLES / "kashmir-loc-2026.gesta.yaml")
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
    # Fixture v2 (post D8.1-fix): 3 layer (marker srinagar + title + legend);
    # Muzaffarabad rimossa per evitare collision con Srinagar (~140km, label
    # collidono a scala 12°×8° del bbox). Vedi MD §7 D8.1 ispezione PNG.
    assert result.layers_rendered >= 3
    assert len(result.layers_skipped) == 0

"""D4 — Test suite per EntityResolver V0.3 (Linea 2).

I 10 acceptance criteria di MD §4 D4, più 2 regression test extra
dalle scoperte aperte §7 D3.

Mapping ai criteri MD §4 D4 (l'interpretazione operativa di alcuni cambia
dopo D2/D3 — annotata caso per caso):

1. `entity:osm:mont-saint-jean` risolve via curated table.
2. `entity:osm:way/12345` (id-based) → errore esplicito V0.4-deferred (MD
   prevedeva risoluzione; ADR 0009 §Tradeoff la sposta a V0.4 — il test resta
   acceptance del comportamento atteso, ovvero no silent + suggerimento).
3. Slug ignoto → `EntityResolutionError` esplicito.
4. `entity:disputed-territories:crimea` risolve a geometria areale.
5. `entity:disputed-territories:eastern-ukraine-occupied` → errore esplicito
   "geometria non disponibile" (scoperta D3 §7: l'entry esiste come disambig
   concettuale ma geometry_ref è null; il sistema fa no silent failure).
6. `entity:disputed-territories:fake-id` → errore esplicito.
7. Composition `entity:disputed-territories:crimea + entity:RUS` produce
   MultiPolygon unione corretta.
8. Marker `anchor: {entity_ref: "entity:osm:mont-saint-jean"} + bearing +
   distance` → coord Vincenty-verified (regression D4.1 Linea 1 con anchor
   reale invece di proxy ISO).
9. Line `waypoints` con anchor `entity:osm:kupiansk` + bearing → polyline
   (regression D4.2 Linea 1, anchor reale invece di mock OSM).
10. `gesta validate` dry-run su YAML con entity_ref non risolvibili (sia
    OSM che disputed) → errori espliciti, no silent skip.

Extra regression (dalle scoperte D3 §7):
11. Russian sphere v2 proxy: union RUS+BLR+Crimea+Transnistria → contiene
    rep-point di tutti gli operandi (scoperta D3: Transnistria sostituisce
    eastern-ukraine-occupied come operando disputed con geometria).
12. UKR − Crimea difference: area UKR diminuita esattamente del contributo
    Crimea (scoperta D3: composition D end-to-end con substrate reali).
"""

from __future__ import annotations

import os

# Headless backend per coerenza con test_renderer.py
os.environ.setdefault("MPLBACKEND", "Agg")

import pyproj  # noqa: E402
import pytest  # noqa: E402
from shapely.geometry import MultiPolygon, Polygon  # noqa: E402

from gesta_renderer.entity_resolver import (  # noqa: E402
    EntityResolutionError,
    EntityResolver,
)
from gesta_renderer.geometry import (  # noqa: E402
    resolve_difference,
    resolve_line_geometry,
    resolve_marker_position,
    resolve_union,
    resolve_zone_geometry,
)
from gesta_renderer.resolvability import check_entity_resolvability  # noqa: E402

GEOD = pyproj.Geod(ellps="WGS84")


@pytest.fixture(scope="module")
def resolver():
    """Default resolver V0.3: Natural Earth 110m + OSM curated + disputed-territories."""
    return EntityResolver()


def _rep_point(geom):
    if hasattr(geom, "geoms"):
        return max(geom.geoms, key=lambda p: p.area).representative_point()
    return geom.representative_point()


# ===========================================================================
# Test 1 — entity:osm:<slug> risolve via curated table
# ===========================================================================

def test_iso_ssd_resolves_via_ne_code_alias(resolver):
    """South Sudan: ISO SSD aliases to Natural Earth's non-standard SDS code
    (was unresolvable → dropped on every Africa map, c32/c34/c41)."""
    r = resolver.resolve("entity:SSD")
    assert r.geometry is not None and r.geometry.area > 0
    assert "sudan" in (r.name or "").lower()


def test_osm_slug_resolves_via_curated_table(resolver):
    r = resolver.resolve("entity:osm:mont-saint-jean")
    assert r.name == "Mont-Saint-Jean"
    assert r.source.startswith("osm-curated v")
    assert r.geometry.x == pytest.approx(4.408333, abs=1e-5)
    assert r.geometry.y == pytest.approx(50.679722, abs=1e-5)


# ===========================================================================
# Test 2 — entity:osm:way/<id> (id-based) → deferred V0.4 explicit error
# ===========================================================================

def test_osm_id_based_is_deferred_v04_explicit(resolver):
    """ADR 0009 §Tradeoff: id-based runtime è rimandato V0.4.
    Schema accetta, resolver rifiuta esplicitamente con suggerimento di
    usare lo slug. Pattern no silent failure."""
    with pytest.raises(EntityResolutionError) as exc_info:
        resolver.resolve("entity:osm:way/12345")
    msg = str(exc_info.value)
    assert "V0.4" in msg or "deferred" in msg.lower()
    assert "slug" in msg.lower()


# ===========================================================================
# Test 3 — Slug OSM ignoto → EntityResolutionError esplicito
# ===========================================================================

def test_osm_unknown_slug_raises_with_suggestions(resolver):
    with pytest.raises(EntityResolutionError) as exc_info:
        resolver.resolve("entity:osm:bologna")
    msg = str(exc_info.value)
    assert "bologna" in msg
    assert "curated" in msg.lower()
    # Suggerimento operativo: lista slug disponibili
    assert "mont-saint-jean" in msg


# ===========================================================================
# Test 4 — entity:disputed-territories:crimea risolve a geometria areale
# ===========================================================================

def test_disputed_crimea_resolves_to_areal_geometry(resolver):
    r = resolver.resolve("entity:disputed-territories:crimea")
    assert r.name == "Crimea"
    assert r.source.startswith("disputed-territories v")
    assert isinstance(r.geometry, (Polygon, MultiPolygon))
    assert r.geometry.area > 0


# ===========================================================================
# Test 5 — eastern-ukraine-occupied → ora ha geometry (aggiunta Linea 4 sessione 2026-06-04)
# ===========================================================================

def test_disputed_eastern_ukraine_resolves(resolver):
    """eastern-ukraine-occupied ha geometry_ref wired dopo Linea 4 fix.
    Deve risolvere senza eccezioni."""
    from shapely.geometry.base import BaseGeometry
    result = resolver.resolve("entity:disputed-territories:eastern-ukraine-occupied")
    assert result is not None
    assert isinstance(result.geometry, BaseGeometry)
    assert result.geometry.is_valid
    # 4 oblast: bounds devono coprire Donbas + Kherson + Zaporizhzhia
    b = result.geometry.bounds
    assert b[0] < 35.0   # min_lon < 35 (Kherson ovest)
    assert b[2] > 39.0   # max_lon > 39 (Luhansk est)
    assert b[1] < 46.5   # min_lat < 46.5 (Kherson sud)
    assert b[3] > 49.5   # max_lat > 49.5 (Luhansk nord)


# ===========================================================================
# Test 6 — disputed-territories:fake-id ignoto → errore esplicito
# ===========================================================================

def test_disputed_unknown_id_raises_with_suggestions(resolver):
    with pytest.raises(EntityResolutionError) as exc_info:
        resolver.resolve("entity:disputed-territories:atlantis-rising")
    msg = str(exc_info.value)
    assert "atlantis-rising" in msg
    # Suggerimento operativo: lista id disponibili
    assert "crimea" in msg


# ===========================================================================
# Test 7 — Composition union Crimea + RUS
# ===========================================================================

def test_composition_union_crimea_plus_rus(resolver):
    geom = resolve_union(
        ["entity:disputed-territories:crimea", "entity:RUS"], resolver,
    )
    assert isinstance(geom, MultiPolygon)
    assert geom.area > 0
    # Contiene rep-point di entrambi
    crimea_rep = _rep_point(
        resolver.resolve("entity:disputed-territories:crimea").geometry
    )
    rus_rep = _rep_point(resolver.resolve("entity:RUS").geometry)
    assert geom.contains(crimea_rep)
    assert geom.contains(rus_rep)


# ===========================================================================
# Test 8 — Marker anchor entity:osm:mont-saint-jean + bearing + distance
# ===========================================================================

def test_marker_anchor_osm_mont_saint_jean_vincenty(resolver):
    """Regression D4.1 Linea 1: ora con anchor OSM reale, non proxy ISO.
    British/French con bearing 0°/180° e distance 650m → distanza
    geodetica fra i due = 1300m esatti."""
    pos_british = {
        "anchor": {"entity_ref": "entity:osm:mont-saint-jean"},
        "bearing": 0.0,
        "distance_m": 650.0,
    }
    pos_french = {
        "anchor": {"entity_ref": "entity:osm:mont-saint-jean"},
        "bearing": 180.0,
        "distance_m": 650.0,
    }
    brit_lon, brit_lat = resolve_marker_position(pos_british, resolver)
    fr_lon, fr_lat = resolve_marker_position(pos_french, resolver)

    # Vincenty inverse British ↔ French
    fwd_az, _, dist = GEOD.inv(brit_lon, brit_lat, fr_lon, fr_lat)
    assert dist == pytest.approx(1300.0, abs=1e-6)
    assert fwd_az == pytest.approx(180.0, abs=1e-3)

    # Anchor reale: ~Mont-Saint-Jean (50.6797°N, 4.4083°E), no più rep-point Belgio
    # Verifica che entrambi i marker siano in quell'intorno (entro 1km, non 15km del Belgio rep-point)
    msj_lon, msj_lat = 4.408333, 50.679722
    _, _, dist_brit_to_msj = GEOD.inv(msj_lon, msj_lat, brit_lon, brit_lat)
    assert dist_brit_to_msj < 1000.0  # entro 1km dal vero Mont-Saint-Jean


# ===========================================================================
# Test 9 — Line uniform waypoints con anchor OSM reali
# ===========================================================================

def test_line_waypoints_with_osm_anchors(resolver):
    """Regression D4.2 Linea 1: ora con anchor OSM curati reali (non mock).
    Donbass frontline da Kupiansk + 30km SE → Bakhmut."""
    geometry = {
        "waypoints": [
            {"anchor": {"entity_ref": "entity:osm:kupiansk"}},
            {"bearing_from_previous": 135.0, "distance_m": 30_000.0},
            {"anchor": {"entity_ref": "entity:osm:bakhmut"}},
        ],
        "shape": "stylized",
    }
    pts = resolve_line_geometry(geometry, resolver)
    assert len(pts) == 3

    # [0] = Kupiansk reale
    assert pts[0] == pytest.approx((37.615458, 49.710370), abs=1e-5)
    # [2] = Bakhmut reale
    assert pts[2] == pytest.approx((37.999878, 48.594898), abs=1e-5)

    # Segmento bearing-based [0]→[1] = 30km esatti
    _, _, d01 = GEOD.inv(pts[0][0], pts[0][1], pts[1][0], pts[1][1])
    assert d01 == pytest.approx(30_000.0, abs=1e-6)


# ===========================================================================
# Test 10 — Dry-run resolvability cattura ref non risolvibili
# ===========================================================================

def _doc_with_layer(layer: dict) -> dict:
    return {
        "gesta_version": "1.0",
        "format_type": "map",
        "id": "test-resolvability-d4",
        "class": "gesta-core/bare@1.0",
        "metadata": {
            "title": "T", "authors": ["A"],
            "publication_date": "2026-05-20",
            "language": "it",
            "temporal_reference": {"type": "instant", "value": "2026-05-20"},
        },
        "map_region": {
            "basemap": {
                "extent": {"viewport_template": "europe"},
                "substrate": {"base": "natural-earth-110m"},
            },
            "layers": [layer],
        },
    }


def test_resolvability_catches_osm_unknown_slug():
    """OSM slug non in curated table → dry-run lo segnala."""
    doc = _doc_with_layer({
        "id": "marker-fake",
        "type": "marker",
        "subtype": "city-other",
        "position": {"entity_ref": "entity:osm:bologna"},
    })
    report = check_entity_resolvability(doc)
    assert not report.is_clean
    assert any("bologna" in e for e in report.errors)


def test_resolvability_catches_disputed_unknown_id():
    """disputed-territories id ignoto → dry-run lo segnala."""
    doc = _doc_with_layer({
        "id": "zone-fake",
        "type": "zone",
        "subtype": "influence-sphere",
        "composition": {
            "operation": "union",
            "operands": [
                {"entity_ref": "entity:RUS"},
                {"entity_ref": "entity:disputed-territories:atlantis-rising"},
            ],
        },
    })
    report = check_entity_resolvability(doc)
    assert not report.is_clean
    assert any("atlantis-rising" in e for e in report.errors)


# ===========================================================================
# Test 11 — Russian sphere v2 proxy (D3 §7 discovery): Crimea + Transnistria
# ===========================================================================

def test_russian_sphere_v2_with_disputed_proxies(resolver):
    """Scoperta D3 §7: la fixture D8 Russian sphere v2 userà
    Crimea+Transnistria invece di Crimea+eastern-ukraine-occupied
    (quest'ultimo ha geometry_ref:null nel substrate).
    Verifica end-to-end che la composition funziona con questi 4 operandi."""
    geom = resolve_union(
        [
            "entity:RUS",
            "entity:BLR",
            "entity:disputed-territories:crimea",
            "entity:disputed-territories:transnistria",
        ],
        resolver,
    )
    assert isinstance(geom, MultiPolygon)
    for op in [
        "entity:RUS", "entity:BLR",
        "entity:disputed-territories:crimea",
        "entity:disputed-territories:transnistria",
    ]:
        rep = _rep_point(resolver.resolve(op).geometry)
        assert geom.contains(rep), f"sphere non contiene rep-point di {op}"


# ===========================================================================
# Test 12 — UKR − Crimea (D3 §7 discovery): difference end-to-end
# ===========================================================================

def test_ukraine_de_facto_minus_crimea(resolver):
    """Scoperta D3 §7: composition D (difference) ora funziona con
    substrate reali. UKR − Crimea riduce l'area UKR del contributo di Crimea."""
    zone = {
        "id": "zone-ukraine-de-facto-2026",
        "type": "zone",
        "subtype": "control-contested",
        "composition": {
            "operation": "difference",
            "operands": [
                {"entity_ref": "entity:UKR"},
                {"entity_ref": "entity:disputed-territories:crimea"},
            ],
        },
    }
    geoms = resolve_zone_geometry(zone, resolver)
    assert len(geoms) == 1
    ukr_minus = geoms[0]
    ukr_full = resolver.resolve("entity:UKR").geometry
    crimea = resolver.resolve("entity:disputed-territories:crimea").geometry

    assert ukr_minus.area > 0
    assert ukr_minus.area < ukr_full.area
    # La riduzione di area è ≤ area Crimea (la parte di Crimea dentro UKR)
    delta = ukr_full.area - ukr_minus.area
    assert 0 < delta <= crimea.area + 1e-6


# ===========================================================================
# Test ADR 0011 — EntityNotFoundError per entity mancanti (skip-able)
# ===========================================================================

def test_unknown_iso_raises_entity_not_found(resolver):
    """ISO code inesistente → EntityNotFoundError (skip-able, not blocking)."""
    from gesta_renderer.entity_resolver import EntityNotFoundError
    with pytest.raises(EntityNotFoundError):
        resolver.resolve("entity:ZZZ")


def test_unknown_disputed_territory_raises_entity_not_found(resolver):
    """Territory id inesistente → EntityNotFoundError (skip-able, not blocking)."""
    from gesta_renderer.entity_resolver import EntityNotFoundError
    with pytest.raises(EntityNotFoundError):
        resolver.resolve("entity:disputed-territories:atlantis-rising")


def test_unknown_osm_slug_raises_entity_not_found(resolver):
    """OSM slug non in curated table → EntityNotFoundError (skip-able)."""
    from gesta_renderer.entity_resolver import EntityNotFoundError
    with pytest.raises(EntityNotFoundError):
        resolver.resolve("entity:osm:this-slug-does-not-exist-zz99")


def test_entity_not_found_is_subclass_of_resolution_error(resolver):
    """EntityNotFoundError is-a EntityResolutionError (ADR 0011 hierarchy)."""
    from gesta_renderer.entity_resolver import EntityNotFoundError, EntityResolutionError
    assert issubclass(EntityNotFoundError, EntityResolutionError)


# === Cascata di fallback provider (foundation salto data-driven, 2026-06-09) ===
# Vedi docs/data-driven-leap-study.md §Area 1 + GeocodingProvider.

from shapely.geometry import Point  # noqa: E402

from gesta_renderer.entity_resolver import (  # noqa: E402
    EntityNotFoundError,
    GeocodingProvider,
    ResolvedEntity,
)


class _FakeProvider:
    """Provider di test: risolve solo i ref nella sua mappa, altrimenti None."""

    def __init__(self, name, mapping):
        self.name = name
        self._mapping = mapping  # entity_ref -> (lon, lat)
        self.calls = []

    def resolve(self, entity_ref):
        self.calls.append(entity_ref)
        if entity_ref in self._mapping:
            lon, lat = self._mapping[entity_ref]
            return ResolvedEntity(
                entity_ref=entity_ref,
                canonical_id=entity_ref,
                source=f"provider:{self.name}",
                geometry=Point(lon, lat),
                name=entity_ref,
            )
        return None


class _BrokenProvider:
    name = "broken"

    def resolve(self, entity_ref):
        raise RuntimeError("simulated provider outage")


def test_fake_provider_satisfies_protocol():
    """_FakeProvider è un GeocodingProvider strutturale (runtime_checkable)."""
    assert isinstance(_FakeProvider("x", {}), GeocodingProvider)


def test_fallback_resolves_ref_missing_from_builtin():
    """Un ref non risolvibile dal built-in viene risolto dal fallback provider."""
    prov = _FakeProvider("pelias-stub", {"entity:osm:fictional-village": (12.5, 41.9)})
    r = EntityResolver(fallback_providers=[prov])
    resolved = r.resolve("entity:osm:fictional-village")
    assert resolved.geometry.equals(Point(12.5, 41.9))
    assert resolved.source == "provider:pelias-stub"
    assert prov.calls == ["entity:osm:fictional-village"]


def test_builtin_takes_precedence_over_fallback():
    """Se il built-in risolve (ISO), il provider di fallback non viene interpellato."""
    prov = _FakeProvider("should-not-be-called", {"entity:ITA": (0, 0)})
    r = EntityResolver(fallback_providers=[prov])
    resolved = r.resolve("entity:ITA")
    assert resolved.source == "natural-earth-110m"
    assert prov.calls == []  # built-in ha vinto, fallback mai chiamato


def test_fallback_order_first_match_wins():
    """A parità di copertura, vince il primo provider in ordine."""
    p1 = _FakeProvider("primary", {"entity:osm:x": (1, 1)})
    p2 = _FakeProvider("secondary", {"entity:osm:x": (2, 2)})
    r = EntityResolver(fallback_providers=[p1, p2])
    resolved = r.resolve("entity:osm:x")
    assert resolved.source == "provider:primary"
    assert p2.calls == []  # p1 ha già risolto, p2 non interpellato


def test_broken_provider_is_skipped_chain_continues():
    """Un provider che solleva viene saltato; il successivo risolve."""
    good = _FakeProvider("good", {"entity:osm:y": (3, 3)})
    r = EntityResolver(fallback_providers=[_BrokenProvider(), good])
    resolved = r.resolve("entity:osm:y")
    assert resolved.source == "provider:good"


def test_no_fallback_still_raises_not_found():
    """Nessun provider risolve → ri-solleva EntityNotFoundError del built-in."""
    prov = _FakeProvider("empty", {})
    r = EntityResolver(fallback_providers=[prov])
    with pytest.raises(EntityNotFoundError):
        r.resolve("entity:osm:nonexistent-slug-zzz")
    assert prov.calls == ["entity:osm:nonexistent-slug-zzz"]


def test_default_resolver_has_no_fallback_providers():
    """Comportamento storico invariato: cascata vuota di default."""
    assert EntityResolver().fallback_providers == []

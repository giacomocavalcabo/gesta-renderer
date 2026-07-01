"""Test per la cascata di geocoding providers (foundation salto data-driven).

Copre la "terza via" dello studio (GeoNamesLocalProvider su SQLite locale) e la
giunzione di estensibilità (registry + entry-points). Vedi
docs/data-driven-leap-study.md §Area 1 e geocoding_providers.py.
"""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("MPLBACKEND", "Agg")

import pytest  # noqa: E402
from shapely.geometry import Point  # noqa: E402

from gesta_renderer.entity_resolver import (  # noqa: E402
    EntityNotFoundError,
    EntityResolver,
    GeocodingProvider,
)
from gesta_renderer.geocoding_providers import (  # noqa: E402
    GeoNamesLocalProvider,
    WHGLocalProvider,
    available_providers,
    build_geonames_sqlite,
    build_whg_sqlite,
    create_geocoding_provider,
    default_geocoding_providers,
    discover_entry_point_providers,
    register_geocoding_provider,
)

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def geonames_db(tmp_path_factory):
    """Costruisce un SQLite GeoNames dalla fixture TSV (prova anche il builder)."""
    db = tmp_path_factory.mktemp("geonames") / "sample.sqlite"
    n = build_geonames_sqlite(FIXTURES / "geonames-sample.tsv", db)
    assert n == 5, f"attese 5 righe ingerite, ottenute {n}"
    return db


@pytest.fixture(scope="module")
def provider(geonames_db):
    return GeoNamesLocalProvider(geonames_db)


def test_provider_satisfies_protocol(provider):
    assert isinstance(provider, GeocodingProvider)


def test_resolve_by_geonameid(provider):
    r = provider.resolve("entity:geonames:3057124")
    assert r is not None
    assert r.canonical_id == "geonames:3057124"
    assert r.source == "geonames-local"
    assert r.geometry.equals(Point(16.87673, 49.15327))  # (lon, lat)


def test_resolve_by_name(provider):
    r = provider.resolve("entity:geonames:name:Slavkov u Brna")
    assert r is not None
    assert r.name == "Slavkov u Brna"
    assert abs(r.geometry.x - 16.87673) < 1e-6


def test_name_lookup_is_case_insensitive(provider):
    r = provider.resolve("entity:geonames:name:brno")
    assert r is not None and r.name == "Brno"


def test_name_disambiguation_prefers_higher_population(provider):
    """Due 'Lyon' → vince quello a popolazione maggiore (FR), deterministico."""
    r = provider.resolve("entity:geonames:name:Lyon")
    assert r is not None
    assert r.geometry.x == pytest.approx(4.84671)  # Lyon FR, non US
    assert r.geometry.y == pytest.approx(45.74846)


def test_unknown_name_returns_none(provider):
    assert provider.resolve("entity:geonames:name:Castelgandolfo") is None


def test_non_geonames_ref_returns_none(provider):
    """Un ref che non gli compete → None (la cascata prova il successivo)."""
    assert provider.resolve("entity:ITA") is None
    assert provider.resolve("entity:osm:mont-saint-jean") is None


# --- Cascata end-to-end via EntityResolver -------------------------------- #

def test_cascade_resolves_geonames_via_fallback(geonames_db):
    """Il built-in non sa nulla di 'geonames:' → il provider risolve via cascata."""
    r = EntityResolver(fallback_providers=[GeoNamesLocalProvider(geonames_db)])
    resolved = r.resolve("entity:geonames:name:Slavkov u Brna")
    assert resolved.source == "geonames-local"
    assert resolved.name == "Slavkov u Brna"


def test_cascade_unknown_still_raises(geonames_db):
    r = EntityResolver(fallback_providers=[GeoNamesLocalProvider(geonames_db)])
    with pytest.raises(EntityNotFoundError):
        r.resolve("entity:geonames:name:Nowhereville")


# --- Giunzione di estensibilità (registry + entry-points) ----------------- #

def test_geonames_provider_is_registered():
    assert "geonames-local" in available_providers()


def test_create_provider_by_name(geonames_db):
    prov = create_geocoding_provider("geonames-local", db_path=geonames_db)
    assert isinstance(prov, GeoNamesLocalProvider)
    assert prov.resolve("entity:geonames:3078610").name == "Brno"


def test_register_third_party_provider():
    """Simula un mattoncino di terze parti registrato via decoratore."""

    @register_geocoding_provider("test-third-party")
    def _make(**_):
        class _P:
            name = "test-third-party"

            def resolve(self, ref):
                return None

        return _P()

    assert "test-third-party" in available_providers()
    assert create_geocoding_provider("test-third-party").name == "test-third-party"


def test_create_unknown_provider_raises():
    with pytest.raises(KeyError):
        create_geocoding_provider("does-not-exist")


def test_discover_entry_points_is_safe():
    """Senza plugin installati ritorna lista (vuota), senza crash."""
    discovered = discover_entry_point_providers()
    assert isinstance(discovered, list)


# --- WHG (provider storico): risolve i nomi d'epoca -------------------------- #

@pytest.fixture(scope="module")
def whg_db(tmp_path_factory):
    db = tmp_path_factory.mktemp("whg") / "whg.sqlite"
    n = build_whg_sqlite(FIXTURES / "whg-sample.lpf.json", db)
    assert n == 3, f"attesi 3 luoghi, ottenuti {n}"
    return db


@pytest.fixture(scope="module")
def whg_provider(whg_db):
    return WHGLocalProvider(whg_db)


def test_whg_provider_satisfies_protocol(whg_provider):
    assert isinstance(whg_provider, GeocodingProvider)


def test_whg_resolves_historical_name_austerlitz(whg_provider):
    """Il caso che sblocca lo storico: 'Austerlitz' (nome d'epoca) → geometria
    di Slavkov u Brna (nome moderno = titolo)."""
    r = whg_provider.resolve("entity:whg:name:Austerlitz")
    assert r is not None
    assert r.name == "Slavkov u Brna"
    assert r.source == "whg-local"
    assert r.geometry.x == pytest.approx(16.87673)
    assert r.geometry.y == pytest.approx(49.15327)


def test_whg_resolves_by_title_and_id(whg_provider):
    assert whg_provider.resolve("entity:whg:name:Prace").name == "Prace"
    assert whg_provider.resolve("entity:whg:67890").name == "Prace"


def test_whg_polygon_geometry_reduced_to_point(whg_provider):
    """Una geometria areale (Moravia) è ridotta a un punto rappresentativo."""
    r = whg_provider.resolve("entity:whg:name:Mähren")
    assert r is not None and r.name == "Moravia"
    assert 16.0 <= r.geometry.x <= 17.0 and 49.0 <= r.geometry.y <= 50.0


def test_whg_unknown_and_foreign_ref_return_none(whg_provider):
    assert whg_provider.resolve("entity:whg:name:Atlantis") is None
    assert whg_provider.resolve("entity:geonames:name:Lyon") is None  # non è un ref whg


def test_whg_is_registered():
    assert "whg-local" in available_providers()


# --- Nomi storici/alternati (via scalabile, GeoNames alternateNames) ---------- #

@pytest.fixture(scope="module")
def geonames_db_with_alt(tmp_path_factory):
    db = tmp_path_factory.mktemp("geonames_alt") / "sample.sqlite"
    n = build_geonames_sqlite(
        FIXTURES / "geonames-sample.tsv", db,
        alt_names_path=FIXTURES / "geonames-altnames-sample.tsv",
    )
    assert n == 5
    return db


def test_historical_name_resolves_via_alternatenames(geonames_db_with_alt):
    """Il caso che rende scalabile lo storico SENZA WHG: 'Austerlitz' (nome
    storico/tedesco) → Slavkov u Brna, da GeoNames alternateNames."""
    p = GeoNamesLocalProvider(geonames_db_with_alt)
    r = p.resolve("entity:geonames:name:Austerlitz")
    assert r is not None and r.name == "Slavkov u Brna"
    assert r.geometry.x == pytest.approx(16.87673)


def test_alternatename_variant_resolves(geonames_db_with_alt):
    p = GeoNamesLocalProvider(geonames_db_with_alt)
    assert p.resolve("entity:geonames:name:Brünn").name == "Brno"


def test_non_toponym_lang_codes_excluded(geonames_db_with_alt):
    """I codici non-toponomastici (link/wkdt/...) non entrano nell'indice nomi."""
    p = GeoNamesLocalProvider(geonames_db_with_alt)
    assert p.resolve("entity:geonames:name:https://example.org/slavkov") is None


def test_canonical_name_still_works_with_alt_table(geonames_db_with_alt):
    """Aggiungere alt_names non rompe il match canonico moderno."""
    p = GeoNamesLocalProvider(geonames_db_with_alt)
    assert p.resolve("entity:geonames:name:Brno").name == "Brno"


def test_db_without_alt_table_falls_back_gracefully(geonames_db):
    """Un DB costruito SENZA alternateNames continua a risolvere i nomi canonici
    (la query UNION cade con grazia sul solo match canonico)."""
    p = GeoNamesLocalProvider(geonames_db)
    assert p.resolve("entity:geonames:name:Brno").name == "Brno"


def test_default_providers_empty_when_no_substrates(tmp_path):
    """Nessun DB presente → cascata vuota (comportamento storico invariato)."""
    assert default_geocoding_providers(substrates_root=tmp_path) == []


def test_default_providers_autodetects_present_dbs(geonames_db, whg_db, tmp_path):
    """Auto-detect: costruisce i provider per i DB presenti su disco."""
    (tmp_path / "geonames").mkdir()
    (tmp_path / "whg").mkdir()
    import shutil
    shutil.copy(geonames_db, tmp_path / "geonames" / "geonames.sqlite")
    shutil.copy(whg_db, tmp_path / "whg" / "whg.sqlite")
    provs = default_geocoding_providers(substrates_root=tmp_path)
    names = {p.name for p in provs}
    assert "geonames-local" in names
    assert "whg-local" in names
    # e la cascata auto-rilevata risolve davvero
    r = EntityResolver(fallback_providers=provs)
    assert r.resolve("entity:whg:name:Austerlitz").name == "Slavkov u Brna"


def test_combined_cascade_modern_and_historical(geonames_db, whg_db):
    """Cascata con entrambi i provider: i ref prefix-scoped non confliggono.
    GeoNames risolve il moderno, WHG risolve lo storico."""
    r = EntityResolver(
        fallback_providers=[GeoNamesLocalProvider(geonames_db), WHGLocalProvider(whg_db)]
    )
    modern = r.resolve("entity:geonames:name:Brno")
    historical = r.resolve("entity:whg:name:Austerlitz")
    assert modern.source == "geonames-local" and modern.name == "Brno"
    assert historical.source == "whg-local" and historical.name == "Slavkov u Brna"

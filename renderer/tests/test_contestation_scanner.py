"""Test del contestation scanner (V0.3.1).

Il scanner scopre i territori contesi referenziati nei layer di un documento
mappa (via entity_ref, members, label text che matchano `trigger_focus`) e
verifica che ognuno abbia una scelta di disambiguazione esplicita o un
default applicabile dalla classe.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from gesta_renderer.contestation_scanner import (
    ContestationReport,
    scan_contestation,
)
from gesta_renderer.loader import load_yaml
from gesta_renderer.registry import Registry

FIXTURES = Path(__file__).parent / "fixtures"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _territories() -> dict[str, Any]:
    """Carica il substrato canonico disputed-territories (no geometrie)."""
    return Registry().load_substrate_disputed_territories()


def _bare_class() -> dict[str, Any]:
    return Registry().resolve_class("gesta-core/bare@1.0")


def _continental_class() -> dict[str, Any]:
    return Registry().resolve_class("gesta-core/continental-narrative@1.0")


def _map_with_crimea_zone(
    *,
    disambig_state: dict[str, str] | None = None,
    use_disputed_ref: bool = True,
) -> dict[str, Any]:
    """Costruisce un documento mappa minimale con una zona che referenzia la
    Crimea via entity_ref di tipo disputed-territories.
    """
    ref = "entity:disputed-territories:crimea" if use_disputed_ref else "entity:UKR"
    return {
        "gesta_version": "1.0",
        "format_type": "map",
        "id": "doc-test-contestation-001",
        "class": "gesta-core/continental-narrative@1.0",
        "metadata": {
            "title": "Test contestation",
            "authors": ["Test"],
            "publication_date": "2026-05-14",
            "language": "it",
            "temporal_reference": {"type": "instant", "value": "2026-05-14"},
        },
        "disambiguation_state": disambig_state or {},
        "map_region": {
            "basemap": {
                "extent": {"bbox": [20, 38, 50, 52]},
                "projection": {"type": "lambert-conformal-conic", "centered_on": [35, 45]},
                "substrate": {"base": "natural-earth-50m"},
            },
            "layers": [
                {
                    "id": "zone-crimea",
                    "type": "zone",
                    "subtype": "control-contested",
                    "label": "Crimea",
                    "members": [{"entity_ref": ref}],
                }
            ],
        },
    }


# ---------------------------------------------------------------------------
# Test 1 — documento clean (Crimea dichiarata esplicitamente)
# ---------------------------------------------------------------------------

def test_scan_clean_when_explicit_disambig():
    """Crimea referenziata + dichiarata in disambiguation_state → clean."""
    map_doc = _map_with_crimea_zone(disambig_state={"crimea": "dual_name"})
    class_doc = _continental_class()
    territories = _territories()

    report = scan_contestation(map_doc, class_doc, territories)

    assert isinstance(report, ContestationReport)
    assert report.is_clean
    assert report.errors == []
    assert report.warnings == []
    assert report.applied_defaults == []


# ---------------------------------------------------------------------------
# Test 2 — Crimea + continental-narrative + nessun disambig_state → 1 warning
# ---------------------------------------------------------------------------

def test_scan_applies_class_default_with_warning():
    """Crimea referenziata, no disambig_state, classe continental-narrative
    → 1 warning con applied_default = ('crimea', 'dual_name')."""
    map_doc = _map_with_crimea_zone()
    class_doc = _continental_class()
    territories = _territories()

    report = scan_contestation(map_doc, class_doc, territories)

    assert report.is_clean  # no errors, solo warnings
    assert len(report.warnings) == 1
    assert "crimea" in report.warnings[0]
    assert ("crimea", "dual_name") in report.applied_defaults


# ---------------------------------------------------------------------------
# Test 3 — Crimea + classe bare + nessun disambig_state → 1 error (ASK_ALWAYS)
# ---------------------------------------------------------------------------

def test_scan_bare_class_requires_explicit_disambig():
    """Classe bare ha class_defaults[bare] = ASK_ALWAYS per ogni territorio
    conteso → scanner deve produrre error."""
    map_doc = _map_with_crimea_zone()
    map_doc["class"] = "gesta-core/bare@1.0"
    class_doc = _bare_class()
    territories = _territories()

    report = scan_contestation(map_doc, class_doc, territories)

    assert not report.is_clean
    assert len(report.errors) == 1
    assert "crimea" in report.errors[0]
    # Almeno un riferimento a ASK_ALWAYS o "esplicita" deve essere presente.
    msg = report.errors[0].lower()
    assert "esplicita" in msg or "ask_always" in msg
    assert report.applied_defaults == []


# ---------------------------------------------------------------------------
# Test 4 — documento senza territori sensibili → report vuoto
# ---------------------------------------------------------------------------

def test_scan_no_sensitive_entities_returns_empty():
    """Documento minimale che parla solo di Italia → no errors, no warnings."""
    map_doc = load_yaml(FIXTURES / "minimal.gesta.yaml")
    # Rimuovi il disambiguation_state esistente per essere sicuri che non sia
    # quello a "salvare" il documento.
    map_doc["disambiguation_state"] = {}
    # Sostituisci ogni layer con un singolo zone su Italia + label Italia.
    map_doc["map_region"]["layers"] = [
        {
            "id": "zone-italy",
            "type": "zone",
            "subtype": "political-de-jure",
            "label": "Italia",
            "members": [{"entity_ref": "entity:ITA"}],
        },
        {
            "id": "label-italy",
            "type": "label",
            "subtype": "toponym-country",
            "text": "ITALIA",
            "anchor": {"entity_ref": "entity:ITA"},
        },
    ]
    class_doc = _continental_class()
    territories = _territories()

    report = scan_contestation(map_doc, class_doc, territories)

    assert report.is_clean
    assert report.errors == []
    assert report.warnings == []
    assert report.applied_defaults == []


# ---------------------------------------------------------------------------
# Test 5 — label text che matcha trigger_focus
# ---------------------------------------------------------------------------

def test_scan_trigger_focus_match_via_label_text():
    """Un label con testo 'krym' (trigger_focus di crimea) deve far scattare
    lo scanner anche senza entity_ref disputed esplicita."""
    map_doc = {
        "gesta_version": "1.0",
        "format_type": "map",
        "id": "doc-test-trigger-focus",
        "class": "gesta-core/bare@1.0",
        "metadata": {
            "title": "Test trigger focus",
            "authors": ["Test"],
            "publication_date": "2026-05-14",
            "language": "it",
            "temporal_reference": {"type": "instant", "value": "2026-05-14"},
        },
        "disambiguation_state": {},
        "map_region": {
            "basemap": {
                "extent": {"bbox": [20, 38, 50, 52]},
                "projection": {"type": "lambert-conformal-conic", "centered_on": [35, 45]},
                "substrate": {"base": "natural-earth-110m"},
            },
            "layers": [
                {
                    "id": "label-krym",
                    "type": "label",
                    "subtype": "toponym-region",
                    "text": "Krym",
                    "anchor": {"coordinates": [34.0, 45.0]},
                }
            ],
        },
    }
    class_doc = _bare_class()
    territories = _territories()

    report = scan_contestation(map_doc, class_doc, territories)

    # Precise trigger (Jack 2026-06-12): "Krym" is only a TEXT mention (a toponym
    # label), not an entity_ref drawing the territory → NO hard error, just a soft
    # non-blocking advisory warning. The render must not be blocked by incidental prose.
    assert report.is_clean              # warnings don't block
    assert not report.errors
    assert len(report.warnings) == 1
    assert "crimea" in report.warnings[0]
    assert "trigger_focus" in report.warnings[0]


# ---------------------------------------------------------------------------
# Test 6 — always_require_explicit: default di classe non sufficiente
# ---------------------------------------------------------------------------

def _map_with_taiwan_zone(*, disambig_state: dict[str, str] | None = None) -> dict[str, Any]:
    return {
        "gesta_version": "1.0",
        "format_type": "map",
        "id": "doc-test-taiwan",
        "class": "gesta-core/continental-narrative@1.0",
        "metadata": {
            "title": "Taiwan test",
            "authors": ["Test"],
            "publication_date": "2026-06-09",
            "language": "en",
            "temporal_reference": {"type": "instant", "value": "2026-06-09"},
        },
        "disambiguation_state": disambig_state or {},
        "map_region": {
            "basemap": {
                "extent": {"bbox": [115, 20, 130, 30]},
                "projection": {"type": "mercator"},
                "substrate": {"base": "natural-earth-110m"},
            },
            "layers": [
                {
                    "id": "zone-taiwan",
                    "type": "zone",
                    "subtype": "political-de-facto",
                    "label": "Taiwan",
                    "members": [{"entity_ref": "entity:disputed-territories:taiwan"}],
                }
            ],
        },
    }


def test_always_require_explicit_blocks_class_default():
    """Taiwan ha always_require_explicit=true: anche con continental-narrative
    (che ha un default per taiwan), lo scanner DEVE produrre un error se
    il documento non dichiara esplicitamente in disambiguation_state."""
    map_doc = _map_with_taiwan_zone()
    class_doc = _continental_class()
    territories = _territories()

    report = scan_contestation(map_doc, class_doc, territories)

    assert not report.is_clean
    assert len(report.errors) == 1
    assert "taiwan" in report.errors[0]
    assert "always_require_explicit" in report.errors[0] or "ESPLICITA" in report.errors[0]
    # Nessun default applicato — il documento deve dichiararlo esplicitamente.
    assert report.applied_defaults == []


def test_always_require_explicit_clean_when_doc_declares():
    """Taiwan + disambig_state esplicito nel documento → clean."""
    map_doc = _map_with_taiwan_zone(disambig_state={"taiwan": "name_only_neutral"})
    class_doc = _continental_class()
    territories = _territories()

    report = scan_contestation(map_doc, class_doc, territories)

    assert report.is_clean
    assert report.errors == []
    assert report.applied_defaults == []


# ---------------------------------------------------------------------------
# Extra — fixture esistenti devono passare clean (vincolo del task)
# ---------------------------------------------------------------------------

def test_existing_crimea_disambig_fixtures_are_clean():
    """I 4 fixture di crimea-disambig dichiarano esplicitamente la Crimea →
    scanner deve essere clean per tutti."""
    fixture_dir = FIXTURES / "crimea-disambig"
    files = sorted(fixture_dir.glob("*.gesta.yaml"))
    assert len(files) >= 4, f"Atteso ≥4 fixture, trovati {len(files)}"

    registry = Registry()
    territories = registry.load_substrate_disputed_territories()

    for f in files:
        map_doc = load_yaml(f)
        class_doc = registry.resolve_class(map_doc["class"])
        report = scan_contestation(map_doc, class_doc, territories)
        assert report.is_clean, (
            f"Fixture {f.name} non clean: errors={report.errors!r}"
        )
        # Le fixture dichiarano esplicitamente crimea → no applied_defaults.
        assert report.applied_defaults == [], (
            f"Fixture {f.name} avrebbe dovuto avere disambig esplicita "
            f"(no applied_defaults), invece: {report.applied_defaults!r}"
        )


# ---------------------------------------------------------------------------
# Precise trigger (Jack 2026-06-12): text-only mention never hard-blocks
# ---------------------------------------------------------------------------

def test_always_explicit_text_only_mention_does_not_block():
    """Taiwan is always_require_explicit. Named only in a label TEXT (no entity_ref
    drawing it) → NO hard error, just a soft warning; render proceeds. The entity_ref
    path still enforces (see test_always_require_explicit_blocks_class_default)."""
    map_doc = {
        "gesta_version": "1.0", "format_type": "map", "id": "doc-taiwan-text",
        "class": "gesta-core/continental-narrative@1.0",
        "metadata": {"title": "East Asia", "authors": ["t"],
                     "publication_date": "2026-06-12", "language": "en",
                     "temporal_reference": {"type": "instant", "value": "2026-06-12"}},
        "disambiguation_state": {},
        "map_region": {
            "basemap": {"extent": {"bbox": [110, 18, 130, 30]},
                        "projection": {"type": "mercator", "centered_on": [120, 24]},
                        "substrate": {"base": "natural-earth-110m"}},
            "layers": [
                {"id": "lbl", "type": "label", "subtype": "toponym-region",
                 "text": "Taiwan", "anchor": {"coordinates": [121.0, 23.5]}},
            ],
        },
    }
    report = scan_contestation(map_doc, _continental_class(), _territories())
    assert report.is_clean            # NOT blocked by an incidental text mention
    assert not report.errors
    assert any("taiwan" in w for w in report.warnings)

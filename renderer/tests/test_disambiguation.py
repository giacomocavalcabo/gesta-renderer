"""Test della disambiguation resolution."""

from __future__ import annotations

from pathlib import Path

from gesta_renderer.disambiguation import resolve_disambiguation
from gesta_renderer.loader import load_yaml
from gesta_renderer.registry import Registry

FIXTURES = Path(__file__).parent / "fixtures"


def test_resolve_minimal_map():
    map_doc = load_yaml(FIXTURES / "minimal.gesta.yaml")
    registry = Registry()
    class_doc = registry.resolve_class(map_doc["class"])

    report = resolve_disambiguation(map_doc, class_doc, registry)

    assert report.is_complete
    assert len(report.decisions) == 2

    by_id = {d.entity_id: d for d in report.decisions}
    assert "crimea" in by_id
    assert by_id["crimea"].mode_id == "dual_name"
    assert by_id["crimea"].source == "document"

    assert "taiwan" in by_id
    assert by_id["taiwan"].mode_id == "name_only_neutral"
    assert by_id["taiwan"].source == "document"


def test_resolve_picks_localized_label_for_english():
    """Quando `metadata.language: en`, il resolver sceglie label_translations.en
    invece del label canonico italiano. Coerente con il principio iterate-concrete:
    pilot su Crimea + eastern-ukraine-occupied, copertura cresce per evidenza.
    """
    map_doc = load_yaml(FIXTURES / "minimal.gesta.yaml")
    map_doc["metadata"]["language"] = "en"

    registry = Registry()
    class_doc = registry.resolve_class(map_doc["class"])
    report = resolve_disambiguation(map_doc, class_doc, registry)

    by_id = {d.entity_id: d for d in report.decisions}
    # Crimea dual_name ha label_translations.en
    assert by_id["crimea"].mode_label == "Crimea — RU de facto / UA de jure"
    assert by_id["crimea"].mode_source is not None
    assert "UNGA" in by_id["crimea"].mode_source, (
        f"En source deve contenere UNGA (non AGNU italiano). Got: {by_id['crimea'].mode_source!r}"
    )


def test_resolve_falls_back_to_canonical_when_translation_missing():
    """Se non c'è translation per la lingua richiesta, fallback al label canonico (IT)."""
    map_doc = load_yaml(FIXTURES / "minimal.gesta.yaml")
    map_doc["metadata"]["language"] = "fr"  # nessuna traduzione FR

    registry = Registry()
    class_doc = registry.resolve_class(map_doc["class"])
    report = resolve_disambiguation(map_doc, class_doc, registry)

    by_id = {d.entity_id: d for d in report.decisions}
    # Taiwan name_only_neutral non ha label_translations → fallback canonical
    assert by_id["taiwan"].mode_label is not None
    # Crimea dual_name canonical label IT
    assert "RU de facto" in by_id["crimea"].mode_label  # presente in entrambe le lingue, OK


def test_resolve_explicit_language_overrides_metadata():
    """Il parametro language esplicito vince su metadata.language."""
    map_doc = load_yaml(FIXTURES / "minimal.gesta.yaml")
    map_doc["metadata"]["language"] = "it"

    registry = Registry()
    class_doc = registry.resolve_class(map_doc["class"])
    report = resolve_disambiguation(map_doc, class_doc, registry, language="en")

    by_id = {d.entity_id: d for d in report.decisions}
    assert "UNGA" in (by_id["crimea"].mode_source or "")


def test_resolve_unknown_entity():
    """Un'entità non in disputed-territories.json o contested-toponyms.json deve produrre error."""
    map_doc = load_yaml(FIXTURES / "minimal.gesta.yaml")
    map_doc["disambiguation_state"]["totally-fake-entity"] = "some_mode"

    registry = Registry()
    class_doc = registry.resolve_class(map_doc["class"])

    report = resolve_disambiguation(map_doc, class_doc, registry)
    assert not report.is_complete
    assert any("totally-fake-entity" in e for e in report.errors)


def test_resolve_invalid_mode():
    """Un mode non valido per l'entità deve produrre error."""
    map_doc = load_yaml(FIXTURES / "minimal.gesta.yaml")
    map_doc["disambiguation_state"]["crimea"] = "totally_invalid_mode"

    registry = Registry()
    class_doc = registry.resolve_class(map_doc["class"])

    report = resolve_disambiguation(map_doc, class_doc, registry)
    assert not report.is_complete
    assert any("totally_invalid_mode" in e for e in report.errors)

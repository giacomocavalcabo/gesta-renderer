"""Test del validator JSON Schema."""

from __future__ import annotations

from pathlib import Path

from gesta_renderer.loader import load_yaml
from gesta_renderer.validator import validate_document

FIXTURES = Path(__file__).parent / "fixtures"
REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def test_validate_minimal_map():
    doc = load_yaml(FIXTURES / "minimal.gesta.yaml")
    report = validate_document(doc, format_type="map")
    assert report.valid, f"Errori: {[str(e) for e in report.errors]}"
    assert report.format_type == "map"


def test_validate_all_classes():
    """Tutte le 6 classi gesta-core devono validare."""
    classes_dir = REPO_ROOT / "registry" / "classes" / "gesta-core"
    files = sorted(classes_dir.glob("*.gesta-class.yaml"))
    assert len(files) == 6, f"Atteso 6 classi, trovate {len(files)}"

    for f in files:
        doc = load_yaml(f)
        report = validate_document(doc, format_type="class")
        assert report.valid, f"Errori in {f.name}: {[str(e) for e in report.errors]}"


def test_validate_all_schemas():
    """Tutti i 5 schemi map-type gesta-core devono validare."""
    schemas_dir = REPO_ROOT / "registry" / "schemas" / "gesta-core"
    files = sorted(schemas_dir.glob("*.gesta-schema.yaml"))
    assert len(files) == 5, f"Atteso 5 schemi, trovati {len(files)}"

    for f in files:
        doc = load_yaml(f)
        report = validate_document(doc, format_type="schema")
        assert report.valid, f"Errori in {f.name}: {[str(e) for e in report.errors]}"


def test_invalid_map_missing_required():
    """Un documento senza campi required deve fallire."""
    bad = {"gesta_version": "1.0", "format_type": "map", "id": "bad"}
    report = validate_document(bad, format_type="map")
    assert not report.valid
    assert any("required" in str(e).lower() or "richiesto" in str(e).lower() for e in report.errors)


def test_invalid_map_wrong_format_type():
    """format_type sbagliato per uno schema deve fallire."""
    doc = load_yaml(FIXTURES / "minimal.gesta.yaml")
    doc["format_type"] = "class"  # corrupt
    report = validate_document(doc, format_type="map")
    assert not report.valid


def test_schema_rejects_entity_ref_unknown_sub_source():
    """Schema deve rifiutare entity_ref con sub-source non in oneOf.

    Storia di questo test:
    - Linea 1 (ADR 0005): catchava `entity:disputed-territories:*` come "sub-source
      ignoto", AI hallucination al test Mar Nero Turno 1.
    - Linea 2 (ADR 0009 D1.d): `entity:disputed-territories:*` e `entity:osm:*`
      sono ora prima-classe in oneOf. Il test resta semanticamente utile per
      catchare sub-source *futuri* che l'AI inventa prima che siano wired.
      Esempio paradigmatico: `entity:pleiades:*` (riservato V2 mondo antico),
      `entity:facility:*` (speculativo). Vedi ADR 0009 §Limiti noti.
    """
    doc = load_yaml(FIXTURES / "minimal.gesta.yaml")
    # corrupt: cambia il members del primo zone-layer ad un sub-source ignoto
    for layer in doc["map_region"]["layers"]:
        if layer.get("type") == "zone":
            layer["members"][0]["entity_ref"] = "entity:pleiades:roma-antica"
            break
    report = validate_document(doc, format_type="map")
    assert not report.valid, "Schema deve rifiutare sub-source non in oneOf"


def test_resolvability_dry_run_catches_unknown_iso():
    """Dry-run del resolver deve catturare ISO code inesistenti.

    Schema accetta entity:XYZ (3 lettere maiuscole, sintassi OK) ma il
    resolver non lo trova in Natural Earth → errore di resolvability.
    """
    from gesta_renderer.resolvability import check_entity_resolvability

    doc = load_yaml(FIXTURES / "minimal.gesta.yaml")
    for layer in doc["map_region"]["layers"]:
        if layer.get("type") == "zone":
            layer["members"][0]["entity_ref"] = "entity:XYZ"  # sintassi OK, ISO inesistente
            break
    # Schema OK
    schema_report = validate_document(doc, format_type="map")
    assert schema_report.valid, "Schema deve accettare entity:XYZ (sintassi OK)"
    # Resolvability fallisce
    res_report = check_entity_resolvability(doc)
    assert not res_report.is_clean, "Dry-run deve catturare ISO inesistente"
    assert any("XYZ" in e for e in res_report.errors)


def test_resolvability_passes_for_valid_iso():
    """Dry-run su entity_ref tutti validi (es. entity:ITA) deve essere clean."""
    from gesta_renderer.resolvability import check_entity_resolvability

    doc = load_yaml(FIXTURES / "minimal.gesta.yaml")
    res_report = check_entity_resolvability(doc)
    assert res_report.is_clean, (
        f"minimal.gesta.yaml usa solo entity:ITA, deve passare. Errori: {res_report.errors}"
    )
    assert "entity:ITA" in res_report.checked

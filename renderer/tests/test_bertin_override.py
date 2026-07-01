"""Tests for §2.3 Bertin validator override.

Bertin violations are errors by default (blocking valid=False).
With override_bertin: true + override_bertin_motivation: "..." they become
non-blocking warnings.

Coverage:
1. No Bertin violations → valid=True (baseline).
2. >8 explicit hues → error (blocking) without override.
3. override_bertin=true + motivation → demoted to warning, valid=True.
4. override_bertin=true but no motivation → error (invalid override).
5. choropleth-qualitative + quantitative method → error without override.
6. override_bertin=true + motivation with qualitative+quantitative → warning.
7. Schema: override_bertin_motivation must be ≥10 chars.
"""

from __future__ import annotations

from typing import Any

from gesta_renderer.validator import validate_document

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_HUES = [
    "#aa1111", "#bb2222", "#cc3333", "#dd4444", "#ee5555",
    "#aa6666", "#bb7777", "#cc8888", "#dd9999",  # 9 distinct hues
]


def _make_map_doc(
    layers: list[dict[str, Any]],
    override_bertin: bool | None = None,
    override_bertin_motivation: str | None = None,
) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "gesta_version": "1.0",
        "format_type": "map",
        "id": "test-bertin-override",
        "class": "gesta-core/bare@1.0",
        "metadata": {
            "title": "Bertin override test",
            "authors": ["Test"],
            "publication_date": "2026-06-09",
            "language": "en",
            "temporal_reference": {"type": "instant", "value": "2026-06-09"},
        },
        "map_region": {
            "basemap": {
                "extent": {"bbox": [6.0, 36.0, 19.0, 48.0]},
                "projection": {"type": "mercator"},
            },
            "layers": layers,
        },
    }
    if override_bertin is not None:
        doc["override_bertin"] = override_bertin
    if override_bertin_motivation is not None:
        doc["override_bertin_motivation"] = override_bertin_motivation
    return doc


def _zone_with_hue(zone_id: str, hue: str) -> dict[str, Any]:
    return {
        "id": zone_id,
        "type": "zone",
        "subtype": "influence-sphere",
        "label": zone_id,
        "members": [{"entity_ref": "entity:ITA"}],
        "style": {"fill": hue},
    }


def _qualitative_zone_with_quantitative_method() -> dict[str, Any]:
    # No `value` on members — schema-valid, but Bertin application check fires
    # because subtype=choropleth-qualitative + method=natural-breaks (ordinal method
    # for nominal data = Bertin construction error §B.12).
    return {
        "id": "qual-zone",
        "type": "zone",
        "subtype": "choropleth-qualitative",
        "label": "Qual zone",
        "members": [
            {"entity_ref": "entity:ITA"},
            {"entity_ref": "entity:FRA"},
        ],
        "scheme": {"method": "natural-breaks"},
    }


# ---------------------------------------------------------------------------
# 1. Baseline: no Bertin violations
# ---------------------------------------------------------------------------


def test_no_bertin_violations_is_clean():
    """No Bertin violations → valid=True, no errors."""
    doc = _make_map_doc([_zone_with_hue("z1", "#aa1111")])
    report = validate_document(doc, format_type="map")
    bertin_errors = [e for e in report.errors if "Bertin" in str(e) or "tinte" in str(e)]
    assert not bertin_errors


# ---------------------------------------------------------------------------
# 2. >8 hues → error (no override)
# ---------------------------------------------------------------------------


def test_too_many_hues_is_blocking_error():
    """9 explicit hues → Bertin violation is a blocking error (valid=False)."""
    layers = [_zone_with_hue(f"z{i}", h) for i, h in enumerate(_HUES)]
    doc = _make_map_doc(layers)
    report = validate_document(doc, format_type="map")
    assert not report.valid, "9 hues must produce blocking error without override"
    bertin_errors = [e for e in report.errors if "tinte" in str(e).lower() or "Bertin" in str(e)]
    assert len(bertin_errors) >= 1


# ---------------------------------------------------------------------------
# 3. override_bertin=true + motivation → warning only
# ---------------------------------------------------------------------------


def test_override_bertin_with_motivation_demotes_to_warning():
    """override_bertin=true + motivation → Bertin violations become warnings."""
    layers = [_zone_with_hue(f"z{i}", h) for i, h in enumerate(_HUES)]
    doc = _make_map_doc(
        layers,
        override_bertin=True,
        override_bertin_motivation="Mappa etnica multi-gruppo: ogni tinta identifica un gruppo etnolinguistico distinto.",
    )
    report = validate_document(doc, format_type="map")
    assert report.valid, f"With override+motivation must be valid. Errors: {report.errors}"
    bertin_warnings = [w for w in report.warnings if "tinte" in str(w).lower() or "Bertin" in str(w)]
    assert len(bertin_warnings) >= 1, "Bertin violation should still appear as warning"


# ---------------------------------------------------------------------------
# 4. override_bertin=true but no motivation → error
# ---------------------------------------------------------------------------


def test_override_bertin_without_motivation_is_error():
    """override_bertin=true but missing motivation → validation error."""
    layers = [_zone_with_hue(f"z{i}", h) for i, h in enumerate(_HUES)]
    doc = _make_map_doc(layers, override_bertin=True)
    report = validate_document(doc, format_type="map")
    assert not report.valid
    motivation_error = any(
        "motivation" in str(e).lower() or "override_bertin_motivation" in str(e)
        for e in report.errors
    )
    assert motivation_error, f"Must error on missing motivation. Errors: {report.errors}"


# ---------------------------------------------------------------------------
# 5. choropleth-qualitative + quantitative method → error without override
# ---------------------------------------------------------------------------


def test_qualitative_choropleth_quantitative_method_is_error():
    """choropleth-qualitative + natural-breaks is a Bertin construction error."""
    doc = _make_map_doc([_qualitative_zone_with_quantitative_method()])
    report = validate_document(doc, format_type="map")
    assert not report.valid
    bertin_errors = [e for e in report.errors if "Bertin" in str(e) or "qualitative" in str(e).lower()]
    assert len(bertin_errors) >= 1


# ---------------------------------------------------------------------------
# 6. Same + override → warning
# ---------------------------------------------------------------------------


def test_qualitative_choropleth_override_with_motivation():
    """override_bertin + motivation bypasses qualitative+quantitative Bertin error."""
    doc = _make_map_doc(
        [_qualitative_zone_with_quantitative_method()],
        override_bertin=True,
        override_bertin_motivation="Mappa retorica: il gradiente di valore enfatizza gerarchia editoriale intenzionale.",
    )
    report = validate_document(doc, format_type="map")
    assert report.valid, f"Override must clear Bertin error. Errors: {report.errors}"


# ---------------------------------------------------------------------------
# 7. Schema: override_bertin_motivation must be ≥10 chars
# ---------------------------------------------------------------------------


def test_schema_rejects_short_motivation():
    """override_bertin_motivation < 10 chars → schema error."""
    layers = [_zone_with_hue(f"z{i}", h) for i, h in enumerate(_HUES)]
    doc = _make_map_doc(
        layers,
        override_bertin=True,
        override_bertin_motivation="breve",  # 5 chars < 10
    )
    report = validate_document(doc, format_type="map")
    assert not report.valid, "Schema should reject motivation shorter than 10 chars"

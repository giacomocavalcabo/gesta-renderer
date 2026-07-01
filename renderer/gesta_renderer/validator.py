"""Validation di file Gesta contro i JSON Schemas autoritativi.

Carica gli schemi da `../format-spec/v1/` (relativi al package).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema import ValidationError as JsonSchemaValidationError

# Path al format-spec/v1 — risale dal package alla root del repo
_PACKAGE_ROOT = Path(__file__).resolve().parent.parent.parent
_SCHEMA_DIR = _PACKAGE_ROOT / "format-spec" / "v1"


class ValidationError(Exception):
    """Errore di validazione di un documento Gesta."""

    def __init__(self, message: str, errors: list[ValidationIssue] | None = None):
        super().__init__(message)
        self.errors: list[ValidationIssue] = errors or []


@dataclass
class ValidationIssue:
    """Singolo problema di validazione."""

    path: str
    message: str
    severity: str = "error"  # error | warning

    def __str__(self) -> str:
        return f"[{self.severity}] {self.path}: {self.message}"


@dataclass
class ValidationReport:
    """Report completo di validazione."""

    valid: bool
    format_type: str
    errors: list[ValidationIssue] = field(default_factory=list)
    warnings: list[ValidationIssue] = field(default_factory=list)

    def __bool__(self) -> bool:
        return self.valid


_VALIDATORS_CACHE: dict[str, Draft202012Validator] = {}


def _get_validator(format_type: str) -> Draft202012Validator:
    """Lazy-load del validator per il format_type richiesto."""
    if format_type in _VALIDATORS_CACHE:
        return _VALIDATORS_CACHE[format_type]

    schema_file_map = {
        "map": "map.schema.json",
        "class": "class.schema.json",
        "schema": "schema.schema.json",
    }
    if format_type not in schema_file_map:
        raise ValidationError(
            f"format_type non riconosciuto: {format_type!r}. "
            f"Atteso: {list(schema_file_map.keys())}"
        )

    schema_path = _SCHEMA_DIR / schema_file_map[format_type]
    if not schema_path.is_file():
        raise ValidationError(
            f"Schema file non trovato: {schema_path}. "
            f"Verificare che format-spec/v1/ sia presente nel repo."
        )

    with schema_path.open(encoding="utf-8") as f:
        schema = json.load(f)

    validator = Draft202012Validator(schema)
    _VALIDATORS_CACHE[format_type] = validator
    return validator


def validate_document(doc: dict[str, Any], format_type: str | None = None) -> ValidationReport:
    """Valida un documento Gesta contro lo schema appropriato.

    Args:
        doc: Documento parsato (dict).
        format_type: Tipo. Se None, si legge da doc['format_type'].

    Returns:
        ValidationReport con `valid` boolean e lista di errori/warnings.
    """
    if format_type is None:
        format_type = doc.get("format_type")
        if not isinstance(format_type, str):
            return ValidationReport(
                valid=False,
                format_type="<unknown>",
                errors=[
                    ValidationIssue(
                        path="$",
                        message="format_type mancante o non stringa",
                    )
                ],
            )

    try:
        validator = _get_validator(format_type)
    except ValidationError as e:
        return ValidationReport(
            valid=False,
            format_type=format_type,
            errors=[ValidationIssue(path="$", message=str(e))],
        )

    issues: list[ValidationIssue] = []
    for err in validator.iter_errors(doc):
        issues.append(
            ValidationIssue(
                path=_format_jsonpath(err),
                message=err.message,
            )
        )

    # Application-level checks with human-readable messages.
    # Schema oneOf produces cryptic "X is not valid under any of the given
    # schemas" errors; these checks emit targeted messages alongside.
    # Pattern: belt-and-suspenders + ADR 0005 (EntityRef tightening).
    # The schema errors stay so the user has the formal evidence; the
    # application messages stay so the user understands what to fix.
    warnings: list[ValidationIssue] = []
    if format_type == "map":
        issues.extend(_check_zone_members_xor_composition(doc))
        warnings.extend(_check_marker_symbol_consistency(doc))
        warnings.extend(_check_legend_for_categorical_encoding(doc))
        warnings.extend(_check_provenance(doc))
        # §2.3 Bertin override: senza override → errori bloccanti; con override +
        # motivazione → warning non-bloccanti (l'autore dichiara intento retorico).
        bertin_issues = _check_color_discipline(doc)
        if bertin_issues:
            override = doc.get("override_bertin", False)
            motivation = doc.get("override_bertin_motivation", "")
            if override and motivation:
                warnings.extend(bertin_issues)
            elif override and not motivation:
                issues.append(ValidationIssue(
                    path="$.override_bertin_motivation",
                    message=(
                        "override_bertin è true ma override_bertin_motivation è "
                        "assente o vuoto. Documenta la motivazione retorica/editoriale "
                        "per l'override (minimo 10 caratteri)."
                    ),
                ))
                issues.extend(bertin_issues)
            else:
                issues.extend(bertin_issues)

    return ValidationReport(
        valid=len(issues) == 0,
        format_type=format_type,
        errors=issues,
        warnings=warnings,
    )


#: Forme che portano valore iconico mnemonico (Bertin: identificazione singola)
#: o appartengono alla famiglia-cerchio di default. Variare la forma fra queste
#: dentro una stessa categoria è legittimo solo per `military-base` (anchor=navale
#: vs shield/star=terra, canon §B.2). Vedi canon §B.9.
_ICONIC_OK = {"anchor", "shield", "star", "star-filled", "explosion",
              "target-concentric", "flag-round",
              "circle", "circle-filled", "circle-outline", "circle-double"}


def _check_marker_symbol_consistency(doc: dict[str, Any]) -> list[ValidationIssue]:
    """Warning (non error): la forma di un marker è identità iconica, non
    categoria — Bertin (vol-07 p.95-97,324), canon §B.9. Marker della stessa
    categoria (`subtype`) dovrebbero condividere la forma; la categoria si
    distingue per colore/size, non variando la forma.

    Segnala quando ≥2 marker dello stesso `subtype` portano `style.icon`
    espliciti *diversi* — varietà di forma senza base categoriale. Esenta
    `military-base`, dove anchor (navale) vs shield/star (terra) è una
    distinzione geografica legittima (§B.2). È una guideline di stile pulito,
    quindi warning, non errore: non invalida la mappa.
    """
    issues: list[ValidationIssue] = []
    map_region = doc.get("map_region")
    if not isinstance(map_region, dict):
        return issues
    layers = map_region.get("layers")
    if not isinstance(layers, list):
        return issues

    icons_by_subtype: dict[str, set[str]] = {}
    for layer in layers:
        if not isinstance(layer, dict) or layer.get("type") != "marker":
            continue
        subtype = layer.get("subtype")
        if not isinstance(subtype, str) or subtype == "military-base":
            continue
        style = layer.get("style") or {}
        icon = style.get("icon")
        if isinstance(icon, str):
            icons_by_subtype.setdefault(subtype, set()).add(icon)

    for subtype, icons in icons_by_subtype.items():
        if len(icons) > 1:
            issues.append(
                ValidationIssue(
                    path="$.map_region.layers",
                    severity="warning",
                    message=(
                        f"Marker subtype {subtype!r}: forme diverse "
                        f"({sorted(icons)}) per la stessa categoria. La forma "
                        f"identifica (Bertin: associativa, non selettiva); la "
                        f"categoria si legge dal colore. Canon §B.9: stessa "
                        f"categoria → stessa forma. Usa una sola icona e "
                        f"distingui per color/size, oppure subtype distinti."
                    ),
                )
            )
    return issues


def _map_layers(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Lista dei layer del map_region (vuota se struttura assente/malformata)."""
    map_region = doc.get("map_region")
    if not isinstance(map_region, dict):
        return []
    layers = map_region.get("layers")
    if not isinstance(layers, list):
        return []
    return [l for l in layers if isinstance(l, dict)]


#: Zone il cui colore codifica una CATEGORIA non auto-evidente: senza legenda il
#: lettore non può decodificarle. Le zone politiche standard (de-jure/de-facto,
#: confini) sono escluse — convenzione cartografica condivisa. Vedi canon §B.10.
_CATEGORICAL_ZONE_SUBTYPES = {
    "influence-sphere", "control-contested",
    "choropleth-quantitative", "choropleth-qualitative",
    "ethnic", "linguistic", "religious",
}


def _check_legend_for_categorical_encoding(doc: dict[str, Any]) -> list[ValidationIssue]:
    """Warning: una mappa con codifica-colore categoriale (sfere d'influenza,
    choropleth, mosaici etnico/linguistico/religioso) ma SENZA legenda è muta —
    il lettore non può decodificare i colori. Canon §B.10 (legenda condizionale:
    default-ON per codifiche non auto-evidenti; austerità altrimenti).

    Non blocca: l'autore può avere una ragione (es. legenda nel testo della
    pubblicazione esterna). È una guideline di stile pulito → warning.
    """
    layers = _map_layers(doc)
    categorical = [
        l for l in layers
        if l.get("type") == "zone" and l.get("subtype") in _CATEGORICAL_ZONE_SUBTYPES
    ]
    if not categorical:
        return []
    has_legend = any(
        l.get("type") == "cartouche" and l.get("subtype") == "legend"
        for l in layers
    )
    if has_legend:
        return []
    subtypes = sorted({l.get("subtype") for l in categorical})
    return [
        ValidationIssue(
            path="$.map_region.layers",
            severity="warning",
            message=(
                f"La mappa usa codifica-colore categoriale ({subtypes}) ma non "
                f"ha una legenda (cartouche subtype 'legend'). Senza chiave il "
                f"lettore non può decodificare i colori. Canon §B.10: la legenda "
                f"è default-ON per codifiche non auto-evidenti. Aggiungi una "
                f"cartouche-legend, oppure ometti se la chiave è esterna."
            ),
        )
    ]


def _check_provenance(doc: dict[str, Any]) -> list[ValidationIssue]:
    """Warning: una mappa geopolitica dovrebbe dichiarare la propria provenienza
    (fonti). title/where/when sono già schema-required; `metadata.sources` è
    opzionale e spesso omesso dall'AI. Canon §A.2 (Sources & credits) + tesi
    politico-onesta del progetto (le mappe sono citabili/accademiche).
    """
    md = doc.get("metadata")
    if not isinstance(md, dict):
        return []
    sources = md.get("sources")
    if isinstance(sources, list) and len(sources) > 0:
        return []
    return [
        ValidationIssue(
            path="$.metadata.sources",
            severity="warning",
            message=(
                "Nessuna fonte dichiarata (metadata.sources). Una mappa "
                "geopolitica dovrebbe dichiarare la provenienza dei dati per "
                "essere citabile/verificabile (canon §A.2, map piece 'Sources "
                "& credits'). Aggiungi almeno una fonte."
            ),
        )
    ]


#: Metodi di classificazione QUANTITATIVI: presuppongono un ordine sui valori.
#: Applicarli a un choropleth-qualitative (categorie nominali) è un "errore di
#: costruzione" Bertin — il valore introduce ordine fittizio. Vedi canon §B.12.
_QUANTITATIVE_METHODS = {"natural-breaks", "equal-interval", "quantile"}
_MAX_CATEGORICAL_HUES = 8  # Bertin vol-07 p.96-97: colore selettivo fino a ~7-8 tinte


def _check_color_discipline(doc: dict[str, Any]) -> list[ValidationIssue]:
    """Warning (Bertin vol-07 p.96-97, canon §B.12):
    (a) il colore è selettivo fino a ~7-8 tinte; oltre, le famiglie non si
        isolano più a colpo d'occhio.
    (b) il valore (chiaro→scuro) NON va usato per categorie nominali: un
        `choropleth-qualitative` classificato con metodo quantitativo o polarità
        bipolare usa l'ordine per dati senza ordine — errore di costruzione.
    Conta solo i colori dichiarati esplicitamente (gli override dell'autore/AI),
    non i default di classe.
    """
    issues: list[ValidationIssue] = []
    layers = _map_layers(doc)

    hues: set[str] = set()
    for l in layers:
        style = l.get("style") or {}
        for key in ("fill", "color", "stroke", "stroke_color"):
            v = style.get(key)
            if isinstance(v, str) and v.startswith("#"):
                hues.add(v.lower())
    if len(hues) > _MAX_CATEGORICAL_HUES:
        issues.append(
            ValidationIssue(
                path="$.map_region.layers",
                severity="warning",
                message=(
                    f"{len(hues)} tinte esplicite distinte: oltre ~"
                    f"{_MAX_CATEGORICAL_HUES} il colore perde selettività (Bertin "
                    f"vol-07 p.96-97, canon §B.12) — le categorie non si isolano "
                    f"più a colpo d'occhio. Riduci le categorie o accorpa."
                ),
            )
        )

    for l in layers:
        if l.get("type") != "zone" or l.get("subtype") != "choropleth-qualitative":
            continue
        scheme = l.get("scheme") or l.get("choropleth") or {}
        if not isinstance(scheme, dict):
            continue
        method = scheme.get("method")
        polarity = scheme.get("polarity")
        if method in _QUANTITATIVE_METHODS or polarity == "bipolar":
            issues.append(
                ValidationIssue(
                    path=f"$.map_region.layers (zone {l.get('id', '?')!r})",
                    severity="warning",
                    message=(
                        f"Zone {l.get('id', '?')!r}: choropleth-qualitative "
                        f"(categorie nominali) classificato con "
                        f"{method or polarity!r}, che presuppone un ordine. "
                        f"Bertin: usare il valore/ordine per dati nominali è un "
                        f"errore di costruzione (canon §B.12). Distingui per "
                        f"tinta (colore selettivo), non per valore."
                    ),
                )
            )
    return issues


def _check_zone_members_xor_composition(doc: dict[str, Any]) -> list[ValidationIssue]:
    """Application check: each `zone` layer must declare exactly one of
    `members`, `composition`, or `geometry_source` — not multiple, not none.

    The schema enforces this via the `oneOf` constraint at the top of
    `ZoneLayer`, but its message ("is not valid under any of the given
    schemas") is opaque. This check produces a targeted, human-readable
    message that names the offending zone by id.
    """
    issues: list[ValidationIssue] = []
    map_region = doc.get("map_region")
    if not isinstance(map_region, dict):
        return issues
    layers = map_region.get("layers")
    if not isinstance(layers, list):
        return issues
    for i, layer in enumerate(layers):
        if not isinstance(layer, dict):
            continue
        if layer.get("type") != "zone":
            continue
        layer_id = layer.get("id", f"<layer-{i}>")
        sources = [k for k in ("members", "composition", "geometry_source") if k in layer]
        if len(sources) > 1:
            issues.append(
                ValidationIssue(
                    path=f"$.map_region.layers[{i}]",
                    message=(
                        f"Zone {layer_id!r}: {sources!r} are mutually exclusive. "
                        f"A zone uses exactly one of: members, composition, "
                        f"geometry_source. Remove all but one."
                    ),
                )
            )
        elif len(sources) == 0:
            issues.append(
                ValidationIssue(
                    path=f"$.map_region.layers[{i}]",
                    message=(
                        f"Zone {layer_id!r}: missing geometry declaration. "
                        f"A zone must declare exactly one of: 'members' (list of "
                        f"member entities), 'composition' (spatial operation), or "
                        f"'geometry_source' (external GeoJSON path/url/session)."
                    ),
                )
            )
    return issues


def _format_jsonpath(err: JsonSchemaValidationError) -> str:
    """Format del JSON path di un errore."""
    if err.absolute_path:
        parts = ["$"]
        for p in err.absolute_path:
            if isinstance(p, int):
                parts.append(f"[{p}]")
            else:
                parts.append(f".{p}")
        return "".join(parts)
    return "$"

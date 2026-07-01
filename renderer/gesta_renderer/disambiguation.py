"""Disambiguation resolution.

Combina:
- `disambiguation_profile` della classe applicata (default)
- `disambiguation_state` del documento mappa (override)
- Substrate `disputed-territories.json` + `contested-toponyms.json` (validità modes)

Produce un report di tutte le disambiguazioni applicate, con dichiarazione di
sorgente (class default vs document override) e mode finale per ogni entità.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from gesta_renderer.registry import Registry


# Marker speciale: la classe `bare` richiede risoluzione esplicita per ogni
# territorio conteso (nessun default silenzioso).
ASK_ALWAYS = "ASK_ALWAYS"


@dataclass
class DisambiguationDecision:
    """Singola decisione di disambiguazione."""

    entity_id: str  # "crimea", "persian-arabian-gulf", ecc.
    entity_type: str  # "territory" | "toponym"
    mode_id: str  # mode applicato (es. "de_jure_un", "dual_name")
    mode_label: str  # label human-readable del mode (per legenda), nella lingua del doc
    source: str  # "document" | "class_default" | "missing"
    render_hint: str | None = None  # render hint del mode (per il renderer)
    notes: str | None = None  # note editoriali del mode
    mode_source: str | None = None  # fonte storica del mode (es. "UNGA 68/262"), nella lingua del doc

    def __str__(self) -> str:
        return f"{self.entity_id} → {self.mode_id} (from {self.source})"


def _pick_translation(
    base_value: str | None,
    translations: dict[str, str] | None,
    language: str | None,
) -> str | None:
    """Sceglie la traduzione corretta da `label`/`source` + `*_translations`.

    Logica:
    - Se `language` è None o vuota → ritorna `base_value` (canonical IT).
    - Se `translations` ha la chiave esatta della lingua → usa quella.
    - Se `language` è regionalizzata (es. `en-US`) e c'è la lingua base → usa quella.
    - Altrimenti → fallback al `base_value` canonico.

    La canonical language del substrate è l'italiano (vedi CLAUDE.md). Le altre
    sono opt-in via `*_translations` e crescono per evidenza, non per anticipazione.
    """
    if not language:
        return base_value
    if not translations:
        return base_value
    if language in translations:
        return translations[language]
    # Lingua regionalizzata: prova base (en-US → en)
    base_lang = language.split("-", 1)[0]
    if base_lang != language and base_lang in translations:
        return translations[base_lang]
    return base_value


@dataclass
class DisambiguationReport:
    """Report completo di risoluzione disambiguazioni."""

    decisions: list[DisambiguationDecision] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def is_complete(self) -> bool:
        """True se tutte le entità referenziate hanno una scelta esplicita."""
        return len(self.missing) == 0 and len(self.errors) == 0

    def by_source(self, source: str) -> list[DisambiguationDecision]:
        return [d for d in self.decisions if d.source == source]


def collect_referenced_entities(map_doc: dict[str, Any]) -> set[str]:
    """Scansiona un documento mappa e raccoglie tutte le entità contese referenziate
    direttamente in `disambiguation_state`.

    NB: V0.1 si limita al campo `disambiguation_state`. V1.1 farà scansione
    profonda dei layer per dedurre quali entità sensibili appaiono.
    """
    state = map_doc.get("disambiguation_state") or {}
    if not isinstance(state, dict):
        return set()
    return set(state.keys())


def _temporal_year(value: Any) -> int | None:
    """Anno (con segno per BC) da una ISO-date/period string, o None."""
    if not isinstance(value, str):
        return None
    head = value.lstrip("-")[:4]
    if head.isdigit():
        return -int(head) if value.startswith("-") else int(head)
    return None


def _mode_temporal_warning(entity_id: str, mode_id: str, mode_data: dict, doc_year: int | None) -> str | None:
    """N24: il mode risolto dev'essere coerente col temporal_reference della mappa.

    Confronta `valid_from`/`valid_until` (opzionali, sul mode nel substrato) con
    l'anno del documento. Warning non bloccante quando il mode è anacronistico
    (es. 'de_facto_post_2014' per Crimea su una mappa del 1990).
    """
    if doc_year is None:
        return None
    a, b = _temporal_year(mode_data.get("valid_from")), _temporal_year(mode_data.get("valid_until"))
    if a is not None and doc_year < a:
        return (f"disambiguation temporale: mode '{mode_id}' per '{entity_id}' valido dal "
                f"{mode_data.get('valid_from')}, ma la mappa è al {doc_year} (precedente) — "
                f"mode anacronistico (warning, non errore).")
    if b is not None and doc_year > b:
        return (f"disambiguation temporale: mode '{mode_id}' per '{entity_id}' valido fino al "
                f"{mode_data.get('valid_until')}, ma la mappa è al {doc_year} (successivo) — "
                f"mode anacronistico (warning, non errore).")
    return None


def resolve_disambiguation(
    map_doc: dict[str, Any],
    class_doc: dict[str, Any],
    registry: Registry,
    language: str | None = None,
    repair_invalid: bool = False,
) -> DisambiguationReport:
    """Risolve la disambiguation_state finale per una mappa.

    Args:
        map_doc: Documento mappa parsato.
        class_doc: Documento classe risolta.
        registry: Registry per caricare i substrati territori/toponimi.
        language: Lingua del documento (ISO 639-1 o regionalizzata, es. `en`,
            `en-GB`). Se None, si legge da `map_doc.metadata.language`. Determina
            quale `label_translations`/`source_translations` usare nelle decisioni.

    Returns:
        Report con tutte le decisioni applicate, con label/source nella lingua
        richiesta (o canonical IT in fallback).
    """
    report = DisambiguationReport()
    if language is None:
        language = (map_doc.get("metadata") or {}).get("language")
    _doc_year = _temporal_year(
        ((map_doc.get("metadata") or {}).get("temporal_reference") or {}).get("value")
    )

    try:
        territories_data = registry.load_substrate_disputed_territories()
        toponyms_data = registry.load_substrate_contested_toponyms()
    except Exception as e:  # noqa: BLE001
        report.errors.append(f"Caricamento substrati fallito: {e}")
        return report

    # Index entity_id → entity_data
    territories_idx = {t["id"]: t for t in territories_data.get("territories", [])}
    toponyms_idx = {t["id"]: t for t in toponyms_data.get("toponyms", [])}

    class_profile = class_doc.get("disambiguation_profile") or {}
    doc_state = map_doc.get("disambiguation_state") or {}

    # Unione delle entità referenziate (dal doc + dal class profile in V1.1 sarà
    # esteso). Per ora V0.1: solo dal doc_state esplicito.
    referenced = set(doc_state.keys())

    for entity_id in sorted(referenced):
        # Determina type
        if entity_id in territories_idx:
            entity_type = "territory"
            entity_data = territories_idx[entity_id]
        elif entity_id in toponyms_idx:
            entity_type = "toponym"
            entity_data = toponyms_idx[entity_id]
        else:
            report.errors.append(
                f"Entità sconosciuta in disambiguation_state: {entity_id!r}. "
                f"Verificare i substrati disputed-territories e contested-toponyms."
            )
            continue

        # Determina mode: doc_state ha priorità su class profile
        if entity_id in doc_state:
            mode_id = doc_state[entity_id]
            source = "document"
        elif entity_id in class_profile:
            mode_id = class_profile[entity_id]
            source = "class_default"
        else:
            report.missing.append(entity_id)
            continue

        if mode_id == ASK_ALWAYS:
            report.missing.append(entity_id)
            continue

        # Verifica mode valido per entità
        modes_avail = entity_data.get("modes") or entity_data.get("variants") or {}
        if mode_id not in modes_avail:
            # AI drift: a mode that belongs to a DIFFERENT territory. On the AI path
            # (repair_invalid=True) fall back to the class's configured default for
            # this entity — a valid, pre-approved choice — and repair the document so
            # the correction is visible in the YAML. Strict callers (CLI) hard-fail.
            fallback = class_profile.get(entity_id)
            if repair_invalid and fallback in modes_avail:
                report.warnings.append(
                    f"Mode {mode_id!r} non valido per {entity_id!r} → uso il default "
                    f"di classe {fallback!r} (modi ammessi: {sorted(modes_avail.keys())})."
                )
                doc_state_obj = map_doc.get("disambiguation_state")
                if isinstance(doc_state_obj, dict):
                    doc_state_obj[entity_id] = fallback
                mode_id = fallback
                source = "class_default"
            else:
                report.errors.append(
                    f"Mode {mode_id!r} non valido per {entity_id!r}. "
                    f"Modes ammessi: {sorted(modes_avail.keys())}"
                )
                continue

        mode_data = modes_avail[mode_id]
        _tw = _mode_temporal_warning(entity_id, mode_id, mode_data, _doc_year)
        if _tw:
            report.warnings.append(_tw)
        localized_label = _pick_translation(
            mode_data.get("label"),
            mode_data.get("label_translations"),
            language,
        ) or mode_id
        localized_source = _pick_translation(
            mode_data.get("source"),
            mode_data.get("source_translations"),
            language,
        )
        report.decisions.append(
            DisambiguationDecision(
                entity_id=entity_id,
                entity_type=entity_type,
                mode_id=mode_id,
                mode_label=localized_label,
                source=source,
                render_hint=mode_data.get("render"),
                notes=mode_data.get("notes"),
                mode_source=localized_source,
            )
        )

    return report

"""Contestation scanner.

Scansiona un documento mappa Gesta alla ricerca di **territori contesi**
referenziati nei suoi layer (via `entity_ref`, membri di zone, label text
che matchano `trigger_focus`) e verifica che ognuno abbia una scelta di
disambiguazione esplicita.

A differenza di `disambiguation.py` (che *risolve* le entità dichiarate in
`disambiguation_state`), questo modulo *scopre* quali entità sensibili sono
implicitamente referenziate dai layer della mappa e flagga il fatto che
non siano state dichiarate esplicitamente.

Logica per ogni territorio scoperto:

1. Se `map_doc.disambiguation_state[territory_id]` esiste → OK (clean).
2. Altrimenti, controlla `class_doc.disambiguation_profile[territory_id]`
   e, in fallback, `territory.class_defaults[class_id]`:
   - mode == `ASK_ALWAYS` → **ERROR**.
   - mode valido → **WARNING** + applied_default.
3. Se nessun default è disponibile → **ERROR**.

NB: la separazione tra "risoluzione" (disambiguation.py) e "scansione"
(questo file) è intenzionale: la risoluzione lavora sul set di entità
dichiarate dall'autore; la scansione interroga i layer per scoprire entità
non dichiarate. Sono due responsabilità ortogonali.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# Marker importato per consistenza — stesso valore usato in disambiguation.py.
from gesta_renderer.disambiguation import ASK_ALWAYS


@dataclass
class ContestationReport:
    """Report della scansione di territori contesi nei layer del documento."""

    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # (territory_id, mode_id) — territori per cui è stato applicato un default
    # di classe perché non dichiarati esplicitamente.
    applied_defaults: list[tuple[str, str]] = field(default_factory=list)

    @property
    def is_clean(self) -> bool:
        """True se nessun errore. I warning non bloccano."""
        return len(self.errors) == 0


# ---------------------------------------------------------------------------
# Layer scanning
# ---------------------------------------------------------------------------

def _collect_entity_refs(map_doc: dict[str, Any]) -> set[str]:
    """Estrae tutti gli `entity_ref` referenziati nei layer (ricorsivo sugli inset)."""

    refs: set[str] = set()

    def _walk(obj: Any) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k == "entity_ref" and isinstance(v, str):
                    refs.add(v)
                elif k in ("anchor_start", "anchor_end", "anchor") and isinstance(v, str):
                    # geometry.anchor_start / anchor_end / position.anchor
                    # (anchor è sometimes una stringa entity_ref diretta)
                    if v.startswith("entity:"):
                        refs.add(v)
                else:
                    _walk(v)
        elif isinstance(obj, list):
            for item in obj:
                _walk(item)

    map_region = map_doc.get("map_region") or {}
    layers = map_region.get("layers") or []
    _walk(layers)
    return refs


def _collect_label_texts(map_doc: dict[str, Any]) -> list[str]:
    """Estrae i testi visibili dei layer (label.text, layer.label, cartouche titles).

    Serve a matching dei `trigger_focus` dei territori contesi: una mappa che
    nomina "Crimea" in un toponimo richiede disambiguazione anche se non c'è
    nessun entity_ref a un territorio conteso.
    """

    texts: list[str] = []

    def _walk_layer(layer: dict[str, Any]) -> None:
        # label.text
        if isinstance(layer.get("text"), str):
            texts.append(layer["text"])
        # layer.label (zone, line, marker)
        if isinstance(layer.get("label"), str):
            texts.append(layer["label"])
        # cartouche.contents.title / subtitle
        contents = layer.get("contents")
        if isinstance(contents, dict):
            for k in ("title", "subtitle", "text"):
                if isinstance(contents.get(k), str):
                    texts.append(contents[k])
        # inset ricorsivo
        inset_region = layer.get("inset_map_region")
        if isinstance(inset_region, dict):
            for inner in inset_region.get("layers") or []:
                if isinstance(inner, dict):
                    _walk_layer(inner)

    map_region = map_doc.get("map_region") or {}
    for layer in map_region.get("layers") or []:
        if isinstance(layer, dict):
            _walk_layer(layer)
    return texts


def _entity_ref_matches_territory(entity_ref: str, territory_id: str) -> bool:
    """True se l'`entity_ref` punta esplicitamente al territorio conteso.

    Forme accettate (case-insensitive sul suffisso):
        entity:territory:<id>
        entity:disputed:<id>
        entity:disputed-territories:<id>
    """
    if not entity_ref.startswith("entity:"):
        return False
    payload = entity_ref[len("entity:"):]
    if ":" not in payload:
        return False
    sub_source, sub_id = payload.split(":", 1)
    if sub_source not in ("territory", "disputed", "disputed-territories"):
        return False
    return sub_id.lower() == territory_id.lower()


def _text_hits_trigger(text: str, trigger_focus: list[str]) -> str | None:
    """Restituisce il trigger matchato (case-insensitive substring), o None."""
    if not text:
        return None
    haystack = text.lower()
    for trigger in trigger_focus:
        if not trigger:
            continue
        if trigger.lower() in haystack:
            return trigger
    return None


# ---------------------------------------------------------------------------
# Scanner principale
# ---------------------------------------------------------------------------

def scan_contestation(
    map_doc: dict[str, Any],
    class_doc: dict[str, Any],
    territories_data: dict[str, Any],
) -> ContestationReport:
    """Scansiona un documento mappa per territori contesi non dichiarati.

    Args:
        map_doc: documento mappa parsato (con `disambiguation_state` e
            `map_region.layers`).
        class_doc: documento classe risolta (con `id`, `disambiguation_profile`).
        territories_data: substrato `disputed-territories` caricato (dict con
            chiave `territories` = lista di territori canonici).

    Returns:
        `ContestationReport` con errors/warnings/applied_defaults.
    """
    report = ContestationReport()

    territories = (territories_data or {}).get("territories") or []
    if not territories:
        return report

    class_id = class_doc.get("id") or ""
    class_profile: dict[str, str] = class_doc.get("disambiguation_profile") or {}
    doc_state: dict[str, str] = map_doc.get("disambiguation_state") or {}

    # Pre-collect refs e label texts una sola volta (scan O(layers + territories)).
    entity_refs = _collect_entity_refs(map_doc)
    label_texts = _collect_label_texts(map_doc)

    # Per ogni territorio canonico, controlla se è referenziato.
    for territory in territories:
        territory_id = territory.get("id")
        if not territory_id:
            continue

        # Trigger PRECISO: il territorio è un elemento cartografico reale (entity_ref
        # in zona/marker/linea) → enforcement pieno.
        hit_via_ref = any(
            _entity_ref_matches_territory(ref, territory_id) for ref in entity_refs
        )
        # Menzione solo testuale (label/titolo/prosa) → segnale debole.
        triggered_by_text: str | None = None
        if not hit_via_ref:
            triggers = territory.get("trigger_focus") or []
            for text in label_texts:
                triggered_by_text = _text_hits_trigger(text, triggers)
                if triggered_by_text:
                    break

        if not hit_via_ref and not triggered_by_text:
            continue

        if territory_id in doc_state:
            # Già dichiarato — il resolver lo valida. Clean per noi.
            continue

        # PRECISE TRIGGER (decisione Jack, 2026-06-12): un territorio conteso RICHIEDE
        # la disambiguazione solo quando è DISEGNATO come entità (entity_ref). Una mera
        # menzione testuale in una label/titolo/annotation NON blocca il render — al più
        # un avviso soft non bloccante. Così la disciplina vale dove rappresenti davvero
        # il territorio, senza far fallire briefing normali che nominano e basta
        # Taiwan/Gerusalemme/Crimea. (Prima: hard-error sul testo → falsi positivi.)
        if not hit_via_ref:
            report.warnings.append(
                f"Territorio conteso {territory_id!r} nominato in un testo "
                f"(trigger_focus={triggered_by_text!r}) ma non disegnato come entità. "
                f"Se lo stai rappresentando, dichiara una scelta in `disambiguation_state`."
            )
            continue

        # --- Territorio DISEGNATO via entity_ref → enforcement pieno. ---
        always_explicit = territory.get("always_require_explicit", False)

        # Territori always_require_explicit: nemmeno un default di classe basta.
        if always_explicit:
            report.errors.append(
                f"Territorio conteso {territory_id!r} disegnato (entity_ref) "
                f"richiede disambiguazione ESPLICITA nel documento "
                f"(always_require_explicit=true): il default di classe non è "
                f"sufficiente per questo territorio politicamente sensibile. "
                f"Aggiungere a `disambiguation_state`."
            )
            continue

        # Cerca default: prima class_profile, poi territory.class_defaults[class_id].
        applied_mode: str | None = None
        default_source: str | None = None

        if territory_id in class_profile:
            applied_mode = class_profile[territory_id]
            default_source = f"class_profile[{class_id!r}]"
        else:
            class_defaults = territory.get("class_defaults") or {}
            if class_id in class_defaults:
                applied_mode = class_defaults[class_id]
                default_source = f"territory.class_defaults[{class_id!r}]"

        if applied_mode is None:
            report.errors.append(
                f"Territorio conteso {territory_id!r} disegnato (entity_ref) "
                f"ma nessuna disambiguazione esplicita né default disponibile "
                f"per la classe {class_id!r}."
            )
            continue

        if applied_mode == ASK_ALWAYS:
            report.errors.append(
                f"Territorio conteso {territory_id!r} disegnato (entity_ref) "
                f"richiede disambiguazione esplicita: la classe {class_id!r} "
                f"non fornisce default ({applied_mode}). Aggiungerlo a "
                f"`disambiguation_state` nel documento."
            )
            continue

        # Default applicabile → warning.
        report.warnings.append(
            f"Territorio conteso {territory_id!r} disegnato (entity_ref) "
            f"senza disambiguazione esplicita. Applicato default da "
            f"{default_source} = {applied_mode!r}. Considera dichiarazione "
            f"esplicita in `disambiguation_state`."
        )
        report.applied_defaults.append((territory_id, applied_mode))

    return report

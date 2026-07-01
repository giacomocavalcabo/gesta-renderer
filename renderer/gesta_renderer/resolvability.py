"""Dry-run resolvability check per entity_ref.

Lo schema JSON valida la *sintassi* degli entity_ref. Questo modulo verifica
che ogni ref dichiarato nel documento sia effettivamente *risolvibile a
runtime* dall'entity_resolver — cioè che il resolver abbia il vocabolario
e il dato per restituire una geometry.

Senza questo check, il pattern di "confident failure" è strutturale:
schema OK → render skip silenzioso → mappa che sembra a posto ma manca
elementi. Vedi notes ai-test-mar-nero/notes.md per il caso emerso al
Turno 1 (eastern-ukraine-occupied).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from gesta_renderer.entity_resolver import EntityResolutionError, EntityResolver
from gesta_renderer.substrate_loader import get_natural_earth


@dataclass
class ResolvabilityReport:
    """Report del dry-run di risoluzione su tutti gli entity_ref del documento."""

    checked: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def is_clean(self) -> bool:
        return len(self.errors) == 0


def _collect_entity_refs(doc: dict[str, Any]) -> list[tuple[str, str]]:
    """Estrae tutti gli entity_ref dichiarati nel documento.

    Ritorna una lista di (json_path_approssimato, ref_string) per ogni
    occorrenza. Cattura: zone.members[i].entity_ref, label/marker/zone.anchor.entity_ref,
    line.geometry.anchor_start/anchor_end, marker.position.entity_ref e .anchor,
    e recursione su inset_map_region.
    """
    refs: list[tuple[str, str]] = []

    def _walk(obj: Any, path: str) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                child_path = f"{path}.{k}"
                if (
                    k in ("entity_ref", "anchor_start", "anchor_end", "anchor")
                    and isinstance(v, str)
                    and v.startswith("entity:")
                ):
                    refs.append((child_path, v))
                else:
                    _walk(v, child_path)
        elif isinstance(obj, list):
            for i, item in enumerate(obj):
                _walk(item, f"{path}[{i}]")

    _walk(doc, "$")
    return refs


def check_entity_resolvability(
    doc: dict[str, Any],
    resolver: EntityResolver | None = None,
) -> ResolvabilityReport:
    """Verifica che ogni entity_ref nel documento sia risolvibile dal resolver.

    Il resolver utilizzato deve usare la **stessa risoluzione Natural Earth
    del documento** (letta da `basemap.substrate.base`). Altrimenti il
    dry-run fallisce su entità presenti a 50m/10m ma non a 110m (es. Malta,
    Cipro Nord), pur essendo perfettamente renderizzabili.

    Args:
        doc: documento mappa parsato.
        resolver: istanza di EntityResolver. Se None, ne istanzia uno con
            il Natural Earth alla risoluzione dichiarata dal doc (fallback 110m).

    Returns:
        ResolvabilityReport. is_clean=True se tutti i ref sono risolvibili.
    """
    report = ResolvabilityReport()

    refs = _collect_entity_refs(doc)
    if not refs:
        return report

    if resolver is None:
        substrate_base = (
            (doc.get("map_region") or {}).get("basemap", {}).get("substrate") or {}
        ).get("base", "natural-earth-110m")
        if substrate_base.startswith("natural-earth-"):
            ne_resolution = substrate_base.removeprefix("natural-earth-")
        else:
            ne_resolution = "110m"
        from gesta_renderer.geocoding_providers import default_geocoding_providers
        resolver = EntityResolver(
            natural_earth=get_natural_earth(ne_resolution),
            fallback_providers=default_geocoding_providers(),
        )
    for path, ref in refs:
        report.checked.append(ref)
        try:
            resolver.resolve(ref)
        except EntityResolutionError as e:
            report.errors.append(f"{path}: {ref!r} non risolvibile — {e}")
    return report

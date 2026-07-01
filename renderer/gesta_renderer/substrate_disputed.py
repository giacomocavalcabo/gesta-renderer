"""Disputed-territories substrate wrapper — Linea 2 D3.

Espone `registry/substrates/disputed-territories/v1.json` come resolvable
entity_ref di prima classe (`entity:disputed-territories:<id>`) per
`EntityResolver`. Simmetrico a `substrate_osm.py`.

Il file v1.json esisteva da prima di Linea 2 (creato per disambiguation
overlay precedente) — qui viene **wrapped** in un'API di lookup per il
resolver, non duplicato.

V0.3 — risoluzione name-based via `id` del territory (es. `crimea`,
`eastern-ukraine-occupied`). Le geometrie GeoJSON vengono convertite a
shapely `BaseGeometry` via `shapely.geometry.shape()`.

Il `detail_level` (regional / continental / world / local) governa la
risoluzione spaziale della geometria. V0.3 default: `continental`
(scala country/multi-country, NE 50m), con cascata di fallback.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from shapely.geometry import shape as shapely_shape
from shapely.geometry.base import BaseGeometry

from gesta_renderer.registry import Registry

logger = logging.getLogger(__name__)


@dataclass
class DisputedTerritoryEntry:
    """Una entry del substrate disputed-territories esposta come entità."""

    id: str
    names: dict[str, list[str]] = field(default_factory=dict)
    geometry: BaseGeometry | None = None
    geometry_detail_level: str | None = None  # "regional" | "continental" | ...
    geometry_provenance: Any = None

    def display_name(self, lang: str = "en") -> str | None:
        """Nome canonico per il display, fallback alle altre lingue."""
        names = self.names.get(lang)
        if names:
            return names[0]
        for lang_key in ("en", "it", "fr", "es"):
            names = self.names.get(lang_key)
            if names:
                return names[0]
        # Ultima chance: prima lingua disponibile
        for vals in self.names.values():
            if vals:
                return vals[0]
        return None


class DisputedTerritoriesSubstrate:
    """Wrapper di `Registry.load_substrate_disputed_territories` come lookup
    per il resolver.

    Args:
        registry: istanza `Registry` (default: nuovo `Registry()`).
        detail_level: `regional` | `continental` (default) | `world` | `local`.
            Governa quale geometria GeoJSON si carica via cascata di fallback.

    Raises:
        FileNotFoundError: il substrate disputed-territories v1.json non esiste.
    """

    def __init__(
        self,
        registry: Registry | None = None,
        detail_level: str = "continental",
    ):
        self._registry = registry or Registry()
        self._detail_level = detail_level
        data = self._registry.load_substrate_disputed_territories(
            detail_level=detail_level
        )
        self.version: str = data.get("version", "unknown")
        self._entries: dict[str, DisputedTerritoryEntry] = {}
        for territory in data.get("territories", []):
            t_id = territory["id"]
            geom_dict = territory.get("geometry")
            geom: BaseGeometry | None = None
            if geom_dict is not None:
                try:
                    geom = shapely_shape(geom_dict)
                except Exception as e:
                    logger.warning(
                        "Disputed territory %r: GeoJSON shape conversion fallita "
                        "a detail_level=%r — %s",
                        t_id, detail_level, e,
                    )
            self._entries[t_id] = DisputedTerritoryEntry(
                id=t_id,
                names=dict(territory.get("names") or {}),
                geometry=geom,
                geometry_detail_level=territory.get("_geometry_detail_level"),
                geometry_provenance=territory.get("_geometry_provenance"),
            )

    def resolve_id(self, t_id: str) -> tuple[BaseGeometry, DisputedTerritoryEntry]:
        """Risolve un id di territorio a `(geometry, entry)`.

        Args:
            t_id: id del territorio (es. `'crimea'`).

        Returns:
            Tupla `(geometry, entry)`. La geometria è una shapely
            `BaseGeometry` (Polygon o MultiPolygon a seconda dell'entrata).

        Raises:
            KeyError: id non in substrate. Messaggio include gli id
                disponibili e suggerimento operativo.
            RuntimeError: l'id esiste ma la geometria non è disponibile
                al detail_level corrente (cascata di fallback fallita).
        """
        entry = self._entries.get(t_id)
        if entry is None:
            available = ", ".join(sorted(self._entries.keys()))
            raise KeyError(
                f"Disputed territory id {t_id!r} non in substrate "
                f"(registry/substrates/disputed-territories/v1.json). "
                f"Id disponibili: [{available}]. Aggiungi al substrate o "
                f"correggi l'entity_ref."
            )
        if entry.geometry is None:
            raise RuntimeError(
                f"Disputed territory {t_id!r}: geometria non disponibile a "
                f"detail_level={self._detail_level!r}. Probabile causa: il "
                f"file GeoJSON corrispondente in "
                f"registry/substrates/disputed-territories/geometries/ non "
                f"esiste a quella risoluzione. Verificare geometry_ref "
                f"nell'entry del substrate."
            )
        return entry.geometry, entry

    def has_id(self, t_id: str) -> bool:
        return t_id in self._entries

    def ids(self) -> list[str]:
        return sorted(self._entries.keys())

    def __len__(self) -> int:
        return len(self._entries)


def get_disputed_substrate(
    registry: Registry | None = None,
    detail_level: str = "continental",
) -> DisputedTerritoriesSubstrate:
    """Default loader del substrate disputed-territories."""
    return DisputedTerritoriesSubstrate(registry=registry, detail_level=detail_level)

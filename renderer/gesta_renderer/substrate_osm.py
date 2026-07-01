"""OSM substrate loader — Linea 2 D2.

Carica `registry/substrates/osm/slug-curated.yaml` (formato definito da
`slug-curated.schema.json`) e espone risoluzione name-based slug → geometria
WGS84 per `EntityResolver`.

V0.3 — name-based slug only. La forma id-based (`entity:osm:way/<id>`) è
schema-valid (vedi ADR 0009 §Decision) ma la runtime resolution è rimandata
a V0.4; il dispatcher in `EntityResolver` la rifiuta con messaggio esplicito
che suggerisce di aggiungere uno slug curato.

V0.3 — solo `geometry_kind: point`. Polygon e linestring nella tabella curata
sono riservati per espansione futura.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from shapely.geometry import Point
from shapely.geometry.base import BaseGeometry


@dataclass
class OSMCuratedEntry:
    """Una entry della curated OSM table."""

    slug: str
    name_full: str
    lat: float
    lon: float
    geometry_kind: str = "point"
    osm_type: str | None = None
    osm_id: int | None = None
    country_iso_a3: str | None = None
    categories: list[str] = field(default_factory=list)
    notes: str | None = None
    sources: list[str] = field(default_factory=list)


class OSMSubstrate:
    """Loader e risolutore della curated OSM table.

    Args:
        curated_path: path al file YAML della curated table. Se assente, usa
            il path standard `registry/substrates/osm/slug-curated.yaml`.

    Raises:
        FileNotFoundError: il path della curated table non esiste.
        ValueError: il file YAML non è conforme al curated schema (manca
            `version` o `entries`).
    """

    def __init__(self, curated_path: Path):
        if not curated_path.is_file():
            raise FileNotFoundError(
                f"OSM curated table non trovata: {curated_path}. "
                f"Verificare che registry/substrates/osm/slug-curated.yaml "
                f"sia presente nel repo."
            )
        with curated_path.open(encoding="utf-8") as f:
            data: dict[str, Any] = yaml.safe_load(f)

        if "version" not in data or "entries" not in data:
            raise ValueError(
                f"OSM curated table {curated_path} non conforme: required "
                f"'version' e 'entries'. Vedi slug-curated.schema.json."
            )

        self.version: str = data["version"]
        self._entries: dict[str, OSMCuratedEntry] = {}
        for slug, entry_data in data["entries"].items():
            self._entries[slug] = OSMCuratedEntry(
                slug=slug,
                name_full=entry_data["name_full"],
                lat=float(entry_data["lat"]),
                lon=float(entry_data["lon"]),
                geometry_kind=entry_data.get("geometry_kind", "point"),
                osm_type=entry_data.get("osm_type"),
                osm_id=entry_data.get("osm_id"),
                country_iso_a3=entry_data.get("country_iso_a3"),
                categories=list(entry_data.get("categories") or []),
                notes=entry_data.get("notes"),
                sources=list(entry_data.get("sources") or []),
            )

    def resolve_slug(self, slug: str) -> tuple[BaseGeometry, OSMCuratedEntry]:
        """Risolve uno slug a `(geometria, entry)`.

        Args:
            slug: stringa kebab-case (es. `'mont-saint-jean'`).

        Returns:
            Tupla `(geometry, entry)`. La geometria è un `shapely.Point`
            con `(lon, lat)` WGS84 (convenzione shapely/GeoJSON).

        Raises:
            KeyError: slug non in curated table. Messaggio include
                gli slug disponibili e suggerimento operativo.
            NotImplementedError: l'entry ha `geometry_kind` ≠ 'point'
                (riservato per espansione futura).
        """
        entry = self._entries.get(slug)
        if entry is None:
            available = ", ".join(sorted(self._entries.keys()))
            raise KeyError(
                f"OSM slug {slug!r} non in curated table "
                f"(registry/substrates/osm/slug-curated.yaml, version "
                f"{self.version}). Slug disponibili: [{available}]. "
                f"Aggiungi entry alla tabella oppure usa id-based "
                f"entity:osm:<type>/<id> (runtime id-based rimandata a "
                f"V0.4, vedi ADR 0009 §Tradeoff)."
            )
        if entry.geometry_kind != "point":
            raise NotImplementedError(
                f"OSM slug {slug!r} ha geometry_kind={entry.geometry_kind!r}; "
                f"V0.3 supporta solo 'point'. Polygon/linestring riservati "
                f"per espansione futura (V0.4+)."
            )
        return Point(entry.lon, entry.lat), entry

    def has_slug(self, slug: str) -> bool:
        return slug in self._entries

    def slugs(self) -> list[str]:
        return sorted(self._entries.keys())

    def __len__(self) -> int:
        return len(self._entries)


def get_osm_substrate(curated_path: Path | None = None) -> OSMSubstrate:
    """Default loader della OSM curated table.

    Risolve il path standard `registry/substrates/osm/slug-curated.yaml`
    relativo al package root, senza richiedere argomenti dal caller.
    """
    if curated_path is None:
        package_root = Path(__file__).resolve().parent.parent.parent
        curated_path = (
            package_root / "registry" / "substrates" / "osm" / "slug-curated.yaml"
        )
    return OSMSubstrate(curated_path)

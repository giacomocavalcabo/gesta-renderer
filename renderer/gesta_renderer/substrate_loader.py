"""Substrate loader per dati geografici.

V0.2: solo Natural Earth 110m countries. Caricamento singolo all'avvio,
indice ISO3 + ISO2 → geometry in memoria (singleton).

V0.3+: aggiunta Natural Earth 50m, OSM extracts, disputed-territories
geometry overrides.
"""

from __future__ import annotations

import logging
from functools import cached_property
from pathlib import Path
from typing import Any

import geopandas as gpd
from shapely.geometry.base import BaseGeometry

logger = logging.getLogger(__name__)

# Path al registry — risale dal package alla root del repo
_PACKAGE_ROOT = Path(__file__).resolve().parent.parent.parent
_NATURAL_EARTH_DIR = _PACKAGE_ROOT / "registry" / "substrates" / "natural-earth"


class SubstrateError(Exception):
    """Errore di caricamento substrato."""


class NaturalEarthLoader:
    """Loader del substrato Natural Earth.

    Singleton in memoria per sessione. Costruisce indici ISO3/ISO2 → geometry
    al primo accesso. Successivi lookup O(1).
    """

    def __init__(self, resolution: str = "110m"):
        """Inizializza il loader.

        Args:
            resolution: '110m' | '50m' | '10m' (V0.2: solo 110m disponibile).
        """
        self.resolution = resolution
        self.shapefile_path = (
            _NATURAL_EARTH_DIR / resolution / f"ne_{resolution}_admin_0_countries.shp"
        )
        if not self.shapefile_path.is_file():
            raise SubstrateError(
                f"Natural Earth {resolution} countries shapefile non trovato: "
                f"{self.shapefile_path}. "
                f"Scaricare da naturalearthdata.com o eseguire setup script."
            )

    @cached_property
    def gdf(self) -> gpd.GeoDataFrame:
        """GeoDataFrame completo (cached)."""
        logger.info(f"Caricamento Natural Earth {self.resolution} countries...")
        gdf = gpd.read_file(self.shapefile_path)
        logger.info(f"Caricati {len(gdf)} country records (CRS={gdf.crs}).")
        return gdf

    @cached_property
    def by_iso3(self) -> dict[str, BaseGeometry]:
        """Indice ADM0_A3 (ISO 3166-1 alpha-3) → geometry."""
        return {row.ADM0_A3: row.geometry for row in self.gdf.itertuples()}

    @cached_property
    def by_iso2(self) -> dict[str, BaseGeometry]:
        """Indice ISO_A2 (ISO 3166-1 alpha-2) → geometry."""
        # Alcuni country hanno ISO_A2 = '-99' (es. France, Norway, Kosovo).
        # Useremo il fallback `name` ma per V0.2 marca -99 come None.
        idx = {}
        for row in self.gdf.itertuples():
            iso2 = getattr(row, "ISO_A2", None)
            if iso2 and iso2 != "-99":
                idx[iso2] = row.geometry
        return idx

    @cached_property
    def by_name(self) -> dict[str, BaseGeometry]:
        """Indice NAME (display name) → geometry. Fallback per casi -99."""
        return {row.NAME: row.geometry for row in self.gdf.itertuples()}

    @cached_property
    def country_attributes(self) -> dict[str, dict[str, Any]]:
        """Attributi completi indexati per ADM0_A3."""
        idx = {}
        for row in self.gdf.itertuples(index=False):
            attrs = row._asdict()
            attrs.pop("geometry", None)
            idx[attrs["ADM0_A3"]] = attrs
        return idx

    def get(self, code: str) -> BaseGeometry | None:
        """Resolve di un ISO code (alpha-2 o alpha-3) a geometry.

        Args:
            code: ISO 3166-1 alpha-2 o alpha-3 (es. 'IT', 'ITA', 'RU', 'RUS').

        Returns:
            Geometry MultiPolygon o None se non trovato.
        """
        code = code.upper()
        if len(code) == 3 and code in self.by_iso3:
            return self.by_iso3[code]
        if len(code) == 2 and code in self.by_iso2:
            return self.by_iso2[code]
        return None


# Singleton globale (lazy init)
_default_loader: NaturalEarthLoader | None = None


def get_natural_earth(resolution: str = "110m") -> NaturalEarthLoader:
    """Ritorna il loader Natural Earth singleton (lazy init)."""
    global _default_loader
    if _default_loader is None or _default_loader.resolution != resolution:
        _default_loader = NaturalEarthLoader(resolution=resolution)
    return _default_loader

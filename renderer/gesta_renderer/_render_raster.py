"""Renderer per layer type "raster" — overlay PNG/JPG georeferenziato.

Posizionamento: ax.imshow con extent=[lon_min, lon_max, lat_min, lat_max]
e transform=ccrs.PlateCarree(). Il PNG deve essere già georeferenziato
(l'utente o l'AI fornisce le coordinate dell'extent nel DSL).
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def _render_raster(
    ax: Any,
    layer: dict[str, Any],
    assets_dir: Path | None,
) -> bool:
    """Piazza un'immagine PNG/JPG come overlay geografico.

    Args:
        ax: matplotlib Axes con proiezione cartopy.
        layer: dict DSL del layer (type=raster).
        assets_dir: directory radice degli asset del progetto.

    Returns:
        True se il raster è stato renderizzato.
    """
    import cartopy.crs as ccrs
    import matplotlib.pyplot as plt

    asset_id = layer.get("asset_id")
    style = layer.get("style") or {}
    extent_spec = layer.get("extent") or {}

    # Validazione extent
    required_keys = ("lon_min", "lon_max", "lat_min", "lat_max")
    missing = [k for k in required_keys if k not in extent_spec]
    if missing:
        logger.warning(
            "Raster layer '%s': extent incompleto — campi mancanti: %s",
            layer.get("id"), missing,
        )
        return False

    lon_min = float(extent_spec["lon_min"])
    lon_max = float(extent_spec["lon_max"])
    lat_min = float(extent_spec["lat_min"])
    lat_max = float(extent_spec["lat_max"])

    if lon_min >= lon_max:
        logger.warning("Raster layer '%s': lon_min >= lon_max", layer.get("id"))
        return False
    if lat_min >= lat_max:
        logger.warning("Raster layer '%s': lat_min >= lat_max", layer.get("id"))
        return False

    opacity = max(0.0, min(1.0, float(style.get("opacity", 1.0))))
    zorder = int(style.get("zorder", 2))

    # Carica immagine
    if not asset_id:
        logger.warning("Raster layer '%s': asset_id mancante", layer.get("id"))
        return False
    if not assets_dir:
        logger.warning("Raster layer '%s': assets_dir non fornita", layer.get("id"))
        return False

    img = None
    loaded_path = None
    for candidate in [
        assets_dir / f"{asset_id}.png",
        assets_dir / f"{asset_id}.jpg",
        assets_dir / f"{asset_id}.jpeg",
        assets_dir / asset_id,
    ]:
        if candidate.exists():
            loaded_path = candidate
            break

    if loaded_path is None:
        logger.warning(
            "Raster layer '%s': file non trovato per asset_id='%s' in %s",
            layer.get("id"), asset_id, assets_dir,
        )
        return False

    try:
        img = plt.imread(str(loaded_path))
    except Exception as exc:
        logger.warning("Impossibile caricare raster %s: %s", loaded_path, exc)
        return False

    # matplotlib imshow extent: [left, right, bottom, top]
    ax.imshow(
        img,
        extent=[lon_min, lon_max, lat_min, lat_max],
        transform=ccrs.PlateCarree(),
        alpha=opacity,
        zorder=zorder,
        origin="upper",
        interpolation="lanczos",
        aspect="auto",
    )
    return True

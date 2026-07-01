"""Renderer per layer type "icon" — icone custom (PNG/SVG) a coordinate geografiche.

Usa matplotlib OffsetImage + AnnotationBbox per piazzare immagini arbitrarie
a coordinate WGS84 sulla proiezione cartopy.
"""
from __future__ import annotations

import io
import logging
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

_SIZE_TO_PX: dict[str, int] = {
    "small": 24,
    "medium": 40,
    "large": 64,
    "xl": 96,
}


def _load_png_bytes(data: bytes) -> "np.ndarray | None":
    """Carica PNG bytes → RGBA float32 array."""
    import matplotlib.pyplot as plt
    try:
        img = plt.imread(io.BytesIO(data))
        return _normalize_rgba(img)
    except Exception as exc:
        logger.warning("Impossibile decodificare immagine: %s", exc)
        return None


def _normalize_rgba(img: np.ndarray) -> np.ndarray:
    if img.dtype == np.uint8:
        img = img.astype(np.float32) / 255.0
    if img.ndim == 2:  # grayscale
        img = np.stack([img, img, img, np.ones_like(img)], axis=-1)
    elif img.shape[2] == 3:  # RGB → RGBA
        img = np.concatenate([img, np.ones((*img.shape[:2], 1), dtype=img.dtype)], axis=-1)
    return img


def _load_asset_image(asset_path: Path) -> "np.ndarray | None":
    """Carica PNG/JPG/SVG → numpy RGBA float32."""
    import matplotlib.pyplot as plt

    if not asset_path.exists():
        logger.warning("Icon asset non trovato: %s", asset_path)
        return None

    if asset_path.suffix.lower() == ".svg":
        try:
            import cairosvg
            png_bytes = cairosvg.svg2png(url=str(asset_path), output_width=96)
            return _load_png_bytes(png_bytes)
        except ImportError:
            logger.warning(
                "cairosvg non disponibile — SVG icon non renderizzata. "
                "Installa: pip install cairosvg"
            )
            return None
        except Exception as exc:
            logger.warning("Conversione SVG asset fallita: %s", exc)
            return None

    try:
        img = plt.imread(str(asset_path))
        return _normalize_rgba(img)
    except Exception as exc:
        logger.warning("Impossibile caricare asset %s: %s", asset_path, exc)
        return None


def _load_svg_inline(svg_text: str) -> "np.ndarray | None":
    """Rasterizza SVG inline → numpy RGBA float32."""
    try:
        import cairosvg
        png_bytes = cairosvg.svg2png(bytestring=svg_text.encode(), output_width=96)
        return _load_png_bytes(png_bytes)
    except ImportError:
        logger.warning(
            "cairosvg non disponibile — svg_inline non renderizzato. "
            "Installa: pip install cairosvg"
        )
        return None
    except Exception as exc:
        logger.warning("svg_inline render fallito: %s", exc)
        return None


def _render_icon(
    ax: Any,
    layer: dict[str, Any],
    theme: Any,
    assets_dir: Path | None,
) -> bool:
    """Piazza icone custom a coordinate geografiche.

    Args:
        ax: matplotlib Axes con proiezione cartopy.
        layer: dict DSL del layer (type=icon).
        theme: Theme risolto (non usato direttamente, per consistenza di firma).
        assets_dir: directory radice degli asset del progetto.

    Returns:
        True se almeno un'icona è stata renderizzata.
    """
    import cartopy.crs as ccrs
    from matplotlib.offsetbox import AnnotationBbox, OffsetImage

    style = layer.get("style") or {}
    asset_id = layer.get("asset_id")
    svg_inline = layer.get("svg_inline")
    positions = layer.get("positions") or []

    if not positions:
        logger.warning("Icon layer '%s' senza positions — skip", layer.get("id"))
        return False

    # Risolvi immagine
    img: np.ndarray | None = None
    if svg_inline:
        img = _load_svg_inline(svg_inline)
    elif asset_id and assets_dir:
        for candidate in [
            assets_dir / f"{asset_id}.png",
            assets_dir / f"{asset_id}.jpg",
            assets_dir / f"{asset_id}.jpeg",
            assets_dir / f"{asset_id}.svg",
            assets_dir / asset_id,  # asset_id potrebbe includere già l'estensione
        ]:
            if candidate.exists():
                img = _load_asset_image(candidate)
                break

    if img is None:
        logger.warning(
            "Icon layer '%s': immagine non disponibile (asset_id=%s, svg_inline=%s)",
            layer.get("id"), asset_id, bool(svg_inline),
        )
        return False

    # Dimensione: px come zoom relativo alla dimensione dell'immagine
    size_spec = style.get("size", "medium")
    if isinstance(size_spec, dict):
        px = float(size_spec.get("px", 40))
    else:
        px = float(_SIZE_TO_PX.get(str(size_spec), _SIZE_TO_PX["medium"]))

    max_dim = max(img.shape[:2])
    zoom = px / max_dim if max_dim > 0 else 1.0

    opacity = float(style.get("opacity", 1.0))
    anchor = style.get("anchor", "center")
    # box_alignment: (horizontal_fraction, vertical_fraction)
    # vertical: bottom=0.0 (icona sopra il punto), center=0.5, top=1.0 (icona sotto)
    box_alignment_y = {"bottom": 0.0, "center": 0.5, "top": 1.0}.get(str(anchor), 0.5)

    rendered = 0
    for pos in positions:
        if not isinstance(pos, dict):
            continue
        lon: float | None = None
        lat: float | None = None

        if "coordinates" in pos:
            coords = pos["coordinates"]
            if isinstance(coords, (list, tuple)) and len(coords) >= 2:
                lon, lat = float(coords[0]), float(coords[1])
        elif "entity_ref" in pos:
            # entity_ref richiede il resolver — non disponibile in questa firma.
            # Log e skip: l'utente deve usare coordinates o passare il resolver.
            logger.warning(
                "Icon layer '%s': entity_ref '%s' — usa coordinates: [lon, lat]",
                layer.get("id"), pos["entity_ref"],
            )
            continue

        if lon is None or lat is None:
            continue

        imagebox = OffsetImage(img, zoom=zoom, alpha=opacity)
        ab = AnnotationBbox(
            imagebox,
            (lon, lat),
            xycoords=ccrs.PlateCarree()._as_mpl_transform(ax),
            frameon=False,
            pad=0.0,
            box_alignment=(0.5, box_alignment_y),
        )
        ax.add_artist(ab)
        rendered += 1

    return rendered > 0

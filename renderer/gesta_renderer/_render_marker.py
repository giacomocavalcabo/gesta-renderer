"""Marker rendering and position resolution."""
from __future__ import annotations

import logging
from typing import Any, TYPE_CHECKING

import cartopy.crs as ccrs

if TYPE_CHECKING:
    from gesta_renderer.entity_resolver import EntityResolver
    from gesta_renderer.theme_resolver import Theme

logger = logging.getLogger(__name__)

_ICON_TO_MPL_MARKER = {
    "circle": "o",
    "circle-filled": "o",
    "circle-outline": "o",
    "square": "s",
    "square-filled": "s",
    "square-outline": "s",
    "shield": "s",
    "diamond": "D",
    "diamond-filled": "D",
    "thin-diamond": "d",
    "triangle": "^",
    "triangle-up": "^",
    "triangle-down": "v",
    "triangle-left": "<",
    "triangle-right": ">",
    "star": "*",
    "star-filled": "*",
    "anchor": "v",
    # Naval / maritime assets (carrier, fleet, port-of-war): a sideways triangle
    # reads as a ship's prow — distinct from land symbols. Found missing in c54.
    "naval": ">",
    "ship": ">",
    "carrier": ">",
    "fleet": ">",
    "explosion": "X",
    "explosion-filled": "X",
    "cross": "x",
    "plus": "+",
    "pentagon": "p",
    "hexagon": "h",
}

_SIZE_TO_AREA = {
    # Bumped up (Jack feedback: units/markers too small to read — "non ci sono i
    # plotoni"). Markers now read as deliberate symbols rather than faint dots.
    "small": 70,
    "medium": 160,
    "large": 340,
}

# Unit-blocks read as area-filled rectangles, so they need more footprint than a
# point glyph to be legible as a formation.
_UNIT_BLOCK_AREA = {
    "small": 320,
    "medium": 620,
    "large": 1100,
}


def _unit_block_marker_path(icon: str):
    """Costruisce un marker NATO-style: riquadro unità + simbolo di branca interno.

    Un solo Path composito (riquadro chiuso → riempito; i simboli interni sono
    sotto-tracciati aperti → solo stroke). Zoom-invariante perché usato come
    marker di `scatter` (dimensione in punti, non in coordinate dati).
    """
    from matplotlib.path import Path as _MplPath
    import numpy as np

    hw, hh = 0.78, 0.50  # mezza-larghezza / mezza-altezza del riquadro (≈1.56:1)
    verts: list[tuple[float, float]] = [
        (-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh), (-hw, -hh),
    ]
    codes: list[int] = [
        _MplPath.MOVETO, _MplPath.LINETO, _MplPath.LINETO,
        _MplPath.LINETO, _MplPath.CLOSEPOLY,
    ]

    def _seg(p0, p1):
        verts.extend([p0, p1])
        codes.extend([_MplPath.MOVETO, _MplPath.LINETO])

    sym = (icon or "").lower()
    if sym in ("infantry", "x", "foot"):
        _seg((-hw, -hh), (hw, hh))
        _seg((-hw, hh), (hw, -hh))
    elif sym in ("cavalry", "diagonal", "horse", "recon"):
        _seg((-hw, -hh), (hw, hh))
    elif sym in ("armor", "armored", "armour", "tank", "oval", "mechanized"):
        th = np.linspace(0.0, 2.0 * np.pi, 25)
        ex, ey = hw * 0.62 * np.cos(th), hh * 0.74 * np.sin(th)
        verts.append((ex[0], ey[0]))
        codes.append(_MplPath.MOVETO)
        for i in range(1, len(th)):
            verts.append((ex[i], ey[i]))
            codes.append(_MplPath.LINETO)

    return _MplPath(verts, codes)


def _render_unit_block(ax, theme, x, y, style, hint) -> None:
    """Disegna un unit-block (riquadro NATO-style) a (x, y) in coordinate dati."""
    import matplotlib.colors as mcolors

    color_spec = style.get("color") or hint.get("color", "foreground")
    color = theme.color(color_spec)
    size_val = style.get("size")
    if isinstance(size_val, (int, float)):
        area = float(size_val)
    else:
        size_name = size_val or hint.get("size", "medium")
        area = _UNIT_BLOCK_AREA.get(size_name, _UNIT_BLOCK_AREA["medium"])

    icon = style.get("icon") or hint.get("icon", "")
    path = _unit_block_marker_path(icon)
    # Fill tenue dello schieramento + bordo crisp a piena opacità.
    facecolor = mcolors.to_rgba(color, 0.30)
    ax.scatter(
        [x], [y],
        s=area,
        marker=path,
        facecolor=[facecolor],
        edgecolor=color,
        linewidths=1.3,
        transform=ccrs.PlateCarree(),
        zorder=8,
    )


def _resolve_marker_position(
    pos: dict[str, Any], resolver: "EntityResolver"
) -> tuple[float, float] | None:
    """Risolve un MarkerPosition (oneOf) a coordinate (lon, lat) WGS84."""
    from gesta_renderer.geometry import (
        GeometryResolutionError,
        resolve_marker_position as _resolve,
    )
    from gesta_renderer.entity_resolver import EntityResolutionError

    if "anchor" in pos:
        return _resolve(pos, resolver)

    try:
        return _resolve(pos, resolver)
    except (EntityResolutionError, GeometryResolutionError) as e:
        logger.warning("Marker position non risolta: %s", e)
        return None


def _render_marker(
    ax,
    layer: dict[str, Any],
    theme: "Theme",
    resolver: "EntityResolver",
) -> bool:
    """Renderizza un marker. Ritorna True se posizionato, False se skip."""
    subtype = layer["subtype"]
    hint = theme.render_hint("marker", subtype)
    style = layer.get("style") or {}

    pos = _resolve_marker_position(layer["position"], resolver)
    if pos is None:
        return False
    x, y = pos

    color_spec = style.get("color") or hint.get("color", "foreground")
    color = theme.color(color_spec)

    if subtype == "unit-block":
        # Formazione NATO-style (riquadro + simbolo branca) invece di un punto.
        _render_unit_block(ax, theme, x, y, style, hint)
        icon = style.get("icon") or hint.get("icon", "")
    else:
        icon = style.get("icon") or hint.get("icon", "circle")
        mpl_marker = _ICON_TO_MPL_MARKER.get(icon, "o")

        size_val = style.get("size")
        if isinstance(size_val, (int, float)):
            area = float(size_val)
        else:
            size_name = size_val or hint.get("size", "medium")
            area = _SIZE_TO_AREA.get(size_name, _SIZE_TO_AREA["medium"])

        _is_outline = icon.endswith("-outline")
        facecolor = "none" if _is_outline else color
        edgecolor = color
        edge_width = 1.2 if _is_outline else 0.6

        ax.scatter(
            [x], [y],
            s=area,
            marker=mpl_marker,
            facecolor=facecolor,
            edgecolor=edgecolor,
            linewidths=edge_width,
            transform=ccrs.PlateCarree(),
            zorder=8,
        )

    label = layer.get("label")
    if label:
        from gesta_renderer._render_label import _adjacency_for_marker
        from gesta_renderer._render_utils import _parse_font_family, _text_halo

        label_size_pt = theme.typography.get("sizes", {}).get("tertiary", 12)
        family = _parse_font_family(theme.typography.get("family", {}).get("primary", "serif"))
        annot = ax.annotate(
            label,
            xy=(x, y),
            xycoords=ccrs.PlateCarree()._as_mpl_transform(ax),
            xytext=(0, 6),
            textcoords="offset points",
            fontsize=label_size_pt,
            color=theme.color(color_spec),
            family=family,
            ha="center",
            va="bottom",
            zorder=9,
            path_effects=_text_halo(theme, label_size_pt),
        )
        # Hook into the existing placement pass (Imhof 8-priority + adjustText):
        # the renderer runs _apply_imhof_placement / collision avoidance afterwards.
        annot._gesta_placement_auto = True
        annot._gesta_adjacency_pref = _adjacency_for_marker(subtype, icon)
        annot._gesta_resolver = resolver

    return True

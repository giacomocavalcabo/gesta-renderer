"""Line and arrow rendering."""
from __future__ import annotations

import logging
from typing import Any, TYPE_CHECKING

import cartopy.crs as ccrs
from matplotlib.patches import FancyArrowPatch

from gesta_renderer._render_utils import _parse_font_family, _text_halo

if TYPE_CHECKING:
    from gesta_renderer.entity_resolver import EntityResolver
    from gesta_renderer.theme_resolver import Theme

logger = logging.getLogger(__name__)

_STROKE_PATTERN_TO_LINESTYLE = {
    "solid": "-",
    "dashed": "--",
    "dotted": ":",
    "dash-dot": "-.",
}


def _resolve_line_points(
    geometry: dict[str, Any], resolver: "EntityResolver"
) -> list[tuple[float, float]] | None:
    """Risolve una LineGeometry a una lista di punti (lon, lat) WGS84."""
    from gesta_renderer.geometry import (
        GeometryResolutionError,
        resolve_line_geometry as _resolve,
    )
    from gesta_renderer.entity_resolver import EntityResolutionError

    if "waypoints" in geometry:
        return _resolve(geometry, resolver)

    try:
        return _resolve(geometry, resolver)
    except (EntityResolutionError, GeometryResolutionError) as e:
        logger.warning("Line geometry non risolta: %s", e)
        return None


def _render_line(
    ax,
    layer: dict[str, Any],
    theme: "Theme",
    resolver: "EntityResolver",
) -> bool:
    """Renderizza un layer di tipo line. Ritorna True se disegnato."""
    subtype = layer["subtype"]
    hint = theme.render_hint("line", subtype)
    style = layer.get("style") or {}

    pts = _resolve_line_points(layer["geometry"], resolver)
    if pts is None or len(pts) < 2:
        return False

    lons = [p[0] for p in pts]
    lats = [p[1] for p in pts]

    stroke_color_spec = (
        style.get("stroke_color") or style.get("stroke") or hint.get("stroke", "foreground")
    )
    color = theme.color(stroke_color_spec)

    arrow_spec = layer.get("arrow") or {}
    arrow_head = arrow_spec.get("head")
    arrowhead_scale = float(style.get("arrowhead_size") or hint.get("arrowhead_size", 0))
    is_arrow = (
        arrow_head in ("single", "double")
        or subtype == "movement-arrow"
        or arrowhead_scale > 0
    )

    # Movement arrows read as deliberate, bold strokes by default — they were always
    # thin before (Jack: "frecce un po' più spesse").
    _default_sw = 3.2 if is_arrow else 1.5
    stroke_width = float(style.get("stroke_width") or hint.get("stroke_width") or _default_sw)
    pattern = style.get("stroke_pattern") or hint.get("stroke_pattern", "solid")
    linestyle = _STROKE_PATTERN_TO_LINESTYLE.get(pattern, "-")
    dash_seq = style.get("stroke_dash") or hint.get("stroke_dash")

    status = layer.get("status", "existing")
    alpha = 1.0 if status in ("existing", "proposed") else 0.5

    plot_kwargs: dict[str, Any] = {
        "color": color,
        "linewidth": stroke_width,
        "linestyle": linestyle,
        "alpha": alpha,
        "transform": ccrs.PlateCarree(),
        "zorder": 5,
        "solid_capstyle": "round",
    }
    if dash_seq and linestyle == "-":
        plot_kwargs["dashes"] = list(dash_seq)
        plot_kwargs.pop("linestyle", None)

    use_curve = bool(style.get("curve") or hint.get("curve"))
    if use_curve and len(pts) == 2:
        _explicit_bulge = style.get("curve_bulge", hint.get("curve_bulge"))
        if _explicit_bulge is not None:
            bulge = float(_explicit_bulge)
        else:
            # Deterministic but VARIED default so several arrows on one map don't all
            # share an identical arc (Jack: "hanno sempre la stessa curvatura").
            _seed = (abs(pts[0][0]) * 1.7 + abs(pts[0][1]) * 2.3
                     + abs(pts[1][0]) * 3.1 + abs(pts[1][1]) * 4.7)
            bulge = 0.09 + 0.15 * ((_seed * 0.61803) % 1.0)   # ~0.09–0.24
        pts = _bezier_quad(pts[0], _arc_control_point(pts[0], pts[1], bulge), pts[1])
        lons = [p[0] for p in pts]
        lats = [p[1] for p in pts]

    _line_artists = ax.plot(lons, lats, **plot_kwargs)
    if is_arrow:
        # Give the arrow SHAFT a gentle hand-drawn character (Jack: "frecce un po' più
        # disegnate") — but a mild, controlled sketch, NOT the erratic theme wobble he
        # rejected ("freccia ondulata"). Exclude from the global sketch pass so a
        # hand-drawn theme can't double-apply and amplify it. Deterministic per geometry.
        for _ln in _line_artists:
            _ln._gesta_no_sketch = True
            _ln.set_sketch_params(scale=1.5, length=52.0, randomness=1.1)

    if is_arrow:
        scale = arrowhead_scale if arrowhead_scale > 0 else 8.0
        _draw_arrowhead(ax, pts[-2], pts[-1], color, stroke_width, scale, alpha)
        if arrow_head == "double":
            _draw_arrowhead(ax, pts[1], pts[0], color, stroke_width, scale, alpha)

    label = layer.get("label")
    if label:
        mid_idx = len(pts) // 2
        if len(pts) % 2 == 0:
            mx = (pts[mid_idx - 1][0] + pts[mid_idx][0]) / 2
            my = (pts[mid_idx - 1][1] + pts[mid_idx][1]) / 2
        else:
            mx, my = pts[mid_idx]
        label_size_pt = theme.typography.get("sizes", {}).get("tertiary", 12)
        family = _parse_font_family(theme.typography.get("family", {}).get("primary", "serif"))
        annot = ax.annotate(
            label,
            xy=(mx, my),
            xycoords=ccrs.PlateCarree()._as_mpl_transform(ax),
            xytext=(0, 6),
            textcoords="offset points",
            fontsize=label_size_pt,
            color=theme.color("foreground"),
            family=family,
            ha="center",
            va="bottom",
            zorder=7,
            path_effects=_text_halo(theme, label_size_pt),
        )
        annot._gesta_placement_auto = True
        annot._gesta_adjacency_pref = "either"
        annot._gesta_resolver = resolver
    return True


def _arc_control_point(
    p0: tuple[float, float],
    p1: tuple[float, float],
    bulge: float = 0.12,
) -> tuple[float, float]:
    """Punto di controllo bezier quadratica per un arco tra p0 e p1."""
    lon0, lat0 = p0
    lon1, lat1 = p1
    mid_lon = (lon0 + lon1) / 2.0
    mid_lat = (lat0 + lat1) / 2.0
    dx, dy = lon1 - lon0, lat1 - lat0
    chord = (dx * dx + dy * dy) ** 0.5
    if chord < 1e-6:
        return (mid_lon, mid_lat)
    px, py = -dy / chord, dx / chord
    if py < 0:
        px, py = -px, -py
    offset = bulge * chord
    arc_mid = (mid_lon + px * offset, mid_lat + py * offset)
    ctrl_lon = 2.0 * arc_mid[0] - 0.5 * (lon0 + lon1)
    ctrl_lat = 2.0 * arc_mid[1] - 0.5 * (lat0 + lat1)
    return (ctrl_lon, ctrl_lat)


def _bezier_quad(
    p0: tuple[float, float],
    ctrl: tuple[float, float],
    p1: tuple[float, float],
    n: int = 20,
) -> list[tuple[float, float]]:
    """Campiona una bezier quadratica in n punti equidistanti in t∈[0,1]."""
    pts = []
    for i in range(n + 1):
        t = i / n
        s = 1.0 - t
        lon = s * s * p0[0] + 2 * s * t * ctrl[0] + t * t * p1[0]
        lat = s * s * p0[1] + 2 * s * t * ctrl[1] + t * t * p1[1]
        pts.append((lon, lat))
    return pts


def _draw_arrowhead(
    ax,
    from_pt: tuple[float, float],
    to_pt: tuple[float, float],
    color: str,
    stroke_width: float,
    arrowhead_scale: float,
    alpha: float,
) -> None:
    """Disegna una testa di freccia da `from_pt` a `to_pt` in coordinate WGS84."""
    proj_from = ax.projection.transform_point(from_pt[0], from_pt[1], ccrs.PlateCarree())
    proj_to = ax.projection.transform_point(to_pt[0], to_pt[1], ccrs.PlateCarree())
    mutation_scale = stroke_width * arrowhead_scale
    arrow = FancyArrowPatch(
        posA=proj_from,
        posB=proj_to,
        arrowstyle="-|>,head_length=0.5,head_width=0.35",
        mutation_scale=mutation_scale,
        facecolor=color,
        edgecolor=color,
        lw=0,
        alpha=alpha,
        shrinkA=0,
        shrinkB=0,
        zorder=6,
    )
    arrow._gesta_no_sketch = True  # arrowheads stay crisp under hand-drawn themes
    ax.add_patch(arrow)

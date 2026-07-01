"""Annotation rendering: editorial-narrative callouts + prose-block paragraphs.

Schema v1.5.1 `AnnotationLayer`. Due subtype:
- editorial-narrative: callout interpretativo breve, ancorato a una feature o a un
  punto; con `position` *-feature offset + leader line sottile verso il punto.
- prose-block: paragrafo di prosa di larghezza `width_percent`, tipicamente posto
  a margine (il blocco di testo interpretativo della scuola continental-narrative).

Anchor (`AnnotationAnchor` oneOf):
- feature: target_id → representative point della geometria di un altro layer.
- free:    coordinates [lon, lat] WGS84 (GeoJSON, lon prima).
- margin:  posto in un angolo in coordinate axes-fraction (usa `position`).

`position` mescola valori feature-relative (above/below/left/right-of-feature) e
angoli assoluti (top-left/…). I primi sono offset dal punto con leader line; i
secondi (e ogni anchor `margin`, e ogni prose-block) cadono nel margine in
transAxes. Coerente con il pattern callout di _render_label (ax.annotate + offset).
"""
from __future__ import annotations

import logging
import textwrap
from typing import Any, TYPE_CHECKING

import cartopy.crs as ccrs

from gesta_renderer._render_utils import _parse_font_family, _text_halo

if TYPE_CHECKING:
    from gesta_renderer.entity_resolver import EntityResolver
    from gesta_renderer.geometry import LayerResolver
    from gesta_renderer.theme_resolver import Theme

logger = logging.getLogger(__name__)


# position feature-relative → (dx_pt, dy_pt, ha, va). Offset dal punto ancora.
_FEATURE_OFFSET: dict[str, tuple[float, float, str, str]] = {
    "above-feature": (0.0, 20.0, "center", "bottom"),
    "below-feature": (0.0, -20.0, "center", "top"),
    "right-of-feature": (20.0, 0.0, "left", "center"),
    "left-of-feature": (-20.0, 0.0, "right", "center"),
}

# position angolo assoluto → (x_frac, y_frac, ha, va) in ax.transAxes, con padding.
_CORNER_POS: dict[str, tuple[float, float, str, str]] = {
    "top-left": (0.02, 0.98, "left", "top"),
    "top-right": (0.98, 0.98, "right", "top"),
    "bottom-left": (0.02, 0.02, "left", "bottom"),
    "bottom-right": (0.98, 0.02, "right", "bottom"),
}


def _size_pt(theme: "Theme", size_name: str) -> float:
    """Token size → pt, via theme.typography.sizes (stesso default di _render_label)."""
    sizes = theme.typography.get("sizes", {})
    return {
        "title": sizes.get("title", 32),
        "subtitle": sizes.get("subtitle", 18),
        "primary": sizes.get("primary", 22),
        "secondary": sizes.get("secondary", 15),
        "tertiary": sizes.get("tertiary", 12),
    }.get(size_name, 14)


def _apply_case(text: str, case_t: str) -> str:
    return {
        "uppercase": text.upper(),
        "lowercase": text.lower(),
        "smallcaps": text.upper(),
        "regular": text,
    }.get(case_t, text)


def _callout_box(theme: "Theme") -> dict[str, Any]:
    """Pannello semi-opaco per i callout editorial-narrative (idioma continental:
    annotazione boxata con leader line). Garantisce leggibilità del testo su QUALSIASI
    riempimento sottostante (zone scure, water, mosaici) — l'alone glifo da solo non
    basta su fill saturi. Stesso linguaggio del pannello prose-block, più compatto."""
    return dict(
        boxstyle="round,pad=0.35",
        facecolor=theme.color("background"),
        edgecolor=theme.color("foreground_secondary"),
        linewidth=0.6,
        alpha=0.85,
    )


def _resolve_anchor_point(
    anchor: dict[str, Any],
    resolver: "EntityResolver",
    layer_resolver: "LayerResolver | None",
) -> tuple[float, float] | None:
    """Risolve un anchor feature/free a (lon, lat). None se non risolvibile o margin."""
    a_type = anchor.get("type")
    if a_type == "free":
        coords = anchor.get("coordinates")
        if coords and len(coords) == 2:
            return float(coords[0]), float(coords[1])
        return None
    if a_type == "feature":
        target_id = anchor.get("target_id")
        if not target_id or layer_resolver is None:
            return None
        try:
            geom = layer_resolver._resolve_layer_ref(target_id)
        except Exception as e:  # noqa: BLE001 — target non risolvibile → skip pulito
            logger.warning("Annotation anchor feature %r non risolto: %s", target_id, e)
            return None
        if geom is None or geom.is_empty:
            return None
        from shapely.geometry import MultiPolygon

        if isinstance(geom, MultiPolygon):
            geom = max(geom.geoms, key=lambda p: p.area)
        rep = geom.representative_point()
        return rep.x, rep.y
    return None  # margin


def _wrap_text(
    ax, text: str, width_percent: float, size_pt: float, *, min_chars: int = 8
) -> str:
    """Word-wrap deterministico a una larghezza ~= width_percent della figura.

    Stima char/riga da larghezza-figura e font-size (≈0.55·size·dpi/72 per char),
    coerente con la stima bbox di _render_label. Niente layout iterativo: stabile
    a parità di (testo, tema, dimensione) → preserva "stesso DSL → stessa mappa".
    """
    fig_w_px = ax.figure.get_size_inches()[0] * ax.figure.dpi
    target_px = (width_percent / 100.0) * fig_w_px
    char_px = max(size_pt * 0.55 * ax.figure.dpi / 72.0, 1.0)
    max_chars = max(min_chars, int(target_px / char_px))
    return textwrap.fill(text, max_chars)


def _render_annotation(
    ax,
    layer: dict[str, Any],
    theme: "Theme",
    resolver: "EntityResolver",
    projection: ccrs.CRS,
    bbox: list[float] | None = None,
    layer_resolver: "LayerResolver | None" = None,
) -> bool:
    """Renderizza un'annotation. Ritorna True se disegnata, False se skip."""
    text = layer["text"]
    subtype = layer.get("subtype", "editorial-narrative")
    anchor = layer.get("anchor") or {}
    position = layer.get("position")
    typo = layer.get("typography") or {}

    # Typography: prose-block è corpo (tertiary), narrative è callout (secondary).
    default_size = "tertiary" if subtype == "prose-block" else "secondary"
    size_pt = _size_pt(theme, typo.get("size", default_size))
    fontweight = {"regular": "normal", "medium": "medium", "bold": "bold"}.get(
        typo.get("weight", "regular"), "normal"
    )
    fontstyle = "italic" if "italic" in typo.get("style", "") else "normal"
    color = theme.color(typo.get("color") or "foreground")
    family = _parse_font_family(theme.typography.get("family", {}).get("primary", "serif"))
    display_text = _apply_case(text, typo.get("case", "regular"))

    is_corner = position in _CORNER_POS
    is_margin = anchor.get("type") == "margin"
    is_block = subtype == "prose-block"

    # ── Caso 1: blocco a margine (prose-block, anchor margin, o position angolo) ──
    if is_block or is_margin or is_corner:
        corner = position if is_corner else "top-left"
        # Place the block in the figure MARGIN (the cream letterbox bands around the
        # map), not over the geography — "il testo deve stare in disparte" (Jack). The
        # corner is anchored to the figure edge on the roomiest matching side.
        _fig = ax.figure
        _b = ax.get_position()
        m_left, m_right = _b.x0, 1.0 - _b.x1
        want_right = corner.endswith("right")
        want_top = corner.startswith("top")
        # For a tall map the side bands are roomy → hug whichever side the corner names;
        # default x to the side with more cream so the block clears the map.
        fpad = 0.012
        if want_right:
            x_frac, ha = 1.0 - fpad, "right"
        else:
            x_frac, ha = fpad, "left"
        if want_top:
            y_frac, va = 1.0 - fpad, "top"
        else:
            y_frac, va = fpad, "bottom"
        # Narrower default width so a margin block stays a slim column, not a banner.
        _default_w = 22.0 if is_block else 26.0
        width_percent = layer.get("width_percent", _default_w)
        wrapped = _wrap_text(ax, display_text, width_percent, size_pt)

        # prose-block: pannello leggero per staccarlo dalla mappa (continental school).
        bbox_kw = None
        if is_block:
            bbox_kw = dict(
                boxstyle="square,pad=0.6",
                facecolor=theme.color("background"),
                edgecolor=theme.color("foreground_secondary"),
                linewidth=0.6,
                alpha=0.9,
            )
        ax.text(
            x_frac, y_frac, wrapped,
            transform=_fig.transFigure,
            fontsize=size_pt,
            fontweight=fontweight,
            fontstyle=fontstyle,
            color=color,
            family=family,
            ha=ha, va=va,
            zorder=11,
            bbox=bbox_kw,
            path_effects=None if is_block else _text_halo(theme, size_pt),
        )
        return True

    # ── Caso 2: callout ancorato a un punto (editorial-narrative) ──
    point = _resolve_anchor_point(anchor, resolver, layer_resolver)
    if point is None:
        return False
    x, y = point
    pt_transform = ccrs.PlateCarree()._as_mpl_transform(ax)

    offset = _FEATURE_OFFSET.get(position or "")
    # Testo lungo → wrap a ~26 char per non sforare la mappa.
    if len(display_text) > 40:
        display_text = _wrap_text(ax, display_text, 22.0, size_pt, min_chars=18)

    # Pannello opaco sotto al callout: il box garantisce contrasto, quindi l'alone
    # glifo è ridondante (e impasta il testo dentro un riquadro chiaro) → niente halo.
    box_kw = _callout_box(theme)

    if offset is None:
        # Nessun offset: testo direttamente sul punto, dentro al pannello.
        ax.text(
            x, y, display_text,
            transform=ccrs.PlateCarree(),
            fontsize=size_pt, fontweight=fontweight, fontstyle=fontstyle,
            color=color, family=family, ha="center", va="center",
            zorder=11, bbox=box_kw,
        )
        return True

    dx, dy, ha, va = offset
    ax.annotate(
        display_text,
        xy=(x, y), xycoords=pt_transform,
        xytext=(dx, dy), textcoords="offset points",
        fontsize=size_pt, fontweight=fontweight, fontstyle=fontstyle,
        color=color, family=family, ha=ha, va=va,
        zorder=11, bbox=box_kw,
        arrowprops=dict(
            arrowstyle="-",
            color=theme.color("foreground_secondary"),
            linewidth=0.9,
            shrinkA=4, shrinkB=3,
        ),
    )
    return True

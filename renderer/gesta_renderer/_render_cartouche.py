"""Cartouche rendering: legend, title, source-credit, choropleth colorbar."""
from __future__ import annotations

import logging
from typing import Any, TYPE_CHECKING

import numpy as np
from matplotlib.patches import FancyBboxPatch, Rectangle

from gesta_renderer._render_utils import (
    _format_legend_value,
    _hex_to_rgb,
    _parse_font_family,
    _sequential_color,
)

if TYPE_CHECKING:
    from matplotlib.figure import Figure
    from gesta_renderer.disambiguation import DisambiguationReport
    from gesta_renderer.theme_resolver import Theme

logger = logging.getLogger(__name__)

_LEGEND_LABELS: dict[str, dict[str, str]] = {
    "it": {
        "default_title": "Legenda",
        "source_prefix": "Fonte",
        "overlay_unavailable": "(overlay grafico non disponibile a questa scala)",
    },
    "en": {
        "default_title": "Legend",
        "source_prefix": "Source",
        "overlay_unavailable": "(graphic overlay unavailable at this scale)",
    },
}


def _legend_strings(language: str | None) -> dict[str, str]:
    """Ritorna il bundle stringhe localizzate per la legenda auto-generated."""
    if not language:
        return _LEGEND_LABELS["it"]
    if language in _LEGEND_LABELS:
        return _LEGEND_LABELS[language]
    base = language.split("-", 1)[0]
    if base in _LEGEND_LABELS:
        return _LEGEND_LABELS[base]
    return _LEGEND_LABELS["it"]


def _choose_legend_corner(
    ax,
    est_legend_size_ax: tuple[float, float] = (0.28, 0.20),
) -> str:
    """Sceglie il corner dell'axes con minor overlap rispetto ai feature layer.

    Computato in fig-coords normalizzate rispetto al frame visibile dell'axes
    (ax.get_position()). Per ognuno dei 4 corner candidate (TL, TR, BL, BR),
    costruisce un bounding box stimato della legend, calcola l'overlap con i
    feature layer renderizzati (zorder < 20), sceglie il corner col minor overlap.
    """
    w, h = est_legend_size_ax
    candidates = {
        "bottom-left":  (0, 0, w, h),
        "bottom-right": (1 - w, 0, 1, h),
        "top-left":     (0, 1 - h, w, 1),
        "top-right":    (1 - w, 1 - h, 1, 1),
    }

    ax_bbox = ax.get_position()
    if ax_bbox.width <= 0 or ax_bbox.height <= 0:
        return "bottom-right"

    def _display_to_axframe(x_disp, y_disp):
        fx, fy = ax.figure.transFigure.inverted().transform((x_disp, y_disp))
        return (
            (fx - ax_bbox.x0) / ax_bbox.width,
            (fy - ax_bbox.y0) / ax_bbox.height,
        )

    occupied_boxes: list[tuple[float, float, float, float]] = []
    for patch in ax.patches:
        if getattr(patch, "zorder", 0) >= 20:
            continue
        try:
            bbox = patch.get_window_extent()
            x0, y0 = _display_to_axframe(bbox.x0, bbox.y0)
            x1, y1 = _display_to_axframe(bbox.x1, bbox.y1)
            occupied_boxes.append((min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)))
        except Exception:  # noqa: BLE001
            continue
    for line in ax.lines:
        if getattr(line, "zorder", 0) >= 20:
            continue
        try:
            bbox = line.get_window_extent()
            x0, y0 = _display_to_axframe(bbox.x0, bbox.y0)
            x1, y1 = _display_to_axframe(bbox.x1, bbox.y1)
            occupied_boxes.append((min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)))
        except Exception:  # noqa: BLE001
            continue

    if not occupied_boxes:
        return "bottom-right"

    best_corner = "bottom-right"
    best_score = -1.0
    for name, (cx0, cy0, cx1, cy1) in candidates.items():
        cand_area = max((cx1 - cx0) * (cy1 - cy0), 1e-9)
        overlap_total = 0.0
        for ox0, oy0, ox1, oy1 in occupied_boxes:
            ox = max(0.0, min(cx1, ox1) - max(cx0, ox0))
            oy = max(0.0, min(cy1, oy1) - max(cy0, oy0))
            overlap_total += ox * oy
        score = 1.0 - min(overlap_total / cand_area, 1.0)
        if score > best_score:
            best_score = score
            best_corner = name
    return best_corner


def _render_choropleth_colorbar(
    ax,
    theme: "Theme",
    field_name: str,
    vmin: float,
    vmax: float,
    base_hex: str | None,
    position: str = "auto",
    bipolar: bool = False,
    midpoint: float | None = None,
) -> None:
    """Aggiunge una colorbar inset per un choropleth quantitativo (§B.10).

    bipolar=True mostra la rampa divergente freddo→neutro→caldo con un tick
    aggiuntivo al midpoint (default: 0 o centro del range).
    """
    from gesta_renderer._render_utils import _bipolar_color, _warm_sequential_color

    if position == "auto":
        corner = _choose_legend_corner(ax, est_legend_size_ax=(0.07, 0.30))
    else:
        corner = position

    cw, ch, margin = 0.042, 0.27, 0.04
    _corners = {
        "bottom-right": (1 - cw - margin, margin,          cw, ch),
        "bottom-left":  (margin,           margin,          cw, ch),
        "top-right":    (1 - cw - margin,  1 - ch - margin, cw, ch),
        "top-left":     (margin,           1 - ch - margin, cw, ch),
    }
    x0, y0, _cw, _ch = _corners.get(corner, _corners["bottom-right"])

    cbar_ax = ax.inset_axes([x0, y0, _cw, _ch])

    n = 64
    if bipolar:
        mid = midpoint if midpoint is not None else (0.0 if vmin < 0 < vmax else (vmin + vmax) / 2.0)
        gradient = np.array([
            [c / 255.0 for c in _hex_to_rgb(_bipolar_color(
                vmin + (vmax - vmin) * i / (n - 1), vmin, vmax, mid
            ))]
            for i in range(n)
        ]).reshape(n, 1, 3)
    elif base_hex is None:
        # Default: rampa calda crema→ocra→ruggine (coerente coi fill choropleth).
        gradient = np.array([
            [c / 255.0 for c in _hex_to_rgb(_warm_sequential_color(
                vmin + (vmax - vmin) * i / (n - 1), vmin, vmax
            ))]
            for i in range(n)
        ]).reshape(n, 1, 3)
    else:
        gradient = np.array([
            [c / 255.0 for c in _hex_to_rgb(_sequential_color(
                vmin + (vmax - vmin) * i / (n - 1), vmin, vmax, base_hex
            ))]
            for i in range(n)
        ]).reshape(n, 1, 3)

    cbar_ax.imshow(gradient, aspect="auto", origin="lower",
                   extent=[0, 1, 0, 1], interpolation="bilinear")

    _cbar_fs = max(7.0, theme.typography.get("sizes", {}).get("tertiary", 12) * 0.75)
    cbar_ax.set_xlim(0, 1)
    cbar_ax.set_ylim(0, 1)
    cbar_ax.set_xticks([])
    cbar_ax.yaxis.set_tick_params(labelsize=_cbar_fs, length=3, direction="out", right=True, left=False)
    cbar_ax.yaxis.tick_right()

    if bipolar:
        mid = midpoint if midpoint is not None else (0.0 if vmin < 0 < vmax else (vmin + vmax) / 2.0)
        mid_pos = 0.0 if vmax <= vmin else (mid - vmin) / (vmax - vmin)
        mid_pos = max(0.02, min(0.98, mid_pos))
        cbar_ax.set_yticks([0.02, mid_pos, 0.98])
        cbar_ax.set_yticklabels(
            [_format_legend_value(vmin), _format_legend_value(mid), _format_legend_value(vmax)],
            fontsize=_cbar_fs,
            color=theme.color("foreground"),
        )
    else:
        cbar_ax.set_yticks([0.02, 0.98])
        cbar_ax.set_yticklabels(
            [_format_legend_value(vmin), _format_legend_value(vmax)],
            fontsize=_cbar_fs,
            color=theme.color("foreground"),
        )

    fg = theme.color("foreground")
    cbar_ax.set_title(field_name, fontsize=_cbar_fs, color=fg, pad=3, loc="center")

    for spine in cbar_ax.spines.values():
        spine.set_linewidth(0.4)
        spine.set_edgecolor(fg)

    cbar_ax.set_facecolor(theme.background)
    cbar_ax.patch.set_alpha(0.85)


def _render_choropleth_discrete_legend(
    ax,
    theme: "Theme",
    field_name: str,
    breaks: list[float],
    class_colors: list[str],
    vmin: float,
    position: str = "auto",
) -> None:
    """Legenda a classi discrete per un choropleth classificato (§B.10).

    A differenza della colorbar continua, mostra una swatch per classe con il suo
    intervallo di valori reale (dai `breaks`) — onesto sul fatto che la mappa è
    binnata, non continua. `breaks` sono gli upper-bound (k voci, l'ultima ≈ vmax);
    `class_colors` la tinta per classe (sequenziale o bipolare, indifferente).
    """
    k = min(len(breaks), len(class_colors))
    if k == 0:
        return

    def fmt(v: float) -> str:
        return _format_legend_value(v)

    # Etichette di range per classe (basso→alto): [vmin–b0], [b0–b1], …, [b_{k-2}–b_{k-1}].
    labels: list[str] = []
    lo = vmin
    for i in range(k):
        labels.append(f"{fmt(lo)}–{fmt(breaks[i])}")
        lo = breaks[i]

    # Stima ingombro per la scelta dell'angolo (più largo della colorbar per le label).
    est_w, est_h = 0.16, min(0.34, 0.040 * k + 0.06)
    if position == "auto":
        corner = _choose_legend_corner(ax, est_legend_size_ax=(est_w, est_h))
    else:
        corner = position

    margin = 0.04
    _corners = {
        "bottom-right": (1 - est_w - margin, margin),
        "bottom-left":  (margin,             margin),
        "top-right":    (1 - est_w - margin, 1 - est_h - margin),
        "top-left":     (margin,             1 - est_h - margin),
    }
    x0, y0 = _corners.get(corner, _corners["bottom-right"])

    leg_ax = ax.inset_axes([x0, y0, est_w, est_h])
    leg_ax.set_xlim(0, 1)
    leg_ax.set_ylim(0, k + 1.2)  # +1.2 per il titolo
    leg_ax.set_xticks([])
    leg_ax.set_yticks([])

    fg = theme.color("foreground")
    family = _parse_font_family(theme.typography.get("family", {}).get("primary", "serif"))
    _disc_fs = max(7.0, theme.typography.get("sizes", {}).get("tertiary", 12) * 0.75)
    sw_w, sw_x = 0.20, 0.06

    for i in range(k):  # i=0 (classe bassa) in fondo
        y = i + 0.1
        leg_ax.add_patch(Rectangle(
            (sw_x, y), sw_w, 0.8,
            facecolor=class_colors[i],
            edgecolor=fg,
            linewidth=0.4,
        ))
        leg_ax.text(
            sw_x + sw_w + 0.06, y + 0.4, labels[i],
            fontsize=_disc_fs, color=fg, family=family,
            ha="left", va="center",
        )

    leg_ax.text(
        0.5, k + 0.55, field_name,
        fontsize=_disc_fs, color=fg, family=family,
        ha="center", va="center",
    )

    for spine in leg_ax.spines.values():
        spine.set_linewidth(0.4)
        spine.set_edgecolor(fg)
    leg_ax.set_facecolor(theme.background)
    leg_ax.patch.set_alpha(0.85)


def _render_choropleth_categorical_legend(
    ax,
    theme: "Theme",
    field_name: str,
    categories: list[tuple[str, str]],
    position: str = "auto",
) -> None:
    """Legenda categoriale per un choropleth qualitativo (§B.12): una swatch per
    categoria con la sua etichetta. `categories` = lista di (label, color) nell'ordine
    di comparsa. Specchio di `_render_choropleth_discrete_legend` ma senza range."""
    k = len(categories)
    if k == 0:
        return

    est_w, est_h = 0.18, min(0.34, 0.040 * k + 0.06)
    if position == "auto":
        corner = _choose_legend_corner(ax, est_legend_size_ax=(est_w, est_h))
    else:
        corner = position

    margin = 0.04
    _corners = {
        "bottom-right": (1 - est_w - margin, margin),
        "bottom-left":  (margin,             margin),
        "top-right":    (1 - est_w - margin, 1 - est_h - margin),
        "top-left":     (margin,             1 - est_h - margin),
    }
    x0, y0 = _corners.get(corner, _corners["bottom-right"])

    leg_ax = ax.inset_axes([x0, y0, est_w, est_h])
    leg_ax.set_xlim(0, 1)
    leg_ax.set_ylim(0, k + 1.2)
    leg_ax.set_xticks([])
    leg_ax.set_yticks([])

    fg = theme.color("foreground")
    family = _parse_font_family(theme.typography.get("family", {}).get("primary", "serif"))
    _disc_fs = max(7.0, theme.typography.get("sizes", {}).get("tertiary", 12) * 0.75)
    sw_w, sw_x = 0.20, 0.06

    for i, (label, color) in enumerate(reversed(categories)):  # first category on top
        y = i + 0.1
        leg_ax.add_patch(Rectangle(
            (sw_x, y), sw_w, 0.8,
            facecolor=color, edgecolor=fg, linewidth=0.4,
        ))
        leg_ax.text(
            sw_x + sw_w + 0.06, y + 0.4, str(label),
            fontsize=_disc_fs, color=fg, family=family, ha="left", va="center",
        )

    if field_name:
        leg_ax.text(
            0.5, k + 0.55, field_name,
            fontsize=_disc_fs, color=fg, family=family, ha="center", va="center",
        )

    for spine in leg_ax.spines.values():
        spine.set_linewidth(0.4)
        spine.set_edgecolor(fg)
    leg_ax.set_facecolor(theme.background)
    leg_ax.patch.set_alpha(0.85)


def _legend_items_from_report(
    report: "DisambiguationReport",
    territories_data: dict[str, Any],
    theme: "Theme",
) -> list[tuple[str, str]]:
    """Estrae items (color, label) dal report di disambiguazione."""
    items: list[tuple[str, str]] = []
    territories_idx = {t["id"]: t for t in territories_data.get("territories", [])}
    for decision in report.decisions:
        t = territories_idx.get(decision.entity_id, {})
        mode_data = (t.get("modes") or {}).get(decision.mode_id, {})
        sovereign_colors = t.get("sovereign_colors") or {}
        sub_geometries = t.get("sub_geometries") or {}

        render_hint = mode_data.get("render")
        if render_hint in (
            "tri-partition-with-loc", "oslo-zones-detailed", "berm-line-partition",
        ) and sub_geometries:
            for sub_id, sub_data in sub_geometries.items():
                if not isinstance(sub_data, dict):
                    continue
                sov = sub_data.get("sovereign_de_facto")
                color = sovereign_colors.get(sov) if sov else None
                if color is None:
                    color = theme.color("neutral")
                label = sub_data.get("label", sub_id)
                items.append((color, label))
            continue

        sov_iso = mode_data.get("sovereign")
        color = sovereign_colors.get(sov_iso) if sov_iso else None
        if color is None and sovereign_colors:
            color = next(iter(sovereign_colors.values()))
        if color is None:
            color = theme.color("neutral")
        items.append((color, decision.mode_label))
    return items


def _layer_display_color(lyr: dict[str, Any], theme: "Theme") -> str:
    """Colour a legend swatch should use for a layer = the colour the layer is
    ACTUALLY drawn with. Reads the layer's own style first (lines use `stroke`,
    zones `fill`, markers `color`), then falls back to the theme render_hint.
    Keeps legend swatches matching the map (Jack feedback: legend colours that
    neither matched the map nor each other)."""
    style = lyr.get("style") or {}
    ltype = lyr.get("type")
    subtype = lyr.get("subtype", "")
    if ltype == "zone":
        hint = theme.render_hint("zone", subtype)
        return theme.color(style.get("fill") or style.get("fill_color") or hint.get("fill", "state_default"))
    if ltype == "line":
        hint = theme.render_hint("line", subtype)
        return theme.color(
            style.get("stroke") or style.get("stroke_color") or style.get("color")
            or hint.get("stroke", "foreground")
        )
    if ltype == "marker":
        hint = theme.render_hint("marker", subtype)
        return theme.color(style.get("color") or style.get("fill") or hint.get("fill", "foreground"))
    return theme.color("neutral")


def _render_cartouche_legend(
    fig: "Figure",
    ax,
    layer: dict[str, Any],
    theme: "Theme",
    report: "DisambiguationReport | None",
    territories_data: dict[str, Any] | None,
    language: str | None = None,
    map_doc: dict[str, Any] | None = None,
    ref_targets: "set[str] | None" = None,
) -> None:
    """Renderizza una cartouche-legend come color key strutturata.

    `ref_targets` is the set of layer-ids that are used as composition operands
    by other layers (i.e. intermediate/pipeline layers).  These are excluded from
    all auto-generated legend paths so intermediate pipeline steps never appear
    as user-facing legend entries.
    """
    _ref_targets: set[str] = ref_targets or set()
    contents = layer.get("contents") or {}
    auto = layer.get("auto_generated", False)
    position = layer.get("position") or "auto"
    strings = _legend_strings(language)
    title_text = contents.get("title") or strings["default_title"]

    items: list[tuple[str, str]] = []
    # Author-written `entries` are explicit intent and win over every auto path:
    # otherwise an incidental contested-territory report (even a soft text-only
    # mention) would hijack a hand-curated legend and silently drop it.
    if contents.get("entries"):
        for e in contents["entries"]:
            items.append((e.get("color", theme.color("neutral")), e.get("label", "")))
    elif auto and report and territories_data:
        items = _legend_items_from_report(report, territories_data, theme)
    elif contents.get("auto_entries"):
        _ae = contents["auto_entries"]
        _doc_layers_list = (map_doc.get("map_region") or {}).get("layers") or [] if map_doc else []
        doc_layers = {lyr.get("id"): lyr for lyr in _doc_layers_list}
        # `auto_entries: true` (model shorthand/drift) → derive entries from every
        # labelled thematic layer, instead of crashing on `for entry in True`.
        if _ae is True:
            _entries = [lyr.get("id") for lyr in _doc_layers_list
                        if lyr.get("type") in ("zone", "line", "marker")
                        and lyr.get("label")
                        and lyr.get("id") not in _ref_targets]
        elif isinstance(_ae, (list, tuple)):
            _entries = list(_ae)
        else:
            _entries = []
        for entry in _entries:
            lid = entry if isinstance(entry, str) else entry.get("id")
            if lid in _ref_targets:
                continue
            lyr = doc_layers.get(lid)
            if lyr is None:
                continue
            label = lyr.get("label") or lid
            items.append((_layer_display_color(lyr, theme), label))

    if auto and not items and map_doc is not None:
        doc_layers_list = (map_doc.get("map_region") or {}).get("layers") or []
        for lyr in doc_layers_list:
            ltype = lyr.get("type")
            if ltype not in ("zone", "line"):
                continue
            if lyr.get("visible") is False:
                continue
            if lyr.get("id") in _ref_targets:
                continue
            label = lyr.get("label") or lyr.get("id", "")
            if not label:
                continue
            items.append((_layer_display_color(lyr, theme), label))

    legend_size = theme.typography.get("sizes", {}).get("tertiary", 12)
    family = _parse_font_family(theme.typography.get("family", {}).get("primary", "serif"))

    ax_bbox = ax.get_position()
    # The figure letterboxes the map to preserve its aspect, leaving cream margins on
    # the narrow sides. Place the legend OUT THERE ("in disparte" — Jack), not over the
    # geography: anchor to the figure edge and, for auto, pick the roomiest margin band.
    m_left, m_right = ax_bbox.x0, 1.0 - ax_bbox.x1
    m_bottom, m_top = ax_bbox.y0, 1.0 - ax_bbox.y1
    if position == "auto":
        _side, _room = max(
            [("right-mid", m_right), ("left-mid", m_left),
             ("bottom-right", m_bottom), ("top-right", m_top)],
            key=lambda kv: kv[1],
        )
        if _room >= 0.12:
            position = _side
        else:
            n_items = max(len(items), 1)
            position = _choose_legend_corner(
                ax, est_legend_size_ax=(0.28, 0.04 + n_items * 0.045)
            )

    fig_pad = 0.012
    fig_anchors = {
        "bottom-left":  (fig_pad,         fig_pad,        "left",   "bottom"),
        "bottom-right": (1.0 - fig_pad,   fig_pad,        "right",  "bottom"),
        "top-left":     (fig_pad,         1.0 - fig_pad,  "left",   "top"),
        "top-right":    (1.0 - fig_pad,   1.0 - fig_pad,  "right",  "top"),
        "left-mid":     (fig_pad,         0.5,            "left",   "center"),
        "right-mid":    (1.0 - fig_pad,   0.5,            "right",  "center"),
    }
    fx, fy, ha, va = fig_anchors.get(position, fig_anchors["bottom-right"])

    if not items:
        text = title_text
        if contents.get("notes"):
            text += "\n" + str(contents["notes"])
        fig.text(
            fx, fy, text, ha=ha, va=va,
            fontsize=legend_size, family=family,
            color=theme.color("foreground"),
            bbox={
                "facecolor": theme.background,
                "edgecolor": theme.color("border_default"),
                "alpha": 0.92,
                "boxstyle": "round,pad=0.6",
            },
            zorder=20,
        )
        return

    fig_w, fig_h = fig.get_size_inches()
    n = len(items)
    row_h = (legend_size * 1.8) / (fig_h * 72)
    title_h = (legend_size * 2.0) / (fig_h * 72)
    pad = 0.012
    _MAX_LEGEND_LABEL = 42
    # Box width FITS the content (longest label + swatch, and the title) so text never
    # overflows the box. Previously box_w was a fixed 0.18 and any label longer than a
    # few words spilled out the right edge (Jack feedback: "legenda con testo che sfora").
    _swatch_w = row_h * 0.55 * (fig_h / fig_w)
    _char_w = 0.55 * (legend_size * 0.92) / (fig_w * 72)
    _title_char_w = 0.55 * legend_size / (fig_w * 72)
    _longest = min(max((len(l) for _c, l in items), default=8), _MAX_LEGEND_LABEL)
    _text_w = _swatch_w + 0.014 + _longest * _char_w + 0.02
    _title_w = len(str(title_text)) * _title_char_w + 0.03
    box_w = min(0.50, max(0.16, _text_w, _title_w))
    box_h = title_h + n * row_h + pad * 2

    if ha == "right":
        x0 = fx - box_w
    elif ha == "center":
        x0 = fx - box_w / 2
    else:
        x0 = fx
    if va == "bottom":
        y0 = fy
    elif va == "top":
        y0 = fy - box_h
    else:
        y0 = fy - box_h / 2

    bg = FancyBboxPatch(
        (x0, y0), box_w, box_h,
        boxstyle="round,pad=0.005",
        facecolor=theme.background,
        edgecolor=theme.color("border_default"),
        alpha=0.92,
        transform=fig.transFigure,
        zorder=20,
        clip_on=False,
    )
    fig.add_artist(bg)

    fig.text(
        x0 + box_w / 2,
        y0 + box_h - pad,
        title_text,
        ha="center", va="top",
        fontsize=legend_size,
        family=family,
        color=theme.color("foreground"),
        fontweight="bold",
        zorder=21,
    )

    swatch_size_fig = row_h * 0.55
    text_offset = swatch_size_fig + 0.010
    for i, (color, label) in enumerate(items):
        row_y_top = y0 + box_h - title_h - i * row_h - pad
        sw_x = x0 + pad * 1.5
        sw_y = row_y_top - row_h * 0.85
        swatch = Rectangle(
            (sw_x, sw_y), swatch_size_fig * (fig_h / fig_w), swatch_size_fig,
            facecolor=color,
            edgecolor=theme.color("foreground"),
            linewidth=0.5,
            alpha=0.85,
            transform=fig.transFigure,
            zorder=21,
            clip_on=False,
        )
        fig.add_artist(swatch)
        display_label = (label[:_MAX_LEGEND_LABEL - 1] + "…") if len(label) > _MAX_LEGEND_LABEL else label
        fig.text(
            sw_x + text_offset, sw_y + swatch_size_fig / 2,
            display_label,
            ha="left", va="center",
            fontsize=legend_size * 0.92,
            family=family,
            color=theme.color("foreground"),
            zorder=21,
        )


def _render_cartouche_source_credit(
    fig: "Figure",
    layer: dict[str, Any],
    theme: "Theme",
    map_doc: dict[str, Any],
    report: "DisambiguationReport | None",
    territories_data: dict[str, Any] | None,
    language: str | None = None,
) -> None:
    """Renderizza un cartouche `source-credit`."""
    contents = layer.get("contents") or {}
    auto = layer.get("auto_generated", False)
    position = layer.get("position", "bottom-banner")
    strings = _legend_strings(language)

    raw_parts: list[str] = []
    if contents.get("text"):
        raw_parts.append(str(contents["text"]))
    if auto:
        meta = map_doc.get("metadata", {}) or {}
        meta_sources = meta.get("sources") or []
        for s in meta_sources:
            name = s.get("name") if isinstance(s, dict) else None
            if name:
                raw_parts.append(str(name))
        # The disputed-territories registry authors `mode_source` in Italian (project
        # data convention). Only fold it into the visible source line on Italian maps;
        # on en/other maps it would leak Italian prose, so omit it.
        if report and territories_data and (language is None or language == "it"):
            for decision in report.decisions:
                if decision.mode_source:
                    for piece in str(decision.mode_source).split(";"):
                        piece = piece.strip()
                        if piece:
                            raw_parts.append(piece)
    if not raw_parts:
        return

    seen: set[str] = set()
    parts: list[str] = []
    for p in raw_parts:
        key = p.strip().lower()
        if key in seen:
            continue
        seen.add(key)
        parts.append(p.strip())

    text = " · ".join(parts)
    text = f"{strings.get('source_prefix', 'Source')}: {text}"

    typo_size = theme.typography.get("sizes", {}).get("tertiary", 12)
    family = _parse_font_family(theme.typography.get("family", {}).get("primary", "serif"))

    positions = {
        "bottom-banner": (0.5, 0.005, "center", "bottom"),
        "bottom-left": (0.02, 0.005, "left", "bottom"),
        "bottom-right": (0.98, 0.005, "right", "bottom"),
    }
    fx, fy, ha, va = positions.get(position, positions["bottom-banner"])

    fig.text(
        fx, fy, text, ha=ha, va=va,
        fontsize=typo_size * 0.85,
        family=family,
        color=theme.color("foreground"),
        fontstyle="italic",
        alpha=0.8,
        zorder=20,
    )


def _render_cartouche_disclaimer(
    fig: "Figure",
    layer: dict[str, Any],
    theme: "Theme",
    language: str | None = None,
) -> None:
    """Renderizza un cartouche `disclaimer` — nota di metodo/limite a piè di mappa.

    Il system prompt istruisce il modello a usare un disclaimer per le ambiguità;
    finora il renderer lo skippava in silenzio. Ora ne rende il testo (o un default
    per lingua), così una scelta del modello prompt-incoraggiata non è più un no-op.
    """
    contents = layer.get("contents") or {}
    text = contents.get("text") or contents.get("disclaimer")
    if not text:
        text = (
            "Ricostruzione interpretativa; i confini mostrati non implicano riconoscimento."
            if (language or "it").startswith("it")
            else "Interpretive reconstruction; boundaries shown do not imply recognition."
        )
    text = str(text)
    position = layer.get("position", "bottom-left")
    typo_size = theme.typography.get("sizes", {}).get("tertiary", 12)
    family = _parse_font_family(theme.typography.get("family", {}).get("primary", "serif"))
    positions = {
        "bottom-banner": (0.5, 0.03, "center", "bottom"),
        "bottom-left": (0.02, 0.03, "left", "bottom"),
        "bottom-right": (0.98, 0.03, "right", "bottom"),
    }
    fx, fy, ha, va = positions.get(position, positions["bottom-left"])
    fig.text(
        fx, fy, text, ha=ha, va=va,
        fontsize=typo_size * 0.8,
        family=family,
        color=theme.color("foreground_secondary"),
        fontstyle="italic",
        alpha=0.75,
        zorder=20,
        wrap=True,
    )


def _render_title(
    fig: "Figure",
    ax,
    layer: dict[str, Any],
    theme: "Theme",
    map_doc: dict[str, Any],
) -> None:
    contents = layer.get("contents") or {}
    title = contents.get("title") or map_doc["metadata"].get("title", "")
    subtitle = contents.get("subtitle") or map_doc["metadata"].get("subtitle")
    series_marker = contents.get("series_marker")

    title_size = theme.typography.get("sizes", {}).get("title", 32)
    subtitle_size = theme.typography.get("sizes", {}).get("subtitle", 18)
    family = _parse_font_family(theme.typography.get("family", {}).get("primary", "serif"))
    color = theme.color("foreground")

    full_title = f"{series_marker} — {title}" if series_marker else title

    fig.suptitle(
        full_title,
        fontsize=title_size,
        fontweight="bold",
        color=color,
        family=family,
        y=0.97,
    )
    if subtitle:
        ax.set_title(subtitle, fontsize=subtitle_size, color=color, family=family, style="italic")

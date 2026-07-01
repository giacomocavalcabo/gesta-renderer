"""Label placement: Imhof 8-priority, adjustText, callout clearance pass."""
from __future__ import annotations

import logging

import cartopy.crs as ccrs
import numpy as np
from matplotlib.patches import FancyArrowPatch

logger = logging.getLogger(__name__)


# ── Constants ─────────────────────────────────────────────────────────────────

# Oltre questo numero di etichette auto-posizionate, i pass Imhof/clearance restano
# CORRETTI ma O(n²), e — più importante — la mappa è oltre la densità comunicativa
# leggibile (§B.5: 200 marker sono illeggibili comunque). La risposta giusta è
# aggregazione/selezione a monte (§A.5), non un solver più veloce: ottimizzare il
# placement disegnerebbe in fretta una mappa che resta illeggibile. Quindi avvisiamo
# invece di produrre in silenzio una mappa lenta e sovraccarica.
LEGIBLE_LABEL_BUDGET = 100


# density (tema) → budget di label leggibili. È il consumatore reale di `density`
# (rhetorical_economy → density → questo budget): un tema denso tollera più label
# prima del warning, uno sparso meno. Non è aggregazione (Blocker 4, deferred) — solo
# la soglia oltre cui segnalare il sovraccarico.
_DENSITY_BUDGET = {"sparse": 60, "medium": 100, "dense": 150, "dazzling": 220}


def budget_for_density(density: str | None) -> int:
    return _DENSITY_BUDGET.get(density or "medium", LEGIBLE_LABEL_BUDGET)


def label_density_warning(ax, budget: int = LEGIBLE_LABEL_BUDGET) -> str | None:
    """Warning string when auto-placed labels exceed the (density-scaled) budget, else None.

    Conta le etichette che attraversano il placement O(n²): marker label
    (`_gesta_placement_auto`) + country label (`_gesta_country_label`). Il `budget`
    è scalato dalla density del tema (vedi `budget_for_density`).
    """
    from matplotlib.text import Annotation

    n = 0
    for t in ax.texts:
        if isinstance(t, Annotation) and getattr(t, "_gesta_placement_auto", False):
            n += 1
        elif getattr(t, "_gesta_country_label", False):
            n += 1
    if n <= budget:
        return None
    return (
        f"{n} etichette auto-posizionate superano la soglia di densità leggibile "
        f"({budget}, density tema): il placement resta corretto ma è O(n²) e la mappa "
        f"è oltre la densità comunicativa. Valuta aggregazione o selezione a monte "
        f"(§A.5) invece di mostrare tutte le feature."
    )


# Label placement → (dx_pts, dy_pts, ha, va). Default "right".
_LABEL_PLACEMENT_OFFSET = {
    "above": (0, 10, "center", "bottom"),
    "below": (0, -10, "center", "top"),
    "right": (10, 0, "left", "center"),
    "left": (-10, 0, "right", "center"),
    "auto": (10, 0, "left", "center"),
}

# 8 priorità Imhof per point label placement (Krygier-Wood vol-05 cap. 10 p. 216).
# Ordine: top-right (preferita) → bottom-center (ultima risorsa).
_IMHOF_DIRECTIONS: list[tuple[str, tuple[float, float], str, str]] = [
    ("top-right",    ( 1.0,  1.0), "left",   "bottom"),
    ("top-left",     (-1.0,  1.0), "right",  "bottom"),
    ("bottom-right", ( 1.0, -1.0), "left",   "top"),
    ("bottom-left",  (-1.0, -1.0), "right",  "top"),
    ("right",        ( 1.2,  0.0), "left",   "center"),
    ("left",         (-1.2,  0.0), "right",  "center"),
    ("above",        ( 0.0,  1.2), "center", "bottom"),
    ("below",        ( 0.0, -1.2), "center", "top"),
]
_IMHOF_OFFSET_MAGNITUDES: list[float] = [10.0, 22.0, 38.0]  # pt
_IMHOF_LEADER_MAGNITUDES: list[float] = [60.0, 90.0]  # pt — fallback con leader line

# Round B.1 — Adjacency rules per marker subtype/icon.
_ADJACENCY_PREFERENCE: dict[tuple[str, str], str] = {
    ("military-base", "anchor"): "water",
    ("military-base", "shield"): "land",
    ("military-base", "star"): "land",
    ("chokepoint-strategic", "*"): "water",
    ("infrastructure-point", "square-filled"): "either",
    ("infrastructure-point", "*"): "land",
    ("city-capital", "*"): "land",
    ("city-regional", "*"): "land",
    ("city-other", "*"): "land",
    ("border-crossing", "*"): "land",
    ("landmark", "*"): "land",
}


# ── Adjacency helpers ─────────────────────────────────────────────────────────

def _adjacency_for_marker(subtype: str, icon: str | None) -> str:
    """Risolve preferenza adjacency da subtype/icon. Default 'either'."""
    if icon and (subtype, icon) in _ADJACENCY_PREFERENCE:
        return _ADJACENCY_PREFERENCE[(subtype, icon)]
    if (subtype, "*") in _ADJACENCY_PREFERENCE:
        return _ADJACENCY_PREFERENCE[(subtype, "*")]
    return "either"


# ── Bounding-box helpers ──────────────────────────────────────────────────────

def _bbox_overlap(b1, b2, pad: float = 6.0) -> bool:
    """Verifica overlap fra due Bbox matplotlib (display coords), con padding."""
    return not (
        b1.x1 + pad < b2.x0
        or b2.x1 + pad < b1.x0
        or b1.y1 + pad < b2.y0
        or b2.y1 + pad < b1.y0
    )


def _estimate_label_bbox(
    ax,
    marker_data_xy: tuple[float, float],
    offset_points: tuple[float, float],
    label_text: str,
    fontsize_pt: float,
    ha: str,
    va: str,
):
    """Bbox stimata in display coords di una label posizionata con
    xytext=(dx,dy) offset_points dal marker, con alignment ha/va.

    Stima dimensioni: width ≈ fontsize × char_count × 0.55, height ≈ fontsize × 1.2.
    """
    from matplotlib.transforms import Bbox

    transform = ccrs.PlateCarree()._as_mpl_transform(ax)
    mx, my = transform.transform_point(marker_data_xy)
    dpi = ax.figure.dpi
    dx_px = offset_points[0] * dpi / 72
    dy_px = offset_points[1] * dpi / 72
    width = fontsize_pt * max(len(label_text), 1) * 0.65 * dpi / 72
    height = fontsize_pt * 1.3 * dpi / 72

    cx = mx + dx_px
    cy = my + dy_px
    if ha == "left":
        x0, x1 = cx, cx + width
    elif ha == "right":
        x0, x1 = cx - width, cx
    else:
        x0, x1 = cx - width / 2, cx + width / 2
    if va == "bottom":
        y0, y1 = cy, cy + height
    elif va == "top":
        y0, y1 = cy - height, cy
    else:
        y0, y1 = cy - height / 2, cy + height / 2
    return Bbox.from_extents(x0, y0, x1, y1)


def _callout_estimated_bbox(ax, annot) -> "Bbox | None":
    """Bbox stimata in display coords di un marker callout (Annotation offset points).

    Wrapper su _estimate_label_bbox che estrae i parametri dall'Annotation
    direttamente — usato dal Round C clearance pass.
    """
    try:
        from matplotlib.transforms import Bbox  # noqa: F401
        marker_xy = annot.xy
        dx, dy = annot.xyann
        label = annot.get_text()
        fontsize = annot.get_fontsize()
        ha = annot.get_ha()
        va = annot.get_va()
        return _estimate_label_bbox(ax, marker_xy, (dx, dy), label, fontsize, ha, va)
    except Exception:  # noqa: BLE001
        return None


def _arrow_patch_obstacles(ax, renderer) -> list:
    """Gap #1 — bbox display delle teste-freccia (FancyArrowPatch) come ostacoli."""
    obstacles = []
    for p in ax.patches:
        if not p.get_visible() or not isinstance(p, FancyArrowPatch):
            continue
        try:
            obstacles.append(p.get_window_extent(renderer))
        except Exception:  # noqa: BLE001
            continue
    return obstacles


# ── Imhof placement ───────────────────────────────────────────────────────────

def _apply_imhof_placement(ax) -> None:
    """Round A.2 — Imhof 8-priority placement automatico per marker labels.

    Per ogni Annotation marker con `_gesta_placement_auto = True`, prova le 8
    priorità Imhof in ordine e sceglie la prima posizione la cui bbox stimata
    non collide con: altri text già piazzati, segmenti di linee, label marker
    già posizionati nel pass corrente.
    """
    from matplotlib.text import Annotation
    from matplotlib.transforms import Bbox

    marker_labels = [
        t for t in ax.texts
        if isinstance(t, Annotation) and getattr(t, "_gesta_placement_auto", False)
    ]
    if not marker_labels:
        return

    fig = ax.figure
    try:
        fig.canvas.draw()
    except Exception:  # noqa: BLE001
        return
    try:
        renderer = fig.canvas.get_renderer()
    except AttributeError:
        return

    static_obstacles = []
    for t in ax.texts:
        if t in marker_labels:
            continue
        try:
            static_obstacles.append(t.get_window_extent(renderer))
        except Exception:  # noqa: BLE001
            continue

    for ln in ax.lines:
        if not ln.get_visible():
            continue
        try:
            xs = np.asarray(ln.get_xdata())
            ys = np.asarray(ln.get_ydata())
            if len(xs) < 2:
                continue
            pts_data = list(zip(xs, ys))
            for i in range(len(pts_data) - 1):
                p0 = ax.transData.transform(pts_data[i])
                p1 = ax.transData.transform(pts_data[i + 1])
                x0, x1 = sorted([p0[0], p1[0]])
                y0, y1 = sorted([p0[1], p1[1]])
                static_obstacles.append(
                    Bbox.from_extents(x0 - 2, y0 - 2, x1 + 2, y1 + 2)
                )
        except Exception:  # noqa: BLE001
            continue

    static_obstacles.extend(_arrow_patch_obstacles(ax, renderer))

    placed_bboxes: list = []

    for label in marker_labels:
        marker_xy = label.xy
        text_value = label.get_text()
        fontsize = label.get_fontsize()
        adjacency = getattr(label, "_gesta_adjacency_pref", "either")
        resolver = getattr(label, "_gesta_resolver", None)

        def _passes_adjacency(offset_pt) -> bool:
            if adjacency == "either" or resolver is None:
                return True
            try:
                from gesta_renderer._render_projection import _point_is_water
                transform = ccrs.PlateCarree()._as_mpl_transform(ax)
                mx, my = transform.transform_point(marker_xy)
                dpi = ax.figure.dpi
                cx = mx + offset_pt[0] * dpi / 72
                cy = my + offset_pt[1] * dpi / 72
                lon, lat = transform.inverted().transform((cx, cy))
                if not (np.isfinite(lon) and np.isfinite(lat)):
                    return True
                is_water = _point_is_water(lon, lat, resolver.natural_earth)
                if adjacency == "water" and is_water:
                    return True
                if adjacency == "land" and not is_water:
                    return True
                return False
            except Exception:  # noqa: BLE001
                return True

        chosen = None
        leader = False
        for require_adjacency in (True, False) if adjacency != "either" else (False,):
            for magnitude_idx, magnitude in enumerate(_IMHOF_OFFSET_MAGNITUDES):
                for name, direction, ha, va in _IMHOF_DIRECTIONS:
                    offset_pt = (direction[0] * magnitude, direction[1] * magnitude)
                    if require_adjacency and not _passes_adjacency(offset_pt):
                        continue
                    try:
                        bbox = _estimate_label_bbox(
                            ax, marker_xy, offset_pt, text_value, fontsize, ha, va
                        )
                    except Exception:  # noqa: BLE001
                        continue
                    collides = any(
                        _bbox_overlap(bbox, ob)
                        for ob in static_obstacles + placed_bboxes
                    )
                    if not collides:
                        chosen = (offset_pt, ha, va, bbox)
                        break
                if chosen is not None:
                    break
            if chosen is not None:
                break

        if chosen is None:
            for magnitude in _IMHOF_LEADER_MAGNITUDES:
                for name, direction, ha, va in _IMHOF_DIRECTIONS:
                    offset_pt = (direction[0] * magnitude, direction[1] * magnitude)
                    try:
                        bbox = _estimate_label_bbox(
                            ax, marker_xy, offset_pt, text_value, fontsize, ha, va
                        )
                    except Exception:  # noqa: BLE001
                        continue
                    collides = any(
                        _bbox_overlap(bbox, ob)
                        for ob in static_obstacles + placed_bboxes
                    )
                    if not collides:
                        chosen = (offset_pt, ha, va, bbox)
                        leader = True
                        break
                if chosen is not None:
                    break

        if chosen is not None:
            offset_pt, ha, va, bbox = chosen
            label.set_position(offset_pt)
            label.set_ha(ha)
            label.set_va(va)
            if leader:
                try:
                    ax.annotate(
                        "",
                        xy=label.xy,
                        xycoords=label.xycoords,
                        xytext=offset_pt,
                        textcoords="offset points",
                        zorder=label.get_zorder() - 0.1,
                        arrowprops=dict(
                            arrowstyle="-",
                            color="#999999",
                            linewidth=0.4,
                            alpha=0.7,
                            shrinkA=2,
                            shrinkB=2,
                        ),
                    )
                except Exception:  # noqa: BLE001
                    pass
            placed_bboxes.append(bbox)


def _apply_country_label_placement(ax) -> None:
    """Round A.2 — placement Imhof esteso ai country labels.

    Per ogni Text marcato con `_gesta_country_label = True`, prova candidati
    alternativi dentro il polygon del country contenitore.
    """
    from matplotlib.text import Annotation
    from matplotlib.transforms import Bbox
    from shapely.geometry import Point

    country_labels = [
        t for t in ax.texts
        if getattr(t, "_gesta_country_label", False)
    ]
    if not country_labels:
        return

    fig = ax.figure
    try:
        fig.canvas.draw()
        renderer = fig.canvas.get_renderer()
    except Exception:  # noqa: BLE001
        return

    static_obstacles = []
    for t in ax.texts:
        if getattr(t, "_gesta_country_label", False):
            continue
        try:
            static_obstacles.append(t.get_window_extent(renderer))
        except Exception:  # noqa: BLE001
            continue
    for ln in ax.lines:
        if not ln.get_visible() or ln.get_label().startswith("_"):
            continue
        try:
            xs = ln.get_xdata()
            ys = ln.get_ydata()
            if len(xs) < 2:
                continue
            for i in range(len(xs) - 1):
                p0 = ax.transData.transform((xs[i], ys[i]))
                p1 = ax.transData.transform((xs[i + 1], ys[i + 1]))
                if not all(map(np.isfinite, [p0[0], p0[1], p1[0], p1[1]])):
                    continue
                x0, x1 = sorted([p0[0], p1[0]])
                y0, y1 = sorted([p0[1], p1[1]])
                static_obstacles.append(
                    Bbox.from_extents(x0 - 2, y0 - 2, x1 + 2, y1 + 2)
                )
        except Exception:  # noqa: BLE001
            continue

    static_obstacles.extend(_arrow_patch_obstacles(ax, renderer))

    placed_bboxes: list = []

    for lbl in country_labels:
        polygon = getattr(lbl, "_gesta_country_polygon", None)
        anchor = getattr(lbl, "_gesta_country_anchor", None)
        if polygon is None or anchor is None:
            try:
                placed_bboxes.append(lbl.get_window_extent(renderer))
            except Exception:  # noqa: BLE001
                pass
            continue

        try:
            rep = polygon.representative_point()
            cen = polygon.centroid
            minx, miny, maxx, maxy = polygon.bounds
            qw = (maxx - minx) * 0.20
            qh = (maxy - miny) * 0.20
            candidates_xy = [anchor, (rep.x, rep.y)]
            if (cen.x, cen.y) != (rep.x, rep.y):
                candidates_xy.append((cen.x, cen.y))
            for dx, dy in [(-qw, qh), (qw, qh), (-qw, -qh), (qw, -qh)]:
                cand = (cen.x + dx, cen.y + dy)
                if polygon.contains(Point(cand[0], cand[1])):
                    candidates_xy.append(cand)
        except Exception:  # noqa: BLE001
            continue

        text_val = lbl.get_text()
        fontsize = lbl.get_fontsize()
        dpi = fig.dpi
        w_px = fontsize * max(len(text_val), 1) * 0.65 * dpi / 72
        h_px = fontsize * 1.3 * dpi / 72

        chosen = None
        for cand in candidates_xy:
            try:
                cx, cy = ax.transData.transform(cand)
                if not (np.isfinite(cx) and np.isfinite(cy)):
                    continue
                cand_bbox = Bbox.from_extents(
                    cx - w_px / 2, cy - h_px / 2,
                    cx + w_px / 2, cy + h_px / 2,
                )
            except Exception:  # noqa: BLE001
                continue
            collides = any(
                _bbox_overlap(cand_bbox, ob)
                for ob in static_obstacles + placed_bboxes
            )
            if not collides:
                chosen = (cand, cand_bbox)
                break

        if chosen is not None:
            new_xy, bbox = chosen
            lbl.set_position(new_xy)
            placed_bboxes.append(bbox)
        else:
            try:
                placed_bboxes.append(lbl.get_window_extent(renderer))
            except Exception:  # noqa: BLE001
                pass


# ── adjustText + callout clearance ────────────────────────────────────────────

def _is_offset_annotation(t) -> bool:
    """True se è un'annotation con xytext offset (marker callout, non un label libero)."""
    from matplotlib.text import Annotation
    if not isinstance(t, Annotation):
        return False
    tc = getattr(t, "_textcoords", None) or getattr(t, "anncoords", None)
    return tc == "offset points"


def _apply_label_collision_avoidance(ax, warnings: list[str]) -> None:
    """Riposiziona le label degli ax per evitare overlap.

    Usa adjustText (matplotlib-native). Signature usa `warnings: list[str]`
    invece di RenderResult per evitare import circolare.
    """
    try:
        from adjustText import adjust_text
    except ImportError:
        warnings.append("adjustText non disponibile: label collision avoidance saltata")
        return

    texts = [t for t in ax.texts if not _is_offset_annotation(t)]
    if len(texts) < 2:
        _apply_callout_clearance(ax)
        return

    lines = []
    for ln in ax.lines:
        if not ln.get_visible() or ln.get_label().startswith("_"):
            continue
        try:
            xs = np.asarray(ln.get_xdata())
            ys = np.asarray(ln.get_ydata())
            if not (np.all(np.isfinite(xs)) and np.all(np.isfinite(ys))):
                continue
        except Exception:  # noqa: BLE001
            continue
        lines.append(ln)
    obstacles = lines

    saved_state = np.random.get_state()
    try:
        np.random.seed(0)
        adjust_kwargs = dict(
            ax=ax,
            expand=(1.15, 1.30),
            arrowprops=dict(arrowstyle="-", color="#888888", lw=0.3, alpha=0.6),
            iter_lim=200,
        )
        if obstacles:
            adjust_kwargs["objects"] = obstacles
        adjust_text(texts, **adjust_kwargs)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"adjustText fallita: {e}")
        warnings.append(f"Label collision avoidance fallita: {e}")
    finally:
        np.random.set_state(saved_state)

    _apply_callout_clearance(ax)


def _apply_callout_clearance(ax) -> None:
    """Round C — clearance pass per marker callout con placement esplicito.

    adjustText non tocca ax.annotate() callouts (filtrati da _is_offset_annotation).
    Questo pass O(n²) controlla ogni coppia di callout: se i loro bbox stimati
    si sovrappongono, sposta il secondo (b) lungo l'asse y di (overlap + 2pt).
    Max 4 iterazioni per convergenza.
    """
    from matplotlib.text import Annotation

    callouts = [
        t for t in ax.texts
        if isinstance(t, Annotation) and _is_offset_annotation(t)
    ]
    if len(callouts) < 2:
        return

    dpi = ax.figure.dpi
    for _ in range(4):
        moved = False
        for i, a in enumerate(callouts):
            bb_a = _callout_estimated_bbox(ax, a)
            if bb_a is None:
                continue
            for b in callouts[i + 1:]:
                bb_b = _callout_estimated_bbox(ax, b)
                if bb_b is None:
                    continue
                if not _bbox_overlap(bb_a, bb_b, pad=2.0):
                    continue
                overlap_y = min(bb_a.y1, bb_b.y1) - max(bb_a.y0, bb_b.y0)
                if overlap_y <= 0:
                    continue
                nudge_pt = (overlap_y + 2.0) * 72.0 / dpi
                dx_b, dy_b = b.xyann
                b_cy = (bb_b.y0 + bb_b.y1) / 2.0
                a_cy = (bb_a.y0 + bb_a.y1) / 2.0
                sign = -1.0 if b_cy < a_cy else 1.0
                new_xy = (dx_b, dy_b + sign * nudge_pt)
                try:
                    b.xyann = new_xy
                except AttributeError:
                    b._x, b._y = new_xy
                moved = True
        if not moved:
            break

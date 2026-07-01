"""Zone rendering + disambiguation overlays."""
from __future__ import annotations

import logging
from typing import Any, TYPE_CHECKING

import cartopy.crs as ccrs
import numpy as np
from matplotlib.patches import PathPatch
from shapely.geometry import LineString
from shapely.geometry.base import BaseGeometry
from shapely.geometry.multipolygon import MultiPolygon
from shapely.geometry.polygon import Polygon
from shapely.ops import split as shapely_split, unary_union

from gesta_renderer._render_projection import _geometry_to_paths, _polygon_to_path
from gesta_renderer._render_utils import _parse_font_family, _text_halo
from gesta_renderer._render_label import _LABEL_PLACEMENT_OFFSET, _estimate_label_bbox

if TYPE_CHECKING:
    from gesta_renderer.entity_resolver import EntityResolver
    from gesta_renderer.disambiguation import DisambiguationReport
    from gesta_renderer.theme_resolver import Theme
    from gesta_renderer.substrate_loader import NaturalEarthLoader

logger = logging.getLogger(__name__)

# Cache della terraferma (unione di tutti i paesi NE) per `clip: land`, per loader.
_LAND_UNION_CACHE: dict[int, BaseGeometry] = {}


def _land_union(natural_earth) -> BaseGeometry:
    key = id(natural_earth)
    if key not in _LAND_UNION_CACHE:
        _LAND_UNION_CACHE[key] = unary_union(list(natural_earth.by_iso3.values()))
    return _LAND_UNION_CACHE[key]


def _resolve_clip_geometry(clip_spec: str | None, resolver: "EntityResolver") -> BaseGeometry | None:
    """Risolve un target di clip (`land` o un EntityRef) alla sua geometria."""
    if not clip_spec:
        return None
    if clip_spec == "land":
        return _land_union(resolver.natural_earth)
    try:
        return resolver.resolve(clip_spec).geometry
    except Exception as e:  # noqa: BLE001
        logger.warning("clip target %r non risolto (%s) — clip ignorato", clip_spec, e)
        return None


def _clip_one(geom: BaseGeometry, clip_geom: BaseGeometry) -> BaseGeometry:
    """Interseca `geom` con `clip_geom`, tenendo solo le componenti areali."""
    try:
        c = geom.intersection(clip_geom)
    except Exception:  # noqa: BLE001
        return geom
    if c.is_empty or c.geom_type in ("Polygon", "MultiPolygon"):
        return c
    polys = [g for g in getattr(c, "geoms", []) if g.geom_type in ("Polygon", "MultiPolygon")]
    return unary_union(polys) if polys else Polygon()


def _clip_geoms(geoms, clip_geom: BaseGeometry | None):
    """Ritaglia una lista di geometrie al confine; scarta i risultati vuoti.

    Impedisce lo sconfinamento di una zona oltre il paese-focus o nel mare:
    ogni pixel resta dentro il confine dichiarato (`clip` / map_region.focus)."""
    if clip_geom is None:
        return geoms
    out = []
    for g in geoms:
        c = _clip_one(g, clip_geom)
        if not c.is_empty:
            out.append(c)
    return out


# Mappa l'enum `outline` di ZoneStyle (schema) sui linestyle matplotlib.
_OUTLINE_TO_LINESTYLE: dict[str, str] = {
    "solid": "-",
    "dashed": "--",
    "dotted": ":",
    "dash-dot": "-.",
    "none": "None",
}


# ── Zone rendering ────────────────────────────────────────────────────────────

def _fill_geoms(
    ax,
    geoms,
    *,
    facecolor: str,
    edgecolor: str,
    linewidth: float,
    alpha: float,
    linestyle: str = "-",
    dashes: list[float] | None = None,
) -> None:
    """Disegna i poligoni `geoms` come PathPatch con un fill uniforme.

    Helper condiviso dai quattro percorsi di una zone a tinta piatta
    (preresolved / geometry_source / composition / members) — evita la
    duplicazione del blocco add_patch.
    """
    for geom in geoms:
        for path in _geometry_to_paths(geom):
            patch = PathPatch(
                path,
                facecolor=facecolor,
                edgecolor=edgecolor,
                linewidth=linewidth,
                alpha=alpha,
                linestyle=linestyle,
                transform=ccrs.PlateCarree(),
            )
            # `dashes` (sequenza esplicita) ha priorità sul linestyle simbolico,
            # coerente con _render_line: permette outline_dash author-defined.
            if dashes:
                # I Patch matplotlib non hanno set_dashes (è di Line2D): la
                # sequenza dash si passa come linestyle (offset, onoffseq).
                patch.set_linestyle((0, tuple(dashes)))
            # Le zone portano confini con SIGNIFICATO geografico (confini reali,
            # linee di controllo): il filtro hand-drawn (set_sketch_params) le
            # farebbe ondulare uniformemente, distruggendo la precisione. Escluse,
            # come le frecce. Il carattere "disegnato" resta sulle linee dedicate.
            patch._gesta_no_sketch = True
            ax.add_patch(patch)


def _stroke_geoms(
    ax,
    geoms,
    *,
    edgecolor: str,
    linewidth: float,
    linestyle: str = "-",
    dashes: list[float] | None = None,
) -> None:
    """Disegna un contorno crisp (alpha=1) sopra il fill di una zone sintetica.

    Le zone composition/free-geometry hanno fill semi-trasparente: se il bordo
    eredita lo stesso alpha sparisce e la zona legge come una macchia sfocata.
    Tracciare il contorno a piena opacità in un pass separato la àncora come
    perimetro deliberato (#5).
    """
    if edgecolor == "none" or linewidth <= 0:
        return
    for geom in geoms:
        for path in _geometry_to_paths(geom):
            patch = PathPatch(
                path,
                facecolor="none",
                edgecolor=edgecolor,
                linewidth=linewidth,
                alpha=1.0,
                linestyle=linestyle,
                transform=ccrs.PlateCarree(),
                zorder=3.5,
            )
            if dashes:
                # I Patch matplotlib non hanno set_dashes (è di Line2D): la
                # sequenza dash si passa come linestyle (offset, onoffseq).
                patch.set_linestyle((0, tuple(dashes)))
            patch._gesta_no_sketch = True  # perimetro netto, mai ondulato (vedi _fill_geoms)
            ax.add_patch(patch)


def _render_zone(
    ax,
    layer: dict[str, Any],
    theme: "Theme",
    resolver: "EntityResolver",
    projection: ccrs.CRS,
    layer_resolver=None,
    preresolved_geom: BaseGeometry | None = None,
    base_dir: str | None = None,
    focus_clip_geom: BaseGeometry | None = None,
    session_store: dict[str, Any] | None = None,
) -> list[str]:
    """Render a zone layer. Returns a list of non-fatal warning strings."""
    from gesta_renderer.entity_resolver import EntityNotFoundError, EntityResolutionError
    from gesta_renderer.geometry import GeometryResolutionError, CompositionError

    subtype = layer["subtype"]
    # Clip-al-confine: il `clip` di layer ha precedenza, altrimenti map_region.focus.
    clip_geom = _resolve_clip_geometry(layer.get("clip"), resolver) if layer.get("clip") else focus_clip_geom
    hint = theme.render_hint("zone", subtype)
    style = layer.get("style") or {}
    fill = theme.color(style.get("fill") or hint.get("fill", "state_default"))
    fill_opacity = float(style.get("fill_opacity", hint.get("fill_opacity", 0.5)))

    # Outline: honor the author's ZoneStyle (outline / outline_color /
    # outline_width / outline_dash), falling back to the theme hint. Composition
    # and free-geometry zones (union/buffer/intersect/influence-sphere) get a
    # stronger default edge in the zone's own fill color so they read as a
    # deliberate, anchored zone instead of a faint sprawling blob (#5).
    is_synthetic = "composition" in layer or "geometry_source" in layer
    default_outline_color = (
        style.get("fill") or hint.get("fill", "state_default")
    ) if is_synthetic else (hint.get("outline_color") or hint.get("outline") or "border_default")
    default_outline_width = 1.6 if is_synthetic else float(hint.get("outline_width", 0.8))

    outline_enum = style.get("outline", "solid")
    outline_color = theme.color(
        style.get("outline_color") or hint.get("outline_color") or default_outline_color
    )
    outline_width = float(style.get("outline_width", hint.get("outline_width", default_outline_width)))
    if outline_enum == "none":
        outline_color = "none"
    linestyle = _OUTLINE_TO_LINESTYLE.get(outline_enum, "-")
    dashes = style.get("outline_dash")

    fill_kw = dict(facecolor=fill, edgecolor=outline_color,
                   linewidth=outline_width, alpha=fill_opacity,
                   linestyle=linestyle, dashes=dashes)

    # Percorso fast: geometria pre-risolta dal caller (data-layer batch simplify).
    if preresolved_geom is not None:
        _fill_geoms(ax, _clip_geoms([preresolved_geom], clip_geom), **fill_kw)
        return []

    if "geometry_source" in layer:
        # V2 — Livello A: GeoJSON esterno (path/url/session). Errori propagati
        # come Linea 1 — nessun silent failure.
        from gesta_renderer.geometry.geosource import GeometrySourceError, load_geojson_geometry
        try:
            geom = load_geojson_geometry(
                layer["geometry_source"], base_dir=base_dir, session_store=session_store
            )
        except GeometrySourceError as e:
            raise EntityNotFoundError(
                f"geometry_source non caricabile per zone {layer.get('id')!r}: {e}"
            ) from e
        geoms = _clip_geoms([geom], clip_geom)
        _fill_geoms(ax, geoms, **{**fill_kw, "edgecolor": "none"})
        _stroke_geoms(ax, geoms, edgecolor=outline_color, linewidth=outline_width,
                      linestyle=linestyle, dashes=dashes)
        return []

    if "composition" in layer:
        if layer_resolver is None:
            from gesta_renderer.geometry import LayerResolver
            layer_resolver = LayerResolver([layer], resolver)
        try:
            geoms = layer_resolver.resolve_zone_layer(layer)
        except (CompositionError, EntityNotFoundError, EntityResolutionError) as e:
            raise EntityNotFoundError(str(e)) from e
        geoms = _clip_geoms(geoms, clip_geom)
        _fill_geoms(ax, geoms, **{**fill_kw, "edgecolor": "none"})
        _stroke_geoms(ax, geoms, edgecolor=outline_color, linewidth=outline_width,
                      linestyle=linestyle, dashes=dashes)
        return []

    # members path (legacy) — risolvi (geom, member) preservando il valore per
    # il choropleth per-membro.
    resolved_members: list[tuple[BaseGeometry, dict[str, Any]]] = []
    member_warnings = []
    for m in layer.get("members", []):
        if "entity_ref" in m:
            try:
                resolved = resolver.resolve(m["entity_ref"])
                resolved_members.append((resolved.geometry, m))
            except EntityNotFoundError as e:
                member_warnings.append(str(e))
                logger.warning("Skip member %s: %s", m["entity_ref"], e)
            except EntityResolutionError as e:
                member_warnings.append(str(e))
                logger.warning("Skip member %s: %s", m["entity_ref"], e)
        elif "region" in m:
            logger.warning("region members (%s) non implementati V0.2", m.get("region"))

    if not resolved_members:
        details = "; ".join(member_warnings) if member_warnings else "nessun membro risolvibile"
        from gesta_renderer.entity_resolver import EntityNotFoundError
        raise EntityNotFoundError(
            f"Tutti i membri della zone non risolti — {details}"
        )

    # Clip-al-confine (focus / clip esplicito): ritaglia ogni membro, scartando
    # quelli che cadono interamente fuori dal confine. Vale sia per il flat-fill
    # che per il choropleth per-membro.
    if clip_geom is not None:
        clipped_members = []
        for g, m in resolved_members:
            cg = _clip_one(g, clip_geom)
            if not cg.is_empty:
                clipped_members.append((cg, m))
        resolved_members = clipped_members
        if not resolved_members:
            return member_warnings

    # Choropleth per-membro: solo se i membri portano davvero dati di classe
    # (`value`/`label`). Il path `data-layer` genera zone sintetiche con questo
    # subtype ma il colore già in `style.fill` e nessun `value` sul membro —
    # quelle devono cadere nel flat-fill sotto, non essere riclassificate.
    if subtype in ("choropleth-quantitative", "choropleth-qualitative"):
        has_member_data = any(
            (isinstance(m.get("value"), (int, float)) and not isinstance(m.get("value"), bool))
            or (isinstance(m.get("value"), str) and m.get("value").strip())
            or m.get("label") is not None
            for _g, m in resolved_members
        )
        if has_member_data:
            member_warnings.extend(
                _render_choropleth_members(
                    ax, layer, theme, subtype, resolved_members,
                    outline_color, outline_width, fill_opacity,
                )
            )
            return member_warnings

    # flat-fill (non-choropleth): tutti i membri con la stessa tinta.
    _fill_geoms(ax, [g for g, _m in resolved_members], **fill_kw)

    return member_warnings if "members" in layer else []


def _render_choropleth_members(
    ax,
    layer: dict[str, Any],
    theme: "Theme",
    subtype: str,
    resolved_members: list[tuple[BaseGeometry, dict[str, Any]]],
    outline_color: str,
    outline_width: float,
    fill_opacity: float,
) -> list[str]:
    """Colora ogni membro di una zone choropleth in base al suo `value`/`label`.

    Quantitativo (§B.10): classifica i valori via `scheme.method` (natural-breaks
    | equal-interval | quantile | manual | unclassified) e mappa ogni classe a uno
    step della rampa sequenziale chiaro→scuro. Emette la colorbar se `show_legend`.
    Qualitativo: palette categorica per valore/label (Bertin — colore=selettivo).
    Membri senza `value` (nel quantitativo) → tinta neutra + warning.
    """
    from gesta_renderer._render_utils import (
        _QUALITATIVE_PALETTE,
        _bipolar_color,
        _class_breaks,
        _class_index,
        _sequential_color,
        _warm_sequential_color,
    )

    warnings: list[str] = []
    scheme = layer.get("scheme") or {}
    # Default: rampa calda editoriale (crema→ocra→ruggine). Un autore può forzare una
    # monocromia su tinta specifica con `scheme.base_color` (es. blu per "freddo").
    override_base = scheme.get("base_color")
    base_hex = override_base or (
        theme.color("primary") if "primary" in theme.palette else "#8B2E3F"
    )
    neutral = theme.color("state_default")

    def _add(geom: BaseGeometry, color: str) -> None:
        _fill_geoms(ax, [geom], facecolor=color, edgecolor=outline_color,
                    linewidth=outline_width, alpha=fill_opacity)

    if subtype == "choropleth-qualitative":
        cats: list = []
        for _g, m in resolved_members:
            cat = m.get("value", m.get("label"))
            if cat is not None and cat not in cats:
                cats.append(cat)
        cat_color = {
            c: _QUALITATIVE_PALETTE[i % len(_QUALITATIVE_PALETTE)]
            for i, c in enumerate(cats)
        }
        if len(cats) > len(_QUALITATIVE_PALETTE):
            warnings.append(
                f"§B.12: {len(cats)} categorie > {len(_QUALITATIVE_PALETTE)} tinte "
                f"distinguibili — il colore perde selettività."
            )
        for geom, m in resolved_members:
            cat = m.get("value", m.get("label"))
            _add(geom, cat_color.get(cat, neutral))
        if layer.get("show_legend", True) and cats:
            from gesta_renderer._render_cartouche import (
                _render_choropleth_categorical_legend,
            )
            _render_choropleth_categorical_legend(
                ax, theme,
                layer.get("label") or "",
                [(str(c), cat_color[c]) for c in cats],
                position=layer.get("legend_position", "auto"),
            )
        return warnings

    # choropleth-quantitative
    valued = [(g, float(m["value"])) for g, m in resolved_members
              if isinstance(m.get("value"), (int, float)) and not isinstance(m.get("value"), bool)]
    n_missing = len(resolved_members) - len(valued)
    if n_missing:
        warnings.append(
            f"{n_missing} membro/i senza `value` numerico in un choropleth-quantitative "
            f"— resi con tinta neutra."
        )
    if not valued:
        warnings.append("choropleth-quantitative senza alcun `value` — fallback tinta piatta.")
        for geom, _m in resolved_members:
            _add(geom, neutral)
        return warnings

    vals = [v for _g, v in valued]
    vmin, vmax = min(vals), max(vals)
    method = scheme.get("method", "natural-breaks")
    bipolar = scheme.get("polarity") == "bipolar"
    midpoint = 0.0 if vmin < 0 < vmax else (vmin + vmax) / 2.0

    # Funzione colore per valore continuo (usata da unclassified e per costruire
    # i colori di classe).
    if bipolar:
        def _color_at(v: float) -> str:
            return _bipolar_color(v, vmin, vmax, midpoint)
    elif override_base:
        def _color_at(v: float) -> str:
            return _sequential_color(v, vmin, vmax, base_hex)
    else:
        def _color_at(v: float) -> str:
            return _warm_sequential_color(v, vmin, vmax)

    breaks: list[float] | None = None
    class_colors: list[str] | None = None
    if method == "unclassified":
        # Colore continuo per valore — niente classi, niente legenda discreta.
        for geom, v in valued:
            _add(geom, _color_at(v))
    else:
        n_classes = int(scheme.get("classes", 5))
        breaks = _class_breaks(vals, method, n_classes, manual_breaks=scheme.get("breaks"))
        k = max(len(breaks), 1)
        if bipolar:
            # Colore di classe = posizione del valore-soglia nel range divergente.
            class_colors = [
                _bipolar_color(vmin + (vmax - vmin) * i / max(k - 1, 1), vmin, vmax, midpoint)
                for i in range(k)
            ]
        elif override_base:
            # Colore di classe = step uniforme nella monocromia richiesta dall'autore.
            class_colors = [_sequential_color(c, 0, max(k - 1, 1), base_hex) for c in range(k)]
        else:
            # Default: step uniformi sulla rampa calda crema→ocra→ruggine.
            class_colors = [_warm_sequential_color(c, 0, max(k - 1, 1)) for c in range(k)]
        for geom, v in valued:
            _add(geom, class_colors[_class_index(v, breaks)])

    # membri senza valore → neutro, sotto la legenda
    valued_ids = {id(g) for g, _v in valued}
    for geom, _m in resolved_members:
        if id(geom) not in valued_ids:
            _add(geom, neutral)

    if layer.get("show_legend", True):
        from gesta_renderer._render_cartouche import (
            _render_choropleth_colorbar,
            _render_choropleth_discrete_legend,
        )
        field = layer.get("label") or "value"
        pos = layer.get("legend_position", "auto")
        if breaks is not None and class_colors is not None:
            # Classificato → legenda a classi discrete (onesta sui bin reali).
            _render_choropleth_discrete_legend(
                ax, theme, field, breaks, class_colors, vmin, position=pos,
            )
        else:
            # Unclassified → colorbar continua.
            _render_choropleth_colorbar(
                ax, theme,
                field_name=field,
                vmin=vmin, vmax=vmax,
                # base_hex=None → la colorbar usa la rampa calda di default.
                base_hex=base_hex if override_base else None,
                position=pos,
                bipolar=bipolar,
                midpoint=midpoint if bipolar else None,
            )

    return warnings


# ── Country label helpers ─────────────────────────────────────────────────────

def _resolve_country_label_size_autoscale(
    coords: tuple[float, float],
    natural_earth: "NaturalEarthLoader",
    bbox: list[float],
) -> str | None:
    """Round A — typography scale-aware automatica per `toponym-country`."""
    from shapely.geometry import Point

    if not coords or len(coords) < 2:
        return None
    bbox_area = (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])
    if bbox_area <= 0:
        return None

    point = Point(coords[0], coords[1])
    for geom in natural_earth.by_iso3.values():
        try:
            if geom.contains(point):
                ratio = geom.area / bbox_area
                if ratio >= 0.08:
                    return "primary"
                if ratio >= 0.02:
                    return "secondary"
                return "tertiary"
        except Exception:  # noqa: BLE001
            continue
    return None


def _render_label(
    ax,
    layer: dict[str, Any],
    theme: "Theme",
    resolver: "EntityResolver",
    projection: ccrs.CRS,
    bbox: list[float] | None = None,
) -> None:
    text = layer["text"]
    subtype = layer["subtype"]
    hint = theme.render_hint("label", subtype)
    hint_typo = hint.get("typography", {})

    layer_typo = layer.get("typography") or {}
    typo = {**hint_typo, **layer_typo}

    anchor = layer["anchor"]
    if "entity_ref" in anchor:
        resolved = resolver.resolve(anchor["entity_ref"])
        geom = resolved.geometry
        if isinstance(geom, MultiPolygon):
            largest = max(geom.geoms, key=lambda p: p.area)
            rep = largest.representative_point()
        else:
            rep = geom.representative_point()
        x, y = rep.x, rep.y
    elif "coordinates" in anchor:
        x, y = anchor["coordinates"]
    else:
        return

    if "size" not in typo and subtype == "toponym-country" and bbox is not None:
        auto_size = _resolve_country_label_size_autoscale(
            (x, y), resolver.natural_earth, bbox
        )
        if auto_size:
            typo["size"] = auto_size

    size_name = typo.get("size", "secondary")
    size_pt = {
        "title": theme.typography.get("sizes", {}).get("title", 32),
        "subtitle": theme.typography.get("sizes", {}).get("subtitle", 18),
        "primary": theme.typography.get("sizes", {}).get("primary", 22),
        "secondary": theme.typography.get("sizes", {}).get("secondary", 15),
        "tertiary": theme.typography.get("sizes", {}).get("tertiary", 12),
    }.get(size_name, 15)
    weight_name = typo.get("weight", "regular")
    fontweight = {"regular": "normal", "medium": "medium", "bold": "bold"}.get(weight_name, "normal")
    fontstyle = "italic" if "italic" in typo.get("style", "") else "normal"
    color = theme.color(typo.get("color") or "foreground")
    case_t = typo.get("case", "regular")
    display_text = {
        "uppercase": text.upper(),
        "lowercase": text.lower(),
        "smallcaps": text.upper(),
        "regular": text,
    }.get(case_t, text)

    family = _parse_font_family(theme.typography.get("family", {}).get("primary", "serif"))

    text_obj = ax.text(
        x, y,
        display_text,
        transform=ccrs.PlateCarree(),
        fontsize=size_pt,
        fontweight=fontweight,
        fontstyle=fontstyle,
        color=color,
        family=family,
        ha="center",
        va="center",
        zorder=10,
        path_effects=_text_halo(theme, size_pt),
    )
    if subtype == "toponym-country":
        text_obj._gesta_country_label = True
        text_obj._gesta_country_anchor = (x, y)
        text_obj._gesta_country_polygon = None
        try:
            from shapely.geometry import Point
            point = Point(x, y)
            for geom in resolver.natural_earth.by_iso3.values():
                if geom.contains(point):
                    text_obj._gesta_country_polygon = geom
                    break
        except Exception:  # noqa: BLE001
            pass


# ── Polygon splitting ─────────────────────────────────────────────────────────

def _split_polygon_bichrome(
    polygon: Polygon | MultiPolygon, axis: str
) -> tuple[Polygon | MultiPolygon, Polygon | MultiPolygon] | None:
    bounds = polygon.bounds
    pad = 1.0
    if axis == "horizontal":
        mid = (bounds[1] + bounds[3]) / 2
        splitter = LineString([(bounds[0] - pad, mid), (bounds[2] + pad, mid)])
        sort_key = lambda g: g.centroid.y  # noqa: E731
    elif axis == "vertical":
        mid = (bounds[0] + bounds[2]) / 2
        splitter = LineString([(mid, bounds[1] - pad), (mid, bounds[3] + pad)])
        sort_key = lambda g: g.centroid.x  # noqa: E731
    else:
        return None
    result = shapely_split(polygon, splitter)
    parts = [g for g in result.geoms if g.area > 0]
    if len(parts) < 2:
        return None
    parts.sort(key=sort_key)
    return parts[0], parts[-1]


def _split_polygon_n_ways(
    polygon: Polygon | MultiPolygon,
    n: int,
    axis: str = "vertical",
) -> list[Polygon | MultiPolygon] | None:
    if n < 2:
        return None
    bounds = polygon.bounds
    pad = 1.0
    if axis == "vertical":
        lo, hi = bounds[0], bounds[2]
        cross_lo, cross_hi = bounds[1] - pad, bounds[3] + pad
        make_splitter = lambda x: LineString([(x, cross_lo), (x, cross_hi)])  # noqa: E731
        sort_key = lambda g: g.centroid.x  # noqa: E731
    elif axis == "horizontal":
        lo, hi = bounds[1], bounds[3]
        cross_lo, cross_hi = bounds[0] - pad, bounds[2] + pad
        make_splitter = lambda y: LineString([(cross_lo, y), (cross_hi, y)])  # noqa: E731
        sort_key = lambda g: g.centroid.y  # noqa: E731
    else:
        return None
    splitters = [make_splitter(lo + (hi - lo) * i / n) for i in range(1, n)]
    current = polygon
    for s in splitters:
        result = shapely_split(current, s)
        parts = [g for g in result.geoms if g.area > 0]
        if len(parts) < 2:
            current = parts[0] if parts else current
            break
        parts.sort(key=sort_key)
        current = polygon
        break
    from shapely.geometry import MultiLineString
    multi = MultiLineString(splitters)
    result = shapely_split(polygon, multi)
    parts = [g for g in result.geoms if g.area > 0]
    if len(parts) < n:
        if len(parts) == 0:
            return None
        parts.sort(key=sort_key)
        return parts
    parts.sort(key=sort_key)
    return parts[:n]


def _polygon_from_geojson(geojson: dict[str, Any]) -> Polygon | MultiPolygon | None:
    """Costruisce uno Shapely Polygon/MultiPolygon da una GeoJSON geometry dict."""
    gtype = geojson.get("type")
    coords = geojson.get("coordinates")
    if not coords:
        return None
    if gtype == "Polygon":
        exterior = coords[0]
        holes = coords[1:] if len(coords) > 1 else None
        return Polygon(exterior, holes=holes)
    if gtype == "MultiPolygon":
        polys = []
        for poly_coords in coords:
            exterior = poly_coords[0]
            holes = poly_coords[1:] if len(poly_coords) > 1 else None
            polys.append(Polygon(exterior, holes=holes))
        return MultiPolygon(polys)
    return None


# ── Disambiguation overlays ───────────────────────────────────────────────────

_RENDER_HINT_FAMILY: dict[str, str] = {
    "solid-fill-state-color": "solid",
    "solid-fill-state-color-with-LOC": "solid",
    "solid-fill-distinct-state-color": "solid",
    "solid-fill-distinct-color": "solid",
    "solid-distinct-de-facto-color": "solid",
    "solid-argentina-color": "solid",
    "solid-azerbaijan-color": "solid",
    "solid-china-color": "solid",
    "solid-china-color-with-subdivision": "solid",
    "solid-china-with-nine-dash-line": "solid",
    "solid-georgia-color": "solid",
    "solid-india-color": "solid",
    "solid-israel-color": "solid",
    "solid-moldova-color": "solid",
    "solid-morocco-color": "solid",
    "solid-pakistan-color": "solid",
    "solid-palestinian-color": "solid",
    "solid-sadr-color": "solid",
    "solid-south-sudan-color": "solid",
    "solid-sudan-color": "solid",
    "solid-syria-color-with-occupation-pattern": "solid",
    "solid-uk-color": "solid",
    "solid-vietnam-color": "solid",
    "same-color-as-china": "solid",
    "same-color-as-serbia": "solid",
    "same-color-as-cyprus-with-occupation-pattern": "solid",
    "georgia-color-with-occupation-pattern": "solid",
    "moldova-color-with-russian-troops-marker": "solid",
    "china-color-with-contestation-pattern": "solid",
    "china-color-with-exile-reference-marker": "solid",
    "china-color-with-uyghur-reference": "solid",
    "historical-armenia-color": "solid",
    "israeli-controlled": "solid",
    "israeli-controlled-greater-area": "solid",
    "dashed-pattern-neutral": "pattern",
    "dashed-pattern": "pattern",
    "dashed-border-neutral": "pattern",
    "dashed-internal-line": "pattern",
    "hatched-pattern-neutral": "pattern",
    "hatched-pattern-multi-claim": "pattern",
    "outline-only-no-fill-no-flag": "pattern",
    "neutral-no-political-marker": "pattern",
    "neutral-pending-pattern": "pattern",
    "neutral-with-un-references": "pattern",
    "neutral-with-eez-references": "pattern",
    "historical-disputed-pattern": "pattern",
    "historical-pattern": "pattern",
    "cultural-region-extended-pattern": "pattern",
    "tri-partition-with-loc": "tri-partition",
    "oslo-zones-detailed": "tri-partition",
    "berm-line-partition": "tri-partition",
    "tri-partition-with-buffer-zone": "pattern",
    "tri-zone-with-undof": "pattern",
    "triple-layer-overlay": "pattern",
    "multi-disputed-zones-detailed": "pattern",
    "fragmented-palestinian-areas": "pattern",
    "gaza-blockade-overlay": "pattern",
    "settlement-pattern-overlay": "pattern",
    "front-line-dynamic": "pattern",
    "color-coded-by-occupier-per-feature": "pattern",
    "dual-fill-pattern": "dual",
    "uk-color-with-dual-toponym": "dual",
    "1949-armistice-line": "dual",
    "two-distinct-states-1967-borders": "dual",
}


def _render_disambiguation_overlays(
    ax,
    report: "DisambiguationReport",
    territories_data: dict[str, Any],
    theme: "Theme",
    suppress_inline_label: bool = False,
) -> None:
    """Renderizza overlay grafici per i territori contesi."""
    territories_idx = {t["id"]: t for t in territories_data.get("territories", [])}

    for decision in report.decisions:
        territory = territories_idx.get(decision.entity_id)
        if territory is None:
            continue
        geojson = territory.get("geometry")
        if not geojson:
            logger.debug(f"Territorio '{decision.entity_id}' senza geometry — skip overlay")
            continue
        polygon = _polygon_from_geojson(geojson)
        if polygon is None:
            continue

        mode_data = territory.get("modes", {}).get(decision.mode_id, {})
        render_hint = mode_data.get("render", "")
        sovereign_iso = mode_data.get("sovereign")
        sovereign_colors = territory.get("sovereign_colors", {})
        neutral_color = theme.color("neutral")

        family = _RENDER_HINT_FAMILY.get(render_hint)
        if family is None:
            logger.warning(
                f"render_hint '{render_hint}' non mappato in _RENDER_HINT_FAMILY "
                f"per {decision.entity_id}; fallback 'pattern'."
            )
            family = "pattern"

        paths = _geometry_to_paths(polygon)

        if family == "solid":
            fill_color = sovereign_colors.get(sovereign_iso) if sovereign_iso else None
            if fill_color is None and sovereign_colors:
                fill_color = next(iter(sovereign_colors.values()))
            if fill_color is None:
                fill_color = neutral_color
            for path in paths:
                ax.add_patch(PathPatch(
                    path,
                    facecolor=fill_color,
                    edgecolor=theme.color("border_default"),
                    linewidth=0.7,
                    alpha=0.85,
                    transform=ccrs.PlateCarree(),
                    zorder=3,
                ))
        elif family == "pattern":
            for path in paths:
                ax.add_patch(PathPatch(
                    path,
                    facecolor=theme.color("state_default"),
                    edgecolor=neutral_color,
                    linewidth=1.2,
                    linestyle="--",
                    hatch="///",
                    alpha=0.65,
                    transform=ccrs.PlateCarree(),
                    zorder=3,
                ))
        elif family == "dual":
            colors_list = list(sovereign_colors.items())
            axis = mode_data.get("dual_split_axis", "horizontal")
            try:
                halves = _split_polygon_bichrome(polygon, axis)
            except Exception as e:  # noqa: BLE001
                logger.warning(f"Split fallito per {decision.entity_id}: {e}; fallback hatch")
                halves = None
            if halves and len(colors_list) >= 2:
                for half_poly, (iso, color) in zip(halves, colors_list[:2]):
                    for path in _geometry_to_paths(half_poly):
                        ax.add_patch(PathPatch(
                            path,
                            facecolor=color,
                            edgecolor="none",
                            alpha=0.75,
                            transform=ccrs.PlateCarree(),
                            zorder=3,
                        ))
            else:
                for path in paths:
                    ax.add_patch(PathPatch(
                        path,
                        facecolor=theme.color("state_default"),
                        edgecolor=theme.color("foreground"),
                        linewidth=1.0,
                        hatch="xx",
                        alpha=0.6,
                        transform=ccrs.PlateCarree(),
                        zorder=3,
                    ))
            for path in paths:
                ax.add_patch(PathPatch(
                    path,
                    facecolor="none",
                    edgecolor=theme.color("foreground"),
                    linewidth=1.2,
                    transform=ccrs.PlateCarree(),
                    zorder=4,
                ))
        elif family == "tri-partition":
            sub_geometries = territory.get("sub_geometries") or {}
            sub_with_geom = [
                (sub_id, sub_data) for sub_id, sub_data in sub_geometries.items()
                if isinstance(sub_data, dict) and sub_data.get("geometry")
            ]
            if sub_with_geom:
                for sub_id, sub_data in sub_with_geom:
                    sub_poly = _polygon_from_geojson(sub_data["geometry"])
                    if sub_poly is None:
                        continue
                    sov_iso = sub_data.get("sovereign_de_facto")
                    color = sovereign_colors.get(sov_iso) if sov_iso else None
                    if color is None:
                        color = neutral_color
                    for path in _geometry_to_paths(sub_poly):
                        ax.add_patch(PathPatch(
                            path,
                            facecolor=color,
                            edgecolor="none",
                            alpha=0.75,
                            transform=ccrs.PlateCarree(),
                            zorder=3,
                        ))
                for path in paths:
                    ax.add_patch(PathPatch(
                        path,
                        facecolor="none",
                        edgecolor=theme.color("foreground"),
                        linewidth=1.2,
                        transform=ccrs.PlateCarree(),
                        zorder=4,
                    ))
                _BOUNDARY_LABELS = {
                    "tri-partition-with-loc": "Line of Control",
                    "berm-line-partition": "Berm",
                }
                boundary_label = _BOUNDARY_LABELS.get(render_hint)
                draw_boundary_line = boundary_label is not None
                from shapely.geometry import MultiLineString
                drawn_locs = []
                for i, (id_a, data_a) in enumerate(sub_with_geom):
                    poly_a = _polygon_from_geojson(data_a["geometry"])
                    if poly_a is None:
                        continue
                    for id_b, data_b in sub_with_geom[i + 1:]:
                        poly_b = _polygon_from_geojson(data_b["geometry"])
                        if poly_b is None:
                            continue
                        try:
                            shared = poly_a.boundary.intersection(poly_b.boundary)
                        except Exception:  # noqa: BLE001
                            continue
                        if shared.is_empty:
                            continue
                        drawn_locs.append(shared)
                if drawn_locs and draw_boundary_line:
                    from shapely.geometry import LineString as _LS, MultiLineString as _MLS
                    locs_union = unary_union(drawn_locs)
                    line_components = []
                    if isinstance(locs_union, _LS):
                        line_components = [locs_union]
                    elif isinstance(locs_union, _MLS):
                        line_components = list(locs_union.geoms)
                    elif hasattr(locs_union, "geoms"):
                        line_components = [
                            g for g in locs_union.geoms if isinstance(g, _LS)
                        ]
                    for line in line_components:
                        lons, lats = zip(*line.coords)
                        ax.plot(
                            lons, lats,
                            color=theme.color("foreground"),
                            linewidth=1.8,
                            linestyle=(0, (6, 3)),
                            transform=ccrs.PlateCarree(),
                            zorder=5,
                            solid_capstyle="round",
                        )
                    if line_components and boundary_label:
                        longest = max(line_components, key=lambda l: l.length)
                        mid = longest.interpolate(0.5, normalized=True)
                        label_size = theme.typography.get("sizes", {}).get("tertiary", 12)
                        font_family = _parse_font_family(
                            theme.typography.get("family", {}).get("primary", "serif")
                        )
                        ax.annotate(
                            boundary_label,
                            xy=(mid.x, mid.y),
                            xycoords=ccrs.PlateCarree()._as_mpl_transform(ax),
                            xytext=(8, 8),
                            textcoords="offset points",
                            fontsize=label_size,
                            color=theme.color("foreground"),
                            family=font_family,
                            fontstyle="italic",
                            zorder=12,
                            path_effects=_text_halo(theme, label_size),
                        )
            else:
                colors_list = list(sovereign_colors.items())
                n = len(colors_list)
                partitions = None
                if n >= 2:
                    try:
                        partitions = _split_polygon_n_ways(polygon, n, axis="vertical")
                    except Exception as e:  # noqa: BLE001
                        logger.warning(
                            f"tri-partition split fallito per {decision.entity_id}: "
                            f"{e}; fallback hatch."
                        )
                if partitions and len(partitions) == n:
                    for part, (iso, color) in zip(partitions, colors_list):
                        for path in _geometry_to_paths(part):
                            ax.add_patch(PathPatch(
                                path,
                                facecolor=color,
                                edgecolor="none",
                                alpha=0.75,
                                transform=ccrs.PlateCarree(),
                                zorder=3,
                            ))
                    for path in paths:
                        ax.add_patch(PathPatch(
                            path,
                            facecolor="none",
                            edgecolor=theme.color("foreground"),
                            linewidth=1.2,
                            transform=ccrs.PlateCarree(),
                            zorder=4,
                        ))
                else:
                    for path in paths:
                        ax.add_patch(PathPatch(
                            path,
                            facecolor=theme.color("state_default"),
                            edgecolor=neutral_color,
                            linewidth=1.2,
                            linestyle="--",
                            hatch="///",
                            alpha=0.65,
                            transform=ccrs.PlateCarree(),
                            zorder=3,
                        ))

        if family in ("pattern", "dual", "tri-partition") and not suppress_inline_label:
            label_text = mode_data.get("label", decision.entity_id)
            centroid = polygon.representative_point()
            label_size = theme.typography.get("sizes", {}).get("tertiary", 12)
            font_family = _parse_font_family(
                theme.typography.get("family", {}).get("primary", "serif")
            )
            ax.annotate(
                label_text,
                xy=(centroid.x, centroid.y),
                xycoords=ccrs.PlateCarree()._as_mpl_transform(ax),
                xytext=(0, 0),
                textcoords="offset points",
                fontsize=label_size,
                color=theme.color("foreground"),
                family=font_family,
                ha="center",
                va="center",
                fontstyle="italic",
                zorder=11,
                bbox={
                    "facecolor": theme.background,
                    "edgecolor": "none",
                    "alpha": 0.75,
                    "pad": 1.5,
                },
            )

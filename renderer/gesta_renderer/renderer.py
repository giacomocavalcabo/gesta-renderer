"""Renderer principale matplotlib + cartopy — orchestratore.

Deleghe:
- _render_types.py    : dataclass RenderResult, FeatureProvenance
- _render_utils.py    : palette, font, colori, utils
- _render_projection.py : proiezioni, viewport, geometry→path
- _render_label.py    : Imhof placement, collision avoidance
- _render_zone.py     : zone, labels toponomici, disambiguation overlays
- _render_line.py     : linee, frecce, bezier
- _render_marker.py   : marker, symbol rendering
- _render_data_layer.py : choropleth, graduated symbol/line
- _render_cartouche.py  : legend, title, source-credit, colorbar
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import cartopy.crs as ccrs
import matplotlib as mpl
import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.patches import PathPatch

# Determinismo: hash salt fisso garantisce ID clip-path stabili tra render identici.
mpl.rcParams["svg.hashsalt"] = "gesta-renderer-deterministic-v1"

from gesta_renderer._render_types import FeatureProvenance, RenderResult  # noqa: E402 (after rcParams)
from gesta_renderer._render_projection import (
    _VIEWPORT_TEMPLATES,
    _build_projection,
    _collect_ref_targets,
    _geometry_to_paths,
    _is_polar_projection,
    _projected_aspect,
    _set_viewport_from_bbox,
    _taggable_artists,
    projection_fallback_note,
)
from gesta_renderer._render_label import (
    _apply_country_label_placement,
    _apply_imhof_placement,
    _apply_label_collision_avoidance,
    label_density_warning,
)
from gesta_renderer._render_zone import (
    _RENDER_HINT_FAMILY,
    _render_disambiguation_overlays,
    _render_label,
    _render_zone,
    _resolve_country_label_size_autoscale,
    _split_polygon_n_ways,
)
from gesta_renderer._render_utils import (
    _GRADUATED_AREA_MAX,
    _GRADUATED_AREA_MIN,
    _graduated_area,
    _sequential_color,
    _simplify_zone_geometries,
)
from gesta_renderer._render_line import _render_line
from gesta_renderer._render_marker import _render_marker
from gesta_renderer._render_annotation import _render_annotation
from gesta_renderer._render_icon import _render_icon
from gesta_renderer._render_raster import _render_raster
from gesta_renderer._render_data_layer import _render_data_layer
from gesta_renderer._render_cartouche import (
    _render_cartouche_disclaimer,
    _render_cartouche_legend,
    _render_cartouche_source_credit,
    _render_title,
)
from gesta_renderer.disambiguation import DisambiguationReport
from gesta_renderer.entity_resolver import EntityNotFoundError, EntityResolutionError, EntityResolver
from gesta_renderer.substrate_loader import NaturalEarthLoader, get_natural_earth
from gesta_renderer.theme_resolver import Theme

# Re-export for backwards compatibility (tests import from renderer directly).
__all__ = ["FeatureProvenance", "RenderResult", "render_document", "save_render"]

logger = logging.getLogger(__name__)


def _layer_entity_refs(layer: dict[str, Any]):
    """Yield the entity_ref strings a hand-authored layer resolves against."""
    t = layer.get("type")
    if t == "marker":
        pos = layer.get("position")
        if isinstance(pos, dict):
            if isinstance(pos.get("entity_ref"), str):
                yield pos["entity_ref"]
            anchor = pos.get("anchor")
            if isinstance(anchor, dict) and isinstance(anchor.get("entity_ref"), str):
                yield anchor["entity_ref"]
    elif t == "line":
        geom = layer.get("geometry") or {}
        if isinstance(geom, dict):
            for k in ("anchor_start", "anchor_end"):
                v = geom.get(k)
                if isinstance(v, str) and v.startswith("entity:"):
                    yield v
                elif isinstance(v, dict) and isinstance(v.get("entity_ref"), str):
                    yield v["entity_ref"]
            for wp in geom.get("waypoints") or []:
                a = wp.get("anchor") if isinstance(wp, dict) else None
                if isinstance(a, dict) and isinstance(a.get("entity_ref"), str):
                    yield a["entity_ref"]
    elif t == "zone":
        for m in layer.get("members") or []:
            if isinstance(m, dict) and isinstance(m.get("entity_ref"), str):
                yield m["entity_ref"]
        comp = layer.get("composition")
        if isinstance(comp, dict):
            for op in comp.get("operands") or []:
                if isinstance(op, dict) and isinstance(op.get("entity_ref"), str):
                    yield op["entity_ref"]


def _collect_layer_provenance(layer: dict[str, Any], resolver) -> list[FeatureProvenance]:
    """Per-node substrate provenance for a successfully-rendered hand-authored layer.

    Read-only: resolves each entity_ref to record which substrate/provider supplied
    its geometry (§B.11 — extends the audit trail beyond the data-layer path).
    A geometry_source zone records the external source instead. Resolution failures
    are ignored here — the render already surfaced them as warnings.
    """
    from gesta_renderer.entity_resolver import EntityNotFoundError, EntityResolutionError

    layer_id = layer.get("id", "?")
    gs = layer.get("geometry_source")
    if isinstance(gs, dict):
        src = gs.get("path") or gs.get("url") or gs.get("session") or "geometry_source"
        return [FeatureProvenance(
            feature_id=layer_id, entity_ref="", source=str(src),
            provider="geometry_source", layer_id=layer_id,
        )]

    records: list[FeatureProvenance] = []
    for ref in _layer_entity_refs(layer):
        try:
            re_ = resolver.resolve(ref)
        except (EntityNotFoundError, EntityResolutionError):
            continue
        except Exception:  # noqa: BLE001 — provenance must never break the render
            continue
        records.append(FeatureProvenance(
            feature_id=layer_id, entity_ref=ref, source=re_.source,
            provider=re_.provider_name, layer_id=layer_id,
        ))
    return records


def _doc_is_historical(map_doc: dict[str, Any], layers: list) -> bool:
    """True if the document is a historical-extent map — used to match the
    basemap resolution to period geometry (V3, phase 5).

    Heuristic: any zone member referencing `entity:historical:*`, or a
    `temporal_reference` whose year is clearly pre-modern (< 1900).
    """
    for layer in layers:
        if isinstance(layer, dict) and layer.get("type") == "zone":
            for m in layer.get("members") or []:
                ref = m.get("entity_ref") if isinstance(m, dict) else None
                if isinstance(ref, str) and ref.startswith("entity:historical:"):
                    return True
    tr = (map_doc.get("metadata") or {}).get("temporal_reference") or {}
    val = tr.get("value")
    if isinstance(val, str) and val[:4].isdigit() and int(val[:4]) < 1900:
        return True
    return False


def _resolution_for_span(bbox: list[float]) -> str:
    """Pick a Natural Earth resolution from a bbox's max angular span: tight
    regional extents get fine coastlines, world extents stay coarse."""
    lon0, lat0, lon1, lat1 = bbox
    span = max(abs(lon1 - lon0), abs(lat1 - lat0))
    if span <= 15:
        return "10m"
    if span <= 45:
        return "50m"
    return "110m"


def _doc_target_year(map_doc: dict[str, Any]) -> int | None:
    """The document's reference year from `metadata.temporal_reference.value`
    (the leading 4 digits), or None."""
    tr = (map_doc.get("metadata") or {}).get("temporal_reference") or {}
    val = tr.get("value")
    if isinstance(val, str) and len(val) >= 4 and val[:4].isdigit():
        return int(val[:4])
    return None


def _collect_provenance(
    resolver, result: RenderResult, *, commercial: bool, target_year: int | None = None
) -> None:
    """Aggregate substrate attributions, gate NonCommercial data, and note when
    period geometry doesn't match the document's date (V3).

    Reads `resolver.used_entities` (every entity that supplied geometry). Each
    distinct attribution string is added to `result.attributions`. In commercial
    render-mode, any entity whose substrate manifest declares `commercial_ok:
    false` raises a loud warning naming the library + license. When a historical
    geometry's validity interval is far from `target_year`, a temporal-
    approximation note is emitted — the map must not silently imply the wrong
    epoch (spec §5).
    """
    used = getattr(resolver, "used_entities", None) or []
    seen_attr: set[str] = set()
    nc: dict[str, str] = {}  # source → license, for the commercial gate
    temporal_notes: set[str] = set()
    for e in used:
        attr = getattr(e, "attribution", None)
        if attr and attr not in seen_attr:
            seen_attr.add(attr)
            result.attributions.append(attr)
        if getattr(e, "commercial_ok", None) is False:
            nc[getattr(e, "source", "?") or "?"] = getattr(e, "license", "?") or "?"
        ys, ye = getattr(e, "year_start", None), getattr(e, "year_end", None)
        if target_year is not None and (ys is not None or ye is not None):
            lo = ys if ys is not None else ye
            hi = ye if ye is not None else ys
            # Tolerate a small slack; flag only clearly anachronistic geometry.
            if target_year < lo - 5 or target_year > hi + 5:
                epoch = f"{lo}" if lo == hi else f"{lo}–{hi}"
                temporal_notes.add(
                    f"EPOCA: '{getattr(e, 'name', None) or e.entity_ref}' ha confini "
                    f"~{epoch} ma il documento è datato {target_year} — geometria "
                    f"approssimata, scegli un'entità/snapshot dell'epoca giusta."
                )
    for note in sorted(temporal_notes):
        result.warnings.append(note)
    if commercial and nc:
        for source, lic in sorted(nc.items()):
            result.warnings.append(
                f"LICENZA: dati '{source}' sono {lic} (NonCommercial) ma il render "
                f"è in modalità commerciale — rimuovere o sostituire con una fonte "
                f"commercial-OK prima della pubblicazione."
            )


def render_document(
    map_doc: dict[str, Any],
    class_doc: dict[str, Any],
    theme: Theme,
    natural_earth: NaturalEarthLoader | None = None,
    disambiguation_report: DisambiguationReport | None = None,
    territories_data: dict[str, Any] | None = None,
    base_dir: str | None = None,
    commercial: bool = False,
    session_store: dict[str, Any] | None = None,
    _render_depth: int = 0,
) -> RenderResult:
    """Renderizza un documento mappa.

    Args:
        map_doc: documento mappa parsato e validato.
        class_doc: classe risolta.
        theme: Theme risolto.
        natural_earth: loader Natural Earth (default: 110m).
        disambiguation_report: report di disambig risolto. Se presente +
            territories_data, applica overlay grafici per i territori contesi.
        territories_data: substrate disputed-territories.json caricato (dict).

    Returns:
        RenderResult con figure matplotlib.
    """
    map_region = map_doc["map_region"]
    basemap = map_region["basemap"]
    layers = map_region.get("layers", [])
    doc_language = (map_doc.get("metadata") or {}).get("language")

    substrate_base = (basemap.get("substrate") or {}).get("base")
    explicit_substrate = bool(substrate_base)
    if substrate_base and substrate_base.startswith("natural-earth-"):
        ne_resolution = substrate_base.removeprefix("natural-earth-")
    else:
        ne_resolution = "110m"
    # Historical basemap mode (V3, phase 5): a precise period polygon (CShapes /
    # AWMC / free coordinates) sitting on a coarse 110m basemap shows a coast/
    # border mismatch — the two detail levels disagree (Jack, Ottoman/Aegean
    # review). When the doc is historical and did not pin its own substrate,
    # match the basemap resolution to the extent so the coast detail tracks the
    # fill's precision instead of staying world-coarse.
    if not explicit_substrate:
        _bbox = (basemap.get("extent") or {}).get("bbox")
        if _bbox and _doc_is_historical(map_doc, layers):
            ne_resolution = _resolution_for_span(_bbox)
    ne = natural_earth or get_natural_earth(ne_resolution)

    from gesta_renderer.geocoding_providers import default_geocoding_providers
    resolver = EntityResolver(ne, fallback_providers=default_geocoding_providers())

    from gesta_renderer.geometry import LayerResolver
    layer_resolver = LayerResolver(layers, resolver)

    # map_region.focus → confine di clip di default per TUTTE le zone areali, così
    # nessuna area di controllo sconfina in altri paesi o nel mare (override per
    # zona via il suo `clip`). Risolto una volta sola.
    focus_clip_geom = None
    focus_ref = map_region.get("focus")
    if focus_ref:
        from gesta_renderer._render_zone import _resolve_clip_geometry
        focus_clip_geom = _resolve_clip_geometry(focus_ref, resolver)

    # Projection + extent
    proj_spec = basemap.get("projection", {"type": "robinson"})
    extent_spec = basemap["extent"]

    # Resolve viewport_template → bbox (or special polar extent).
    # For `arctic`: force NorthPolarStereo if the doc didn't already specify it,
    # and use a latitudinal extent covering 60°–90° N.
    vt = extent_spec.get("viewport_template")
    bbox = extent_spec.get("bbox")
    if bbox is None and vt:
        if vt == "arctic":
            # Promote to polar projection unless an azimuthal-polar was already requested
            if proj_spec.get("type") not in ("azimuthal-polar",):
                proj_spec = {**proj_spec, "type": "azimuthal-polar"}
            bbox = [-180, 55, 180, 90]
        elif vt == "antarctic":
            # South-polar mirror of `arctic`. Promote to azimuthal-polar and force a
            # southern centre so _build_projection selects SouthPolarStereo.
            if proj_spec.get("type") != "azimuthal-polar":
                proj_spec = {**proj_spec, "type": "azimuthal-polar"}
            lon0 = (proj_spec.get("centered_on") or [0.0, 0.0])[0]
            proj_spec = {**proj_spec, "centered_on": [lon0, -90.0]}
            bbox = [-180, -90, 180, -55]
        elif vt in _VIEWPORT_TEMPLATES:
            bbox = _VIEWPORT_TEMPLATES[vt]
            if bbox is None:
                bbox = [-180, -85, 180, 85]  # safety fallback for any future None entries
        else:
            logger.warning(
                f"viewport_template '{vt}' non riconosciuto — uso world bbox."
            )
            bbox = [-180, -85, 180, 85]
    if bbox is None:
        bbox = [-180, -85, 180, 85]

    projection = _build_projection(proj_spec)

    # Figure setup
    width, height = theme.preferred_size
    dpi = 100
    fig_w_in, fig_h_in = width / dpi, height / dpi
    # Portrait subjects (Chile, Norway, Vietnam, Italy) in the fixed landscape canvas
    # were letterboxed into a narrow central strip with ~60% dead margins (c97). When
    # the projected extent is clearly taller than wide, make the canvas portrait too so
    # the map fills it. Only triggers for portrait data; landscape/world maps are
    # untouched (keeps every existing layout stable). _render_depth>0 = inset → skip.
    if _render_depth == 0 and not _is_polar_projection(projection):
        data_aspect = _projected_aspect(bbox, projection)  # projH / projW
        if data_aspect is not None and data_aspect > 1.1:
            long_side = max(fig_w_in, fig_h_in)
            short_side = min(fig_w_in, fig_h_in)
            capped = min(data_aspect, 2.2)
            fig_w_in = short_side
            fig_h_in = min(short_side * capped, long_side * 1.45)
    # Object-oriented matplotlib API (no pyplot): each render gets an isolated
    # Figure with its own Agg canvas, NOT registered in pyplot's global manager.
    # This is what makes rendering safe to run concurrently (across processes/
    # threads) — pyplot's global figure registry is shared mutable state and is
    # not thread-safe. The explicit Agg canvas also makes fig.canvas.draw() /
    # get_renderer() (label layout) work without relying on a backend.
    fig = Figure(figsize=(fig_w_in, fig_h_in), dpi=dpi, facecolor=theme.background)
    FigureCanvasAgg(fig)
    ax = fig.add_subplot(1, 1, 1, projection=projection)
    _set_viewport_from_bbox(ax, bbox, projection)
    ax.set_facecolor(theme.color("water_default"))

    # Land fill is ALWAYS drawn; `show_political_boundaries` controls only whether the
    # internal border LINES are shown — NOT whether land exists. Previously a schematic
    # map with show_political_boundaries:false rendered as an all-water blue field (e.g.
    # battle maps, which suppress borders, came out entirely azure with no ground under
    # the units). Jack feedback (b01/b02 rejected: "sfondo tutto azzurro").
    _show_bounds = basemap.get("show_political_boundaries", True)
    for geom in ne.by_iso3.values():
        for path in _geometry_to_paths(geom):
            patch = PathPatch(
                path,
                facecolor=theme.color("state_default"),
                edgecolor=theme.color("border_default") if _show_bounds else "none",
                linewidth=0.5 if _show_bounds else 0.0,
                transform=ccrs.PlateCarree(),
                zorder=1,
            )
            ax.add_patch(patch)

    result = RenderResult(figure=fig)

    # Surface projection approximations/fallbacks instead of only logging them, so
    # the map never silently claims a projection it isn't rendered in (gap #5).
    _proj_note = projection_fallback_note(proj_spec.get("type"))
    if _proj_note:
        logger.warning(_proj_note)
        result.warnings.append(_proj_note)

    # Enunciation axes (v0.6): resolve class defaults + document overrides, expose
    # them, and surface coherence warnings — the renderer reading the axes.
    from gesta_renderer._enunciation import enunciation_warnings, resolve_enunciation_axes
    result.enunciation = resolve_enunciation_axes(class_doc, map_doc)
    for _w in enunciation_warnings(result.enunciation):
        logger.warning(_w)
        result.warnings.append(_w)

    has_auto_disambig_legend = any(
        isinstance(layer, dict)
        and layer.get("type") == "cartouche"
        and layer.get("subtype") == "legend"
        and layer.get("auto_generated") is True
        for layer in layers
    )
    if disambiguation_report and territories_data:
        _render_disambiguation_overlays(
            ax,
            disambiguation_report,
            territories_data,
            theme,
            suppress_inline_label=has_auto_disambig_legend,
        )

    ref_targets = _collect_ref_targets(layers)

    def _should_render(layer_dict: dict) -> bool:
        explicit = layer_dict.get("visible")
        if explicit is False:
            return False
        if explicit is True:
            return True
        return layer_dict.get("id") not in ref_targets

    for layer in layers:
        layer_id = layer.get("id", "<unnamed>")
        layer_type = layer.get("type")
        subtype = layer.get("subtype", "")

        _gid_before = {id(a) for a in _taggable_artists(fig, ax)}

        try:
            if layer_type == "zone":
                if not _should_render(layer):
                    result.layers_skipped.append((layer_id, "zone", "intermediate (ref-targeted)"))
                    continue
                zone_warnings = _render_zone(ax, layer, theme, resolver, projection, layer_resolver=layer_resolver, base_dir=base_dir, focus_clip_geom=focus_clip_geom, session_store=session_store)
                result.layers_rendered += 1
                if layer.get("source"):
                    result.node_sources.append((layer_id, layer["source"]))
                result.provenance.extend(_collect_layer_provenance(layer, resolver))
                for w in (zone_warnings or []):
                    result.warnings.append(f"Layer {layer_id} (render parziale): {w}")
            elif layer_type == "control":
                from gesta_renderer.control import render_control
                ctrl_warnings = render_control(ax, layer, theme, resolver, base_dir=base_dir)
                result.layers_rendered += 1
                for w in (ctrl_warnings or []):
                    result.warnings.append(f"Layer {layer_id} (control): {w}")
            elif layer_type == "admin-choropleth":
                from gesta_renderer.control import render_admin_choropleth
                ac_warnings = render_admin_choropleth(ax, layer, theme, resolver, base_dir=base_dir)
                result.layers_rendered += 1
                for w in (ac_warnings or []):
                    result.warnings.append(f"Layer {layer_id} (admin-choropleth): {w}")
            elif layer_type == "label":
                _render_label(ax, layer, theme, resolver, projection, bbox=bbox)
                result.layers_rendered += 1
            elif layer_type == "marker":
                rendered = _render_marker(ax, layer, theme, resolver)
                if rendered:
                    result.layers_rendered += 1
                    if layer.get("source"):
                        result.node_sources.append((layer_id, layer["source"]))
                    result.provenance.extend(_collect_layer_provenance(layer, resolver))
                else:
                    result.layers_skipped.append((layer_id, "marker", "position non risolvibile in V0.2.2"))
            elif layer_type == "data-layer":
                n_feat, feat_skipped, feat_prov = _render_data_layer(
                    fig, ax, layer, theme, resolver, projection, layer_resolver
                )
                if n_feat > 0:
                    result.layers_rendered += 1
                else:
                    result.layers_skipped.append((layer_id, "data-layer", "nessuna feature risolvibile"))
                for s in feat_skipped:
                    result.warnings.append(f"data-layer {layer_id}: feature saltata — {s}")
                result.provenance.extend(feat_prov)
            elif layer_type == "line":
                if not _should_render(layer):
                    result.layers_skipped.append((layer_id, "line", "intermediate (ref-targeted)"))
                    continue
                rendered = _render_line(ax, layer, theme, resolver)
                if rendered:
                    result.layers_rendered += 1
                    if layer.get("source"):
                        result.node_sources.append((layer_id, layer["source"]))
                    result.provenance.extend(_collect_layer_provenance(layer, resolver))
                else:
                    result.layers_skipped.append((layer_id, "line", "geometry non risolvibile in V0.2.3"))
            elif layer_type == "cartouche" and subtype == "title":
                _render_title(fig, ax, layer, theme, map_doc)
                result.layers_rendered += 1
            elif layer_type == "cartouche" and subtype == "legend":
                _render_cartouche_legend(
                    fig, ax, layer, theme, disambiguation_report, territories_data,
                    language=doc_language,
                    map_doc=map_doc,
                    ref_targets=ref_targets,
                )
                result.layers_rendered += 1
            elif layer_type == "cartouche" and subtype == "source-credit":
                _render_cartouche_source_credit(
                    fig, layer, theme, map_doc,
                    disambiguation_report, territories_data,
                    language=doc_language,
                )
                result.layers_rendered += 1
            elif layer_type == "cartouche" and subtype == "disclaimer":
                _render_cartouche_disclaimer(fig, layer, theme, language=doc_language)
                result.layers_rendered += 1
            elif layer_type == "annotation":
                rendered = _render_annotation(
                    ax, layer, theme, resolver, projection,
                    bbox=bbox, layer_resolver=layer_resolver,
                )
                if rendered:
                    result.layers_rendered += 1
                    if layer.get("source"):
                        result.node_sources.append((layer_id, layer["source"]))
                else:
                    result.layers_skipped.append((layer_id, "annotation", "anchor non risolvibile"))
            elif layer_type == "icon":
                assets_dir = Path(base_dir) if base_dir else None
                rendered = _render_icon(ax, layer, theme, assets_dir)
                if rendered:
                    result.layers_rendered += 1
                else:
                    result.layers_skipped.append((layer_id, "icon", "asset non trovato o non caricabile"))
            elif layer_type == "raster":
                assets_dir = Path(base_dir) if base_dir else None
                rendered = _render_raster(ax, layer, assets_dir)
                if rendered:
                    result.layers_rendered += 1
                else:
                    result.layers_skipped.append((layer_id, "raster", "asset non trovato o extent non valido"))
            elif layer_type == "inset":
                if _render_depth >= 1:
                    # Nested insets (an inset inside an inset) are not supported —
                    # avoid unbounded recursion. Warn, don't crash.
                    result.warnings.append(
                        f"Layer {layer_id} (inset): inset annidato non supportato — omesso."
                    )
                    result.layers_skipped.append((layer_id, "inset", "inset annidato non supportato"))
                else:
                    try:
                        inset_warnings = _render_inset_panel(
                            fig, layer, map_doc, class_doc, theme, ne,
                            base_dir=base_dir, depth=_render_depth,
                        )
                        result.layers_rendered += 1
                        for w in inset_warnings:
                            result.warnings.append(f"Inset {layer_id}: {w}")
                    except Exception as e:  # noqa: BLE001 — inset is additive, never fatal
                        logger.exception("Errore rendering inset %s", layer_id)
                        result.warnings.append(f"Layer {layer_id} (inset): errore — {e}")
                        result.layers_skipped.append((layer_id, "inset", str(e)))
            else:
                # Capability declared in the schema but not yet rendered (network,
                # cartouche scale-and-north, …). Skipping it SILENTLY is a
                # trust bug: e.g. a two-panel "X vs Y" map whose `inset` (the second
                # panel) vanishes still shows a "vs" title. Surface a loud warning so
                # the caller (Studio/CLI) can tell the user the layer was dropped.
                detail = f"{layer_type or '?'}"
                if subtype:
                    detail += f"/{subtype}"
                msg = (
                    f"Layer {layer_id} ({detail}): tipo non ancora reso dal renderer — "
                    f"omesso. La mappa potrebbe non riflettere l'intento completo."
                )
                result.warnings.append(msg)
                result.layers_skipped.append((layer_id, layer_type or "?", "tipo non implementato — omesso (vedi warning)"))
        except EntityNotFoundError as e:
            logger.warning("Layer %s skipped (entity not found): %s", layer_id, e)
            result.warnings.append(f"{layer_id} ({layer_type}): {e}")
            result.layers_skipped.append((layer_id, layer_type or "?", str(e)))
        except EntityResolutionError as e:
            logger.warning("Layer %s skipped (resolution error): %s", layer_id, e)
            result.warnings.append(f"{layer_id} ({layer_type}): {e}")
            result.layers_skipped.append((layer_id, layer_type or "?", str(e)))
        except Exception as e:  # noqa: BLE001
            logger.exception("Errore rendering layer %s", layer_id)
            result.warnings.append(f"Layer {layer_id}: errore inatteso: {e}")
            result.layers_skipped.append((layer_id, layer_type or "?", str(e)))

        if layer_id and layer_id != "<unnamed>":
            for _a in _taggable_artists(fig, ax):
                if id(_a) not in _gid_before and _a.get_gid() is None:
                    _a.set_gid(str(layer_id))

    # v0.6 — hand-drawn line treatment when the theme (derived from the enunciation
    # axis) calls for it. Matplotlib's native sketch path-effect, applied only to
    # thematic artists (zorder > 1) so the basemap stays clean. Deterministic for a
    # given matplotlib version → preserves "same DSL → same map".
    if theme.hand_drawn:
        # Thematic artists carry a layer-id gid (set in the layer loop); the basemap
        # does not — so the hand-drawn line applies to zones/lines/arrows, not the
        # clean basemap.
        for _art in list(ax.patches) + list(ax.lines):
            if _art.get_gid() is not None and not getattr(_art, "_gesta_no_sketch", False):
                try:
                    _art.set_sketch_params(scale=4.0, length=45, randomness=2.5)
                except Exception:  # noqa: BLE001 — sketch is cosmetic, never fatal
                    pass

    from gesta_renderer._render_label import budget_for_density
    _density_warning = label_density_warning(ax, budget=budget_for_density(theme.density))
    if _density_warning:
        logger.warning(_density_warning)
        result.warnings.append(_density_warning)

    _apply_imhof_placement(ax)
    _apply_country_label_placement(ax)
    _apply_label_collision_avoidance(ax, result.warnings)

    # Let map labels extend into the figure margin instead of being hard-clipped at the
    # axes edge. A toponym/marker label whose anchor sits near the viewport border (e.g.
    # a chokepoint at the bottom edge) was sliced off mid-word (Jack feedback: "Bab
    # el-Mandeb tagliato"). The figure/legend text uses fig.text and is unaffected.
    for _t in ax.texts:
        _t.set_clip_on(False)

    # Provenance enforcement (V3): collect attributions from every substrate whose
    # data ended up in the map, and — in commercial render-mode — warn loudly if
    # any of it is licensed NonCommercial. See docs/historical-geometry-architecture.md.
    _collect_provenance(
        resolver, result, commercial=commercial, target_year=_doc_target_year(map_doc)
    )

    return result


# Inset rectangle (figure-fraction) per `position` enum, before aspect correction.
_INSET_ANCHORS = {
    "top-left":     (0.02, "top",    "left"),
    "top-right":    (0.98, "top",    "right"),
    "bottom-left":  (0.02, "bottom", "left"),
    "bottom-right": (0.98, "bottom", "right"),
}


def _render_inset_panel(
    parent_fig,
    layer: dict[str, Any],
    map_doc: dict[str, Any],
    class_doc: dict[str, Any],
    theme: Theme,
    ne: NaturalEarthLoader,
    *,
    base_dir: str | None,
    depth: int,
) -> list[str]:
    """Render an `inset` layer as a real nested panel (the before/after second map).

    The inset carries a full `inset_map_region` (own basemap + layers). We render it
    by recursively calling `render_document` on a sub-document — reusing the ENTIRE
    pipeline — then compositing the result as a raster panel onto the parent figure.
    Rasterizing (vs. transplanting axes) keeps this fully decoupled from the monolith
    and deterministic; at the parent's DPI the panel is crisp for PNG export.
    """
    inset_region = layer["inset_map_region"]
    sub_doc = {**map_doc, "map_region": inset_region}

    sub_result = render_document(
        sub_doc, class_doc, theme,
        natural_earth=ne, base_dir=base_dir,
        _render_depth=depth + 1,
    )
    sub_fig = sub_result.figure
    sub_fig.canvas.draw()
    buf = np.asarray(sub_fig.canvas.buffer_rgba())
    sub_h, sub_w = buf.shape[0], buf.shape[1]
    aspect = sub_h / sub_w if sub_w else 0.5625

    # Panel size as a fraction of the parent figure width.
    size = float(layer.get("size_percent", 33)) / 100.0
    w = size
    h = size * aspect
    pad = 0.02

    position = layer.get("position", "bottom-right")
    if position == "custom" and isinstance(layer.get("custom_position"), dict):
        cx = float(layer["custom_position"]["x_percent"]) / 100.0
        cy = float(layer["custom_position"]["y_percent"]) / 100.0
        left = min(max(cx, 0.0), 1.0 - w)
        bottom = min(max(1.0 - cy - h, 0.0), 1.0 - h)
    else:
        _x, vy, hx = _INSET_ANCHORS.get(position, _INSET_ANCHORS["bottom-right"])
        left = pad if hx == "left" else (1.0 - w - pad)
        bottom = (1.0 - h - pad) if vy == "top" else pad

    inset_ax = parent_fig.add_axes([left, bottom, w, h], zorder=20)
    inset_ax.imshow(buf, aspect="auto", interpolation="antialiased")
    inset_ax.set_xticks([])
    inset_ax.set_yticks([])
    for spine in inset_ax.spines.values():
        spine.set_edgecolor(theme.color("border_default"))
        spine.set_linewidth(1.0)

    title = layer.get("title")
    if title:
        inset_ax.set_title(
            title,
            fontsize=theme.typography.get("sizes", {}).get("tertiary", 12) if hasattr(theme, "typography") else 11,
            color=theme.color("text_default") if "text_default" in theme.palette else "#222222",
            pad=3,
        )

    return list(sub_result.warnings or [])


def save_render(result: RenderResult, output_path: str | Path, dpi: int = 200) -> Path:
    """Salva il risultato del rendering su file. Formato dedotto dall'estensione.

    Supporta: .svg, .png, .pdf, .jpg.
    """
    p = Path(output_path)
    suffix = p.suffix.lower()
    if suffix not in (".svg", ".png", ".pdf", ".jpg", ".jpeg"):
        raise ValueError(
            f"Estensione output non supportata: {suffix}. Usa .svg, .png, .pdf, .jpg."
        )

    metadata = (
        {"Date": None, "Creator": "gesta-renderer"}
        if suffix in (".svg", ".pdf")
        else None
    )
    result.figure.savefig(
        str(p),
        dpi=dpi if suffix in (".png", ".jpg", ".jpeg") else None,
        bbox_inches="tight",
        facecolor=result.figure.get_facecolor(),
        metadata=metadata,
    )
    # No plt.close needed: the OO Figure is not in pyplot's global registry, so it
    # cannot leak across renders — it is reclaimed by GC when `result` is dropped.
    return p

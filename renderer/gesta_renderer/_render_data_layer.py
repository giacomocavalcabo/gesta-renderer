"""Data-layer (choropleth / graduated-symbol) rendering."""
from __future__ import annotations

import logging
from typing import Any, TYPE_CHECKING

from gesta_renderer._render_types import FeatureProvenance
from gesta_renderer._render_utils import (
    _QUALITATIVE_PALETTE,
    _SIMPLIFY_AUTO_THRESHOLD,
    _graduated_area,
    _graduated_stroke,
    _sequential_color,
    _simplify_zone_geometries,
    _warm_sequential_color,
)
from gesta_renderer._render_projection import _taggable_artists
from gesta_renderer._render_zone import _render_zone
from gesta_renderer._render_marker import _render_marker
from gesta_renderer._render_line import _render_line
from gesta_renderer._render_cartouche import _render_choropleth_colorbar

if TYPE_CHECKING:
    from gesta_renderer.entity_resolver import EntityResolver
    from gesta_renderer.theme_resolver import Theme

logger = logging.getLogger(__name__)


def _render_data_layer(
    fig,
    ax,
    layer: dict[str, Any],
    theme: "Theme",
    resolver: "EntityResolver",
    projection=None,
    layer_resolver=None,
) -> tuple[int, list[str], list[FeatureProvenance]]:
    """Espande un `data-layer` (tabella + encoding) in N feature."""
    from gesta_renderer.entity_resolver import EntityNotFoundError, EntityResolutionError
    from shapely.geometry.base import BaseGeometry

    mark = layer.get("mark", "marker")
    layer_id = layer.get("id", "data")
    rows = (layer.get("data") or {}).get("values") or []
    enc = layer.get("encoding") or {}
    pos_field = (enc.get("position") or {}).get("field")
    label_field = (enc.get("label") or {}).get("field")
    color_field = (enc.get("color") or {}).get("field")
    size_field = (enc.get("size") or {}).get("field")
    from_field = (enc.get("from") or {}).get("field")
    to_field = (enc.get("to") or {}).get("field")
    id_key = layer.get("id_key")
    subtype = layer.get("subtype") or "city-other"

    rendered = 0
    skipped: list[str] = []
    prov_records: list[FeatureProvenance] = []

    color_map: dict = {}
    color_is_quant = False
    color_vmin = color_vmax = None

    def _is_num(v):
        return isinstance(v, (int, float)) and not isinstance(v, bool)

    if color_field:
        cvals = [r.get(color_field) for r in rows
                 if isinstance(r, dict) and r.get(color_field) is not None]
        if cvals and all(_is_num(v) for v in cvals):
            color_is_quant = True
            color_vmin, color_vmax = float(min(cvals)), float(max(cvals))
        else:
            cats: list = []
            for v in cvals:
                if v not in cats:
                    cats.append(v)
            color_map = {c: _QUALITATIVE_PALETTE[i % len(_QUALITATIVE_PALETTE)]
                         for i, c in enumerate(cats)}
            if len(cats) > len(_QUALITATIVE_PALETTE):
                skipped.append(
                    f"§B.12: {len(cats)} categorie colore > {len(_QUALITATIVE_PALETTE)} "
                    f"tinte distinguibili — il colore perde selettività; accorpa o usa subtype."
                )

    # Choropleth ramp hue. Default = theme/class primary, but the author may pick a
    # ramp base per map via `encoding.color.base` (a hex, or a theme-color token) so a
    # warm subject reads warm (coffee → brown, debt → red, forest cover → green)
    # instead of inheriting the analytic class's cold default. `range` (light→dark
    # list) is also accepted; its last entry is taken as the base hue.
    _color_enc = enc.get("color") or {}
    _ramp_base = _color_enc.get("base") or _color_enc.get("range")
    if isinstance(_ramp_base, (list, tuple)):
        _ramp_base = _ramp_base[-1] if _ramp_base else None
    if isinstance(_ramp_base, str) and not _ramp_base.startswith("#"):
        try:
            _ramp_base = theme.color(_ramp_base)
        except Exception:  # noqa: BLE001 — unknown token → fall back to default
            _ramp_base = None
    # No explicit base → warm editorial ramp (crema→ocra→ruggine), the default since
    # 2026-06-17. `color_base is None` is the sentinel for "use the warm ramp" (also
    # understood by `_render_choropleth_colorbar`).
    color_base = _ramp_base or None

    def _color_for(row) -> str | None:
        if not color_field:
            return None
        cv = row.get(color_field)
        if cv is None:
            return None
        if color_is_quant and _is_num(cv):
            if color_base is None:
                return _warm_sequential_color(float(cv), color_vmin, color_vmax)
            return _sequential_color(float(cv), color_vmin, color_vmax, color_base)
        return color_map.get(cv)

    size_lo = size_hi = None
    if size_field:
        vals = [float(r[size_field]) for r in rows
                if isinstance(r, dict) and isinstance(r.get(size_field), (int, float))]
        if vals:
            size_lo, size_hi = min(vals), max(vals)

    if mark not in ("marker", "zone", "line"):
        return 0, [f"mark {mark!r} non implementato (atteso: marker | zone | line)"], []

    presimplified: dict[str, BaseGeometry] = {}
    if mark == "zone" and pos_field:
        simplify_opt = layer.get("simplify", "auto")
        simplify_tol = float(layer.get("simplify_tolerance", 0.25))
        n_rows = sum(1 for r in rows if isinstance(r, dict) and r.get(pos_field))
        needs_simplify = (
            simplify_opt is True
            or (simplify_opt == "auto" and n_rows >= _SIMPLIFY_AUTO_THRESHOLD)
        )
        if needs_simplify:
            raw_geoms: dict[str, BaseGeometry] = {}
            raw_providers: dict[str, str] = {}
            for row in rows:
                if not isinstance(row, dict):
                    continue
                ref = row.get(pos_field)
                if ref and str(ref) not in raw_geoms:
                    try:
                        re = resolver.resolve(str(ref))
                        raw_geoms[str(ref)] = re.geometry
                        raw_providers[str(ref)] = re.provider_name
                    except (EntityNotFoundError, EntityResolutionError):
                        pass
            all_builtin = bool(raw_providers) and all(
                p == "built-in" for p in raw_providers.values()
            )
            should_simplify = needs_simplify and not (simplify_opt != True and all_builtin)
            if should_simplify and raw_geoms:
                presimplified = _simplify_zone_geometries(raw_geoms, tolerance=simplify_tol)
                logger.debug(
                    "data-layer %s: simplify=%.2f, %d geometrie semplificate.",
                    layer_id, simplify_tol, len(presimplified),
                )

    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        key_val = row.get(id_key, i) if id_key else i
        feat_id = f"{layer_id}:{key_val}"
        color = _color_for(row)

        prov_refs: list[str] = []

        before = {id(a) for a in _taggable_artists(fig, ax)}
        try:
            if mark == "marker":
                pos_ref = row.get(pos_field) if pos_field else None
                if pos_ref:
                    prov_refs.append(str(pos_ref))
                synthetic = {
                    "id": feat_id,
                    "type": "marker",
                    "subtype": subtype,
                    "position": {"entity_ref": pos_ref} if pos_ref else None,
                }
                if label_field and row.get(label_field) is not None:
                    synthetic["label"] = str(row.get(label_field))
                style: dict = {}
                if color:
                    style["color"] = color
                if size_field and size_lo is not None and isinstance(row.get(size_field), (int, float)):
                    style["size"] = _graduated_area(float(row[size_field]), size_lo, size_hi)
                if style:
                    synthetic["style"] = style
                ok = _render_marker(ax, synthetic, theme, resolver)
            elif mark == "zone":
                pos_ref = row.get(pos_field) if pos_field else None
                if pos_ref:
                    prov_refs.append(str(pos_ref))
                zsub = subtype if subtype != "city-other" else "choropleth-quantitative"
                synthetic = {
                    "id": feat_id,
                    "type": "zone",
                    "subtype": zsub,
                    "members": [{"entity_ref": pos_ref}],
                    "style": {"fill": color or "state_default", "fill_opacity": 0.85},
                }
                pre = presimplified.get(str(pos_ref)) if pos_ref and presimplified else None
                _render_zone(ax, synthetic, theme, resolver, projection,
                             layer_resolver=layer_resolver, preresolved_geom=pre)
                ok = True
            else:  # mark == "line"
                from_ref = row.get(from_field) if from_field else None
                to_ref = row.get(to_field) if to_field else None
                if not from_ref or not to_ref:
                    skipped.append(
                        f"{feat_id}: mark:line richiede encoding.from e encoding.to "
                        f"(from={from_ref!r}, to={to_ref!r})"
                    )
                    continue
                prov_refs.extend([str(from_ref), str(to_ref)])
                lsub = subtype if subtype != "city-other" else "movement-arrow"
                line_style: dict = {}
                if color:
                    line_style["stroke_color"] = color
                if size_field and size_lo is not None and _is_num(row.get(size_field)):
                    line_style["stroke_width"] = _graduated_stroke(
                        float(row[size_field]), size_lo, size_hi
                    )
                synthetic_line: dict[str, Any] = {
                    "id": feat_id,
                    "type": "line",
                    "subtype": lsub,
                    "geometry": {
                        "waypoints": [
                            {"anchor": {"entity_ref": str(from_ref)}},
                            {"anchor": {"entity_ref": str(to_ref)}},
                        ],
                        "shape": "straight",
                    },
                    "arrow": {"head": "single"},
                    "style": line_style,
                }
                if label_field and row.get(label_field) is not None:
                    synthetic_line["label"] = str(row[label_field])
                ok = _render_line(ax, synthetic_line, theme, resolver)
        except (EntityNotFoundError, EntityResolutionError) as e:
            skipped.append(f"{feat_id}: {e}")
            continue

        if ok:
            for a in _taggable_artists(fig, ax):
                if id(a) not in before and a.get_gid() is None:
                    a.set_gid(feat_id)
            rendered += 1
            for eref in prov_refs:
                try:
                    re = resolver.resolve(eref)
                    prov_records.append(FeatureProvenance(
                        feature_id=feat_id,
                        entity_ref=eref,
                        source=re.source,
                        provider=re.provider_name,
                        layer_id=layer_id,
                    ))
                except Exception:  # noqa: BLE001
                    pass
        else:
            skipped.append(f"{feat_id} (posizione non risolvibile)")

    if (
        mark == "zone"
        and color_is_quant
        and rendered > 0
        and layer.get("show_legend", True)
        and color_vmin is not None
        and color_vmax is not None
    ):
        legend_pos = layer.get("legend_position", "auto")
        _render_choropleth_colorbar(
            ax, theme,
            field_name=color_field or "value",
            vmin=color_vmin,
            vmax=color_vmax,
            base_hex=color_base,
            position=legend_pos,
        )

    return rendered, skipped, prov_records

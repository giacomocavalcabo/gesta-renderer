"""AI-output sanitizer for the Gesta engine (ADR 0014, step 0.2).

Moved verbatim from studio/backend/render.py so the sanitizer lives in the
engine, not in a surface. render_map(input_mode="ai") applies
sanitize_ai_output() to fix the drift LLMs introduce before schema validation.

Public entry: sanitize_ai_output(doc) — mutates doc in place.
(_sanitize_ai_output is kept as an internal name; studio/backend/render.py
re-exports it for backward compatibility with the existing test suite.)
"""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)


# ─── moved verbatim from studio/backend/render.py (ADR 0014 step 0.2) ────────
_TOPLEVEL_DROP = {"provenance", "view", "theme", "meta", "sources"}


def _expand_hex_color(val: str) -> str:
    """Expand 3-char hex shorthand to 6-char (e.g. '#C00' → '#CC0000')."""
    if isinstance(val, str) and len(val) == 4 and val.startswith("#"):
        r, g, b = val[1], val[2], val[3]
        return f"#{r}{r}{g}{g}{b}{b}"
    return val


def _normalize_colors_in_style(style: dict) -> None:
    """Expand any 3-char hex colors in a style dict to 6-char."""
    if not isinstance(style, dict):
        return
    color_keys = {"fill", "stroke", "stroke_color", "outline_color", "fill_color", "accent_color", "background_color"}
    for k in list(style.keys()):
        if k in color_keys and isinstance(style[k], str):
            style[k] = _expand_hex_color(style[k])


def _parse_coord_anchor(s: str) -> list[float] | None:
    """Parse an improvised coordinate-literal anchor string to [lon, lat].

    Handles AI drift like "coordinates:[12.60, 35.50]", "[12.6, 35.5]",
    "12.60, 35.50". Returns [lon, lat] floats if exactly two plausible numbers
    are found, else None (caller drops the layer).
    """
    nums = re.findall(r"-?\d+(?:\.\d+)?", s)
    if len(nums) != 2:
        return None
    try:
        lon, lat = float(nums[0]), float(nums[1])
    except ValueError:
        return None
    if not (-180.0 <= lon <= 180.0 and -180.0 <= lat <= 180.0):
        return None
    return [lon, lat]


# Technical DSL/pipeline tokens that leak into human-visible subtitle/notes when
# the model narrates its own composition graph instead of describing the map
# (e.g. "line to buffer-along-line to intersect", "DAG: union -> intersect").
# Lowercased word fragments; hyphenated compounds are split before matching.
_DEBUG_OP_TOKENS = {
    "union", "difference", "intersect", "intersection", "buffer", "along",
    "convex", "concave", "hull", "dissolve", "clip", "simplify", "smooth",
    "geometry", "composition", "operand", "operands", "pipeline",
    "ref", "entity", "polygon", "linestring", "multipolygon", "line", "lines",
}
# Real spatial operations — at least one must be present (a string of only
# generic words like "geometry line" isn't necessarily a pipeline dump).
_DEBUG_REAL_OPS = {
    "union", "difference", "intersect", "intersection", "buffer",
    "convex", "concave", "hull", "dissolve", "clip",
}
# Connectors ignored when judging whether a string is *entirely* technical
# (EN + IT — the prompt produces both languages).
_DEBUG_STOPWORDS = {
    "to", "and", "the", "of", "then", "with", "via", "into", "from",
    "di", "da", "con", "poi", "che", "del", "della", "delle", "dei", "dal",
    "lato", "destro", "sinistro",
}
_DEBUG_DAG_RE = re.compile(r"\bdag\b\s*:", re.IGNORECASE)
_DEBUG_WORD_RE = re.compile(r"[a-zàèéìòùáíóú]{3,}")


def _is_debug_pipeline_text(s: Any) -> bool:
    """True if `s` reads as a renderer-pipeline description, not human prose.

    Conservative by design (the field is human-visible): triggers only on the
    `DAG:` graph marker, or when *every* content word is a known DSL/operation
    token AND at least one real spatial operation is present. Geographic or
    narrative words (toponyms, "sphere", "front", a country code) make the
    string survive — we strip pipeline dumps, never legitimate captions.
    """
    if not isinstance(s, str):
        return False
    t = s.strip()
    if not t:
        return False
    if _DEBUG_DAG_RE.search(t):
        return True
    words = _DEBUG_WORD_RE.findall(t.lower())
    content = [w for w in words if w not in _DEBUG_STOPWORDS]
    if len(content) < 2:
        return False
    return (
        all(w in _DEBUG_OP_TOKENS for w in content)
        and any(w in _DEBUG_REAL_OPS for w in content)
    )


def _sanitize_ai_output(doc: dict) -> None:
    """Mutate doc to fix common AI drift before schema validation.

    Handles:
    - provenance / view / theme top-level invented fields → drop
    - metadata.sources → drop
    - projection.centered_on: null → derive from bbox or use regional default
    - projection.parameters: null → drop (optional field)
    - basemap.extent.viewport_template: unknown value → drop (fallback to bbox)
    """
    # Drop illegal top-level fields
    for k in list(doc.keys()):
        if k in _TOPLEVEL_DROP:
            logger.info("Sanitize: dropping top-level field %r", k)
            del doc[k]

    # Drop metadata.sources
    meta = doc.get("metadata")
    if isinstance(meta, dict) and "sources" in meta:
        logger.info("Sanitize: dropping metadata.sources")
        del meta["sources"]

    # composition.operands: validate each operand has entity_ref, ref, or coordinates.
    # LLMs sometimes produce {bbox: [...]} or other shapes as operands, which fail
    # schema (OperandRef.oneOf). `coordinates` IS valid (v1.10 — point operand for
    # buffer / hull). Fix: drop invalid operands; if all are invalid, remove the layer.
    map_region = doc.get("map_region") or {}
    layers = map_region.get("layers") or []
    layers_to_remove: list[int] = []
    for idx, layer in enumerate(layers):
        if not isinstance(layer, dict):
            continue
        comp = layer.get("composition")
        if not isinstance(comp, dict):
            continue
        operands = comp.get("operands")
        if not isinstance(operands, list):
            continue
        valid_operands = [
            op for op in operands
            if isinstance(op, dict)
            and ("entity_ref" in op or "ref" in op or "coordinates" in op)
        ]
        invalid_count = len(operands) - len(valid_operands)
        if invalid_count > 0 and not valid_operands:
            # All operands are invalid → remove the layer entirely (ADR 0011 pattern)
            logger.info(
                "Sanitize layer %r: all %d operand(s) invalid (got %s) → removing layer",
                layer.get("id"), len(operands),
                [list(op.keys()) for op in operands],
            )
            layers_to_remove.append(idx)
        elif invalid_count > 0:
            logger.info(
                "Sanitize layer %r: dropped %d invalid composition operand(s)",
                layer.get("id"), invalid_count,
            )
            comp["operands"] = valid_operands

        # union/convex-hull with single operand → convert to members (schema needs minItems:2)
        if len(valid_operands) == 1 and comp.get("operation") in ("union", "convex-hull", "concave-hull"):
            entity_operand = valid_operands[0]
            if "entity_ref" in entity_operand:
                logger.info(
                    "Sanitize layer %r: %s with 1 operand → converting to members",
                    layer.get("id"), comp.get("operation"),
                )
                del layer["composition"]
                layer["members"] = [{"entity_ref": entity_operand["entity_ref"]}]

    for idx in reversed(layers_to_remove):
        del layers[idx]

    # zone with an out-of-schema free `geometry` field (e.g. {points: [[lon,lat],...]}).
    # ZoneLayer has NO `geometry`: a zone declares exactly one of members /
    # composition / geometry_source. LLMs sometimes draw a free polygon for a
    # schematic influence blob (and inline points have no valid home in the schema).
    # Strip the invalid `geometry`; if the zone then has no valid declaration, drop
    # the layer (ADR 0011 graceful degradation) so one bad layer never hard-fails
    # the whole render — the user gets a (partial) map plus a warning, not an error.
    zones_to_remove: list[int] = []
    for idx, layer in enumerate(layers):
        if not isinstance(layer, dict) or layer.get("type") != "zone":
            continue
        if "geometry" not in layer:
            continue
        geom = layer.get("geometry")
        geom_desc = list(geom.keys()) if isinstance(geom, dict) else type(geom).__name__
        logger.info(
            "Sanitize zone %r: dropping out-of-schema 'geometry' field (%s)",
            layer.get("id"), geom_desc,
        )
        del layer["geometry"]
        if not any(k in layer for k in ("members", "composition", "geometry_source")):
            logger.info(
                "Sanitize zone %r: no members/composition/geometry_source after "
                "geometry drop → removing layer",
                layer.get("id"),
            )
            zones_to_remove.append(idx)
    for idx in reversed(zones_to_remove):
        del layers[idx]

    # Fix projection issues
    basemap = (doc.get("map_region") or {}).get("basemap") or {}
    projection = basemap.get("projection") or {}
    extent = basemap.get("extent") or {}

    # basemap.substrate gets show_*/relief toggles that belong at basemap level.
    # Substrate (additionalProperties:false) only holds base/sources; models (seen
    # with Claude) tuck show_political_boundaries/show_terrain/show_water_bodies/
    # show_toponyms_base/relief inside it → hard validation failure. Relocate them
    # up to basemap (where the schema defines them); don't clobber an existing value.
    _substrate = basemap.get("substrate")
    if isinstance(_substrate, dict):
        for _k in ("show_political_boundaries", "show_toponyms_base", "show_terrain",
                   "show_water_bodies", "relief"):
            if _k in _substrate:
                _v = _substrate.pop(_k)
                basemap.setdefault(_k, _v)
                logger.info("Sanitize: moved basemap.substrate.%s → basemap.%s", _k, _k)

    # extent: {} or extent: null or extent without bbox/viewport_template → add default
    if "extent" in basemap:
        extent_obj = basemap.get("extent")
        if extent_obj is None:
            # extent: null → replace with default bbox
            logger.info("Sanitize: extent null → adding default bbox=world")
            basemap["extent"] = {"bbox": [-180.0, -60.0, 180.0, 85.0]}
            extent_obj = basemap["extent"]
        if isinstance(extent_obj, dict):
            has_bbox = "bbox" in extent_obj and extent_obj["bbox"] is not None
            has_template = "viewport_template" in extent_obj and extent_obj["viewport_template"] is not None
            if not has_bbox and not has_template:
                logger.info("Sanitize: extent {} empty → adding default bbox=world")
                extent_obj["bbox"] = [-180.0, -60.0, 180.0, 85.0]
    elif basemap:
        # Missing extent entirely
        logger.info("Sanitize: missing extent → adding default")
        basemap["extent"] = {"bbox": [-180.0, -60.0, 180.0, 85.0]}

    # bbox: null / partial null → drop FIRST so _derive_center sees clean extent
    if "bbox" in extent:
        bbox = extent["bbox"]
        bbox_invalid = (
            bbox is None
            or (isinstance(bbox, list) and (
                len(bbox) != 4
                or any(v is None for v in bbox)
                or not all(isinstance(v, (int, float)) for v in bbox)
            ))
        )
        if bbox_invalid:
            logger.info("Sanitize: dropping invalid bbox %r", bbox)
            del extent["bbox"]
            if "viewport_template" not in extent:
                # Use a Europe bbox directly (renderer V0.2 doesn't handle all templates)
                logger.info("Sanitize: no valid extent after bbox drop → defaulting to bbox=Europe")
                extent["bbox"] = [5.0, 35.0, 40.0, 72.0]

    # centered_on: null → derive center from bbox or use regional default
    if "projection" in basemap and "centered_on" in projection:
        co = projection["centered_on"]
        if co is None or (isinstance(co, list) and len(co) == 2 and co[0] is None):
            center = _derive_center(extent)
            logger.info("Sanitize: fixing centered_on null → %s", center)
            projection["centered_on"] = center

    # parameters: null → remove (it's optional)
    if "parameters" in projection and projection["parameters"] is None:
        logger.info("Sanitize: dropping projection.parameters null")
        del projection["parameters"]

    # LCC/Albers near equator → switch to mercator (proj4 crashes when |sp1+sp2|≈0)
    _LCC_TYPES = {"lambert-conformal-conic", "lcc", "albers-equal-area", "albers"}
    if isinstance(projection.get("type"), str) and projection["type"].lower() in _LCC_TYPES:
        co = projection.get("centered_on")
        lat0 = co[1] if isinstance(co, list) and len(co) == 2 else 0
        if abs(float(lat0)) < 20:
            logger.info(
                "Sanitize: switching projection %r → mercator (centered_on lat=%.1f too equatorial for LCC)",
                projection["type"], lat0,
            )
            projection["type"] = "mercator"

    # temporal_reference: normalize partial dates (year-only '2024' → '2024-01-01')
    meta = doc.get("metadata")
    if isinstance(meta, dict):
        tr = meta.get("temporal_reference")
        if isinstance(tr, dict) and tr.get("type") == "instant":
            v = tr.get("value")
            if isinstance(v, (int, str)):
                v_str = str(v).strip()
                # Year only: '2024' → '2024-01-01'
                if v_str.isdigit() and len(v_str) == 4:
                    tr["value"] = f"{v_str}-01-01"
                    logger.info("Sanitize: temporal_reference.value %r → %r", v, tr["value"])
                # Year-month: '2024-01' → '2024-01-01'
                elif len(v_str) == 7 and v_str[4] == "-":
                    tr["value"] = f"{v_str}-01"
                    logger.info("Sanitize: temporal_reference.value %r → %r", v, tr["value"])

    # zone layers: add default subtype if missing (subtype is required)
    # Common case: buffer-along-line composition zones omit subtype
    layers = (doc.get("map_region") or {}).get("layers") or []
    for layer in layers:
        if not isinstance(layer, dict) or layer.get("type") != "zone":
            continue
        if "subtype" not in layer:
            comp = layer.get("composition", {})
            op = comp.get("operation") if isinstance(comp, dict) else None
            default_subtype = (
                "control-contested" if op == "buffer-along-line"
                else "influence-sphere"
            )
            layer["subtype"] = default_subtype
            logger.info(
                "Sanitize zone %r: added default subtype=%r",
                layer.get("id"), default_subtype,
            )

    # all layers: drop temporal_reference (not in any layer schema; it lives at doc metadata level)
    layers = (doc.get("map_region") or {}).get("layers") or []
    for layer in layers:
        if not isinstance(layer, dict):
            continue
        if "temporal_reference" in layer:
            logger.info("Sanitize layer %r: dropping temporal_reference (not in layer schema)", layer.get("id"))
            del layer["temporal_reference"]

    # marker layers: drop fields not in MarkerLayer schema (additionalProperties: false)
    # `visible` is valid for Zone/Line (Linea 3) but NOT for Marker
    _MARKER_INVALID_FIELDS = {"visible", "arrow", "geometry", "composition"}
    layers = (doc.get("map_region") or {}).get("layers") or []
    for layer in layers:
        if not isinstance(layer, dict) or layer.get("type") != "marker":
            continue
        for bad_field in _MARKER_INVALID_FIELDS:
            if bad_field in layer:
                logger.info(
                    "Sanitize marker %r: dropping invalid field %r = %r",
                    layer.get("id"), bad_field, layer[bad_field],
                )
                del layer[bad_field]

    # label_placement is valid ONLY on MarkerLayer (schema). Models sometimes emit it on
    # line/zone/annotation layers (e.g. line + label_placement: auto) → validation failure
    # on the layer's oneOf. Drop it from any non-marker layer (also aligns with the prompt
    # rule against preventive label_placement).
    for layer in layers:
        if not isinstance(layer, dict) or layer.get("type") == "marker":
            continue
        if "label_placement" in layer:
            logger.info(
                "Sanitize layer %r (type=%s): dropping label_placement %r (marker-only field)",
                layer.get("id"), layer.get("type"), layer["label_placement"],
            )
            del layer["label_placement"]

    # typography.size "preventive override": the model sometimes hardcodes the SAME
    # typography.size on many layers (e.g. size: primary on every country label) — the
    # opposite of scale-aware typography, and an anti-pattern the prompt forbids. Heuristic:
    # if ≥2 layers carry typography.size, treat it as preventive and strip the `size` key
    # (keeping weight/case). A single deliberate override survives (user/author exception).
    _typo_layers = [
        L for L in layers
        if isinstance(L, dict)
        and isinstance(L.get("typography"), dict)
        and "size" in L["typography"]
    ]
    if len(_typo_layers) >= 2:
        for L in _typo_layers:
            logger.info(
                "Sanitize layer %r: dropping preventive typography.size %r (%d layers uniform)",
                L.get("id"), L["typography"]["size"], len(_typo_layers),
            )
            del L["typography"]["size"]
            if not L["typography"]:
                del L["typography"]

    # line geometry: normalize anchor_start/anchor_end to a valid AnchorPoint (schema v1.1).
    # AnchorPoint = EntityRef string ("entity:...") OR {coordinates: [lon, lat]} object.
    # Drift handled:
    #   - {entity_ref: "entity:..."} object → unwrap to plain string.
    #   - "coordinates:[lon,lat]" / "[lon,lat]" string (AI improvises a coord literal for an
    #     unnamed endpoint) → convert to {coordinates: [lon, lat]} object (valid since v1.1).
    #   - {coordinates: [lon, lat]} object → keep as-is (valid since v1.1).
    #   - anything else → remove layer (ADR 0011 graceful degradation).
    layers = (doc.get("map_region") or {}).get("layers") or []
    lines_to_remove: list[int] = []
    for idx, layer in enumerate(layers):
        if not isinstance(layer, dict) or layer.get("type") != "line":
            continue
        geom = layer.get("geometry")
        if not isinstance(geom, dict):
            continue
        flagged = False
        for anchor_key in ("anchor_start", "anchor_end"):
            val = geom.get(anchor_key)
            if val is None:
                continue
            if isinstance(val, str) and val.startswith("entity:"):
                # Already a valid EntityRef string — keep as-is (correct form)
                pass
            elif isinstance(val, str):
                # Non-entity string — AI improvised a coordinate literal. Parse out two
                # floats and convert to {coordinates: [lon, lat]} (valid AnchorPoint v1.1).
                coords = _parse_coord_anchor(val)
                if coords is not None:
                    geom[anchor_key] = {"coordinates": coords}
                    logger.info(
                        "Sanitize layer %r: %s %r → {coordinates: %r}",
                        layer.get("id"), anchor_key, val, coords,
                    )
                else:
                    logger.info(
                        "Sanitize layer %r: %s has unparseable string %r — removing layer",
                        layer.get("id"), anchor_key, val,
                    )
                    lines_to_remove.append(idx)
                    flagged = True
                    break
            elif isinstance(val, dict) and "entity_ref" in val:
                # Model emitted {entity_ref: "entity:..."} object — unwrap to plain string
                entity_ref = val["entity_ref"]
                if isinstance(entity_ref, str) and entity_ref.startswith("entity:"):
                    geom[anchor_key] = entity_ref
                    logger.info(
                        "Sanitize layer %r: %s {entity_ref: %r} → plain string",
                        layer.get("id"), anchor_key, entity_ref,
                    )
                else:
                    logger.info(
                        "Sanitize layer %r: %s has invalid entity_ref %r — removing layer",
                        layer.get("id"), anchor_key, entity_ref,
                    )
                    lines_to_remove.append(idx)
                    flagged = True
                    break
            elif isinstance(val, dict) and "coordinates" in val:
                # {coordinates: [lon, lat]} — valid AnchorPoint since v1.1. Keep if well-formed.
                coords = val.get("coordinates")
                if (
                    isinstance(coords, list)
                    and len(coords) == 2
                    and all(isinstance(c, (int, float)) for c in coords)
                ):
                    geom[anchor_key] = {"coordinates": [float(coords[0]), float(coords[1])]}
                else:
                    logger.info(
                        "Sanitize layer %r: %s has malformed coordinates %r — removing layer",
                        layer.get("id"), anchor_key, coords,
                    )
                    lines_to_remove.append(idx)
                    flagged = True
                    break
            else:
                logger.info(
                    "Sanitize layer %r: %s has unsupported anchor %r — removing layer",
                    layer.get("id"), anchor_key, val,
                )
                lines_to_remove.append(idx)
                flagged = True
                break
        if flagged:
            continue
    for idx in reversed(lines_to_remove):
        del layers[idx]

    # line geometry: resolve a geometry that mixes incompatible forms to ONE valid
    # LineGeometry (schema oneOf): {points} | {anchor_start, anchor_end} |
    # {anchor_start, anchor_end?, waypoints} | {waypoints}.
    # KEY: `waypoints` IS valid alongside anchor_start (and an optional anchor_end) —
    # form #3. Only `points` is anchor-incompatible (form #1 is points-only,
    # additionalProperties:false). Previously this over-dropped valid waypoints,
    # silently collapsing a multi-stop route to a straight start→end segment.
    layers = (doc.get("map_region") or {}).get("layers") or []
    for layer in layers:
        if not isinstance(layer, dict) or layer.get("type") != "line":
            continue
        geom = layer.get("geometry")
        if not isinstance(geom, dict):
            continue
        def _is_anchor(v: Any) -> bool:
            # Valid AnchorPoint after normalization: EntityRef string or {coordinates: [...]}.
            return isinstance(v, str) or (isinstance(v, dict) and "coordinates" in v)
        has_start = _is_anchor(geom.get("anchor_start"))
        has_end = _is_anchor(geom.get("anchor_end"))
        has_points = "points" in geom
        has_waypoints = "waypoints" in geom
        if has_waypoints:
            # Converge to a waypoint form (#3 with anchor_start [+anchor_end], or #4).
            # `points` can't coexist → drop it; a lone anchor_end (no anchor_start) isn't
            # part of any waypoint form → drop it. anchor_start [+anchor_end] are KEPT.
            if has_points:
                del geom["points"]
                logger.info("Sanitize layer %r: dropped points (waypoints present)", layer.get("id"))
            if has_end and not has_start:
                del geom["anchor_end"]
                logger.info("Sanitize layer %r: dropped lone anchor_end (waypoints present)", layer.get("id"))
        elif has_points and (has_start or has_end):
            # points + anchors, no waypoints. Prefer a complete anchor pair (form #2),
            # else keep the polyline (form #1) by dropping the lone anchor.
            if has_start and has_end:
                del geom["points"]
                logger.info("Sanitize layer %r: dropped points (anchor pair present)", layer.get("id"))
            elif has_start:
                del geom["anchor_start"]
                logger.info("Sanitize layer %r: dropped lone anchor_start (keeping points)", layer.get("id"))
            else:
                del geom["anchor_end"]
                logger.info("Sanitize layer %r: dropped lone anchor_end (keeping points)", layer.get("id"))

    # line geometry: fix waypoints that contain invalid forms like {coordinates: [...]}
    # Valid waypoint forms: {anchor: {entity_ref:...}} or {bearing_from_previous: N, distance_m: N}
    # Invalid: {coordinates: [...]} — not in schema
    layers = (doc.get("map_region") or {}).get("layers") or []
    waypoint_layers_to_remove: list[int] = []
    for idx, layer in enumerate(layers):
        if not isinstance(layer, dict) or layer.get("type") != "line":
            continue
        geom = layer.get("geometry")
        if not isinstance(geom, dict):
            continue
        waypoints = geom.get("waypoints")
        if not isinstance(waypoints, list):
            continue
        def _is_valid_waypoint(wp: dict) -> bool:
            if not isinstance(wp, dict):
                return False
            if "bearing_from_previous" in wp and "distance_m" in wp:
                return True
            if "anchor" in wp:
                anchor = wp["anchor"]
                if not isinstance(anchor, dict):
                    return False
                entity_ref = anchor.get("entity_ref", "")
                # ref: is for intra-doc composition, NOT for waypoint anchors
                if isinstance(entity_ref, str) and entity_ref.startswith("ref:"):
                    return False
                return bool(entity_ref)
            return False

        valid_wps = [wp for wp in waypoints if _is_valid_waypoint(wp)]
        if len(valid_wps) < len(waypoints):
            dropped = len(waypoints) - len(valid_wps)
            logger.info(
                "Sanitize layer %r: dropped %d invalid waypoint(s) with coordinates key",
                layer.get("id"), dropped,
            )
        if len(valid_wps) < 2:
            # Not enough valid waypoints for a line → remove layer
            logger.info(
                "Sanitize layer %r: < 2 valid waypoints after cleanup → removing layer",
                layer.get("id"),
            )
            waypoint_layers_to_remove.append(idx)
        else:
            geom["waypoints"] = valid_wps
    for idx in reversed(waypoint_layers_to_remove):
        del layers[idx]

    # line style.arrow: model sometimes puts arrow inside style instead of top-level.
    # LineStyle has no arrow field (additionalProperties: false) → move to layer top-level.
    layers = (doc.get("map_region") or {}).get("layers") or []
    for layer in layers:
        if not isinstance(layer, dict) or layer.get("type") != "line":
            continue
        style = layer.get("style")
        if isinstance(style, dict) and "arrow" in style:
            arrow_val = style.pop("arrow")
            if "arrow" not in layer:
                layer["arrow"] = arrow_val
                logger.info(
                    "Sanitize layer %r: moved style.arrow → top-level arrow",
                    layer.get("id"),
                )

    # line subtype: common AI inventions → nearest valid enum value
    _LINE_SUBTYPE_ALIASES: dict[str, str] = {
        "front-line": "border-de-facto",
        "contact-line": "border-de-facto",
        "ceasefire-line": "border-de-facto",
        "military-line": "border-de-facto",
        "frontline": "border-de-facto",
        "line-of-contact": "border-de-facto",
        "arrow": "movement-arrow",
        "trade-route": "route-trade",
        "naval-route": "route-naval",
        "air-route": "route-air",
        "pipeline": "route-pipeline",
        "rail": "route-rail",
    }

    layers = (doc.get("map_region") or {}).get("layers") or []
    for layer in layers:
        if not isinstance(layer, dict):
            continue
        if layer.get("type") == "line" and "subtype" in layer:
            st = layer["subtype"]
            if st in _LINE_SUBTYPE_ALIASES:
                new_st = _LINE_SUBTYPE_ALIASES[st]
                logger.info("Sanitize layer %r: line.subtype %r → %r", layer.get("id"), st, new_st)
                layer["subtype"] = new_st

    # style field aliases: rename common AI inventions to valid schema fields
    _ZONE_STYLE_ALIASES = {
        "outline_pattern": "outline",   # most common; outline enum = solid|dashed|...
        "border_color": "outline_color",
        "border_width": "outline_width",
        "opacity": "fill_opacity",
        "stroke": "outline_color",      # zone uses outline_color, not stroke
        "stroke_color": "outline_color",
        "stroke_width": "outline_width",
        "stroke_pattern": "outline",
    }
    _LINE_STYLE_ALIASES = {
        "color": "stroke_color",
        "line_color": "stroke_color",
        "width": "stroke_width",
        "dash_pattern": "stroke_pattern",
        "outline_pattern": "stroke_pattern",  # wrong field, salvage
    }
    _MARKER_STYLE_ALIASES = {
        "fill_color": "color",
        "marker_color": "color",
        "border_color": None,   # drop (no outline in marker style)
        "stroke_color": None,
        "stroke_width": None,
    }

    for layer in layers:
        if not isinstance(layer, dict):
            continue
        style = layer.get("style")
        if not isinstance(style, dict):
            continue
        layer_type = layer.get("type")

        if layer_type == "zone":
            aliases = _ZONE_STYLE_ALIASES
        elif layer_type == "line":
            aliases = _LINE_STYLE_ALIASES
        elif layer_type == "marker":
            aliases = _MARKER_STYLE_ALIASES
        else:
            continue

        for old_key, new_key in aliases.items():
            if old_key in style:
                old_val = style.pop(old_key)
                if new_key is not None and new_key not in style:
                    style[new_key] = old_val
                    logger.info(
                        "Sanitize layer %r: style.%s → style.%s = %r",
                        layer.get("id"), old_key, new_key, old_val,
                    )
                elif new_key is None:
                    logger.info(
                        "Sanitize layer %r: dropping invalid style.%s = %r",
                        layer.get("id"), old_key, old_val,
                    )

    # viewport_template: unknown string → replace with bbox fallback
    KNOWN_VIEWPORT_TEMPLATES = {
        "world", "europe", "europe-west", "middle-east", "north-africa",
        "sub-saharan-africa", "south-asia", "east-asia", "southeast-asia",
        "central-asia", "caucasus", "balkans", "nordic", "caribbean",
        "north-america", "south-america", "central-america", "arctic",
        "antarctic",
    }
    # Alias mapping: common LLM inventions → bbox fallback [minLon, minLat, maxLon, maxLat]
    VIEWPORT_ALIASES: dict[str, list[float]] = {
        "gulf": [43.0, 22.0, 60.0, 32.0],
        "persian-gulf": [43.0, 22.0, 60.0, 32.0],
        "arabian-gulf": [43.0, 22.0, 60.0, 32.0],
        "europe-eastern": [14.0, 44.0, 40.0, 60.0],
        "eastern-europe": [14.0, 44.0, 40.0, 60.0],
        "baltics": [20.0, 53.0, 29.0, 60.0],
        "black-sea": [27.0, 40.0, 42.0, 48.0],
        "mediterranean": [-6.0, 30.0, 37.0, 48.0],
        "horn-of-africa": [38.0, 2.0, 52.0, 18.0],
        "sahel": [-18.0, 10.0, 25.0, 22.0],
        "central-europe": [8.0, 46.0, 24.0, 56.0],
    }
    if "viewport_template" in extent:
        vt = extent.get("viewport_template")
        if vt is not None and vt not in KNOWN_VIEWPORT_TEMPLATES:
            alias_bbox = VIEWPORT_ALIASES.get(str(vt).lower())
            if alias_bbox:
                logger.info("Sanitize: replacing unknown viewport_template %r with bbox %s", vt, alias_bbox)
                del extent["viewport_template"]
                extent["bbox"] = alias_bbox
            elif "bbox" in extent:
                logger.info("Sanitize: dropping unknown viewport_template %r (bbox already present)", vt)
                del extent["viewport_template"]
            else:
                logger.info("Sanitize: dropping unknown viewport_template %r, no bbox fallback", vt)
                del extent["viewport_template"]
                # After dropping, extent may now be empty {} → add world bbox to prevent schema failure
                if not extent.get("bbox") and not extent.get("viewport_template"):
                    extent["bbox"] = [-180.0, -60.0, 180.0, 85.0]
                    logger.info("Sanitize: added world bbox after dropping unknown template")

    # zone.members: drop members with invalid entity_ref (e.g. 'entity:Slovenia' instead of 'entity:SVN').
    # Valid forms: entity:[A-Z]{2,3}, entity:[A-Z]{2}-[A-Z0-9]+, entity:osm:*,
    # entity:disputed-territories:*, entity:historical:* (polities scomparse — Roma, Ottomani, 1914).
    _VALID_ENTITY_REF = re.compile(
        r'^entity:([A-Z]{2,3}|[A-Z]{2}-[A-Z0-9]+|osm:[a-z0-9-]+'
        r'|disputed-territories:[a-z0-9-]+|historical:[a-z0-9/_-]+)$'
    )
    layers = (doc.get("map_region") or {}).get("layers") or []
    for layer in layers:
        if not isinstance(layer, dict) or layer.get("type") != "zone":
            continue
        members = layer.get("members")
        if not isinstance(members, list):
            continue
        valid = [m for m in members if not isinstance(m, dict) or
                 not m.get("entity_ref") or _VALID_ENTITY_REF.match(str(m["entity_ref"]))]
        if len(valid) < len(members):
            dropped = [m.get("entity_ref") for m in members if isinstance(m, dict) and
                       m.get("entity_ref") and not _VALID_ENTITY_REF.match(str(m["entity_ref"]))]
            logger.info("Sanitize zone %r: dropped invalid entity_ref(s): %s", layer.get("id"), dropped)
            layer["members"] = valid

    # Strip TeX/LaTeX math notation from labels (e.g. "$\rightarrow$" → "→").
    # YAML double-quoted strings process \r as CR, so "$\rightarrow$" from the model
    # becomes "$" + CR + "ightarrow$". Matplotlib fails to parse $...$ as TeX.
    # Strategy: replace $..rightarrow..$ (with optional CR) → "→", then strip remaining $...$
    # YAML \r in "$\rightarrow$" becomes CR, leaving "$" + CR + "ightarrow$"
    _TEX_ARROW = re.compile(r'\$(?:\\|[\r\n])?(?:r|ightarrow)ightarrow\$|\$[\r\n]ightarrow\$', re.IGNORECASE)
    _TEX_MATH = re.compile(r'\$[^$]*\$', re.DOTALL)
    layers = (doc.get("map_region") or {}).get("layers") or []
    for layer in layers:
        if not isinstance(layer, dict):
            continue
        if "label" in layer and isinstance(layer["label"], str):
            orig = layer["label"]
            cleaned = _TEX_ARROW.sub("→", orig)
            cleaned = _TEX_MATH.sub("", cleaned).strip()
            # Normalize multiple spaces
            cleaned = re.sub(r'  +', ' ', cleaned)
            if cleaned != orig:
                logger.info("Sanitize layer %r: stripped TeX from label %r → %r", layer.get("id"), orig, cleaned)
                layer["label"] = cleaned

    # Debug-text leak: strip renderer-pipeline descriptions the model writes into
    # human-visible fields — metadata.subtitle and cartouche contents.subtitle /
    # .notes (e.g. "line to buffer-along-line to intersect", "DAG: union -> ...").
    # The ref-targeted layer filter already hides intermediate layers; this kills
    # the prose leak. Conservative (see _is_debug_pipeline_text) — only pipeline
    # dumps are removed, never legitimate captions.
    meta = doc.get("metadata")
    if isinstance(meta, dict) and _is_debug_pipeline_text(meta.get("subtitle")):
        logger.info("Sanitize: dropping debug-pipeline metadata.subtitle %r", meta["subtitle"])
        del meta["subtitle"]
    layers = (doc.get("map_region") or {}).get("layers") or []
    for layer in layers:
        if not isinstance(layer, dict) or layer.get("type") != "cartouche":
            continue
        contents = layer.get("contents")
        if not isinstance(contents, dict):
            continue
        for field in ("subtitle", "notes"):
            if _is_debug_pipeline_text(contents.get(field)):
                logger.info(
                    "Sanitize cartouche %r: dropping debug-pipeline contents.%s %r",
                    layer.get("id"), field, contents[field],
                )
                del contents[field]

    # Normalize hex colors in all layer styles (3-char → 6-char)
    layers = (doc.get("map_region") or {}).get("layers") or []
    for layer in layers:
        if isinstance(layer, dict) and "style" in layer:
            _normalize_colors_in_style(layer["style"])


def _derive_center(extent: dict) -> list[float]:
    """Compute [lon, lat] center from bbox, or return a generic default."""
    bbox = extent.get("bbox")
    if isinstance(bbox, list) and len(bbox) == 4:
        try:
            lon = (float(bbox[0]) + float(bbox[2])) / 2
            lat = (float(bbox[1]) + float(bbox[3])) / 2
            return [round(lon, 2), round(lat, 2)]
        except (TypeError, ValueError):
            pass
    vt = extent.get("viewport_template", "")
    REGION_CENTERS: dict[str, list[float]] = {
        "middle-east": [45.0, 27.0],
        "europe": [15.0, 52.0],
        "europe-west": [5.0, 48.0],
        "north-africa": [20.0, 27.0],
        "south-asia": [75.0, 25.0],
        "east-asia": [110.0, 35.0],
        "caucasus": [44.0, 42.0],
        "balkans": [21.0, 43.0],
    }
    return REGION_CENTERS.get(vt, [0.0, 30.0])


# Public alias (ADR 0014): the engine-facing name.
sanitize_ai_output = _sanitize_ai_output

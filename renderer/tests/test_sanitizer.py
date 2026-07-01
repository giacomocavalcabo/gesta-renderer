"""S1 — Sanitizer unit tests.

Verifica ogni regola di _sanitize_ai_output() in isolamento.
Input: dict Python (YAML già parsato, stato pre-sanitizer).
Output: asserzioni sul dict mutato in-place.

Zero I/O di rete, zero rendering — eseguibili in < 1s totali.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Studio backend è fuori dal package renderer → aggiungi al path
sys.path.insert(0, str(Path(__file__).parents[2] / "studio"))

from backend.render import _sanitize_ai_output  # noqa: E402


# ── helpers ──────────────────────────────────────────────────────────────────

def _make_doc(**overrides) -> dict:
    """Documento minimale valido come base per i test."""
    doc: dict = {
        "gesta_version": "1.0",
        "format_type": "map",
        "id": "test-doc",
        "class": "gesta-core/continental-narrative@1.0",
        "metadata": {
            "title": "Test",
            "temporal_reference": {"type": "instant", "value": "2024-01-01"},
        },
        "map_region": {
            "basemap": {
                "projection": {"type": "mercator", "centered_on": [20.0, 50.0]},
                "extent": {"bbox": [14.0, 44.0, 38.0, 60.0]},
            },
            "layers": [],
        },
    }
    for k, v in overrides.items():
        doc[k] = v
    return doc


def _layers(doc: dict) -> list:
    return doc["map_region"]["layers"]


def _basemap(doc: dict) -> dict:
    return doc["map_region"]["basemap"]


def _projection(doc: dict) -> dict:
    return _basemap(doc)["projection"]


def _extent(doc: dict) -> dict:
    return _basemap(doc)["extent"]


# ── S1.01–S1.02  top-level field drops ────────────────────────────────────────

def test_s1_01_drop_top_level_theme():
    doc = _make_doc(theme="vintage")
    _sanitize_ai_output(doc)
    assert "theme" not in doc


def test_s1_01b_drop_top_level_view():
    doc = _make_doc(view={"zoom": 5})
    _sanitize_ai_output(doc)
    assert "view" not in doc


def test_s1_01c_drop_top_level_meta():
    doc = _make_doc(meta={"foo": "bar"})
    _sanitize_ai_output(doc)
    assert "meta" not in doc


def test_s1_02_drop_metadata_sources():
    doc = _make_doc()
    doc["metadata"]["sources"] = [{"url": "https://example.com"}]
    _sanitize_ai_output(doc)
    assert "sources" not in doc["metadata"]


# ── S1.03–S1.04  composition operands ─────────────────────────────────────────

def test_s1_03_drop_invalid_composition_operand_keeps_coordinates():
    """Operand con shape ignota (es. {bbox: [...]}) → droppato; entity_ref e
    {coordinates: [lon,lat]} (v1.10, validi) sono preservati."""
    doc = _make_doc()
    _layers(doc).append({
        "id": "z1", "type": "zone", "subtype": "influence-sphere",
        "composition": {
            "operation": "convex-hull",
            "operands": [
                {"entity_ref": "entity:RUS"},
                {"coordinates": [37.6, 55.7]},        # valido (v1.10)
                {"bbox": [0, 0, 10, 10]},             # invalido → droppato
            ],
        },
    })
    _sanitize_ai_output(doc)
    comp = _layers(doc)[0]["composition"]
    assert len(comp["operands"]) == 2
    assert {"entity_ref": "entity:RUS"} in comp["operands"]
    assert {"coordinates": [37.6, 55.7]} in comp["operands"]


def test_s1_03b_remove_layer_when_all_operands_invalid():
    """Se tutti gli operandi sono invalidi (shape ignota), il layer viene rimosso."""
    doc = _make_doc()
    _layers(doc).append({
        "id": "z1", "type": "zone", "subtype": "influence-sphere",
        "composition": {
            "operation": "union",
            "operands": [{"bbox": [0, 0, 10, 10]}],
        },
    })
    _sanitize_ai_output(doc)
    assert len(_layers(doc)) == 0


def test_s1_04_union_single_operand_to_members():
    """union/convex-hull con 1 solo operando → converte a members."""
    doc = _make_doc()
    _layers(doc).append({
        "id": "z1", "type": "zone",
        "composition": {
            "operation": "union",
            "operands": [{"entity_ref": "entity:RUS"}],
        },
    })
    _sanitize_ai_output(doc)
    layer = _layers(doc)[0]
    assert "composition" not in layer
    assert layer.get("members") == [{"entity_ref": "entity:RUS"}]


# ── S1.05–S1.06  zone.subtype default ─────────────────────────────────────────

def test_s1_05_zone_subtype_default_buffer_along_line():
    """Zona senza subtype con composition buffer-along-line → control-contested."""
    doc = _make_doc()
    _layers(doc).append({
        "id": "z1", "type": "zone",
        "composition": {"operation": "buffer-along-line", "line": "ref:l1", "buffer_km": 50},
    })
    _sanitize_ai_output(doc)
    assert _layers(doc)[0]["subtype"] == "control-contested"


def test_s1_06_zone_subtype_default_other():
    """Zona senza subtype (non buffer-along-line) → influence-sphere."""
    doc = _make_doc()
    _layers(doc).append({
        "id": "z1", "type": "zone",
        "members": [{"entity_ref": "entity:RUS"}],
    })
    _sanitize_ai_output(doc)
    assert _layers(doc)[0]["subtype"] == "influence-sphere"


# ── S1.07–S1.10  extent fixes ─────────────────────────────────────────────────

def test_s1_07_extent_null_replaced_with_world_bbox():
    doc = _make_doc()
    _basemap(doc)["extent"] = None
    _sanitize_ai_output(doc)
    assert _extent(doc) == {"bbox": [-180.0, -60.0, 180.0, 85.0]}


def test_s1_08_extent_empty_dict_gets_world_bbox():
    doc = _make_doc()
    _basemap(doc)["extent"] = {}
    _sanitize_ai_output(doc)
    assert _extent(doc)["bbox"] == [-180.0, -60.0, 180.0, 85.0]


def test_s1_09_missing_extent_gets_default():
    doc = _make_doc()
    del _basemap(doc)["extent"]
    _sanitize_ai_output(doc)
    assert "extent" in _basemap(doc)
    assert "bbox" in _basemap(doc)["extent"]


def test_s1_10_bbox_null_replaced():
    doc = _make_doc()
    _extent(doc)["bbox"] = None
    _sanitize_ai_output(doc)
    # bbox null dropped, Europe fallback added
    assert _extent(doc).get("bbox") is not None
    assert len(_extent(doc)["bbox"]) == 4


# ── S1.11–S1.12  projection fixes ─────────────────────────────────────────────

def test_s1_11_centered_on_null_derived_from_bbox():
    doc = _make_doc()
    _extent(doc)["bbox"] = [14.0, 44.0, 38.0, 60.0]
    _projection(doc)["centered_on"] = None
    _sanitize_ai_output(doc)
    co = _projection(doc)["centered_on"]
    assert co is not None
    assert len(co) == 2
    # Center of bbox [14,44,38,60] ≈ [26, 52]
    assert abs(co[0] - 26.0) < 1.0
    assert abs(co[1] - 52.0) < 1.0


def test_s1_12_projection_parameters_null_dropped():
    doc = _make_doc()
    _projection(doc)["parameters"] = None
    _sanitize_ai_output(doc)
    assert "parameters" not in _projection(doc)


# ── S1.13  LCC equatoriale → mercator ─────────────────────────────────────────

def test_s1_13_lcc_equatorial_switched_to_mercator():
    doc = _make_doc()
    _projection(doc).update({"type": "lambert-conformal-conic", "centered_on": [20.0, 5.0]})
    _sanitize_ai_output(doc)
    assert _projection(doc)["type"] == "mercator"


def test_s1_13b_lcc_mid_latitude_unchanged():
    doc = _make_doc()
    _projection(doc).update({"type": "lambert-conformal-conic", "centered_on": [20.0, 50.0]})
    _sanitize_ai_output(doc)
    assert _projection(doc)["type"] == "lambert-conformal-conic"


# ── S1.14  temporal_reference su layer → drop ─────────────────────────────────

def test_s1_14_temporal_reference_on_layer_dropped():
    doc = _make_doc()
    _layers(doc).append({
        "id": "z1", "type": "zone", "subtype": "influence-sphere",
        "members": [{"entity_ref": "entity:RUS"}],
        "temporal_reference": {"type": "instant", "value": "2024-01-01"},
    })
    _sanitize_ai_output(doc)
    assert "temporal_reference" not in _layers(doc)[0]


# ── S1.15–S1.17  line geometry anchor fixes ───────────────────────────────────

def _make_line_layer(**geom_overrides) -> dict:
    layer: dict = {
        "id": "l1", "type": "line", "subtype": "movement-arrow",
        "geometry": {"anchor_start": "entity:RUS", "anchor_end": "entity:UKR"},
    }
    layer["geometry"].update(geom_overrides)
    return layer


def test_s1_15_anchor_start_object_unwrapped_to_string():
    doc = _make_doc()
    layer = _make_line_layer(anchor_start={"entity_ref": "entity:RUS"})
    _layers(doc).append(layer)
    _sanitize_ai_output(doc)
    assert _layers(doc)[0]["geometry"]["anchor_start"] == "entity:RUS"


def test_s1_16_hybrid_geometry_anchor_pair_drops_points():
    """anchor_start + anchor_end + points → points droppato."""
    doc = _make_doc()
    layer = _make_line_layer(points=[[30.0, 50.0], [35.0, 55.0]])
    _layers(doc).append(layer)
    _sanitize_ai_output(doc)
    geom = _layers(doc)[0]["geometry"]
    assert "points" not in geom
    assert "anchor_start" in geom
    assert "anchor_end" in geom


def test_s1_17_hybrid_geometry_only_start_drops_anchor():
    """anchor_start senza anchor_end + points → anchor_start droppato, points mantenuti."""
    doc = _make_doc()
    layer = {
        "id": "l1", "type": "line", "subtype": "movement-arrow",
        "geometry": {
            "anchor_start": "entity:RUS",
            "points": [[30.0, 50.0], [35.0, 55.0]],
        },
    }
    _layers(doc).append(layer)
    _sanitize_ai_output(doc)
    geom = _layers(doc)[0]["geometry"]
    assert "anchor_start" not in geom
    assert "points" in geom


# ── S1.18–S1.19  waypoints invalidi ───────────────────────────────────────────

def test_s1_18_waypoint_with_coordinates_key_dropped():
    """Waypoint invalido droppato; se ne rimangono ≥ 2 validi, layer mantenuto."""
    doc = _make_doc()
    layer = {
        "id": "l1", "type": "line", "subtype": "movement-arrow",
        "geometry": {
            "waypoints": [
                {"anchor": {"entity_ref": "entity:RUS"}},  # valido
                {"anchor": {"entity_ref": "entity:UKR"}},  # valido
                {"coordinates": [37.6, 55.7]},             # invalido → droppato
            ],
        },
    }
    _layers(doc).append(layer)
    _sanitize_ai_output(doc)
    assert len(_layers(doc)) == 1  # layer mantenuto
    wps = _layers(doc)[0]["geometry"]["waypoints"]
    assert len(wps) == 2
    assert all("anchor" in wp for wp in wps)


def test_s1_19_layer_removed_when_too_few_valid_waypoints():
    """< 2 waypoint validi → layer rimosso."""
    doc = _make_doc()
    layer = {
        "id": "l1", "type": "line", "subtype": "movement-arrow",
        "geometry": {
            "waypoints": [{"coordinates": [37.6, 55.7]}],  # 0 validi
        },
    }
    _layers(doc).append(layer)
    _sanitize_ai_output(doc)
    assert len(_layers(doc)) == 0


# ── S1.20  style.arrow → top-level ────────────────────────────────────────────

def test_s1_20_style_arrow_moved_to_top_level():
    doc = _make_doc()
    layer = _make_line_layer()
    layer["style"] = {"stroke_color": "#ff0000", "arrow": True}
    _layers(doc).append(layer)
    _sanitize_ai_output(doc)
    out = _layers(doc)[0]
    assert out.get("arrow") is True
    assert "arrow" not in out.get("style", {})


# ── S1.21  line subtype aliases ───────────────────────────────────────────────

def test_s1_21_line_subtype_alias_front_line():
    doc = _make_doc()
    layer = _make_line_layer()
    layer["subtype"] = "front-line"
    _layers(doc).append(layer)
    _sanitize_ai_output(doc)
    assert _layers(doc)[0]["subtype"] == "border-de-facto"


def test_s1_21b_line_subtype_alias_contact_line():
    doc = _make_doc()
    layer = _make_line_layer()
    layer["subtype"] = "contact-line"
    _layers(doc).append(layer)
    _sanitize_ai_output(doc)
    assert _layers(doc)[0]["subtype"] == "border-de-facto"


# ── S1.22–S1.25  style field aliases ─────────────────────────────────────────

def test_s1_22_zone_style_border_color_renamed():
    doc = _make_doc()
    _layers(doc).append({
        "id": "z1", "type": "zone", "subtype": "influence-sphere",
        "members": [{"entity_ref": "entity:RUS"}],
        "style": {"border_color": "#ff0000"},
    })
    _sanitize_ai_output(doc)
    style = _layers(doc)[0]["style"]
    assert "border_color" not in style
    assert style.get("outline_color") == "#ff0000"


def test_s1_23_line_style_color_renamed():
    doc = _make_doc()
    layer = _make_line_layer()
    layer["style"] = {"color": "#0000ff"}
    _layers(doc).append(layer)
    _sanitize_ai_output(doc)
    style = _layers(doc)[0]["style"]
    assert "color" not in style
    assert style.get("stroke_color") == "#0000ff"


def test_s1_24_marker_style_fill_color_renamed():
    doc = _make_doc()
    _layers(doc).append({
        "id": "m1", "type": "marker", "subtype": "city-capital",
        "label": "Roma",
        "position": {"entity_ref": "entity:osm:rome"},
        "style": {"fill_color": "#ff0000"},
    })
    _sanitize_ai_output(doc)
    style = _layers(doc)[0]["style"]
    assert "fill_color" not in style
    assert style.get("color") == "#ff0000"


def test_s1_25_marker_style_border_color_dropped():
    doc = _make_doc()
    _layers(doc).append({
        "id": "m1", "type": "marker", "subtype": "city-capital",
        "label": "Roma",
        "position": {"entity_ref": "entity:osm:rome"},
        "style": {"border_color": "#000000", "color": "#ff0000"},
    })
    _sanitize_ai_output(doc)
    style = _layers(doc)[0]["style"]
    assert "border_color" not in style
    assert style.get("color") == "#ff0000"  # altri campi non toccati


# ── S1.26–S1.27  viewport template aliases ───────────────────────────────────

def test_s1_26_unknown_viewport_template_mediterranean_aliased():
    doc = _make_doc()
    _extent(doc).clear()
    _extent(doc)["viewport_template"] = "mediterranean"
    _sanitize_ai_output(doc)
    ext = _extent(doc)
    assert "viewport_template" not in ext
    assert ext.get("bbox") == [-6.0, 30.0, 37.0, 48.0]


def test_s1_27_completely_unknown_viewport_template_gets_world_bbox():
    doc = _make_doc()
    _extent(doc).clear()
    _extent(doc)["viewport_template"] = "fantasy-land-that-does-not-exist"
    _sanitize_ai_output(doc)
    ext = _extent(doc)
    assert "viewport_template" not in ext
    assert ext.get("bbox") == [-180.0, -60.0, 180.0, 85.0]


# ── S1.28  zone members entity_ref invalidi ───────────────────────────────────

def test_s1_28_invalid_entity_ref_in_members_dropped():
    """entity:Slovenia (non-ISO) → droppato. entity:SVN (ISO) → mantenuto."""
    doc = _make_doc()
    _layers(doc).append({
        "id": "z1", "type": "zone", "subtype": "influence-sphere",
        "members": [
            {"entity_ref": "entity:SVN"},       # valido
            {"entity_ref": "entity:Slovenia"},  # invalido (nome esteso)
        ],
    })
    _sanitize_ai_output(doc)
    members = _layers(doc)[0]["members"]
    assert len(members) == 1
    assert members[0]["entity_ref"] == "entity:SVN"


# ── S1.29  hex color normalization ────────────────────────────────────────────

def test_s1_29_hex_3char_expanded_to_6char():
    doc = _make_doc()
    _layers(doc).append({
        "id": "z1", "type": "zone", "subtype": "influence-sphere",
        "members": [{"entity_ref": "entity:RUS"}],
        "style": {"fill_color": "#C00"},
    })
    _sanitize_ai_output(doc)
    assert _layers(doc)[0]["style"]["fill_color"] == "#CC0000"


def test_s1_29b_hex_6char_unchanged():
    doc = _make_doc()
    _layers(doc).append({
        "id": "z1", "type": "zone", "subtype": "influence-sphere",
        "members": [{"entity_ref": "entity:RUS"}],
        "style": {"fill_color": "#CC0000"},
    })
    _sanitize_ai_output(doc)
    assert _layers(doc)[0]["style"]["fill_color"] == "#CC0000"


# ── S1.30  TeX notation in labels ────────────────────────────────────────────

def test_s1_30_tex_arrow_in_label_stripped():
    doc = _make_doc()
    _layers(doc).append({
        "id": "a1", "type": "annotation",
        "label": "$\\rightarrow$",
        "anchor": {"free": {"position": "top-left"}},
    })
    _sanitize_ai_output(doc)
    label = _layers(doc)[0]["label"]
    assert "$" not in label


# ── S1.31  temporal_reference normalization ───────────────────────────────────

def test_s1_31_temporal_reference_year_only_normalized():
    doc = _make_doc()
    doc["metadata"]["temporal_reference"] = {"type": "instant", "value": "2024"}
    _sanitize_ai_output(doc)
    assert doc["metadata"]["temporal_reference"]["value"] == "2024-01-01"


def test_s1_31b_temporal_reference_year_month_normalized():
    doc = _make_doc()
    doc["metadata"]["temporal_reference"] = {"type": "instant", "value": "2024-06"}
    _sanitize_ai_output(doc)
    assert doc["metadata"]["temporal_reference"]["value"] == "2024-06-01"


def test_s1_31c_temporal_reference_full_date_unchanged():
    doc = _make_doc()
    doc["metadata"]["temporal_reference"] = {"type": "instant", "value": "2024-06-15"}
    _sanitize_ai_output(doc)
    assert doc["metadata"]["temporal_reference"]["value"] == "2024-06-15"


# ── S1.32  marker invalid fields dropped ─────────────────────────────────────

def test_s1_32_marker_visible_field_dropped():
    doc = _make_doc()
    _layers(doc).append({
        "id": "m1", "type": "marker", "subtype": "city-capital",
        "label": "Roma",
        "position": {"entity_ref": "entity:osm:rome"},
        "visible": True,   # non nel schema MarkerLayer
    })
    _sanitize_ai_output(doc)
    assert "visible" not in _layers(doc)[0]


def test_s1_32b_marker_arrow_field_dropped():
    doc = _make_doc()
    _layers(doc).append({
        "id": "m1", "type": "marker", "subtype": "city-capital",
        "label": "Roma",
        "position": {"entity_ref": "entity:osm:rome"},
        "arrow": True,  # non nel schema MarkerLayer
    })
    _sanitize_ai_output(doc)
    assert "arrow" not in _layers(doc)[0]


def test_s1_32c_label_placement_dropped_from_line():
    """label_placement è marker-only → su line layer viene droppato (fix A13)."""
    doc = _make_doc()
    _layers(doc).append({
        "id": "l1", "type": "line", "subtype": "route-trade",
        "label": "Corridoio del grano",
        "geometry": {"points": [[30.85, 46.48], [28.97, 41.01]], "shape": "curved"},
        "label_placement": "auto",  # invalido su LineLayer
    })
    _sanitize_ai_output(doc)
    assert "label_placement" not in _layers(doc)[0]


def test_s1_32d_label_placement_kept_on_marker():
    """label_placement su marker è valido → mantenuto."""
    doc = _make_doc()
    _layers(doc).append({
        "id": "m1", "type": "marker", "subtype": "city-capital",
        "label": "Sevastopol",
        "position": {"entity_ref": "entity:osm:sevastopol"},
        "label_placement": "left",
    })
    _sanitize_ai_output(doc)
    assert _layers(doc)[0]["label_placement"] == "left"


def test_s1_32e_preventive_typography_size_stripped_when_uniform():
    """≥2 layer con typography.size → pattern preventivo, size strippato (fix C03)."""
    doc = _make_doc()
    for i, name in enumerate(["KOSOVO", "SERBIA", "RUSSIA"]):
        _layers(doc).append({
            "id": f"ann{i}", "type": "annotation", "subtype": "label-place",
            "text": name,
            "anchor": {"entity_ref": "entity:SRB"},
            "typography": {"size": "primary", "weight": "bold"},
        })
    _sanitize_ai_output(doc)
    for L in _layers(doc):
        assert "size" not in (L.get("typography") or {})
        # weight preservato
        assert L["typography"]["weight"] == "bold"


def test_s1_32f_single_typography_size_override_kept():
    """1 solo layer con typography.size → override deliberato, preservato."""
    doc = _make_doc()
    _layers(doc).append({
        "id": "ann1", "type": "annotation", "subtype": "label-place",
        "text": "TAIWAN",
        "anchor": {"entity_ref": "entity:TWN"},
        "typography": {"size": "primary", "weight": "bold"},
    })
    _sanitize_ai_output(doc)
    assert _layers(doc)[0]["typography"]["size"] == "primary"


# ── S1.33  AnchorPoint a coordinate (schema v1.1, fix D25) ────────────────────

def test_s1_33_anchor_coord_string_converted():
    """Caso D25 esatto: anchor_end='coordinates:[12.60, 35.50]' → {coordinates: [...]}."""
    doc = _make_doc()
    layer = _make_line_layer(
        anchor_start="entity:osm:tripoli",
        anchor_end="coordinates:[12.60, 35.50]",
    )
    _layers(doc).append(layer)
    _sanitize_ai_output(doc)
    geom = _layers(doc)[0]["geometry"]
    assert geom["anchor_start"] == "entity:osm:tripoli"
    assert geom["anchor_end"] == {"coordinates": [12.60, 35.50]}


def test_s1_33b_anchor_coord_dict_kept():
    """anchor a forma dict {coordinates: [...]} → mantenuto (valido dal v1.1)."""
    doc = _make_doc()
    layer = _make_line_layer(
        anchor_start="entity:osm:tunis",
        anchor_end={"coordinates": [12.6, 35.5]},
    )
    _layers(doc).append(layer)
    _sanitize_ai_output(doc)
    geom = _layers(doc)[0]["geometry"]
    assert geom["anchor_end"] == {"coordinates": [12.6, 35.5]}
    assert len(_layers(doc)) == 1


def test_s1_33c_anchor_bare_bracket_string_converted():
    """anchor_end='[12.6, 35.5]' (senza prefisso) → {coordinates: [...]}."""
    doc = _make_doc()
    layer = _make_line_layer(anchor_start="entity:RUS", anchor_end="[12.6, 35.5]")
    _layers(doc).append(layer)
    _sanitize_ai_output(doc)
    assert _layers(doc)[0]["geometry"]["anchor_end"] == {"coordinates": [12.6, 35.5]}


def test_s1_33d_anchor_unparseable_string_drops_layer():
    """anchor stringa non-entity e non-coordinate → layer rimosso (ADR 0011)."""
    doc = _make_doc()
    layer = _make_line_layer(anchor_start="entity:RUS", anchor_end="vicino alla Libia")
    _layers(doc).append(layer)
    _sanitize_ai_output(doc)
    assert len(_layers(doc)) == 0


def test_s1_33e_coord_anchor_pair_plus_points_drops_points():
    """coord-anchor pair + points → points droppato (hybrid fix riconosce dict anchor)."""
    doc = _make_doc()
    layer = _make_line_layer(
        anchor_start={"coordinates": [10.0, 34.0]},
        anchor_end={"coordinates": [12.6, 35.5]},
        points=[[10.0, 34.0], [12.6, 35.5]],
    )
    _layers(doc).append(layer)
    _sanitize_ai_output(doc)
    geom = _layers(doc)[0]["geometry"]
    assert "points" not in geom
    assert geom["anchor_start"] == {"coordinates": [10.0, 34.0]}
    assert geom["anchor_end"] == {"coordinates": [12.6, 35.5]}


# ── S1 extra: idempotenza ─────────────────────────────────────────────────────

def test_sanitizer_is_idempotent():
    """Applicare il sanitizer due volte produce lo stesso risultato."""
    import copy
    doc = _make_doc(theme="vintage")
    doc["metadata"]["sources"] = [{"url": "x"}]
    _layers(doc).append({
        "id": "z1", "type": "zone",
        "members": [{"entity_ref": "entity:RUS"}],
        "style": {"border_color": "#ff0000", "fill_color": "#C00"},
    })
    _sanitize_ai_output(doc)
    doc_after_first = copy.deepcopy(doc)
    _sanitize_ai_output(doc)
    assert doc == doc_after_first, "Sanitizer non è idempotente"


# ── S1.xx  zone with out-of-schema free `geometry` (free polygon) ─────────────

def test_zone_free_geometry_only_is_dropped():
    """A zone whose only declaration is an inline `geometry: {points: [...]}`
    (free polygon — not in ZoneLayer schema) is removed, not left to hard-fail
    validation. Regression: Gemini produced this for 'russian influence sphere'."""
    doc = _make_doc()
    _layers(doc).append({
        "id": "zone-russian-influence-black-sea",
        "type": "zone",
        "subtype": "influence-sphere",
        "label": "Sfera di influenza russa",
        "geometry": {"points": [[33.5, 45.5], [32.0, 42.0], [34.5, 41.0]]},
        "style": {"fill_opacity": 0.5},
    })
    _sanitize_ai_output(doc)
    assert _layers(doc) == []  # layer dropped — no valid geometry declaration


def test_zone_free_geometry_alongside_members_keeps_layer():
    """If a zone has BOTH an invalid `geometry` and valid `members`, only the
    stray `geometry` is stripped; the layer survives on its members."""
    doc = _make_doc()
    _layers(doc).append({
        "id": "zone-mixed",
        "type": "zone",
        "subtype": "influence-sphere",
        "members": [{"entity_ref": "entity:RUS"}],
        "geometry": {"points": [[33.5, 45.5], [32.0, 42.0]]},
    })
    _sanitize_ai_output(doc)
    assert len(_layers(doc)) == 1
    layer = _layers(doc)[0]
    assert "geometry" not in layer
    assert layer.get("members") == [{"entity_ref": "entity:RUS"}]


# ── S1.xx  basemap.substrate misplaced show_* / relief toggles ────────────────

def test_substrate_show_toggles_relocated_to_basemap():
    """Claude tucks show_political_boundaries/show_terrain/... inside
    basemap.substrate (additionalProperties:false) → hard validation failure.
    Sanitizer relocates them to basemap level where the schema defines them."""
    doc = _make_doc()
    _basemap(doc)["substrate"] = {
        "base": "natural-earth-110m",
        "show_political_boundaries": False,
        "show_terrain": True,
        "show_water_bodies": True,
        "show_toponyms_base": False,
        "relief": "hypsometric",
    }
    _sanitize_ai_output(doc)
    sub = _basemap(doc)["substrate"]
    bm = _basemap(doc)
    # substrate keeps only its own valid field
    assert sub == {"base": "natural-earth-110m"}
    # toggles moved up
    assert bm["show_political_boundaries"] is False
    assert bm["show_terrain"] is True
    assert bm["show_water_bodies"] is True
    assert bm["show_toponyms_base"] is False
    assert bm["relief"] == "hypsometric"


def test_substrate_relocation_does_not_clobber_existing_basemap_value():
    """An explicit basemap-level toggle wins over a misplaced substrate one."""
    doc = _make_doc()
    _basemap(doc)["show_political_boundaries"] = True
    _basemap(doc)["substrate"] = {"base": "natural-earth-110m", "show_political_boundaries": False}
    _sanitize_ai_output(doc)
    assert _basemap(doc)["show_political_boundaries"] is True  # not clobbered
    assert "show_political_boundaries" not in _basemap(doc)["substrate"]


# ── S1.xx  line {anchor_start, anchor_end, waypoints} (valid form #3) ─────────

def test_line_anchor_pair_plus_waypoints_keeps_waypoints():
    """{anchor_start, anchor_end, waypoints} is a VALID LineGeometry form (#3).
    Regression: the sanitizer used to drop the waypoints, collapsing a multi-stop
    route to a straight start→end segment (silent data loss). Found by eval agents."""
    doc = _make_doc()
    _layers(doc).append({
        "id": "route", "type": "line", "subtype": "route-naval",
        "geometry": {
            "anchor_start": "entity:osm:hormuz",
            "anchor_end": {"coordinates": [5.0, 38.0]},
            "waypoints": [
                {"anchor": {"entity_ref": "entity:osm:bab-el-mandeb"}},
                {"anchor": {"entity_ref": "entity:osm:cairo"}},
            ],
        },
    })
    _sanitize_ai_output(doc)
    geom = _layers(doc)[0]["geometry"]
    assert "waypoints" in geom and len(geom["waypoints"]) == 2   # NOT dropped
    assert geom.get("anchor_start") == "entity:osm:hormuz"
    assert "coordinates" in geom.get("anchor_end", {})


def test_line_anchor_pair_plus_points_still_drops_points():
    """points can't coexist with an anchor pair → points dropped, anchors kept (form #2)."""
    doc = _make_doc()
    _layers(doc).append({
        "id": "ln", "type": "line", "subtype": "border-de-facto",
        "geometry": {"anchor_start": "entity:RUS", "anchor_end": "entity:CHN",
                     "points": [[40, 50], [60, 55]]},
    })
    _sanitize_ai_output(doc)
    geom = _layers(doc)[0]["geometry"]
    assert "points" not in geom
    assert geom["anchor_start"] == "entity:RUS" and geom["anchor_end"] == "entity:CHN"


# ── S1.xx  debug-pipeline text leak (subtitle / legend notes) ─────────────────

def test_debug_subtitle_pipeline_dump_stripped():
    """metadata.subtitle that is a pure composition-pipeline dump → removed."""
    doc = _make_doc()
    doc["metadata"]["subtitle"] = "line to buffer-along-line to intersect"
    _sanitize_ai_output(doc)
    assert "subtitle" not in doc["metadata"]


def test_debug_legend_notes_dag_marker_stripped():
    """legend contents.notes starting with a DAG: graph marker → removed."""
    doc = _make_doc()
    _layers(doc).append({
        "id": "legend", "type": "cartouche", "subtype": "legend",
        "contents": {"notes": "DAG: linea -> buffer 50km lato destro -> intersect con UKR."},
    })
    _sanitize_ai_output(doc)
    assert "notes" not in _layers(doc)[0]["contents"]


def test_debug_cartouche_subtitle_stripped():
    """title cartouche contents.subtitle pipeline dump → removed."""
    doc = _make_doc()
    _layers(doc).append({
        "id": "title", "type": "cartouche", "subtype": "title",
        "contents": {"title": "Donbass occupato",
                     "subtitle": "union then intersect"},
    })
    _sanitize_ai_output(doc)
    contents = _layers(doc)[0]["contents"]
    assert "subtitle" not in contents
    assert contents["title"] == "Donbass occupato"   # legit field untouched


def test_legit_subtitle_preserved():
    """A real human subtitle survives (no false positive)."""
    doc = _make_doc()
    doc["metadata"]["subtitle"] = "Sfere di influenza nel Mar Nero"
    _sanitize_ai_output(doc)
    assert doc["metadata"]["subtitle"] == "Sfere di influenza nel Mar Nero"


def test_legit_subtitle_with_op_word_preserved():
    """A caption that merely contains an operation word stays (geographic content)."""
    doc = _make_doc()
    # "European Union" / "Green Line" — op token present but real words too.
    doc["metadata"]["subtitle"] = "European Union enlargement, 2004 wave"
    _sanitize_ai_output(doc)
    assert doc["metadata"]["subtitle"].startswith("European Union")


def test_legit_legend_notes_preserved():
    """A descriptive legend note survives."""
    doc = _make_doc()
    _layers(doc).append({
        "id": "legend", "type": "cartouche", "subtype": "legend",
        "contents": {"notes": "Confini al 1 marzo 2026; fonte OSM."},
    })
    _sanitize_ai_output(doc)
    assert _layers(doc)[0]["contents"]["notes"].startswith("Confini")

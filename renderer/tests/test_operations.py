"""Tests for the typed-operations layer — pilot remove_member (ADR 0015).

Gates: the applier keeps the document schema-valid, never mutates the input,
collapses union→members correctly, and rejects bad ops gracefully without
corrupting the document.
"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from gesta_renderer.loader import load_yaml
from gesta_renderer.operations import apply_operations
from gesta_renderer.validator import validate_document

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
MAP = EXAMPLES / "russian-sphere-2022.gesta.yaml"
ZONE_ID = "zone-russian-sphere-2022"


def _zone(doc):
    return next(L for L in doc["map_region"]["layers"] if L.get("id") == ZONE_ID)


def _operand_refs(layer):
    if "members" in layer:
        return [m["entity_ref"] for m in layer["members"]]
    return [o["entity_ref"] for o in layer["composition"]["operands"]]


def test_remove_member_drops_operand_and_stays_valid():
    doc = load_yaml(MAP)
    res = apply_operations(doc, [{"op": "remove_member", "layer_id": ZONE_ID, "entity_ref": "entity:BLR"}])
    assert res.ok and len(res.applied) == 1
    refs = _operand_refs(_zone(res.doc))
    assert "entity:BLR" not in refs
    assert refs == ["entity:RUS", "entity:disputed-territories:crimea", "entity:disputed-territories:transnistria"]
    # the engine's promise: the result document is still schema-valid
    assert validate_document(res.doc, format_type="map").valid


def test_input_doc_not_mutated():
    doc = load_yaml(MAP)
    snapshot = deepcopy(doc)
    apply_operations(doc, [{"op": "remove_member", "layer_id": ZONE_ID, "entity_ref": "entity:BLR"}])
    assert doc == snapshot  # pure: original untouched


def test_collapse_union_to_members_when_one_operand_left():
    doc = load_yaml(MAP)
    ops = [
        {"op": "remove_member", "layer_id": ZONE_ID, "entity_ref": "entity:BLR"},
        {"op": "remove_member", "layer_id": ZONE_ID, "entity_ref": "entity:disputed-territories:crimea"},
        {"op": "remove_member", "layer_id": ZONE_ID, "entity_ref": "entity:disputed-territories:transnistria"},
    ]
    res = apply_operations(doc, ops)
    assert res.ok
    zone = _zone(res.doc)
    assert "composition" not in zone  # collapsed
    assert zone["members"] == [{"entity_ref": "entity:RUS"}]
    assert validate_document(res.doc, format_type="map").valid


def test_remove_nonexistent_member_rejected_doc_unchanged():
    doc = load_yaml(MAP)
    res = apply_operations(doc, [{"op": "remove_member", "layer_id": ZONE_ID, "entity_ref": "entity:FRA"}])
    assert not res.ok
    assert "not an operand" in res.rejected[0].reason
    assert _operand_refs(_zone(res.doc)) == ["entity:RUS", "entity:BLR", "entity:disputed-territories:crimea", "entity:disputed-territories:transnistria"]


def test_remove_from_missing_layer_rejected():
    doc = load_yaml(MAP)
    res = apply_operations(doc, [{"op": "remove_member", "layer_id": "nope", "entity_ref": "entity:BLR"}])
    assert not res.ok and "not found" in res.rejected[0].reason


def test_unknown_op_rejected():
    doc = load_yaml(MAP)
    res = apply_operations(doc, [{"op": "frobnicate", "layer_id": ZONE_ID}])
    assert not res.ok and "unknown operation" in res.rejected[0].reason


def test_graceful_mix_good_and_bad():
    doc = load_yaml(MAP)
    res = apply_operations(doc, [
        {"op": "remove_member", "layer_id": ZONE_ID, "entity_ref": "entity:BLR"},   # good
        {"op": "remove_member", "layer_id": ZONE_ID, "entity_ref": "entity:FRA"},   # bad
    ])
    assert len(res.applied) == 1 and len(res.rejected) == 1
    assert "entity:BLR" not in _operand_refs(_zone(res.doc))  # good one still applied


def test_op_composes_with_a_manual_edit():
    """The persistent-doc model: a manual change and an AI op both mutate the same
    document and coexist (this is why manual edits survive an AI turn)."""
    doc = load_yaml(MAP)
    _zone(doc)["style"]["fill_opacity"] = 0.9   # simulate a hand edit
    res = apply_operations(doc, [{"op": "remove_member", "layer_id": ZONE_ID, "entity_ref": "entity:BLR"}])
    zone = _zone(res.doc)
    assert zone["style"]["fill_opacity"] == 0.9          # manual edit preserved
    assert "entity:BLR" not in _operand_refs(zone)        # AI op applied
    assert validate_document(res.doc, format_type="map").valid


# ── add_member ────────────────────────────────────────────────────────────────

def test_add_member_to_composition_operands():
    doc = load_yaml(MAP)
    res = apply_operations(doc, [{"op": "add_member", "layer_id": ZONE_ID, "entity_ref": "entity:KAZ"}])
    assert res.ok
    assert "entity:KAZ" in _operand_refs(_zone(res.doc))
    assert validate_document(res.doc, format_type="map").valid


def test_add_member_duplicate_rejected():
    doc = load_yaml(MAP)
    res = apply_operations(doc, [{"op": "add_member", "layer_id": ZONE_ID, "entity_ref": "entity:RUS"}])
    assert not res.ok and "already an operand" in res.rejected[0].reason


def test_add_member_to_members_zone_after_collapse():
    """Collapse the union to a single-member zone, then add to its `members`."""
    doc = load_yaml(MAP)
    res = apply_operations(doc, [
        {"op": "remove_member", "layer_id": ZONE_ID, "entity_ref": "entity:BLR"},
        {"op": "remove_member", "layer_id": ZONE_ID, "entity_ref": "entity:disputed-territories:crimea"},
        {"op": "remove_member", "layer_id": ZONE_ID, "entity_ref": "entity:disputed-territories:transnistria"},
        {"op": "add_member", "layer_id": ZONE_ID, "entity_ref": "entity:BLR"},
    ])
    assert res.ok
    zone = _zone(res.doc)
    assert "members" in zone and {"entity_ref": "entity:BLR"} in zone["members"]
    assert _operand_refs(zone) == ["entity:RUS", "entity:BLR"]
    assert validate_document(res.doc, format_type="map").valid


# ── modify_layer ──────────────────────────────────────────────────────────────

def test_modify_layer_changes_label():
    doc = load_yaml(MAP)
    res = apply_operations(doc, [{"op": "modify_layer", "layer_id": ZONE_ID, "patch": {"label": "Greater Russia"}}])
    assert res.ok
    assert _zone(res.doc)["label"] == "Greater Russia"
    assert validate_document(res.doc, format_type="map").valid


def test_modify_layer_deep_merges_style():
    doc = load_yaml(MAP)
    res = apply_operations(doc, [
        {"op": "modify_layer", "layer_id": ZONE_ID, "patch": {"style": {"outline_color": "#aa0000"}}}
    ])
    assert res.ok
    style = _zone(res.doc)["style"]
    assert style["outline_color"] == "#aa0000"   # added
    assert style["fill_opacity"] == 0.35          # pre-existing key preserved (deep merge)
    assert validate_document(res.doc, format_type="map").valid


def test_modify_layer_protected_field_rejected():
    doc = load_yaml(MAP)
    res = apply_operations(doc, [{"op": "modify_layer", "layer_id": ZONE_ID, "patch": {"type": "marker"}}])
    assert not res.ok and "protected" in res.rejected[0].reason
    assert _zone(res.doc)["type"] == "zone"   # unchanged


def test_modify_layer_missing_layer_rejected():
    doc = load_yaml(MAP)
    res = apply_operations(doc, [{"op": "modify_layer", "layer_id": "ghost", "patch": {"label": "x"}}])
    assert not res.ok and "not found" in res.rejected[0].reason


# ── create_layer / delete_layer ───────────────────────────────────────────────

_NEW_ZONE = {
    "id": "zone-eu-core",
    "type": "zone",
    "subtype": "influence-sphere",
    "label": "EU core",
    "members": [{"entity_ref": "entity:DEU"}, {"entity_ref": "entity:FRA"}],
}


def test_create_layer_appends_and_stays_valid():
    doc = load_yaml(MAP)
    res = apply_operations(doc, [{"op": "create_layer", "layer": _NEW_ZONE}])
    assert res.ok
    ids = [L["id"] for L in res.doc["map_region"]["layers"]]
    assert "zone-eu-core" in ids and ids[-1] == "zone-eu-core"   # appended
    assert validate_document(res.doc, format_type="map").valid


def test_create_layer_duplicate_id_rejected():
    doc = load_yaml(MAP)
    res = apply_operations(doc, [{"op": "create_layer", "layer": {"id": ZONE_ID, "type": "zone"}}])
    assert not res.ok and "already exists" in res.rejected[0].reason


def test_create_layer_missing_type_rejected():
    doc = load_yaml(MAP)
    res = apply_operations(doc, [{"op": "create_layer", "layer": {"id": "x"}}])
    assert not res.ok and "id' and a 'type" in res.rejected[0].reason


def test_delete_layer_removes_by_id():
    doc = load_yaml(MAP)
    res = apply_operations(doc, [{"op": "delete_layer", "layer_id": "legend"}])
    assert res.ok
    assert "legend" not in [L["id"] for L in res.doc["map_region"]["layers"]]
    assert validate_document(res.doc, format_type="map").valid


def test_delete_layer_missing_rejected():
    doc = load_yaml(MAP)
    res = apply_operations(doc, [{"op": "delete_layer", "layer_id": "ghost"}])
    assert not res.ok and "not found" in res.rejected[0].reason


# ── apply_class / change_view / set_disambiguation / modify_arrow|annotation ──

def test_apply_class_changes_class():
    doc = load_yaml(MAP)
    res = apply_operations(doc, [{"op": "apply_class", "class": "gesta-core/clinical-precise@1.0"}])
    assert res.ok and res.doc["class"] == "gesta-core/clinical-precise@1.0"
    assert validate_document(res.doc, format_type="map").valid


def test_apply_class_requires_class():
    res = apply_operations(load_yaml(MAP), [{"op": "apply_class"}])
    assert not res.ok and "requires 'class'" in res.rejected[0].reason


def test_change_view_patches_basemap():
    doc = load_yaml(MAP)
    res = apply_operations(doc, [{"op": "change_view", "patch": {"extent": {"bbox": [10.0, 35.0, 50.0, 65.0]}}}])
    assert res.ok
    assert res.doc["map_region"]["basemap"]["extent"]["bbox"] == [10.0, 35.0, 50.0, 65.0]
    # substrate (a sibling key under basemap) survives the deep merge
    assert "substrate" in res.doc["map_region"]["basemap"]
    assert validate_document(res.doc, format_type="map").valid


def test_set_disambiguation_sets_mode():
    doc = load_yaml(MAP)
    res = apply_operations(doc, [
        {"op": "set_disambiguation", "entity_id": "entity:disputed-territories:crimea", "mode_id": "ukrainian-de-jure"}
    ])
    assert res.ok
    assert res.doc["disambiguation_state"]["entity:disputed-territories:crimea"] == "ukrainian-de-jure"


def test_modify_arrow_rejects_non_line():
    res = apply_operations(load_yaml(MAP), [{"op": "modify_arrow", "layer_id": ZONE_ID, "patch": {"style": {}}}])
    assert not res.ok and "is not a line" in res.rejected[0].reason


def test_modify_annotation_rejects_non_annotation():
    res = apply_operations(load_yaml(MAP), [{"op": "modify_annotation", "layer_id": ZONE_ID, "patch": {}}])
    assert not res.ok and "is not a annotation" in res.rejected[0].reason


def test_all_ten_operations_registered():
    from gesta_renderer.operations import OPERATION_TYPES
    assert set(OPERATION_TYPES) == {
        "create_layer", "modify_layer", "delete_layer", "add_member", "remove_member",
        "modify_arrow", "modify_annotation", "change_view", "apply_class", "set_disambiguation",
    }

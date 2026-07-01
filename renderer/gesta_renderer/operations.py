"""Typed operations on the Gesta DSL document (ADR 0015).

The persistent DSL document is the source of truth. Edits — human or AI — are
typed operations applied deterministically here, never a regeneration.

apply_operations() is PURE (no AI, input not mutated), schema-aware (it keeps the
document valid), and degrades gracefully: a bad operation is rejected with a
reason while the others still apply (ADR 0011). Lives in the engine (ADR 0014):
a deterministic capability reused by every surface, like render_map.

Pilot operation: remove_member. The framework generalizes by adding handlers to
_OP_HANDLERS; the rest of the CLAUDE.md §7 taxonomy follows one op at a time.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Callable

# union/convex-hull/concave-hull need >= 2 operands (schema minItems). Removing an
# operand down to 1 must convert the composition to `members` to stay valid.
_HULL_OPS = {"union", "convex-hull", "concave-hull"}


class OperationError(Exception):
    """A single operation could not be applied; carries a human-readable reason."""


@dataclass
class OpResult:
    op: dict[str, Any]
    status: str  # "applied" | "rejected"
    reason: str | None = None


@dataclass
class ApplyResult:
    doc: dict[str, Any]
    results: list[OpResult] = field(default_factory=list)

    @property
    def applied(self) -> list[OpResult]:
        return [r for r in self.results if r.status == "applied"]

    @property
    def rejected(self) -> list[OpResult]:
        return [r for r in self.results if r.status == "rejected"]

    @property
    def ok(self) -> bool:
        return not self.rejected


# ── helpers ──────────────────────────────────────────────────────────────────

def _layers(doc: dict[str, Any]) -> list[Any]:
    return (doc.get("map_region") or {}).get("layers") or []


def _find_layer(doc: dict[str, Any], layer_id: str) -> dict[str, Any] | None:
    for layer in _layers(doc):
        if isinstance(layer, dict) and layer.get("id") == layer_id:
            return layer
    return None


# ── operation handlers (mutate `doc` in place; raise OperationError on reject) ──

def _op_remove_member(doc: dict[str, Any], op: dict[str, Any]) -> None:
    """Remove an entity from a zone's members or composition operands.

    op = {op: "remove_member", layer_id: str, entity_ref: str}
    Keeps the document schema-valid: collapsing a union/hull to a single operand
    converts the composition to `members`.
    """
    layer_id = op.get("layer_id")
    entity_ref = op.get("entity_ref")
    if not layer_id or not entity_ref:
        raise OperationError("remove_member requires 'layer_id' and 'entity_ref'")

    layer = _find_layer(doc, layer_id)
    if layer is None:
        raise OperationError(f"layer '{layer_id}' not found")
    if layer.get("type") != "zone":
        raise OperationError(f"layer '{layer_id}' is not a zone (type={layer.get('type')!r})")

    def _matches(entry: Any) -> bool:
        return isinstance(entry, dict) and entry.get("entity_ref") == entity_ref

    # members form
    members = layer.get("members")
    if isinstance(members, list):
        kept = [m for m in members if not _matches(m)]
        if len(kept) == len(members):
            raise OperationError(f"'{entity_ref}' is not a member of '{layer_id}'")
        if not kept:
            raise OperationError(f"removing '{entity_ref}' would leave zone '{layer_id}' empty")
        layer["members"] = kept
        return

    # composition form
    comp = layer.get("composition")
    if isinstance(comp, dict) and isinstance(comp.get("operands"), list):
        operands = comp["operands"]
        kept = [o for o in operands if not _matches(o)]
        if len(kept) == len(operands):
            raise OperationError(f"'{entity_ref}' is not an operand of '{layer_id}'")
        if not kept:
            raise OperationError(f"removing '{entity_ref}' would leave zone '{layer_id}' empty")
        # Keep schema-valid: union/hull with 1 operand → convert to members.
        if len(kept) == 1 and comp.get("operation") in _HULL_OPS and "entity_ref" in kept[0]:
            del layer["composition"]
            layer["members"] = [{"entity_ref": kept[0]["entity_ref"]}]
        else:
            comp["operands"] = kept
        return

    raise OperationError(f"zone '{layer_id}' has no members or composition operands to remove from")


def _op_add_member(doc: dict[str, Any], op: dict[str, Any]) -> None:
    """Add an entity to a zone's members or composition operands.

    op = {op: "add_member", layer_id: str, entity_ref: str}
    """
    layer_id = op.get("layer_id")
    entity_ref = op.get("entity_ref")
    if not layer_id or not entity_ref:
        raise OperationError("add_member requires 'layer_id' and 'entity_ref'")

    layer = _find_layer(doc, layer_id)
    if layer is None:
        raise OperationError(f"layer '{layer_id}' not found")
    if layer.get("type") != "zone":
        raise OperationError(f"layer '{layer_id}' is not a zone (type={layer.get('type')!r})")

    def _present(entries: list[Any]) -> bool:
        return any(isinstance(e, dict) and e.get("entity_ref") == entity_ref for e in entries)

    new_entry = {"entity_ref": entity_ref}

    members = layer.get("members")
    if isinstance(members, list):
        if _present(members):
            raise OperationError(f"'{entity_ref}' is already a member of '{layer_id}'")
        members.append(new_entry)
        return

    comp = layer.get("composition")
    if isinstance(comp, dict) and isinstance(comp.get("operands"), list):
        if _present(comp["operands"]):
            raise OperationError(f"'{entity_ref}' is already an operand of '{layer_id}'")
        comp["operands"].append(new_entry)
        return

    if comp is not None:
        raise OperationError(
            f"zone '{layer_id}' composition does not take members (operation={comp.get('operation')!r})"
        )
    # Zone with neither members nor operand composition → start a members list.
    layer["members"] = [new_entry]


# Structural identity / geometry — changed only by dedicated ops, never by a patch.
_MODIFY_PROTECTED = {"id", "type", "composition", "members", "geometry"}


def _deep_merge(dst: dict[str, Any], src: dict[str, Any]) -> None:
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _deep_merge(dst[k], v)
        else:
            dst[k] = v


def _require_layer(
    doc: dict[str, Any], layer_id: Any, expect_type: str | None = None
) -> dict[str, Any]:
    if not layer_id:
        raise OperationError("operation requires 'layer_id'")
    layer = _find_layer(doc, layer_id)
    if layer is None:
        raise OperationError(f"layer '{layer_id}' not found")
    if expect_type and layer.get("type") != expect_type:
        raise OperationError(
            f"layer '{layer_id}' is not a {expect_type} (type={layer.get('type')!r})"
        )
    return layer


def _apply_layer_patch(layer: dict[str, Any], patch: Any) -> None:
    if not isinstance(patch, dict):
        raise OperationError("the operation requires a 'patch' object")
    protected = _MODIFY_PROTECTED & set(patch)
    if protected:
        raise OperationError(
            f"cannot change protected fields {sorted(protected)} via a patch "
            "(use a dedicated operation)"
        )
    _deep_merge(layer, patch)


def _op_modify_layer(doc: dict[str, Any], op: dict[str, Any]) -> None:
    """Merge a patch into a layer's presentation/params (style, typography,
    label, subtype, …). Cannot touch structural fields (_MODIFY_PROTECTED).
    op = {op: "modify_layer", layer_id, patch}"""
    _apply_layer_patch(_require_layer(doc, op.get("layer_id")), op.get("patch"))


def _op_modify_arrow(doc: dict[str, Any], op: dict[str, Any]) -> None:
    """Modify a line layer's arrow/style. op = {op: "modify_arrow", layer_id, patch}"""
    _apply_layer_patch(_require_layer(doc, op.get("layer_id"), expect_type="line"), op.get("patch"))


def _op_modify_annotation(doc: dict[str, Any], op: dict[str, Any]) -> None:
    """Modify an annotation layer's contents/position.
    op = {op: "modify_annotation", layer_id, patch}"""
    _apply_layer_patch(
        _require_layer(doc, op.get("layer_id"), expect_type="annotation"), op.get("patch")
    )


def _op_create_layer(doc: dict[str, Any], op: dict[str, Any]) -> None:
    """Append a new, fully-specified layer to the map.

    op = {op: "create_layer", layer: {id, type, ...}}
    The new layer's id must be unique. Full schema validity is checked
    downstream by validate_document; here we guard id/type and uniqueness.
    """
    layer = op.get("layer")
    if not isinstance(layer, dict):
        raise OperationError("create_layer requires a 'layer' object")
    lid = layer.get("id")
    ltype = layer.get("type")
    if not lid or not ltype:
        raise OperationError("the new layer needs an 'id' and a 'type'")
    map_region = doc.get("map_region")
    if not isinstance(map_region, dict):
        raise OperationError("document has no map_region")
    if _find_layer(doc, lid) is not None:
        raise OperationError(f"a layer with id '{lid}' already exists")
    map_region.setdefault("layers", []).append(layer)


def _op_delete_layer(doc: dict[str, Any], op: dict[str, Any]) -> None:
    """Remove a layer by id. op = {op: "delete_layer", layer_id: str}"""
    layer_id = op.get("layer_id")
    if not layer_id:
        raise OperationError("delete_layer requires 'layer_id'")
    layers = (doc.get("map_region") or {}).get("layers")
    if not isinstance(layers, list):
        raise OperationError("document has no layers")
    for i, layer in enumerate(layers):
        if isinstance(layer, dict) and layer.get("id") == layer_id:
            del layers[i]
            return
    raise OperationError(f"layer '{layer_id}' not found")


def _op_apply_class(doc: dict[str, Any], op: dict[str, Any]) -> None:
    """Swap the document's cartographic class (theme + disambiguation defaults).
    op = {op: "apply_class", class: "gesta-core/...@x.y"}"""
    class_id = op.get("class") or op.get("class_id")
    if not class_id:
        raise OperationError("apply_class requires 'class'")
    doc["class"] = class_id


def _op_change_view(doc: dict[str, Any], op: dict[str, Any]) -> None:
    """Deep-merge a patch into map_region.basemap (extent/projection/substrate…).
    op = {op: "change_view", patch: {<basemap fields>}}"""
    patch = op.get("patch")
    if not isinstance(patch, dict):
        raise OperationError("change_view requires a 'patch' object")
    map_region = doc.get("map_region")
    if not isinstance(map_region, dict):
        raise OperationError("document has no map_region")
    _deep_merge(map_region.setdefault("basemap", {}), patch)


def _op_set_disambiguation(doc: dict[str, Any], op: dict[str, Any]) -> None:
    """Set a contested entity's disambiguation mode (disambiguation_state is a
    flat entity_id → mode_id mapping). op = {op: "set_disambiguation", entity_id, mode_id}"""
    entity_id = op.get("entity_id") or op.get("territory")
    mode_id = op.get("mode_id") or op.get("mode")
    if not entity_id or not mode_id:
        raise OperationError("set_disambiguation requires 'entity_id' and 'mode_id'")
    state = doc.setdefault("disambiguation_state", {})
    if not isinstance(state, dict):
        raise OperationError("disambiguation_state is not a mapping")
    state[entity_id] = mode_id


# Canonical operation set — aligned with format-spec/v1/map.schema.json operation enum.
_OP_HANDLERS: dict[str, Callable[[dict[str, Any], dict[str, Any]], None]] = {
    "create_layer": _op_create_layer,
    "modify_layer": _op_modify_layer,
    "delete_layer": _op_delete_layer,
    "add_member": _op_add_member,
    "remove_member": _op_remove_member,
    "modify_arrow": _op_modify_arrow,
    "modify_annotation": _op_modify_annotation,
    "change_view": _op_change_view,
    "apply_class": _op_apply_class,
    "set_disambiguation": _op_set_disambiguation,
}

#: Operation types the engine can currently apply (for introspection / AI schema).
OPERATION_TYPES: list[str] = sorted(_OP_HANDLERS)


def apply_operations(
    doc: dict[str, Any],
    ops: list[dict[str, Any]],
    *,
    copy: bool = True,
) -> ApplyResult:
    """Apply a list of typed operations to a DSL document.

    Args:
        doc: the DSL document (map).
        ops: list of operation objects, each `{op: <type>, ...}`.
        copy: if True (default) the input doc is not mutated; the result holds a
            new document.

    Returns:
        ApplyResult(doc, results). Each op is applied independently — a rejected
        op does not stop the others (graceful degradation). The result document
        is intended to stay schema-valid; callers should still validate_document()
        before rendering.
    """
    work = deepcopy(doc) if copy else doc
    results: list[OpResult] = []
    for op in ops:
        if not isinstance(op, dict) or "op" not in op:
            results.append(OpResult(op, "rejected", "operation missing 'op' field"))
            continue
        handler = _OP_HANDLERS.get(op["op"])
        if handler is None:
            results.append(OpResult(op, "rejected", f"unknown operation '{op['op']}'"))
            continue
        try:
            handler(work, op)
            results.append(OpResult(op, "applied"))
        except OperationError as e:
            results.append(OpResult(op, "rejected", str(e)))
    return ApplyResult(work, results)

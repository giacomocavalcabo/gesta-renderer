"""Test del registry."""

from __future__ import annotations

import pytest

from gesta_renderer.registry import QualifiedId, Registry, RegistryError


def test_qualified_id_parse():
    q = QualifiedId.parse("gesta-core/continental-narrative@1.0")
    assert q.namespace == "gesta-core"
    assert q.name == "continental-narrative"
    assert q.version == "1.0"
    assert str(q) == "gesta-core/continental-narrative@1.0"


def test_qualified_id_parse_with_patch():
    q = QualifiedId.parse("gesta-core/foo@1.2.3")
    assert q.version == "1.2.3"


def test_qualified_id_invalid():
    with pytest.raises(RegistryError, match="invalido"):
        QualifiedId.parse("not-a-valid-id")


def test_registry_resolve_class():
    r = Registry()
    doc = r.resolve_class("gesta-core/continental-narrative@1.0")
    assert doc["id"] == "continental-narrative"
    assert doc["format_type"] == "class"


def test_registry_resolve_schema():
    r = Registry()
    doc = r.resolve_schema("gesta-core/battle-tactical@1.0")
    assert doc["id"] == "battle-tactical"
    assert doc["format_type"] == "schema"


def test_registry_list_classes():
    r = Registry()
    classes = r.list_classes("gesta-core")
    names = {c.name for c in classes}
    assert names == {
        "bare",
        "generic-analytic",
        "continental-narrative",
        "critical-positioned",
        "clinical-precise",
        "classical-didactic",
    }


def test_registry_list_schemas():
    r = Registry()
    schemas = r.list_schemas("gesta-core")
    names = {s.name for s in schemas}
    assert names == {
        "battle-tactical",
        "factional-allegiance",
        "influence-network",
        "infrastructure-network",
        "territorial-control",
    }


def test_registry_resolve_nonexistent():
    r = Registry()
    with pytest.raises(RegistryError, match="non trovato"):
        r.resolve_class("gesta-core/nonexistent-class@1.0")


def test_registry_load_substrates():
    r = Registry()
    terr = r.load_substrate_disputed_territories()
    assert len(terr["territories"]) == 20

    topo = r.load_substrate_contested_toponyms()
    assert len(topo["toponyms"]) == 10

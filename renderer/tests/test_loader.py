"""Test del loader YAML."""

from __future__ import annotations

from pathlib import Path

import pytest

from gesta_renderer.loader import LoaderError, detect_format_type, load_yaml

FIXTURES = Path(__file__).parent / "fixtures"


def test_load_minimal_map():
    doc = load_yaml(FIXTURES / "minimal.gesta.yaml")
    assert doc["gesta_version"] == "1.0"
    assert doc["format_type"] == "map"
    assert doc["id"] == "doc-test-minimal-2026-05-13"


def test_detect_format_type():
    doc = load_yaml(FIXTURES / "minimal.gesta.yaml")
    assert detect_format_type(doc) == "map"


def test_detect_format_type_missing():
    with pytest.raises(LoaderError, match="format_type"):
        detect_format_type({"gesta_version": "1.0"})


def test_load_nonexistent():
    with pytest.raises(LoaderError, match="non trovato"):
        load_yaml("/tmp/definitely-does-not-exist.yaml")


def test_load_class_file():
    """Test loading di una classe gesta-core dal registry."""
    repo_root = Path(__file__).resolve().parent.parent.parent
    class_path = (
        repo_root
        / "registry"
        / "classes"
        / "gesta-core"
        / "continental-narrative@1.0.gesta-class.yaml"
    )
    doc = load_yaml(class_path)
    assert doc["format_type"] == "class"
    assert doc["id"] == "continental-narrative"
    assert doc["namespace"] == "gesta-core"

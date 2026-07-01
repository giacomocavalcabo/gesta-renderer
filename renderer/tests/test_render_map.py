"""Tests for the unified render pipeline entrypoint render_map() (ADR 0014).

Gate G0.1: render_map() produces a figure from a real example map, accepts the
three source forms (path / YAML text / dict), and fails loudly at the right
stage on bad input.

Distinct from test_pipeline.py (which covers the Studio render_yaml_to_png path)
and test_sanitizer.py.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("MPLBACKEND", "Agg")

from gesta_renderer.loader import load_yaml
from gesta_renderer.pipeline import RenderMapError, RenderMapResult, render_map

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
EXAMPLE_MAP = EXAMPLES / "russian-sphere-2022.gesta.yaml"


def _assert_good(res: RenderMapResult) -> None:
    assert isinstance(res, RenderMapResult)
    assert res.result.figure is not None
    assert res.result.layers_rendered >= 1
    for key in ("layers_rendered", "layers_skipped", "warnings", "disambig_decisions"):
        assert key in res.summary


def test_render_map_from_path():
    _assert_good(render_map(EXAMPLE_MAP))


def test_render_map_from_yaml_text():
    _assert_good(render_map(EXAMPLE_MAP.read_text(encoding="utf-8")))


def test_render_map_from_dict():
    _assert_good(render_map(load_yaml(EXAMPLE_MAP)))


def test_three_forms_agree_on_layer_count():
    """Same map via path / text / dict → identical rendered-layer count.
    Cheap proxy for the parity gate: one pipeline, one result."""
    n_path = render_map(EXAMPLE_MAP).summary["layers_rendered"]
    n_text = render_map(EXAMPLE_MAP.read_text(encoding="utf-8")).summary["layers_rendered"]
    n_dict = render_map(load_yaml(EXAMPLE_MAP)).summary["layers_rendered"]
    assert n_path == n_text == n_dict


def test_invalid_doc_raises_at_validate():
    with pytest.raises(RenderMapError) as exc:
        render_map({"format_type": "map"})  # missing class / map_region
    assert exc.value.stage in ("validate", "class")


def test_unknown_input_mode_raises():
    with pytest.raises(RenderMapError) as exc:
        render_map(EXAMPLE_MAP, input_mode="bogus")
    assert exc.value.stage == "config"


def test_ai_mode_renders_after_sanitize():
    """ADR 0014 step 0.2: ai_input.py now exists, so input_mode='ai' runs the
    sanitizer then renders. On already-valid DSL it is ~no-op and still renders."""
    res = render_map(load_yaml(EXAMPLE_MAP), input_mode="ai")
    _assert_good(res)
    assert res.sanitized is True


# ── Graceful degradation: invalid layer dropped on AI path, never on strict ───

def _doc_with_one_bad_layer() -> dict:
    return {
        "gesta_version": "1.0", "format_type": "map", "id": "gd-test",
        "class": "gesta-core/continental-narrative@1.0",
        "metadata": {"title": "gd", "authors": ["t"], "publication_date": "2026-06-12",
                     "language": "it",
                     "temporal_reference": {"type": "instant", "value": "2026-06-12"}},
        "map_region": {
            "basemap": {"extent": {"bbox": [10, 40, 30, 55]},
                        "projection": {"type": "mercator", "centered_on": [20, 47]},
                        "substrate": {"base": "natural-earth-110m"},
                        "show_political_boundaries": False},
            "layers": [
                {"id": "good-marker", "type": "marker", "subtype": "city-capital",
                 "label": "Roma", "position": {"coordinates": [12.5, 41.9]}},
                {"id": "bad-marker", "type": "marker", "subtype": "TOTALLY-INVALID-SUBTYPE",
                 "label": "X", "position": {"coordinates": [20, 47]}},
            ],
        },
    }


def test_ai_path_drops_invalid_layer_instead_of_failing():
    import copy
    res = render_map(copy.deepcopy(_doc_with_one_bad_layer()), input_mode="ai")
    assert res.result.layers_rendered == 1  # good-marker survives
    # the drop is surfaced to the user (not silent)
    joined = " ".join(res.summary.get("warnings", []))
    assert "bad-marker" in joined and "scartat" in joined.lower()


def test_strict_path_still_hard_fails_on_invalid_layer():
    import copy
    with pytest.raises(RenderMapError) as exc:
        render_map(copy.deepcopy(_doc_with_one_bad_layer()), input_mode="strict")
    assert exc.value.stage == "validate"

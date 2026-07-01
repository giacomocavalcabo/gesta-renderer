"""Step 3 / ADR 0016 — the SVG render carries element ids tied to the AST.

Gate G3.1: every rendered content layer (zone/line/marker) appears in the SVG as
a <g id="<layer-id>"> group, so a click can resolve to the AST node. The PNG is
unaffected (set_gid is invisible to the raster).
"""

from __future__ import annotations

import io
import os
import re
from pathlib import Path

import pytest

os.environ.setdefault("MPLBACKEND", "Agg")

from gesta_renderer.loader import load_yaml
from gesta_renderer.pipeline import render_map

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
# Content layer types that are click targets (cartouches draw on the figure, not ax).
_CLICKABLE = {"zone", "line", "marker"}


def _svg_gids(rm) -> set[str]:
    buf = io.BytesIO()
    rm.result.figure.savefig(buf, format="svg")
    svg = buf.getvalue().decode("utf-8")
    return set(re.findall(r'<g id="([^"]+)"', svg))


def _expected_layer_ids(rm) -> set[str]:
    skipped = {s["id"] for s in rm.summary["layers_skipped"]}
    layers = (rm.doc.get("map_region") or {}).get("layers") or []
    return {
        L["id"]
        for L in layers
        if isinstance(L, dict)
        and L.get("type") in _CLICKABLE
        and L.get("id")
        and L["id"] not in skipped
    }


@pytest.mark.parametrize("name", ["russian-sphere-2022", "kashmir-loc-2026", "waterloo-schematic"])
def test_rendered_layers_appear_as_svg_groups(name):
    path = EXAMPLES / f"{name}.gesta.yaml"
    if not path.exists():
        pytest.skip(f"example {name} missing")
    rm = render_map(path, input_mode="strict")
    gids = _svg_gids(rm)
    expected = _expected_layer_ids(rm)
    assert expected, f"{name}: no clickable layers rendered (test fixture issue)"
    missing = expected - gids
    assert not missing, f"{name}: layer ids not tagged in SVG: {missing}"


def test_set_gid_does_not_break_png():
    rm = render_map(EXAMPLES / "russian-sphere-2022.gesta.yaml", input_mode="strict")
    buf = io.BytesIO()
    rm.result.figure.savefig(buf, format="png", dpi=80)
    assert buf.getvalue()[:8] == b"\x89PNG\r\n\x1a\n"

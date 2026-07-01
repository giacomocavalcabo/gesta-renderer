"""Tests for the MCP server surface (ADR 0014, Step 2).

Gate G2.x: the three tools register, validate reports bad DSL as data, and
render produces a real image — all over render_map, no engine logic of its own.
"""

from __future__ import annotations

import base64
import os
from pathlib import Path

import pytest

os.environ.setdefault("MPLBACKEND", "Agg")

pytest.importorskip("mcp")

from gesta_renderer import mcp_server as S  # noqa: E402
from gesta_renderer.loader import load_yaml  # noqa: E402

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
EXAMPLE_DOC = load_yaml(EXAMPLES / "russian-sphere-2022.gesta.yaml")


@pytest.mark.asyncio
async def test_three_tools_registered():
    names = {t.name for t in await S.mcp.list_tools()}
    assert {"render_gesta_map", "validate_gesta_map", "engine_version"} <= names


def test_engine_version():
    assert S.engine_version()["renderer_version"]


def test_validate_good_doc():
    assert S.validate_gesta_map(EXAMPLE_DOC)["valid"] is True


def test_validate_bad_doc_is_data():
    out = S.validate_gesta_map({"format_type": "map"})
    assert out["valid"] is False
    assert len(out["errors"]) >= 1


def test_render_png():
    out = S.render_gesta_map(EXAMPLE_DOC, format="png")
    assert "error" not in out
    assert out["mime"] == "image/png"
    assert base64.b64decode(out["image_base64"])[:8] == b"\x89PNG\r\n\x1a\n"
    assert out["summary"]["layers_rendered"] >= 1


def test_render_svg():
    out = S.render_gesta_map(EXAMPLE_DOC, format="svg")
    assert out["mime"] == "image/svg+xml"
    assert "<svg" in base64.b64decode(out["image_base64"]).decode("utf-8", "ignore")[:600]


def test_render_bad_doc_returns_error_not_raise():
    out = S.render_gesta_map({"format_type": "map"})
    assert "error" in out
    assert "stage" in out["error"] and "messages" in out["error"]

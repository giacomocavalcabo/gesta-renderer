"""MCP server exposing the Gesta engine (ADR 0014, Step 2).

Lets any MCP client (Claude Desktop, agents) generate Gesta DSL and render /
validate it against the real engine — a thin wrapper over render_map, with no
engine logic of its own, exactly like every other surface.

Run:
    pip install 'gesta-renderer[mcp]'
    gesta-mcp                       # stdio transport (default)

Tools:
    render_gesta_map(doc, format, dpi, input_mode, scan) -> {image_base64, mime, summary} | {error}
    validate_gesta_map(doc)                              -> {valid, errors}
    engine_version()                                     -> {renderer_version}
"""

from __future__ import annotations

import base64
import io
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP

from gesta_renderer import __version__
from gesta_renderer.pipeline import RenderMapError, render_map
from gesta_renderer.validator import validate_document

mcp = FastMCP("gesta-engine")


@mcp.tool()
def render_gesta_map(
    doc: dict[str, Any],
    format: Literal["png", "svg"] = "png",
    dpi: int = 200,
    input_mode: Literal["strict", "ai"] = "strict",
    scan: bool = True,
) -> dict[str, Any]:
    """Render a Gesta map DSL document to an image.

    Args:
        doc: a Gesta map DSL document (already-parsed object).
        format: "png" (raster) or "svg" (vector).
        dpi: raster resolution (png only).
        input_mode: "strict" assumes valid DSL; "ai" first sanitizes LLM drift.
        scan: run the contestation scanner (its errors abort the render).

    Returns {image_base64, mime, summary} on success, or {error: {stage, messages}}.
    """
    try:
        rm = render_map(doc, input_mode=input_mode, scan=scan)
    except RenderMapError as e:
        return {"error": {"stage": e.stage, "messages": e.messages}}

    fig = rm.result.figure
    buf = io.BytesIO()
    try:
        if format == "svg":
            fig.savefig(buf, format="svg", bbox_inches="tight")
            mime = "image/svg+xml"
        else:
            fig.savefig(buf, format="png", dpi=dpi, bbox_inches="tight")
            mime = "image/png"
    finally:
        # OO Figure (no pyplot registry) → reclaimed by GC, no cross-request leak.
        del fig

    return {
        "image_base64": base64.b64encode(buf.getvalue()).decode("ascii"),
        "mime": mime,
        "summary": rm.summary,
    }


@mcp.tool()
def validate_gesta_map(doc: dict[str, Any]) -> dict[str, Any]:
    """Validate a Gesta map DSL document against the schema (never raises).

    Returns {valid: bool, errors: [str]}.
    """
    report = validate_document(doc, format_type="map")
    return {"valid": report.valid, "errors": [str(e) for e in report.errors]}


@mcp.tool()
def extract_draft_from_prose(
    prose: str,
    historical: bool = False,
    class_id: str = "gesta-core/continental-narrative@1.0",
) -> dict[str, Any]:
    """Extract an editable DSL DRAFT from prose (§12.2 / C2).

    Offline heuristic extraction: geographic entities → a VALID DSL draft whose
    nodes are provenance-stamped (confidence + source span + source hash). Place
    names become entity:geo:name: (or entity:whg:name: if historical=True), to be
    materialised by geocode/WHG. The draft is a starting point — correct it via
    the typed operations. Long prose is chunked + deduped automatically.

    Returns {draft: <DSL doc>, n_markers, n_lines, source: {hash, char_count}}.
    """
    from gesta_renderer.prose_extract import extract_to_draft, source_fingerprint

    draft = extract_to_draft(prose, historical=historical, class_id=class_id)
    layers = draft["map_region"]["layers"]
    return {
        "draft": draft,
        "n_markers": sum(1 for L in layers if L["type"] == "marker"),
        "n_lines": sum(1 for L in layers if L["type"] == "line"),
        "source": source_fingerprint(prose),
    }


@mcp.tool()
def how_to(feature: str | None = None) -> dict[str, Any]:
    """Explain how to use an engine feature from within the product.

    Call with no argument to list explainable features, or with a feature name
    (e.g. "historical", "byo") for step-by-step guidance, including the live list
    of installed historical libraries and their licenses. Use this when a user
    asks for something — e.g. a historical map — and you need the path to it.
    """
    from gesta_renderer.capabilities import how_to as _how_to
    return _how_to(feature)


@mcp.tool()
def engine_version() -> dict[str, str]:
    """Return the Gesta renderer engine version."""
    return {"renderer_version": __version__}


def main() -> None:
    mcp.run()  # stdio transport


if __name__ == "__main__":
    main()

"""Headless HTTP API for the Gesta engine (ADR 0014, Step 1).

Stateless, no AI. A surface that already holds valid DSL gets a map back.
This is a THIN wrapper over `render_map` — it contains no engine logic, exactly
like every other surface. Improving the engine improves this for free.

Run:
    pip install 'gesta-renderer[api]'
    uvicorn gesta_renderer.http_api:app --port 8020      # or: gesta-serve

Endpoints:
    GET  /healthz   -> {status, renderer_version}
    POST /render    -> {image_base64, mime, summary}
    POST /validate  -> {valid, errors}
"""

from __future__ import annotations

import base64
import io
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from gesta_renderer import __version__
from gesta_renderer.pipeline import RenderMapError, render_map
from gesta_renderer.validator import validate_document

app = FastAPI(title="Gesta Engine API", version=__version__)


class RenderRequest(BaseModel):
    doc: dict[str, Any] = Field(..., description="A Gesta map DSL document.")
    format: Literal["png", "svg"] = "png"
    dpi: int = Field(default=200, ge=36, le=600)
    input_mode: Literal["strict", "ai"] = "strict"
    scan: bool = True


class RenderResponse(BaseModel):
    image_base64: str
    mime: str
    summary: dict[str, Any]


class ValidateRequest(BaseModel):
    doc: dict[str, Any]


class ValidateResponse(BaseModel):
    valid: bool
    errors: list[str]


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "renderer_version": __version__}


@app.post("/render", response_model=RenderResponse)
def render(req: RenderRequest) -> RenderResponse:
    try:
        res = render_map(req.doc, input_mode=req.input_mode, scan=req.scan)
    except RenderMapError as e:
        # Predictable engine rejection (validation/class/disambig/contestation).
        raise HTTPException(status_code=422, detail={"stage": e.stage, "messages": e.messages})

    fig = res.result.figure
    buf = io.BytesIO()
    try:
        if req.format == "svg":
            fig.savefig(buf, format="svg", bbox_inches="tight")
            mime = "image/svg+xml"
        else:
            fig.savefig(buf, format="png", dpi=req.dpi, bbox_inches="tight")
            mime = "image/png"
    finally:
        # OO Figure (no pyplot registry) → reclaimed by GC, no cross-request leak.
        del fig

    return RenderResponse(
        image_base64=base64.b64encode(buf.getvalue()).decode("ascii"),
        mime=mime,
        summary=res.summary,
    )


@app.post("/validate", response_model=ValidateResponse)
def validate(req: ValidateRequest) -> ValidateResponse:
    # Never 500 on bad DSL — report it as data.
    report = validate_document(req.doc, format_type="map")
    return ValidateResponse(valid=report.valid, errors=[str(e) for e in report.errors])


def main() -> None:
    import uvicorn

    uvicorn.run("gesta_renderer.http_api:app", host="127.0.0.1", port=8020)


if __name__ == "__main__":
    main()

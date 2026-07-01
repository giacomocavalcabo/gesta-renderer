"""Single source of truth for the render pipeline (ADR 0014).

Every surface — CLI, Studio web app, HTTP API, MCP — calls `render_map()`.
No surface re-implements the orchestration. This is what guarantees that
improving the engine improves all branches at once.

Pipeline: parse → [sanitize if ai] → validate → resolve class → theme →
disambiguation → substrate detail → contestation scan → render → summary.

Transitional note (2026-06-08): `input_mode="ai"` will bind the AI-output
sanitizer once it is moved out of `studio/backend/render.py` into
`gesta_renderer/ai_input.py`. That move edits an existing surface file and is
deferred until the running conv_tests batch frees the working tree. Until then
`input_mode="ai"` raises a clear error if `gesta_renderer.ai_input` is absent.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

os.environ.setdefault("MPLBACKEND", "Agg")

import yaml

from gesta_renderer.disambiguation import resolve_disambiguation
from gesta_renderer.loader import load_yaml

logger = logging.getLogger(__name__)
from gesta_renderer.registry import Registry, ne_resolution_to_detail_level
from collections import Counter

from gesta_renderer.renderer import FeatureProvenance, RenderResult, render_document
from gesta_renderer.theme_resolver import resolve_theme
from gesta_renderer.validator import validate_document

# Single substrate fallback — closes the CLI(50m)/Studio(110m) drift (ADR 0014).
# Matches render_document's own internal default.
DEFAULT_NE_RESOLUTION = "110m"


class RenderMapError(ValueError):
    """Raised when the pipeline cannot produce a map (validation, class,
    disambiguation, or contestation failure). Carries human-readable messages."""

    def __init__(self, stage: str, messages: list[Any]):
        self.stage = stage
        # Coerce to str: validation/disambiguation errors may be ValidationIssue
        # objects, which must survive JSON serialization at the API boundary.
        self.messages = [str(m) for m in messages]
        shown = self.messages[:10]
        joined = "\n".join(f"- {m}" for m in shown)
        # Non-silent truncation: say how many more there are (Blocker 3).
        if len(self.messages) > len(shown):
            joined += f"\n- … e altri {len(self.messages) - len(shown)} (totale {len(self.messages)})"
        super().__init__(f"[{stage}] render_map failed:\n{joined}")


@dataclass
class RenderMapResult:
    """Everything a surface needs after a render. Surfaces present this;
    they never recompute it."""

    result: RenderResult  # matplotlib figure + counters
    summary: dict[str, Any]
    doc: dict[str, Any]  # normalized document (post-sanitize if input_mode="ai")
    class_doc: dict[str, Any]
    theme: Any
    disambiguation_report: Any = None
    contestation_report: Any = None
    sanitized: bool = False
    warnings: list[str] = field(default_factory=list)


def _parse_source(source: str | Path | dict[str, Any]) -> dict[str, Any]:
    """dict → as-is; Path → load_yaml(file); str → YAML text (safe_load)."""
    if isinstance(source, dict):
        return source
    if isinstance(source, Path):
        return load_yaml(source)
    if isinstance(source, str):
        # A short, single-line string that names an existing file → load it.
        # Otherwise treat the string as raw YAML text (the Studio passes YAML text).
        if "\n" not in source and len(source) < 512:
            try:
                p = Path(source)
                if p.exists():
                    return load_yaml(p)
            except OSError:
                pass
        doc = yaml.safe_load(source)
        if not isinstance(doc, dict):
            raise RenderMapError("parse", ["YAML source is not a top-level mapping."])
        return doc
    raise RenderMapError("parse", [f"Unsupported source type: {type(source).__name__}"])


def _layer_signatures(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Lightweight per-layer counts used to detect what the sanitizer dropped."""
    layers = ((doc.get("map_region") or {}).get("layers")) or []
    sigs: list[dict[str, Any]] = []
    for layer in layers:
        if not isinstance(layer, dict):
            continue
        comp = layer.get("composition")
        geom = layer.get("geometry")
        sigs.append({
            "id": layer.get("id"),
            "type": layer.get("type"),
            "members": len(layer.get("members") or []),
            "operands": len(comp.get("operands") or []) if isinstance(comp, dict) else 0,
            "waypoints": len(geom.get("waypoints") or []) if isinstance(geom, dict) else 0,
        })
    return sigs


def _sanitize_actions(before: list[dict], after: list[dict]) -> list[dict[str, Any]]:
    """Diff before/after layer signatures → structured record of dropped data.

    Surfaces the data loss the AI-output sanitizer would otherwise hide in logs
    (Blocker 3): removed layers and reduced member/operand/waypoint counts.
    """
    after_by = {s["id"]: s for s in after if s["id"] is not None}
    after_ids = set(after_by)
    actions: list[dict[str, Any]] = []
    for s in before:
        if s["id"] is not None and s["id"] not in after_ids:
            actions.append({"action": "removed_layer", "layer_id": s["id"], "layer_type": s["type"]})
    for s in before:
        a = after_by.get(s["id"]) if s["id"] is not None else None
        if not a:
            continue
        for k in ("members", "operands", "waypoints"):
            if a[k] < s[k]:
                actions.append({"action": f"dropped_{k}", "layer_id": s["id"], "count": s[k] - a[k]})
    # Layers without an id can still be removed — account for them by count.
    removed_with_id = sum(1 for x in actions if x["action"] == "removed_layer")
    anon_removed = (len(before) - len(after)) - removed_with_id
    if anon_removed > 0:
        actions.append({"action": "removed_layer", "layer_id": None, "count": anon_removed})
    return actions


_LAYER_IDX_RE = re.compile(r"layers\[(\d+)\]")


def _repair_invalid_layers(doc: dict[str, Any], errors: list[Any]) -> list[str]:
    """Drop layers whose index appears in a validation-error path; return their ids.

    Validation issues carry a JSON path like `$.map_region.layers[2]: ...`. We map
    those indices to layers and remove them (highest index first, so earlier indices
    stay valid). Returns the dropped layers' ids (or `#N` when unnamed) for warnings.
    Returns [] when no error is layer-scoped — the caller then hard-fails, since a
    basemap/metadata/top-level error can't be salvaged by dropping a layer.
    """
    layers = (doc.get("map_region") or {}).get("layers")
    if not isinstance(layers, list) or not layers:
        return []
    idxs: set[int] = set()
    for e in errors:
        path = getattr(e, "path", "") or ""
        for m in _LAYER_IDX_RE.finditer(str(path)):
            i = int(m.group(1))
            if 0 <= i < len(layers):
                idxs.add(i)
    if not idxs:
        return []
    dropped: list[str] = []
    for i in sorted(idxs):
        layer = layers[i]
        dropped.append(str(layer.get("id", f"#{i}")) if isinstance(layer, dict) else f"#{i}")
    for i in sorted(idxs, reverse=True):
        del layers[i]
    return dropped


def _apply_ai_sanitizer(doc: dict[str, Any]) -> tuple[bool, list[dict[str, Any]]]:
    """Apply the AI-output sanitizer if available.

    Returns (applied, actions) where `actions` records the data the sanitizer
    dropped (removed layers, dropped members/operands/waypoints) — so the loss is
    reported, not silent (Blocker 3). The sanitizer lives in
    gesta_renderer/ai_input.py (ADR 0014 step 0.2).
    """
    try:
        from gesta_renderer.ai_input import sanitize_ai_output  # type: ignore
    except ImportError as e:
        raise RenderMapError(
            "sanitize",
            [
                "input_mode='ai' requires gesta_renderer.ai_input.sanitize_ai_output, "
                "not yet migrated from studio/backend/render.py (ADR 0014 step 0.2). "
                "Use input_mode='strict' for already-valid DSL."
            ],
        ) from e
    before = _layer_signatures(doc)
    sanitize_ai_output(doc)
    actions = _sanitize_actions(before, _layer_signatures(doc))
    return True, actions


def render_map(
    source: str | Path | dict[str, Any],
    *,
    input_mode: str = "strict",  # "strict" | "ai"
    scan: bool = True,  # contestation scanner (default ON for all surfaces)
    ne_default: str = DEFAULT_NE_RESOLUTION,
    base_dir: str | None = None,  # override: directory radice per asset/geometry_source
    commercial: bool = False,  # commercial render-mode → gate NonCommercial substrate data
    session_store: dict[str, Any] | None = None,  # host-supplied uploaded GeoJSON (BYO)
) -> RenderMapResult:
    """Run the full render pipeline. The one entrypoint every surface uses.

    Args:
        source: path to a .gesta.yaml, raw YAML text, or an already-parsed doc.
        input_mode: "strict" assumes valid DSL; "ai" first runs the AI-output
            sanitizer (handles LLM drift).
        scan: run the contestation scanner; its errors abort the render.
        ne_default: single substrate-resolution fallback when the doc omits one.

    Returns:
        RenderMapResult with the matplotlib figure and a unified summary.

    Raises:
        RenderMapError at the failing stage (validation, class, disambiguation,
        contestation).
    """
    if input_mode not in ("strict", "ai"):
        raise RenderMapError("config", [f"Unknown input_mode={input_mode!r}"])

    warnings: list[str] = []
    # Derive base_dir from source path so relative geometry_source.path entries resolve.
    # If base_dir was explicitly provided (e.g. Studio passing the project assets dir), use it.
    if base_dir is None:
        pass  # will be set by path-detection below
    if isinstance(source, Path) and base_dir is None:
        base_dir = str(source.parent.resolve())
    elif isinstance(source, str) and "\n" not in source and len(source) < 512 and base_dir is None:
        try:
            p = Path(source)
            if p.exists():
                base_dir = str(p.parent.resolve())
        except OSError:
            pass

    doc = _parse_source(source)

    sanitized = False
    sanitize_actions: list[dict[str, Any]] = []
    if input_mode == "ai":
        sanitized, sanitize_actions = _apply_ai_sanitizer(doc)
        # Non-silent sanitizer loss (Blocker 3): surface dropped layers/members
        # as a warning, not just in logs.
        if sanitize_actions:
            n_removed = sum(a.get("count", 1) for a in sanitize_actions if a["action"] == "removed_layer")
            n_dropped = sum(a.get("count", 0) for a in sanitize_actions if a["action"].startswith("dropped_"))
            bits = []
            if n_removed:
                bits.append(f"{n_removed} layer rimossi")
            if n_dropped:
                bits.append(f"{n_dropped} membri/operandi/waypoint scartati")
            if bits:
                warnings.append(
                    "Sanitizer AI: " + ", ".join(bits)
                    + " (vedi summary.sanitize_actions per il dettaglio)."
                )

    if doc.get("format_type") not in (None, "map"):
        raise RenderMapError("validate", [f"format_type={doc.get('format_type')!r} is not 'map'."])

    val_report = validate_document(doc, format_type="map")
    # Graceful degradation (AI path only): rather than hard-fail the whole render
    # because one layer is invalid, drop the layer(s) named in the validation error
    # paths and re-validate. The user gets a (partial) map + a warning instead of a
    # blank error. The sanitizer (above) repairs known drift shapes; this is the
    # general safety net for the long tail it doesn't cover. Errors NOT under a
    # specific layer (basemap/metadata/top-level) can't be salvaged this way → they
    # still raise. Strict path (CLI) stays exact and never silently drops.
    if not val_report.valid and input_mode == "ai":
        repaired_ids: list[str] = []
        for _ in range(3):  # bounded: dropping a layer may surface the next one
            dropped = _repair_invalid_layers(doc, val_report.errors)
            if not dropped:
                break
            repaired_ids.extend(dropped)
            val_report = validate_document(doc, format_type="map")
            if val_report.valid:
                break
        if repaired_ids:
            warnings.append(
                f"Validazione: {len(repaired_ids)} layer non valido/i scartato/i per "
                f"salvare il render invece di fallire (id: {', '.join(repaired_ids)})."
            )
    if not val_report.valid:
        raise RenderMapError("validate", list(val_report.errors))

    registry = Registry()
    try:
        class_doc = registry.resolve_class(doc["class"])
    except Exception as e:  # noqa: BLE001 — surface-friendly message
        raise RenderMapError("class", [f"Cannot resolve class {doc.get('class')!r}: {e}"]) from e

    theme_doc = None
    if doc.get("theme"):
        try:
            theme_doc = registry.load_theme(doc["theme"])
        except Exception as e:  # noqa: BLE001 — un tema mancante non deve abortire il render
            logger.warning("Tema %r non risolto, uso il default della classe: %s", doc.get("theme"), e)
    theme = resolve_theme(class_doc, overrides=doc.get("overrides"), theme_doc=theme_doc)

    # On the AI path, repair an invalid disambiguation mode to the class default
    # (graceful) instead of hard-failing; strict path (CLI) stays exact.
    disambig_report = resolve_disambiguation(
        doc, class_doc, registry, repair_invalid=(input_mode == "ai")
    )
    if disambig_report.errors:
        raise RenderMapError("disambiguation", list(disambig_report.errors))
    warnings.extend(getattr(disambig_report, "warnings", []))

    # Substrate detail level — derived from the doc, single fallback (no 50m/110m split).
    substrate_base = (
        (doc.get("map_region") or {}).get("basemap", {}).get("substrate") or {}
    ).get("base", f"natural-earth-{ne_default}")
    ne_resolution = (
        substrate_base.removeprefix("natural-earth-")
        if substrate_base.startswith("natural-earth-")
        else ne_default
    )
    detail_level = ne_resolution_to_detail_level(ne_resolution)
    try:
        territories_data = registry.load_substrate_disputed_territories(detail_level=detail_level)
    except Exception:  # noqa: BLE001 — overlay is best-effort
        territories_data = None

    contestation_report = None
    if scan and territories_data is not None:
        from gesta_renderer.contestation_scanner import scan_contestation

        contestation_report = scan_contestation(doc, class_doc, territories_data)
        warnings.extend(contestation_report.warnings)
        if contestation_report.errors:
            raise RenderMapError("contestation", list(contestation_report.errors))

    result = render_document(
        doc,
        class_doc,
        theme,
        disambiguation_report=disambig_report,
        territories_data=territories_data,
        base_dir=base_dir,
        commercial=commercial,
        session_store=session_store,
    )
    warnings.extend(result.warnings)

    # Resolution stats (§B.11 / Blocker 3): breakdown di quante feature risolte,
    # quante saltate, e da quale provider — audit trail non-silenzioso.
    prov = result.provenance
    by_provider = dict(Counter(p.provider for p in prov))
    by_source = dict(Counter(p.source for p in prov))
    # Provenienza autoriale per-nodo (campo `source` su zone/marker/line).
    node_sources = [
        {"layer_id": lid, "source": src} for lid, src in result.node_sources
    ]
    skipped_count = sum(
        1 for w in result.warnings if "feature saltata" in w
    )

    summary = {
        "layers_rendered": result.layers_rendered,
        "layers_skipped": [
            {"id": s[0], "type": s[1], "reason": s[2]} for s in result.layers_skipped
        ],
        "sanitize_actions": sanitize_actions,
        "warnings": list(warnings),
        "enunciation": getattr(result, "enunciation", {}),
        "silences": doc.get("silences"),
        "disambig_decisions": [
            {
                "entity_id": d.entity_id,
                "mode_id": d.mode_id,
                "mode_label": getattr(d, "mode_label", None),
            }
            for d in (disambig_report.decisions if disambig_report else [])
        ],
        "contestation_warnings": (
            list(contestation_report.warnings) if contestation_report else []
        ),
        "sanitized": sanitized,
        "ne_resolution": ne_resolution,
        "attributions": list(result.attributions),
        "resolution_stats": {
            "features_resolved": len(prov),
            "features_skipped": skipped_count,
            "by_provider": by_provider,
            "by_source": by_source,
        },
        "provenance": [
            {
                "feature_id": p.feature_id,
                "entity_ref": p.entity_ref,
                "source": p.source,
                "provider": p.provider,
                "layer_id": p.layer_id,
            }
            for p in prov
        ],
        "node_sources": node_sources,
    }

    return RenderMapResult(
        result=result,
        summary=summary,
        doc=doc,
        class_doc=class_doc,
        theme=theme,
        disambiguation_report=disambig_report,
        contestation_report=contestation_report,
        sanitized=sanitized,
        warnings=warnings,
    )

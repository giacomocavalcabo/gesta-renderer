"""Public data-classes shared by the renderer pipeline.

Kept in a separate module so sub-modules (_render_data_layer, etc.) can
import them without creating a circular dependency on renderer.py.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from matplotlib.figure import Figure


@dataclass
class FeatureProvenance:
    """Provenance of a single rendered feature (§B.11 per-node).

    Tracks: which entity_ref → which substrate/provider supplied the geometry.
    Aggregated in RenderResult.provenance for resolution stats + audit.
    """

    feature_id: str   # stable gid (e.g. "flows:de-ua" or "layer-id:key")
    entity_ref: str   # original reference (e.g. "entity:DEU")
    source: str       # substrate (e.g. "natural-earth-110m", "geonames-local")
    provider: str     # provider in the cascade (e.g. "built-in", "geonames-local")
    layer_id: str     # owning layer


@dataclass
class RenderResult:
    """Result returned by render_document()."""

    figure: "Figure"
    layers_rendered: int = 0
    layers_skipped: list[tuple[str, str, str]] = field(default_factory=list)  # (id, type, reason)
    warnings: list[str] = field(default_factory=list)
    provenance: list[FeatureProvenance] = field(default_factory=list)  # §B.11 per-node
    # Provenienza autoriale per-nodo dichiarata nel DSL (campo `source` su
    # zone/marker/line). (layer_id, source) — source è str o dict. §B.11 / Blocker 3.
    node_sources: list[tuple[str, Any]] = field(default_factory=list)
    # Assi enunciation effettivi (class default + override documento), v0.6.
    enunciation: dict = field(default_factory=dict)
    # Auto-attribution strings collected from the substrate manifests whose data
    # ended up in the map (V3 — provenance enforcement). Deduped, render-ready.
    attributions: list[str] = field(default_factory=list)

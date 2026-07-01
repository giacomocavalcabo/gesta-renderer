"""Online-geocoding snapshot — materialise toponyms into the DSL (offline-pure render).

Design decision (2026-06-10): online geocoding runs ONCE here, not at render time.
This step walks point anchors (marker positions, line endpoints/waypoints), geocodes
the toponyms online (Nominatim by default, Pelias optionally — see geocoding_providers),
and rewrites the document so each resolved anchor carries explicit `coordinates` plus a
per-node `source`. The renderer never touches the network, so the core bet holds:
same DSL → same map.

Only POINT anchors are geocoded — never `zone.members` (a point cannot fill an area).

Targets:
  - explicit:  any anchor whose ref is `entity:geo:name:<query>` (always geocoded).
  - auto:      with a `resolver`, any name-bearing anchor ref (`entity:*:name:<X>`)
               that fails offline resolution → geocoded from <X>.

The caller reviews the proposals (a diff of the rewritten document) before committing;
`min_confidence` leaves low-confidence hits un-applied but still reported.
"""

from __future__ import annotations

import copy
import datetime as _dt
import re
from dataclasses import dataclass, field
from typing import Any

from gesta_renderer.geocoding_providers import parse_geo_query

# Geocoder feature kinds that denote an AREA, not a point — a marker resolving to
# one of these is almost always an extraction false-positive (a country/sea named
# in the prose, not a place to pin). Uses the geocoder's own taxonomy (data-driven),
# not a hardcoded toponym list. Straits/states/cities are deliberately NOT here
# (Bosforo→strait, Moscow→state, are legit points).
_AREA_FEATURE_KINDS = frozenset({
    "country", "continent", "sea", "ocean", "bay", "gulf", "archipelago",
})

# Verbose feature phrases that block a match: strip the leading descriptor and the
# core toponym resolves ("Stretti del Bosforo" → "Bosforo"). Only "<feature> di/del Y"
# forms — never bare "Mar Nero" (which correctly resolves to a sea and gets dropped).
_FEATURE_PREFIX_RE = re.compile(
    r"^(strett[oi]\s+(?:del|della|dei|degli|di)|golfo\s+(?:del|di)|baia\s+di|"
    r"isola\s+(?:del|di)|isole\s+(?:del|di)|penisola\s+(?:del|di)|capo\s+di|"
    r"lago\s+di|fiume\s+)\s*",
    re.IGNORECASE,
)

# Leading Italian prepositions/articles an LLM sometimes glues onto a toponym
# ("Dalla Crimea", "Verso Damasco") — strip so the core name resolves.
_LEADING_STOPWORD_RE = re.compile(
    r"^(da|dal|dai|dall[ae']|dagli|de[il]|dell[ae']|degli|nel|nei|nell[ae']|negli|"
    r"sul|sui|sull[ae']|verso|presso|a|ad|in|tra|fra|la|il|lo|le|gli|l['\s])\s+",
    re.IGNORECASE,
)


def _simplify_toponym(query: str) -> str | None:
    """A shorter query to retry when the full name doesn't resolve, or None.

    Strips a leading feature descriptor ("Stretti del Bosforo" → "Bosforo") and/or a
    leading preposition/article ("Dalla Crimea" → "Crimea"). Returns None if nothing
    changed (e.g. "Mar Nero" stays — it correctly resolves to a sea and gets dropped).
    """
    simple = _FEATURE_PREFIX_RE.sub("", query).strip()
    prev = None
    while prev != simple:  # peel stacked stopwords: "Dalla Crimea" → "Crimea"
        prev = simple
        simple = _LEADING_STOPWORD_RE.sub("", simple).strip()
    return simple if simple and simple.lower() != query.lower() else None


@dataclass
class GeocodeProposal:
    """A single proposed (or applied) geocode for one anchor."""

    layer_id: str
    location: str          # e.g. "position", "anchor_start", "waypoints[1].anchor"
    query: str             # the toponym sent to the geocoder
    original_ref: str      # the entity_ref it replaced
    lon: float
    lat: float
    display_name: str
    provider: str
    confidence: float | None = None
    applied: bool = True   # False when below min_confidence (reported, not written)
    reason: str = ""       # why not applied, if applicable


@dataclass
class GeocodeReport:
    proposals: list[GeocodeProposal] = field(default_factory=list)
    not_found: list[tuple[str, str]] = field(default_factory=list)  # (layer_id, ref)
    dropped_areas: list[tuple[str, str, str]] = field(default_factory=list)  # (layer_id, name, kind)

    @property
    def applied(self) -> list[GeocodeProposal]:
        return [p for p in self.proposals if p.applied]


# ---------------------------------------------------------------------------
# Anchor discovery
# ---------------------------------------------------------------------------


def _ref_from_anchor(value: Any) -> str | None:
    """Extract an entity_ref from a marker position / AnchorPoint, if present.

    Marker positions are `{"entity_ref": "..."}`; line AnchorPoints are a bare
    string. `{"coordinates": ...}` / bearing forms carry no ref → None.
    """
    if isinstance(value, str) and value.startswith("entity:"):
        return value
    if isinstance(value, dict) and isinstance(value.get("entity_ref"), str):
        return value["entity_ref"]
    return None


def _anchor_slots(layer: dict[str, Any]) -> list[tuple[str, dict, Any]]:
    """Yield (location_label, container, key) for every point anchor in a layer.

    Markers contribute their `position`; lines contribute anchor_start/anchor_end
    and each waypoint's `anchor`. Zone members are intentionally excluded.
    """
    slots: list[tuple[str, dict, Any]] = []
    ltype = layer.get("type")
    if ltype == "marker" and isinstance(layer.get("position"), dict):
        slots.append(("position", layer, "position"))
    elif ltype == "line":
        geom = layer.get("geometry")
        if isinstance(geom, dict):
            for k in ("anchor_start", "anchor_end"):
                if k in geom:
                    slots.append((k, geom, k))
            for i, wp in enumerate(geom.get("waypoints") or []):
                if isinstance(wp, dict) and "anchor" in wp:
                    slots.append((f"waypoints[{i}].anchor", wp, "anchor"))
    return slots


def _name_bearing_query(ref: str) -> str | None:
    """The geocodable toponym carried by a ref, or None.

    `entity:geo:name:X` / `entity:geo:X` → X (explicit online).
    `entity:<src>:name:X` → X (auto-discovery candidate).
    Other forms (ISO, slugs, ids) carry no human name → None.
    """
    q = parse_geo_query(ref)
    if q:
        return q
    body = ref[len("entity:"):] if ref.startswith("entity:") else ref
    marker = ":name:"
    idx = body.find(marker)
    if idx != -1:
        name = body[idx + len(marker):].strip()
        return name or None
    return None


def _resolves_offline(resolver, ref: str) -> bool:
    from gesta_renderer.entity_resolver import (
        EntityNotFoundError,
        EntityResolutionError,
    )
    try:
        resolver.resolve(ref)
        return True
    except (EntityNotFoundError, EntityResolutionError):
        return False
    except Exception:  # noqa: BLE001 — un resolver difettoso non deve abortire lo snapshot
        return False


def _is_target(ref: str, resolver) -> tuple[bool, str | None]:
    """(is_target, query). Explicit geo: refs always; name-bearing refs only in
    auto mode (resolver given) and only when offline resolution fails."""
    explicit = parse_geo_query(ref)
    if explicit:
        return True, explicit
    if resolver is not None:
        q = _name_bearing_query(ref)
        if q and not _resolves_offline(resolver, ref):
            return True, q
    return False, None


# ---------------------------------------------------------------------------
# Snapshot
# ---------------------------------------------------------------------------


def _coord_value(lon: float, lat: float) -> Any:
    """`[lon, lat]` as a flow-style sequence when ruamel is present, else a plain list.

    Flow style keeps the round-trip diff minimal: `coordinates: [lon, lat]` on one
    line instead of a three-line block sequence. Falls back gracefully so the
    snapshot stays usable without ruamel (PyYAML write path).
    """
    try:
        from ruamel.yaml.comments import CommentedSeq
    except ModuleNotFoundError:
        return [lon, lat]
    seq = CommentedSeq([lon, lat])
    seq.fa.set_flow_style()
    return seq


def _node_source(provider: str, query: str, display_name: str, accessed: str) -> dict:
    return {
        "name": display_name or query,
        "note": f"geocoded '{query}' via {provider}",
        "accessed": accessed,
    }


def geocode_document(
    doc: dict[str, Any],
    provider,
    *,
    resolver=None,
    accessed: str | None = None,
    min_confidence: float | None = None,
    request_delay: float = 0.0,
    drop_area_features: bool = False,
) -> tuple[dict[str, Any], GeocodeReport]:
    """Return (new_doc, report). `new_doc` is a copy with geocoded anchors rewritten
    to explicit coordinates + a per-node `source`. The input doc is not mutated.

    provider: a GeocodingProvider (NominatimProvider / PeliasProvider). Only
    `entity:geo:name:<q>` refs are sent to it; auto-discovered names are wrapped
    into that form before the call.

    drop_area_features: when True, a MARKER whose toponym resolves to an area
    (country/sea/…) is removed from the document instead of pinned — it's almost
    always an extraction false-positive. Reported in `report.dropped_areas`.
    """
    accessed = accessed or _dt.date.today().isoformat()
    new_doc = copy.deepcopy(doc)
    report = GeocodeReport()
    _call_count = 0
    _drop_layer_ids: set[int] = set()  # id() of marker layers to remove (area features)

    layers = ((new_doc.get("map_region") or {}).get("layers")) or []
    for layer in layers:
        if not isinstance(layer, dict):
            continue
        layer_id = layer.get("id", "<unnamed>")
        for location, container, key in _anchor_slots(layer):
            ref = _ref_from_anchor(container.get(key))
            if not ref:
                continue
            is_target, query = _is_target(ref, resolver)
            if not is_target or not query:
                continue

            if request_delay and _call_count:
                import time
                time.sleep(request_delay)
            _call_count += 1
            resolved = provider.resolve(f"entity:geo:name:{query}")
            if resolved is None or resolved.geometry is None:
                # Retry once with a simplified toponym ("Stretti del Bosforo" → "Bosforo").
                simple = _simplify_toponym(query)
                if simple:
                    if request_delay:
                        import time
                        time.sleep(request_delay)
                    _call_count += 1
                    resolved = provider.resolve(f"entity:geo:name:{simple}")
                if resolved is None or resolved.geometry is None:
                    report.not_found.append((layer_id, ref))
                    continue

            # Drop a MARKER that resolved to an area (country/sea/…): false-positive.
            if (
                drop_area_features
                and layer.get("type") == "marker"
                and getattr(resolved, "feature_kind", None) in _AREA_FEATURE_KINDS
            ):
                report.dropped_areas.append((layer_id, query, resolved.feature_kind))
                _drop_layer_ids.add(id(layer))
                continue

            lon, lat = resolved.geometry.x, resolved.geometry.y
            conf = resolved.confidence
            apply = True
            reason = ""
            if min_confidence is not None and conf is not None and conf < min_confidence:
                apply = False
                reason = f"confidence {conf:.2f} < soglia {min_confidence:.2f}"

            report.proposals.append(GeocodeProposal(
                layer_id=layer_id,
                location=location,
                query=query,
                original_ref=ref,
                lon=lon,
                lat=lat,
                display_name=resolved.name or query,
                provider=getattr(provider, "name", "online"),
                confidence=conf,
                applied=apply,
                reason=reason,
            ))

            if apply:
                container[key] = {"coordinates": _coord_value(lon, lat)}
                # Provenienza per-nodo: non sovrascrivere una source autoriale.
                if not layer.get("source"):
                    layer["source"] = _node_source(
                        getattr(provider, "name", "online"),
                        query, resolved.name or query, accessed,
                    )

    # Remove the marker layers flagged as area false-positives.
    if _drop_layer_ids:
        mr = new_doc.get("map_region") or {}
        mr["layers"] = [L for L in (mr.get("layers") or []) if id(L) not in _drop_layer_ids]

    return new_doc, report

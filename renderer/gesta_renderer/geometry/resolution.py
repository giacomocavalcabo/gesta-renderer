"""DSL → WGS84 resolution layer.

Bridges the DSL geometry forms (`marker.position`, `line.geometry`,
`zone.composition`) to the WGS84 coordinates / shapely geometries consumed by
the matplotlib/cartopy rendering pipeline.

All resolvers in this module:

- Take the raw DSL dict (the value of `position`, `geometry`, or `composition`).
- Take an `EntityResolver` for entity_ref → geometry lookup.
- Return WGS84 coordinates as `(lon, lat)` tuples (GeoJSON convention, same as
  the rest of the renderer) or shapely geometries; never intermediate forms.
- Raise explicit errors (`EntityResolutionError`, `CompositionError`,
  `GeometryResolutionError`) on failure — no silent failure, no `None` returns
  for "unsupported".

This module is the D4 deliverable of Linea 1. Internal building blocks live in
`geometry/geodetic.py` (Karney direct problem) and `geometry/composition.py`
(shapely union/difference).
"""

from __future__ import annotations

from typing import Any

from shapely.geometry import LineString, MultiPolygon, Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from gesta_renderer.entity_resolver import EntityResolver
from gesta_renderer.geometry.composition import (
    CompositionError,
    resolve_buffer_along_line,
    resolve_buffer_entity,
    resolve_concave_hull,
    resolve_convex_hull,
    resolve_difference,
    resolve_union,
)
from gesta_renderer.geometry.geodetic import project_point

_FIRST_WAYPOINT_MUST_ANCHOR_MSG = (
    "first waypoint of line geometry must be anchor-based (entity_ref or "
    "coordinates), not bearing+distance — there is no previous point to "
    "compute from"
)


class GeometryResolutionError(Exception):
    """Errore di risoluzione di una forma DSL a coordinate WGS84."""


def _representative_point(geom: BaseGeometry):
    """Punto rappresentativo di una geometria. Per MultiPolygon usa il largest."""
    if isinstance(geom, MultiPolygon):
        if geom.is_empty:
            raise GeometryResolutionError(
                "Cannot take representative point of empty MultiPolygon."
            )
        largest = max(geom.geoms, key=lambda p: p.area)
        return largest.representative_point()
    if geom.is_empty:
        raise GeometryResolutionError(
            f"Cannot take representative point of empty {type(geom).__name__}."
        )
    return geom.representative_point()


def resolve_marker_position(
    position: dict,
    resolver: EntityResolver,
) -> tuple[float, float]:
    """Risolve `marker.position` a `(lon, lat)` WGS84.

    Supporta le tre forme di `MarkerPosition` definite nello schema V1:

    1. `{coordinates: [lon, lat]}` — coordinate dirette
    2. `{entity_ref: "entity:..."}` — `representative_point` dell'entità risolta
    3. `{anchor: {entity_ref}, bearing, distance_m}` — projection geodetica
       (Karney direct via `project_point`) dall'anchor risolto lungo bearing
       per distance_m metri.

    Args:
        position: dict del campo `marker.position` come letto dal YAML.
        resolver: `EntityResolver` per la risoluzione di `entity_ref`.

    Returns:
        Tuple `(lon, lat)` WGS84 (convenzione shapely / GeoJSON).

    Raises:
        EntityResolutionError: un `entity_ref` non si risolve.
        GeometryResolutionError: forma DSL non riconosciuta o malformata
            (schema dovrebbe averla già rifiutata, belt-and-suspenders qui).
    """
    if "coordinates" in position:
        lon, lat = position["coordinates"]
        return float(lon), float(lat)

    if "entity_ref" in position:
        resolved = resolver.resolve(position["entity_ref"])
        rep = _representative_point(resolved.geometry)
        return float(rep.x), float(rep.y)

    if "anchor" in position:
        anchor = position["anchor"]
        if not isinstance(anchor, dict) or "entity_ref" not in anchor:
            raise GeometryResolutionError(
                f"marker.position.anchor must be an object with 'entity_ref' field, "
                f"got {anchor!r}. Expected: {{anchor: {{entity_ref: 'entity:...'}}, "
                f"bearing: <deg>, distance_m: <m>}}."
            )
        bearing = position.get("bearing")
        distance_m = position.get("distance_m")
        if bearing is None or distance_m is None:
            raise GeometryResolutionError(
                f"marker.position with 'anchor' requires both 'bearing' and "
                f"'distance_m'. Got bearing={bearing!r}, distance_m={distance_m!r}."
            )
        resolved = resolver.resolve(anchor["entity_ref"])
        rep = _representative_point(resolved.geometry)
        anchor_lon, anchor_lat = float(rep.x), float(rep.y)
        # project_point returns (lat, lon); swap to (lon, lat).
        lat2, lon2 = project_point(
            anchor_lat, anchor_lon, float(bearing), float(distance_m)
        )
        return lon2, lat2

    raise GeometryResolutionError(
        f"marker.position has no recognised form: {position!r}. "
        f"Valid forms: {{coordinates: [lon, lat]}}, {{entity_ref: 'entity:...'}}, "
        f"or {{anchor: {{entity_ref: 'entity:...'}}, bearing: <deg>, "
        f"distance_m: <m>}}."
    )


def _resolve_waypoint_anchor(
    wp: dict, idx: int, resolver: EntityResolver
) -> tuple[float, float]:
    """Risolve un waypoint anchor-based a `(lon, lat)`."""
    anchor = wp.get("anchor")
    if not isinstance(anchor, dict) or "entity_ref" not in anchor:
        raise GeometryResolutionError(
            f"waypoint {idx}: anchor must be an object with 'entity_ref' field, "
            f"got {anchor!r}."
        )
    resolved = resolver.resolve(anchor["entity_ref"])
    rep = _representative_point(resolved.geometry)
    return float(rep.x), float(rep.y)


def _resolve_anchor_point(
    value, resolver: EntityResolver
) -> tuple[float, float]:
    """Risolve un anchor_start/anchor_end (AnchorPoint, schema v1.1) a `(lon, lat)`.

    Due forme:
    - `str` EntityRef (`"entity:..."`) → `representative_point` dell'entità.
    - `{coordinates: [lon, lat]}` → coordinate dirette, nessuna entity resolution
      (per estremi di linea su punti non nominati: isole minori, mare aperto, ...).

    Raises:
        GeometryResolutionError: forma malformata.
        EntityResolutionError: un `entity_ref` non si risolve.
    """
    if isinstance(value, dict):
        if "coordinates" in value:
            coords = value["coordinates"]
            return (float(coords[0]), float(coords[1]))
        raise GeometryResolutionError(
            f"line anchor object must be {{coordinates: [lon, lat]}}, got {value!r}."
        )
    resolved = resolver.resolve(value)
    p = _representative_point(resolved.geometry)
    return (float(p.x), float(p.y))


def resolve_line_geometry(
    geometry: dict,
    resolver: EntityResolver,
) -> list[tuple[float, float]]:
    """Risolve `line.geometry` a polyline `[(lon, lat), ...]` WGS84.

    Supporta tutte e quattro le forme di `LineGeometry` dello schema V1:

    1. `{points: [[lon, lat], ...], shape}` — coordinate dirette.
    2. `{anchor_start, anchor_end, shape}` — due entity_ref; polyline è la
       coppia `[start, end]` dei rep-point.
    3. `{anchor_start, waypoints, anchor_end?, shape}` — legacy: `anchor_start`
       come entity_ref string + waypoints bearing-based; opzionalmente anchor_end.
    4. `{waypoints, shape}` — forma uniform Linea 1: waypoints eterogenei
       (anchor-based `{anchor: {entity_ref}}` o bearing-based
       `{bearing_from_previous|bearing_from_start, distance_m}`) liberamente
       mescolati. Il **primo** waypoint MUST essere anchor-based — vincolo
       enforced a runtime con messaggio esplicito.

    Args:
        geometry: dict del campo `line.geometry`.
        resolver: `EntityResolver`.

    Returns:
        Polyline come lista di `(lon, lat)` WGS84. Lunghezza ≥ 2.

    Raises:
        EntityResolutionError: un `entity_ref` non si risolve.
        GeometryResolutionError: forma malformata, vincolo violato, o numero
            di punti insufficiente.
    """
    if "points" in geometry:
        pts = geometry["points"]
        if len(pts) < 2:
            raise GeometryResolutionError(
                f"line.geometry.points must have at least 2 entries, got {len(pts)}."
            )
        return [(float(p[0]), float(p[1])) for p in pts]

    has_waypoints = "waypoints" in geometry
    has_anchor_start = "anchor_start" in geometry

    if has_anchor_start and not has_waypoints:
        # Forma 2 — anchor_start + anchor_end.
        if "anchor_end" not in geometry:
            raise GeometryResolutionError(
                f"line.geometry has 'anchor_start' but neither 'anchor_end' "
                f"nor 'waypoints': {geometry!r}"
            )
        start = _resolve_anchor_point(geometry["anchor_start"], resolver)
        end = _resolve_anchor_point(geometry["anchor_end"], resolver)
        return [start, end]

    if has_anchor_start and has_waypoints:
        # Forma 3 (legacy) — anchor_start entity_ref + waypoints bearing-based.
        start_lon, start_lat = _resolve_anchor_point(geometry["anchor_start"], resolver)
        points: list[tuple[float, float]] = [(start_lon, start_lat)]
        prev_lon, prev_lat = start_lon, start_lat
        for i, wp in enumerate(geometry["waypoints"]):
            if not isinstance(wp, dict):
                raise GeometryResolutionError(
                    f"waypoint {i} is not an object: {wp!r}"
                )
            if "anchor" in wp:
                raise GeometryResolutionError(
                    f"waypoint {i}: legacy form (anchor_start + waypoints) "
                    f"supports only bearing-based waypoints. For mixed "
                    f"anchor/bearing chains use form 4 (uniform waypoints, "
                    f"no anchor_start)."
                )
            distance_m = wp.get("distance_m")
            if distance_m is None:
                raise GeometryResolutionError(
                    f"waypoint {i}: bearing-based waypoint requires 'distance_m'."
                )
            if "bearing_from_previous" in wp:
                bearing = wp["bearing_from_previous"]
                ref_lat, ref_lon = prev_lat, prev_lon
            elif "bearing_from_start" in wp:
                bearing = wp["bearing_from_start"]
                ref_lat, ref_lon = start_lat, start_lon
            else:
                raise GeometryResolutionError(
                    f"waypoint {i}: bearing-based waypoint requires "
                    f"'bearing_from_previous' or 'bearing_from_start'."
                )
            lat2, lon2 = project_point(
                ref_lat, ref_lon, float(bearing), float(distance_m)
            )
            points.append((lon2, lat2))
            prev_lon, prev_lat = lon2, lat2
        if "anchor_end" in geometry:
            points.append(_resolve_anchor_point(geometry["anchor_end"], resolver))
        return points

    if has_waypoints:
        # Forma 4 — uniform waypoints (Linea 1 target).
        waypoints = geometry["waypoints"]
        if len(waypoints) < 2:
            raise GeometryResolutionError(
                f"line.geometry.waypoints (uniform form) must have at least 2 "
                f"entries, got {len(waypoints)}."
            )
        first = waypoints[0]
        if not isinstance(first, dict) or "anchor" not in first:
            raise GeometryResolutionError(_FIRST_WAYPOINT_MUST_ANCHOR_MSG)
        first_lon, first_lat = _resolve_waypoint_anchor(first, 0, resolver)
        points = [(first_lon, first_lat)]
        prev_lon, prev_lat = first_lon, first_lat
        for i, wp in enumerate(waypoints[1:], start=1):
            if not isinstance(wp, dict):
                raise GeometryResolutionError(
                    f"waypoint {i} is not an object: {wp!r}"
                )
            if "anchor" in wp:
                lon, lat = _resolve_waypoint_anchor(wp, i, resolver)
            else:
                distance_m = wp.get("distance_m")
                if distance_m is None:
                    raise GeometryResolutionError(
                        f"waypoint {i}: bearing-based waypoint requires 'distance_m'."
                    )
                if "bearing_from_previous" in wp:
                    bearing = wp["bearing_from_previous"]
                    ref_lat, ref_lon = prev_lat, prev_lon
                elif "bearing_from_start" in wp:
                    bearing = wp["bearing_from_start"]
                    ref_lat, ref_lon = first_lat, first_lon
                else:
                    raise GeometryResolutionError(
                        f"waypoint {i}: bearing-based waypoint requires "
                        f"'bearing_from_previous' or 'bearing_from_start'."
                    )
                lat, lon = project_point(
                    ref_lat, ref_lon, float(bearing), float(distance_m)
                )
            points.append((lon, lat))
            prev_lon, prev_lat = lon, lat
        return points

    raise GeometryResolutionError(
        f"line.geometry has no recognised form: {geometry!r}. "
        f"Valid forms: {{points}}, {{anchor_start, anchor_end}}, "
        f"{{anchor_start, waypoints}}, or {{waypoints}}."
    )


def resolve_zone_geometry(
    zone_layer: dict,
    resolver: EntityResolver,
) -> list[BaseGeometry]:
    """Risolve un `zone` Layer a lista di geometrie shapely WGS84.

    Supporta le due forme di zone:

    - `members`: lista di entity_ref / region. Ritorna lista di geometrie
      risolte, una per member. La caratteristica di "lista" preserva il
      pattern di rendering esistente (ogni member disegnato come patch
      separato, eventuali sovrapposizioni visibili).
    - `composition`: operation `union` o `difference` con operands.
      Ritorna lista con un singolo elemento — la `MultiPolygon` risultante
      dall'operazione spaziale (già normalizzata da `composition.py`).
      L'operando è disegnato come patch unico.

    Le due forme sono mutuamente esclusive nello schema (oneOf top-level
    di `ZoneLayer`); questa funzione verifica anche a runtime e solleva
    `GeometryResolutionError` se entrambi presenti (belt-and-suspenders).

    Note: il modulo `composition.py` riceve `entity_refs: Iterable[str]`
    DSL-agnostic; questo wrapper estrae le stringhe dai dict-operandi
    `{entity_ref: "..."}` come da contract di quel modulo.

    Args:
        zone_layer: dict del Layer `type: zone`.
        resolver: `EntityResolver`.

    Returns:
        Lista di geometrie shapely.

    Raises:
        EntityResolutionError: un `entity_ref` non si risolve (path composition).
        CompositionError: operando non areale / vuoto (path composition).
        GeometryResolutionError: zone malformata (XOR violato, region non
            implementata, forma sconosciuta).
    """
    has_members = "members" in zone_layer
    has_composition = "composition" in zone_layer

    if has_members and has_composition:
        zone_id = zone_layer.get("id", "?")
        raise GeometryResolutionError(
            f"Zone {zone_id!r}: 'members' and 'composition' are mutually "
            f"exclusive (schema oneOf). A zone uses members OR composition, "
            f"not both."
        )

    if has_composition:
        comp = zone_layer["composition"]
        operation = comp.get("operation")
        operands = comp.get("operands") or []
        refs = [op["entity_ref"] for op in operands if "entity_ref" in op]
        if len(refs) != len(operands):
            raise GeometryResolutionError(
                f"Zone {zone_layer.get('id', '?')!r}.composition: every "
                f"operand must have 'entity_ref'. Got: {operands!r}"
            )
        if operation == "union":
            return [resolve_union(refs, resolver)]
        if operation == "difference":
            return [resolve_difference(refs, resolver)]
        raise GeometryResolutionError(
            f"Zone {zone_layer.get('id', '?')!r}.composition.operation: "
            f"unknown operation {operation!r}. Valid: 'union', 'difference'."
        )

    if has_members:
        geoms: list[BaseGeometry] = []
        for i, m in enumerate(zone_layer["members"]):
            if "entity_ref" in m:
                resolved = resolver.resolve(m["entity_ref"])
                geoms.append(resolved.geometry)
            elif "region" in m:
                raise GeometryResolutionError(
                    f"Zone member [{i}] with 'region: {m.get('region')!r}': "
                    f"region substrate not yet implemented. Use entity_ref "
                    f"or composition until V0.3 region substrate is wired."
                )
            else:
                raise GeometryResolutionError(
                    f"Zone member [{i}] has neither 'entity_ref' nor "
                    f"'region': {m!r}"
                )
        return geoms

    raise GeometryResolutionError(
        f"Zone {zone_layer.get('id', '?')!r} has neither 'members' nor "
        f"'composition'."
    )


# ---------------------------------------------------------------------------
# Linea 3 D4 — Intra-document layer references + dispatch nuove operations
#
# LayerResolver: traversal DAG con memoization e cycle detection.
# Supporta `ref:layer-id` come operando di composition (Linea 3) in addition
# a `entity_ref:...` (Linea 1+2). Risolve refs ai zone (geometria areale) e
# ai line (LineString per buffer-along-line).
#
# Pattern: il chiamante (renderer dispatch) costruisce un LayerResolver al
# start del render con il layer index del documento + l'EntityResolver, poi
# chiama `layer_resolver.resolve_zone_layer(zone)` per ottenere la lista
# di geometrie areali della zone (con tutti i refs risolti ricorsivamente).
# ---------------------------------------------------------------------------


class LayerResolver:
    """Resolver layer-aware con DAG traversal + cycle detection.

    Args:
        layers: lista dei layer del documento (sequenza ordine top-level).
        entity_resolver: `EntityResolver` per i lookup `entity_ref`.

    Usage:
        layer_resolver = LayerResolver(map_doc["map_region"]["layers"], entity_resolver)
        geoms = layer_resolver.resolve_zone_layer(zone_layer)

    Pattern simmetrico a Linea 1 entity_resolver, ma estende a refs intra-doc.
    Memoization per layer_id; cycle detection via "in_progress" set.
    """

    def __init__(
        self,
        layers: list[dict[str, Any]],
        entity_resolver: EntityResolver,
    ):
        self._layers_by_id: dict[str, dict[str, Any]] = {
            layer["id"]: layer for layer in layers if "id" in layer
        }
        self._entity_resolver = entity_resolver
        self._cache: dict[str, BaseGeometry] = {}
        self._in_progress: set[str] = set()

    # ----- public ----------------------------------------------------------

    def resolve_zone_layer(self, zone_layer: dict[str, Any]) -> list[BaseGeometry]:
        """Risolve un zone layer a lista di geometrie areali.

        Compatibile con `resolve_zone_geometry()` legacy ma supporta:
        - operands con `ref:layer-id` intra-doc (Linea 3)
        - operation `convex-hull`, `concave-hull`, `intersect` (Linea 3)
        - operation `buffer-along-line` con `line_ref` (Linea 3)
        """
        has_members = "members" in zone_layer
        has_composition = "composition" in zone_layer
        if has_members and has_composition:
            zone_id = zone_layer.get("id", "?")
            raise GeometryResolutionError(
                f"Zone {zone_id!r}: 'members' and 'composition' are mutually "
                f"exclusive (schema oneOf)."
            )
        if has_composition:
            return [self._resolve_composition(zone_layer)]
        if has_members:
            geoms: list[BaseGeometry] = []
            for i, m in enumerate(zone_layer["members"]):
                if "entity_ref" in m:
                    resolved = self._entity_resolver.resolve(m["entity_ref"])
                    geoms.append(resolved.geometry)
                elif "region" in m:
                    raise GeometryResolutionError(
                        f"Zone member [{i}] with 'region: {m.get('region')!r}': "
                        f"region substrate not yet implemented."
                    )
                else:
                    raise GeometryResolutionError(
                        f"Zone member [{i}] has neither 'entity_ref' nor 'region'."
                    )
            return geoms
        raise GeometryResolutionError(
            f"Zone {zone_layer.get('id', '?')!r} has neither 'members' nor "
            f"'composition'."
        )

    # ----- internals -------------------------------------------------------

    def _resolve_composition(self, zone_layer: dict[str, Any]) -> BaseGeometry:
        """Dispatch sulle 6 operations + risoluzione operands."""
        comp = zone_layer["composition"]
        operation = comp.get("operation")
        zone_id = zone_layer.get("id", "?")

        if operation == "buffer-along-line":
            line_ref = comp.get("line_ref")
            if not line_ref:
                raise GeometryResolutionError(
                    f"Zone {zone_id!r}.composition: buffer-along-line richiede line_ref."
                )
            line_geom = self._resolve_line_ref(line_ref)
            distance_m = comp.get("distance_m")
            side = comp.get("side", "both")
            return resolve_buffer_along_line(line_geom, float(distance_m), side)

        # Tutte le altre operations usano operands
        operands = comp.get("operands") or []

        # buffer richiede esattamente 1 operando — deve essere dispatchato
        # prima del guard ≥2 che vale solo per le altre operations.
        if operation == "buffer":
            if len(operands) != 1:
                raise GeometryResolutionError(
                    f"Zone {zone_id!r}.composition.buffer: requires exactly 1 operand, "
                    f"got {len(operands)}."
                )
            distance_m = comp.get("distance_m")
            if distance_m is None:
                raise GeometryResolutionError(
                    f"Zone {zone_id!r}.composition.buffer: distance_m is required."
                )
            geom = self._resolve_operand(operands[0])
            return resolve_buffer_entity(geom, float(distance_m))

        if len(operands) < 2:
            raise GeometryResolutionError(
                f"Zone {zone_id!r}.composition.{operation}: requires ≥2 operands, got {len(operands)}."
            )

        if operation == "union":
            # Linea 1 backward-compat: usa Iterable[str] API se TUTTI entity_ref,
            # altrimenti pre-risolve a geometries con LayerResolver.
            return self._resolve_union_or_diff(operands, "union")
        if operation == "difference":
            return self._resolve_union_or_diff(operands, "difference")
        if operation == "convex-hull":
            geometries = [self._resolve_operand(op) for op in operands]
            return resolve_convex_hull(geometries)
        if operation == "concave-hull":
            alpha = comp.get("alpha", 0.5)
            geometries = [self._resolve_operand(op) for op in operands]
            return resolve_concave_hull(geometries, alpha=float(alpha))
        if operation == "intersect":
            geometries = [self._resolve_operand(op) for op in operands]
            return self._resolve_intersect(geometries)

        raise GeometryResolutionError(
            f"Zone {zone_id!r}.composition.operation: unknown {operation!r}. "
            f"Valid: union, difference, convex-hull, concave-hull, "
            f"buffer-along-line, buffer, intersect."
        )

    def _resolve_union_or_diff(self, operands: list[dict], op: str) -> BaseGeometry:
        """Union/difference: pre-resolve operandi a entity_refs strings (per
        compat con composition.resolve_union/_difference API Linea 1), o
        a geometrie pre-risolte se ci sono ref intra-doc."""
        # Se tutti operandi sono entity_ref strings, usa API Linea 1 (string-based)
        if all("entity_ref" in op_ for op_ in operands):
            refs = [op_["entity_ref"] for op_ in operands]
            if op == "union":
                return resolve_union(refs, self._entity_resolver)
            return resolve_difference(refs, self._entity_resolver)
        # Mix entity_ref + ref: pre-resolve to geometries + unary_union/difference manuale
        geometries = [self._resolve_operand(op_) for op_ in operands]
        if op == "union":
            return unary_union(geometries)
        # difference: primary - union(others)
        primary = geometries[0]
        if len(geometries) == 1:
            return primary
        to_subtract = unary_union(geometries[1:])
        return primary.difference(to_subtract)

    def _resolve_intersect(self, geometries: list[BaseGeometry]) -> BaseGeometry:
        """Intersect di N geometries (riduzione pair-wise)."""
        from functools import reduce
        result = reduce(lambda a, b: a.intersection(b), geometries)
        return result

    def _resolve_operand(self, operand: dict[str, Any]) -> BaseGeometry:
        """Risolve un operando (entity_ref, ref:layer-id, o coordinates) a geometry."""
        if "entity_ref" in operand:
            resolved = self._entity_resolver.resolve(operand["entity_ref"])
            return resolved.geometry
        if "coordinates" in operand:
            # Raw [lon, lat] point operand (v1.10). Meaningful for buffer (ring around
            # the point) and convex-/concave-hull (free area from a point cloud) when
            # the location is not a named substrate entity.
            from shapely.geometry import Point

            lon, lat = operand["coordinates"]
            return Point(float(lon), float(lat))
        if "ref" in operand:
            ref_value = operand["ref"]
            if not ref_value.startswith("ref:"):
                raise GeometryResolutionError(
                    f"Operand ref {ref_value!r} must start with 'ref:'."
                )
            layer_id = ref_value[len("ref:"):]
            return self._resolve_layer_ref(layer_id)
        raise GeometryResolutionError(
            f"Operand must have 'entity_ref' or 'ref'. Got: {operand!r}"
        )

    def _resolve_line_ref(self, line_ref: str) -> BaseGeometry:
        """Risolve un line_ref (`ref:layer-id`) a LineString WGS84.

        Validazione type=line PRIMA del lookup memoized (per dare errore
        chiaro line vs non-line), poi delega a `_resolve_layer_ref` che
        memoizza.
        """
        if not line_ref.startswith("ref:"):
            raise GeometryResolutionError(
                f"line_ref {line_ref!r} must start with 'ref:'."
            )
        layer_id = line_ref[len("ref:"):]
        if layer_id not in self._layers_by_id:
            raise GeometryResolutionError(
                f"line_ref points to layer {layer_id!r} not found in document. "
                f"Available layers: {sorted(self._layers_by_id.keys())}"
            )
        layer = self._layers_by_id[layer_id]
        if layer.get("type") != "line":
            raise GeometryResolutionError(
                f"line_ref {line_ref!r} must point to a layer of type 'line', "
                f"got type={layer.get('type')!r}."
            )
        return self._resolve_layer_ref(layer_id)

    def _resolve_layer_ref(self, layer_id: str) -> BaseGeometry:
        """Risolve un layer ref a geometry, con cycle detection + memoization."""
        if layer_id in self._cache:
            return self._cache[layer_id]
        if layer_id in self._in_progress:
            chain = list(self._in_progress) + [layer_id]
            raise GeometryResolutionError(
                f"Cycle detected in layer refs: {' → '.join(chain)}. Layers "
                f"cannot reference themselves transitively."
            )
        if layer_id not in self._layers_by_id:
            raise GeometryResolutionError(
                f"Layer ref to {layer_id!r}: layer not found in document. "
                f"Available: {sorted(self._layers_by_id.keys())}"
            )
        self._in_progress.add(layer_id)
        try:
            layer = self._layers_by_id[layer_id]
            ltype = layer.get("type")
            if ltype == "zone":
                geoms = self.resolve_zone_layer(layer)
                geom = unary_union(geoms) if geoms else MultiPolygon()
            elif ltype == "line":
                points = resolve_line_geometry(layer["geometry"], self._entity_resolver)
                geom = LineString(points)
            elif ltype == "marker":
                lon, lat = resolve_marker_position(layer["position"], self._entity_resolver)
                geom = Point(lon, lat)
            else:
                raise GeometryResolutionError(
                    f"Layer ref {layer_id!r}: type {ltype!r} not supported as ref "
                    f"target. Use zone/line/marker."
                )
            self._cache[layer_id] = geom
            return geom
        finally:
            self._in_progress.discard(layer_id)

"""Spatial composition resolver — union / difference of entity geometries.

The DSL `zone.composition` form expresses a zone as a spatial operation over
the geometries of other entities:

    zone:
      composition:
        operation: union | difference
        operands:
          - { entity_ref: "entity:RU" }
          - { entity_ref: "entity:BY" }
          - ...

This module is **DSL-agnostic** at the interface level: `resolve_union` and
`resolve_difference` accept `entity_refs: Iterable[str]`, i.e. plain strings
pre-extracted from the DSL operands. The caller (D4 resolver integration in
`entity_resolver`) is responsible for unwrapping the operand dicts:

    refs = [op["entity_ref"] for op in zone_layer["composition"]["operands"]]
    geom = resolve_union(refs, resolver)

Keeping the dict-shape knowledge in the resolver layer (not here) preserves
separation of concerns: if the operand schema gains optional fields later
(e.g. `weight`, `as_role`), only the resolver unwrap needs updating, not the
spatial-composition primitives.

This module resolves each operand's entity_ref via `EntityResolver`, then
applies the requested operation via shapely. The result is always normalised
to a `MultiPolygon` so the downstream rendering pipeline sees a uniform type.

Errors are explicit (no silent failure):

- An operand that fails to resolve raises `EntityResolutionError` (re-thrown
  from `EntityResolver.resolve`).
- An operand that resolves to a non-areal geometry (Point, LineString, ...)
  raises `CompositionError`.
- A `difference` whose primary operand is non-areal raises `CompositionError`
  on the primary, same as any other operand.
- An empty result (e.g. `A - A`) is returned as an empty `MultiPolygon` —
  the caller decides whether that is an error in the document.
"""

from __future__ import annotations

from typing import Iterable

from pyproj import CRS, Transformer
from shapely import concave_hull as _shapely_concave_hull
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import transform as shapely_transform
from shapely.ops import unary_union

from gesta_renderer.entity_resolver import EntityResolver

_AREAL_TYPES = (Polygon, MultiPolygon)
_LINE_TYPES = (LineString, MultiLineString)
_WGS84 = CRS.from_epsg(4326)


class CompositionError(Exception):
    """Errore di composizione spaziale (operandi non-areali, risultato invalido)."""


def _resolve_areal(entity_ref: str, resolver: EntityResolver) -> BaseGeometry:
    """Risolve un entity_ref a una geometria areale.

    Raises:
        EntityResolutionError: l'entity_ref non si risolve (propagato dal resolver).
        CompositionError: l'entity_ref risolve a una geometria non areale
            (Point, LineString, ...) o vuota.
    """
    resolved = resolver.resolve(entity_ref)
    geom = resolved.geometry
    if not isinstance(geom, _AREAL_TYPES):
        raise CompositionError(
            f"Operand {entity_ref!r} resolved to non-areal geometry "
            f"{type(geom).__name__}. Composition operands MUST be areal "
            f"(Polygon or MultiPolygon). Markers and lines are not valid operands."
        )
    if geom.is_empty:
        raise CompositionError(
            f"Operand {entity_ref!r} resolved to empty geometry — "
            f"cannot compose."
        )
    return geom


def _to_multipolygon(geom: BaseGeometry) -> MultiPolygon:
    """Normalise an areal geometry to MultiPolygon."""
    if isinstance(geom, MultiPolygon):
        return geom
    if isinstance(geom, Polygon):
        if geom.is_empty:
            return MultiPolygon()
        return MultiPolygon([geom])
    if geom.is_empty:
        return MultiPolygon()
    # GeometryCollection or other: extract polygonal components.
    polys = [g for g in getattr(geom, "geoms", []) if isinstance(g, Polygon)]
    return MultiPolygon(polys)


def resolve_union(
    entity_refs: Iterable[str],
    resolver: EntityResolver,
) -> MultiPolygon:
    """Risolve `composition.operation = union`.

    Equivale a `shapely.ops.unary_union` di tutti gli operandi risolti. Adatto
    a sfere d'influenza composte da più stati / territori, dove l'identità
    della zone è proprio la combinazione areale.

    Args:
        entity_refs: lista di entity_ref strings (es. `["entity:RU", "entity:BY"]`).
            MUST contenere almeno 2 elementi (vincolo schema, non ricontrollato qui).
        resolver: EntityResolver che traduce ogni entity_ref in `ResolvedEntity`.

    Returns:
        MultiPolygon unione di tutte le geometrie risolte.

    Raises:
        EntityResolutionError: un operando non risolve.
        CompositionError: un operando risolve a geometria non areale o vuota.
    """
    geoms = [_resolve_areal(ref, resolver) for ref in entity_refs]
    merged = unary_union(geoms)
    return _to_multipolygon(merged)


def resolve_difference(
    entity_refs: Iterable[str],
    resolver: EntityResolver,
) -> MultiPolygon:
    """Risolve `composition.operation = difference`.

    Primo operando meno tutti gli altri (sottrazione iterativa). Adatto a
    "controllo effettivo" (paese meno aree occupate) o ad altre sottrazioni
    narrative.

    Args:
        entity_refs: lista di entity_ref strings. Il primo è la base, i
            successivi sono sottratti. MUST contenere almeno 2 elementi.
        resolver: EntityResolver.

    Returns:
        MultiPolygon = primary - union(others). Può essere vuoto se la
        sottrazione consuma tutta la base.

    Raises:
        EntityResolutionError: un operando non risolve.
        CompositionError: un operando risolve a geometria non areale o vuota.
    """
    refs = list(entity_refs)
    primary_geom = _resolve_areal(refs[0], resolver)
    subtrahends = [_resolve_areal(ref, resolver) for ref in refs[1:]]
    # Unione dei sottraendi (più efficiente di N difference iterative).
    to_subtract = unary_union(subtrahends) if subtrahends else None
    if to_subtract is None or to_subtract.is_empty:
        result = primary_geom
    else:
        result = primary_geom.difference(to_subtract)
    return _to_multipolygon(result)


# ---------------------------------------------------------------------------
# Linea 3 constructor primitives (D2)
#
# Le funzioni `resolve_convex_hull` e `resolve_concave_hull` accettano
# **shapely geometries pre-risolte** invece di entity_refs strings (come
# fa `resolve_union`). Questa è una scelta di design diversa: per Linea 3 il
# caller (D4 resolver integration) farà il lookup di entity_ref + ref:layer-id
# PRIMA di passare le geometries qui. Motivazione: la capability "ref:layer-id"
# intra-doc non è risolvibile via `EntityResolver`, serve un layer-aware
# resolver; tenerlo fuori da composition.py mantiene la separation of concerns.
#
# Per le funzioni Linea 1 (`resolve_union`, `resolve_difference`) preserviamo
# l'API legacy `Iterable[str]` per backward compat.
# ---------------------------------------------------------------------------


def _validate_hull_inputs(geometries: list[BaseGeometry], operation: str) -> None:
    """Validazione comune per convex_hull / concave_hull.

    Accetta qualunque BaseGeometry (Point, LineString, Polygon, MultiPolygon, ecc.)
    — l'hull è ben definito su qualsiasi set di vertici. L'unico vincolo è
    ≥2 geometrie non-vuote.
    """
    if len(geometries) < 2:
        raise CompositionError(
            f"{operation} richiede almeno 2 operandi, ricevuti {len(geometries)}. "
            f"Lo schema enforce minItems=2 sui composition.operands; questo "
            f"check è belt-and-suspenders per il caller resolver."
        )
    for i, g in enumerate(geometries):
        if g is None or g.is_empty:
            raise CompositionError(
                f"{operation} operando [{i}] è vuoto o None — geometrie valide "
                f"richieste per l'hull. Verifica la risoluzione dei refs."
            )


def resolve_convex_hull(
    geometries: Iterable[BaseGeometry],
) -> MultiPolygon:
    """Risolve `composition.operation = convex-hull`.

    Calcola l'inviluppo convesso (minimum bounding convex polygon) di N
    geometries. Accetta qualunque tipo di shapely BaseGeometry (Point,
    Polygon, MultiPolygon, LineString, ecc.): shapely fa `unary_union`
    delle geometrie + `convex_hull` del risultato.

    Caso d'uso paradigmatico: dominio strategico di N capitali / basi
    (canon §7). Esempio: NATO eastern flank = convex hull di 6 capitali
    (POL, LTU, LVA, EST, ROU, SVK).

    Args:
        geometries: Iterable di shapely BaseGeometry (≥2 elementi non vuoti).

    Returns:
        MultiPolygon che racchiude tutti i vertici delle geometrie input.
        Convex hull è sempre un polygon connesso (può degenerare a
        LineString se 2 punti collineari, gestito).

    Raises:
        CompositionError: <2 operandi o operandi vuoti.
    """
    geoms = list(geometries)
    _validate_hull_inputs(geoms, "convex-hull")
    merged = unary_union(geoms)
    hull = merged.convex_hull
    # convex_hull di 2 Point collineari → LineString. Promote a thin polygon? No:
    # restituiamo come-è in MultiPolygon (vuoto se non areale).
    if not isinstance(hull, _AREAL_TYPES):
        raise CompositionError(
            f"convex-hull di {len(geoms)} operandi ha prodotto geometria "
            f"non areale ({type(hull).__name__}); probabilmente 2 Point "
            f"collineari. Aggiungi un terzo anchor non collineare."
        )
    return _to_multipolygon(hull)


def resolve_concave_hull(
    geometries: Iterable[BaseGeometry],
    alpha: float,
) -> MultiPolygon:
    """Risolve `composition.operation = concave-hull` (alpha-shape).

    Calcola un hull *concavo* parametrizzato da `alpha` ∈ [0, 1]:
    - alpha = 0 → convex hull (= `resolve_convex_hull`)
    - alpha = 0.3-0.5 → buon default per maggior parte cluster
    - alpha → 1 → very concave, segue il contorno preciso

    **Mapping**: il parametro `alpha` del DSL Gesta è invertito rispetto al
    `ratio` di shapely (`shapely.concave_hull(geom, ratio)`):
    `shapely_ratio = 1 - alpha`. Documentato per chiarezza.

    Caso d'uso paradigmatico: cluster sparso di basi militari con corridoi
    vuoti significativi (canon §8) — convex sarebbe troppo inclusivo, alpha
    intermedio cattura la forma reale del cluster.

    Args:
        geometries: Iterable di BaseGeometry (≥2 elementi non vuoti).
        alpha: float in [0, 1]. Schema valida il range.

    Returns:
        MultiPolygon dell'hull concavo.

    Raises:
        CompositionError: input invalidi.
        ValueError: alpha fuori [0, 1] (belt-and-suspenders; schema lo blocca).
    """
    if not (0.0 <= alpha <= 1.0):
        raise ValueError(
            f"alpha={alpha} fuori range [0, 1]. Schema enforce questo; "
            f"check belt-and-suspenders al runtime."
        )
    geoms = list(geometries)
    _validate_hull_inputs(geoms, "concave-hull")
    merged = unary_union(geoms)
    shapely_ratio = 1.0 - alpha
    hull = _shapely_concave_hull(merged, ratio=shapely_ratio)
    if not isinstance(hull, _AREAL_TYPES):
        raise CompositionError(
            f"concave-hull alpha={alpha} ha prodotto geometria non areale "
            f"({type(hull).__name__}). Probabile causa: input degenerati "
            f"(collineari o duplicati). Aggiungi più operandi distinti."
        )
    return _to_multipolygon(hull)


def _local_lambert_crs(line: BaseGeometry) -> CRS:
    """Costruisce una Lambert-conformal-conic CRS locale centrata sul
    midpoint della line, con paralleli a ±1° dal centro lat.

    Per buffer su line corte (<500 km) la distorsione angolare è < 1%.
    Per line lunghe (>1000 km) il buffer apparirà non-uniforme nella
    back-projection WGS84 — limite dichiarato (Vincolo 7 Linea 3).
    """
    bounds = line.bounds  # (minx, miny, maxx, maxy)
    mid_lon = (bounds[0] + bounds[2]) / 2
    mid_lat = (bounds[1] + bounds[3]) / 2
    parallel_1 = mid_lat - 1.0
    parallel_2 = mid_lat + 1.0
    return CRS.from_proj4(
        f"+proj=lcc +lat_0={mid_lat} +lon_0={mid_lon} "
        f"+lat_1={parallel_1} +lat_2={parallel_2} +ellps=WGS84 +units=m"
    )


def resolve_buffer_along_line(
    line_geometry: BaseGeometry,
    distance_m: float,
    side: str = "both",
) -> MultiPolygon:
    """Risolve `composition.operation = buffer-along-line` (Linea 3 D3).

    Costruisce una zona radiale attorno a una line (orientata) in WGS84.

    Pipeline (Vincolo 7 — precision honesty):
    1. Compute Lambert-conformal-conic CRS locale centered_on midpoint
       della line (paralleli ±1° dal centro).
    2. Project line WGS84 → coord metriche locali.
    3. shapely `buffer(distance_m)` simmetrico (`side='both'`) o
       `buffer(±distance_m, single_sided=True)` asimmetrico (`left`/`right`).
    4. Back-project a WGS84 → MultiPolygon.

    Side semantics (rispetto a direzione waypoints, orientata):
    - `'both'`: simmetrico (default schema)
    - `'left'`: single-sided a sinistra della direzione → shapely `+d`
    - `'right'`: single-sided a destra → shapely `-d`

    Caso d'uso paradigmatico (canon §9): Donbass occupato 2026-03-01 =
    buffer-along-line(LOC, 50km, side=right) — Russian-controlled est del fronte.

    **Vincolo 7 — limite di precision**: la Lambert locale introduce
    distorsione angolare crescente con la distanza dal centro. Per line
    >1000 km l'AI dovrebbe **chiedere conferma** (canon §11) prima di
    accettare buffer asimmetrico — il visivo back-projected sarà
    perceptibly non-uniforme.

    Args:
        line_geometry: shapely LineString o MultiLineString in WGS84.
        distance_m: distanza geodetica del buffer in metri (≥ 0).
        side: 'both' | 'left' | 'right'. Default 'both'.

    Returns:
        MultiPolygon WGS84.

    Raises:
        CompositionError: input invalido (non-line geometry, vuoto).
        ValueError: distance_m < 0 o side fuori enum.
    """
    if not isinstance(line_geometry, _LINE_TYPES):
        raise CompositionError(
            f"buffer-along-line richiede LineString o MultiLineString, "
            f"ricevuto {type(line_geometry).__name__}. Verifica che line_ref "
            f"punti a un layer di tipo line."
        )
    if line_geometry.is_empty:
        raise CompositionError(
            f"buffer-along-line: line_geometry vuota. Verifica la "
            f"risoluzione del line_ref."
        )
    if distance_m < 0:
        raise ValueError(f"distance_m={distance_m} negative; richiesto ≥ 0.")
    if side not in ("both", "left", "right"):
        raise ValueError(
            f"side={side!r} non riconosciuto. Valori validi: 'both', "
            f"'left', 'right'."
        )

    if distance_m == 0:
        # Buffer 0 = ritorna geometria vuota (line ha area zero)
        return MultiPolygon()

    # Pipeline projection
    local_crs = _local_lambert_crs(line_geometry)
    to_local = Transformer.from_crs(_WGS84, local_crs, always_xy=True).transform
    to_wgs84 = Transformer.from_crs(local_crs, _WGS84, always_xy=True).transform

    line_local = shapely_transform(to_local, line_geometry)

    if side == "both":
        buffered_local = line_local.buffer(distance_m)
    elif side == "left":
        # shapely single_sided: +distance → left of line direction
        buffered_local = line_local.buffer(distance_m, single_sided=True)
    else:  # 'right'
        # -distance → right of line direction
        buffered_local = line_local.buffer(-distance_m, single_sided=True)

    if buffered_local.is_empty:
        raise CompositionError(
            f"buffer-along-line ha prodotto geometria vuota. Possibile "
            f"causa: line degenerata (waypoint duplicati) o distance_m "
            f"troppo piccolo rispetto alla risoluzione della projection."
        )

    buffered_wgs84 = shapely_transform(to_wgs84, buffered_local)
    if not isinstance(buffered_wgs84, _AREAL_TYPES):
        raise CompositionError(
            f"buffer-along-line back-projection non-areale "
            f"({type(buffered_wgs84).__name__}). Bug del renderer."
        )
    return _to_multipolygon(buffered_wgs84)


def resolve_buffer_entity(
    geometry: BaseGeometry,
    distance_m: float,
) -> MultiPolygon:
    """Radial buffer around an entity geometry (V2 — Linea 1.5).

    Builds a zone covering the entity geometry plus `distance_m` metres
    outward from its boundary. Uses a local Lambert-conformal CRS at the
    geometry's centroid for accurate distance projection.

    Precision note: uniform only within ~500 km of the centroid.
    For very large entities (continent-scale) the outer ring will appear
    slightly non-uniform when back-projected to WGS84 — same declared
    limitation as buffer-along-line (Vincolo 7 Linea 3).

    Args:
        geometry: any Shapely geometry (Polygon, MultiPolygon, Point, ...).
            If Point/MultiPoint, buffers the point directly.
            If Polygon/MultiPolygon, buffers the full outline.
        distance_m: radial distance in metres (≥ 0).

    Returns:
        MultiPolygon in WGS84.

    Raises:
        CompositionError: if geometry is empty or back-projection fails.
    """
    if geometry.is_empty:
        raise CompositionError(
            "buffer: la geometria di input è vuota. "
            "Verifica che l'entity_ref sia risolvibile."
        )

    local_crs = _local_lambert_crs(geometry)
    to_local = Transformer.from_crs("EPSG:4326", local_crs, always_xy=True).transform
    to_wgs84 = Transformer.from_crs(local_crs, "EPSG:4326", always_xy=True).transform

    geom_local = shapely_transform(to_local, geometry)
    buffered_local = geom_local.buffer(distance_m)

    if buffered_local.is_empty:
        raise CompositionError(
            f"buffer ha prodotto geometria vuota (distance_m={distance_m}). "
            f"Possibile causa: geometria degenere o distance_m=0."
        )

    buffered_wgs84 = shapely_transform(to_wgs84, buffered_local)
    if not isinstance(buffered_wgs84, _AREAL_TYPES):
        raise CompositionError(
            f"buffer back-projection non-areale "
            f"({type(buffered_wgs84).__name__}). Bug del renderer."
        )
    return _to_multipolygon(buffered_wgs84)

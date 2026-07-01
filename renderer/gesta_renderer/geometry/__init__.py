"""Geometry construction primitives for Gesta Maps renderer.

This subpackage provides geodetic and spatial-composition helpers that
operate on WGS84 coordinates. They are consumed by the resolver layer
(D4) to turn the DSL geometry-construction forms — `marker.position`
anchor+bearing+distance, `line.geometry` uniform waypoints, `zone.composition`
union/difference — into final WGS84 geometries before projection.

Linea 1 scope. See `docs/decisions/0008-geometry-construction-layer.md`
when written.
"""

from .composition import (
    CompositionError,
    resolve_buffer_along_line,
    resolve_buffer_entity,
    resolve_concave_hull,
    resolve_convex_hull,
    resolve_difference,
    resolve_union,
)
from .geodetic import project_point, project_waypoints
from .geosource import GeometrySourceError, load_geojson_geometry
from .resolution import (
    GeometryResolutionError,
    LayerResolver,
    resolve_line_geometry,
    resolve_marker_position,
    resolve_zone_geometry,
)

__all__ = [
    "project_point",
    "project_waypoints",
    "resolve_union",
    "resolve_difference",
    "resolve_convex_hull",
    "resolve_concave_hull",
    "resolve_buffer_along_line",
    "CompositionError",
    "resolve_buffer_entity",
    "resolve_marker_position",
    "resolve_line_geometry",
    "resolve_zone_geometry",
    "LayerResolver",
    "GeometryResolutionError",
    "load_geojson_geometry",
    "GeometrySourceError",
]

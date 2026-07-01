"""Geodetic primitives — direct problem on WGS84 ellipsoid.

The DSL geometry-construction forms express positions relative to anchors:

- `marker.position` with `{anchor, bearing, distance_m}`: a point at `distance_m`
  from the anchor along `bearing` degrees.
- `line.geometry` uniform `waypoints` with `bearing_from_previous + distance_m`
  segments: each waypoint is a point at `distance_m` from the previous one
  along `bearing_from_previous`.

This module resolves those forms to WGS84 (lat, lon) tuples by solving the
**geodetic direct problem** on the WGS84 ellipsoid via `pyproj.Geod.fwd`,
which implements Karney's algorithm (more accurate than classical Vincenty,
same problem class).

Note on terminology: Linea 1 §4 D2 calls this "Vincenty inverse", but
bearing+distance → endpoint is the **direct** problem (Vincenty 1975, eq. T).
The inverse problem (endpoint pair → bearing+distance) is `pyproj.Geod.inv`,
not used here.
"""

from __future__ import annotations

from typing import Iterable

import pyproj

_WGS84 = pyproj.Geod(ellps="WGS84")


def project_point(
    lat: float,
    lon: float,
    bearing_deg: float,
    distance_m: float,
) -> tuple[float, float]:
    """Resolve (anchor, bearing, distance) → (lat, lon) on WGS84.

    Args:
        lat: Anchor latitude in degrees (WGS84, -90..90).
        lon: Anchor longitude in degrees (WGS84, -180..180).
        bearing_deg: Geodetic bearing in degrees, clockwise from north
            (0 = N, 90 = E, 180 = S, 270 = W). Wrapped to [0, 360).
        distance_m: Geodetic distance in meters along the bearing. MUST be
            non-negative.

    Returns:
        Tuple `(lat2, lon2)` in degrees (WGS84) — the destination point.

    Raises:
        ValueError: if `distance_m` is negative.
    """
    if distance_m < 0:
        raise ValueError(f"distance_m must be non-negative, got {distance_m}")
    lon2, lat2, _back_az = _WGS84.fwd(lon, lat, bearing_deg, distance_m)
    return (lat2, lon2)


def project_waypoints(
    start: tuple[float, float],
    segments: Iterable[tuple[float, float]],
) -> list[tuple[float, float]]:
    """Resolve a chain of bearing+distance segments into a polyline.

    Each segment `(bearing_deg, distance_m)` is applied **from the previous
    resolved point** (not from `start`). The returned list begins with `start`
    and ends with the last resolved point.

    Args:
        start: Starting point `(lat, lon)` in degrees (WGS84).
        segments: Iterable of `(bearing_deg, distance_m)` tuples. Each segment
            is interpreted geodetically against the immediately preceding
            resolved point.

    Returns:
        List of `(lat, lon)` tuples. Length = `1 + len(segments)`. If
        `segments` is empty, returns `[start]`.

    Raises:
        ValueError: if any `distance_m` is negative.
    """
    points: list[tuple[float, float]] = [start]
    lat, lon = start
    for bearing_deg, distance_m in segments:
        lat, lon = project_point(lat, lon, bearing_deg, distance_m)
        points.append((lat, lon))
    return points

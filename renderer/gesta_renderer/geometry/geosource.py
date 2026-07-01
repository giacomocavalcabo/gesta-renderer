"""GeoJSON external geometry loader for Gesta Maps (V2).

Implements the `geometry_source` DSL field on `zone` layers: loads GeoJSON
from a local file path, an HTTP/HTTPS URL, or a session-scoped key (Studio
V2 — stub here, requires backend).

WGS84 is assumed. CRS metadata in the GeoJSON is ignored — authoritative
sources (AWMC, CSHAPES, Natural Earth) are WGS84 by default.

FeatureCollection inputs: all Polygon/MultiPolygon features are unioned.
Non-polygon geometries (LineString, Point) are silently skipped; the caller
raises if nothing remains.
"""

from __future__ import annotations

import json
import os
from typing import Any

from shapely.geometry import MultiPolygon, Polygon
from shapely.ops import unary_union


class GeometrySourceError(Exception):
    """Raised when a geometry_source cannot be loaded or parsed."""


def load_geojson_geometry(
    source: dict[str, Any],
    base_dir: str | None = None,
    session_store: "dict[str, Any] | None" = None,
) -> Polygon | MultiPolygon:
    """Load a Shapely polygon from a geometry_source DSL dict.

    Args:
        source: dict with exactly one of: path, url, session.
        base_dir: directory for resolving relative paths. Defaults to CWD.
        session_store: maps a `session` key → parsed GeoJSON (dict). Supplied by
            the host (Studio) for user-uploaded "blank sheet" geometry (V3). The
            value may be a GeoJSON dict or a JSON string.

    Returns:
        Polygon or MultiPolygon in WGS84 coordinates.

    Raises:
        GeometrySourceError: if loading or parsing fails.
    """
    if "path" in source:
        geojson = _load_from_path(source["path"], base_dir)
    elif "url" in source:
        geojson = _load_from_url(source["url"])
    elif "session" in source:
        geojson = _load_from_session(source["session"], session_store)
    else:
        raise GeometrySourceError(
            "geometry_source must specify exactly one of: path, url, session."
        )
    return _extract_polygon(geojson, source)


# ---------------------------------------------------------------------------
# Loaders
# ---------------------------------------------------------------------------


def _load_from_path(path: str, base_dir: str | None) -> dict[str, Any]:
    resolved = path if os.path.isabs(path) else os.path.join(base_dir or os.getcwd(), path)
    try:
        with open(resolved, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        raise GeometrySourceError(f"geometry_source.path not found: {resolved!r}")
    except json.JSONDecodeError as e:
        raise GeometrySourceError(f"geometry_source.path is not valid JSON ({resolved!r}): {e}")


def _load_from_session(key: str, session_store: "dict[str, Any] | None") -> dict[str, Any]:
    """Resolve a session-scoped GeoJSON key from a host-supplied store (V3 BYO).

    The standalone renderer has no session backend; the host (Studio) passes a
    `session_store` mapping keys to uploaded GeoJSON. A missing store or key is a
    clear, actionable error — never a silent drop.
    """
    if not session_store:
        raise GeometrySourceError(
            f"geometry_source.session ({key!r}) requires a session_store — pass "
            f"one to render_map(session_store=...) (Studio supplies uploaded "
            f"GeoJSON here). Standalone renders should use path/url instead."
        )
    if key not in session_store:
        avail = ", ".join(sorted(session_store)[:10]) or "(empty)"
        raise GeometrySourceError(
            f"geometry_source.session key {key!r} not in session_store. "
            f"Available: {avail}."
        )
    value = session_store[key]
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError as e:
            raise GeometrySourceError(
                f"geometry_source.session {key!r} is not valid JSON: {e}"
            )
    if isinstance(value, dict):
        return value
    raise GeometrySourceError(
        f"geometry_source.session {key!r} must be a GeoJSON dict or JSON string "
        f"(got {type(value).__name__})."
    )


def _load_from_url(url: str) -> dict[str, Any]:
    import urllib.error
    import urllib.request

    try:
        with urllib.request.urlopen(url, timeout=15) as resp:  # noqa: S310
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as e:
        raise GeometrySourceError(f"geometry_source.url fetch failed ({url!r}): {e}")
    except json.JSONDecodeError as e:
        raise GeometrySourceError(f"geometry_source.url response is not valid JSON ({url!r}): {e}")


# ---------------------------------------------------------------------------
# GeoJSON → Shapely
# ---------------------------------------------------------------------------


def _extract_polygon(
    geojson: dict[str, Any], source_hint: dict
) -> Polygon | MultiPolygon:
    gtype = geojson.get("type")

    if gtype == "FeatureCollection":
        polys = [
            p
            for feat in geojson.get("features", [])
            if isinstance(feat, dict) and feat.get("geometry")
            for p in [_geometry_dict_to_shapely(feat["geometry"])]
            if p is not None
        ]
        if not polys:
            raise GeometrySourceError(
                f"geometry_source FeatureCollection contains no Polygon/MultiPolygon "
                f"features: {source_hint}"
            )
        return unary_union(polys)

    if gtype == "Feature":
        geom = geojson.get("geometry")
        if not geom:
            raise GeometrySourceError(
                f"geometry_source Feature has null geometry: {source_hint}"
            )
        p = _geometry_dict_to_shapely(geom)
        if p is None:
            raise GeometrySourceError(
                f"geometry_source Feature geometry is not Polygon/MultiPolygon "
                f"(got {geom.get('type')!r}): {source_hint}"
            )
        return p

    # Raw geometry dict
    p = _geometry_dict_to_shapely(geojson)
    if p is None:
        raise GeometrySourceError(
            f"geometry_source geometry is not Polygon/MultiPolygon "
            f"(got {gtype!r}): {source_hint}"
        )
    return p


def _geometry_dict_to_shapely(geom: dict[str, Any]) -> Polygon | MultiPolygon | None:
    gtype = geom.get("type")
    coords = geom.get("coordinates")
    if not coords:
        return None
    if gtype == "Polygon":
        exterior = coords[0]
        holes = coords[1:] if len(coords) > 1 else None
        return Polygon(exterior, holes=holes)
    if gtype == "MultiPolygon":
        polys = [
            Polygon(pc[0], holes=pc[1:] if len(pc) > 1 else None) for pc in coords
        ]
        return MultiPolygon(polys)
    return None

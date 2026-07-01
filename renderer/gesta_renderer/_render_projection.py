"""Projection setup, viewport clamping, and geometry path conversion."""
from __future__ import annotations

import logging
from typing import Any

import cartopy.crs as ccrs
import numpy as np
from matplotlib.patches import PathPatch
from matplotlib.path import Path as MplPath
from shapely.geometry.base import BaseGeometry
from shapely.geometry.multipolygon import MultiPolygon
from shapely.geometry.polygon import Polygon

logger = logging.getLogger(__name__)


# ── Projection map ────────────────────────────────────────────────────────────

_PROJECTION_MAP = {
    "mercator": ccrs.Mercator,
    "web-mercator": ccrs.Mercator,
    "robinson": ccrs.Robinson,
    "equal-earth": ccrs.EqualEarth,
    "winkel-tripel": ccrs.Robinson,  # fallback — cartopy non ha Winkel-Tripel nativo
    "lambert-conformal-conic": ccrs.LambertConformal,
    "albers-equal-area": ccrs.AlbersEqualArea,
    "azimuthal-equidistant": ccrs.AzimuthalEquidistant,
    "orthographic": ccrs.Orthographic,
    "local-tangent-plane": ccrs.AzimuthalEquidistant,  # fallback per scala locale
    "azimuthal-polar": ccrs.NorthPolarStereo,          # polar stereo; S pole if centered_on lat < 0
}

# Predefined bboxes [west, south, east, north] for all schema-advertised templates.
# Arctic uses a special polar extent (not a lat/lon bbox), so it maps to None and is
# handled separately in _set_viewport_from_bbox.
_VIEWPORT_TEMPLATES: dict[str, list[float] | None] = {
    "world":              [-180, -85, 180, 85],
    "europe":             [-25, 34, 50, 72],
    "europe-west":        [-15, 36, 28, 62],
    "middle-east":        [24, 12, 78, 46],
    "north-africa":       [-18, 8, 58, 40],
    "sub-saharan-africa": [-20, -38, 55, 22],
    "south-asia":         [55, 5, 100, 40],
    "east-asia":          [70, 15, 148, 55],
    "southeast-asia":     [90, -12, 145, 28],
    "central-asia":       [40, 30, 90, 58],
    "caucasus":           [35, 36, 56, 48],
    "balkans":            [12, 36, 32, 50],
    "nordic":             [-5, 54, 35, 72],
    "caribbean":          [-92, 8, -58, 30],
    "north-america":      [-170, 12, -50, 80],
    "south-america":      [-85, -58, -30, 15],
    "central-america":    [-120, 5, -60, 35],
    "arctic":             None,  # polar — handled via set_extent, not bbox
    "antarctic":          None,  # south-polar — handled via set_extent, not bbox
}


# Projections rendered as a visually-close approximation because cartopy has no
# native CRS for them. Surfaced to the user (not just logged) so the map never
# silently claims a projection it isn't — see projection_fallback_note().
_APPROXIMATED_PROJECTIONS = {
    "winkel-tripel": "Robinson",
    "local-tangent-plane": "Azimuthal-Equidistant",
}


def projection_fallback_note(proj_type: str | None) -> str | None:
    """A user-facing note when the requested projection is not rendered natively.

    Returns None when `proj_type` maps to a real cartopy CRS. Approximated
    aliases and unknown types return an honest one-line note.
    """
    if not proj_type:
        return None
    if proj_type in _APPROXIMATED_PROJECTIONS:
        return (
            f"PROIEZIONE: '{proj_type}' non è nativa in cartopy — resa come "
            f"{_APPROXIMATED_PROJECTIONS[proj_type]} (approssimazione visiva)."
        )
    if proj_type not in _PROJECTION_MAP:
        return f"PROIEZIONE: '{proj_type}' non supportata — resa come Robinson."
    return None


def _build_projection(proj_spec: dict[str, Any]) -> ccrs.CRS:
    """Costruisce un CRS cartopy da `basemap.projection` del DSL."""
    proj_type = proj_spec.get("type", "robinson")
    centered_on = proj_spec.get("centered_on") or [0.0, 0.0]
    lon0, lat0 = centered_on
    params = proj_spec.get("parameters") or {}

    proj_class = _PROJECTION_MAP.get(proj_type)
    if proj_class is None:
        logger.warning(f"Proiezione '{proj_type}' non supportata, fallback a Robinson.")
        return ccrs.Robinson(central_longitude=lon0)

    # azimuthal-polar defaults to the North pole, but a southern `centered_on`
    # latitude (e.g. Antarctica at lat -90) must flip to SouthPolarStereo —
    # otherwise antarctic data is drawn upside-down under a north-polar CRS.
    if proj_class is ccrs.NorthPolarStereo and lat0 < 0:
        proj_class = ccrs.SouthPolarStereo

    kwargs: dict[str, Any] = {}
    if proj_class in (ccrs.LambertConformal, ccrs.AlbersEqualArea):
        kwargs["central_longitude"] = lon0
        kwargs["central_latitude"] = lat0
        sp1 = params.get("standard_parallel_1", lat0 - 10)
        sp2 = params.get("standard_parallel_2", lat0 + 10)
        if abs(sp1 + sp2) < 1.0:
            sp2 = sp1 + 1.0
        kwargs["standard_parallels"] = (sp1, sp2)
    elif proj_class in (ccrs.AzimuthalEquidistant, ccrs.Orthographic):
        kwargs["central_longitude"] = lon0
        kwargs["central_latitude"] = lat0
    elif proj_class in (ccrs.NorthPolarStereo, ccrs.SouthPolarStereo):
        # Polar stereographic only takes central_longitude (latitude fixed at ±90°).
        kwargs["central_longitude"] = lon0
    elif proj_class in (ccrs.Mercator, ccrs.Robinson, ccrs.EqualEarth):
        kwargs["central_longitude"] = lon0

    return proj_class(**kwargs)


def _is_polar_projection(projection: ccrs.CRS) -> bool:
    """True for azimuthal/polar projections where xlim/ylim viewport doesn't work."""
    return isinstance(projection, (ccrs.NorthPolarStereo, ccrs.SouthPolarStereo))


def _projected_aspect(bbox: list[float], projection: ccrs.CRS) -> float | None:
    """Rapporto altezza/larghezza dell'extent PROIETTATO (projH / projW).

    Usato per adattare la forma della figura a soggetti portrait (Cile, Norvegia):
    > 1 = più alto che largo. Campiona i bordi della bbox come `_set_viewport_from_bbox`
    e ne misura il minimum bounding rectangle proiettato. None se non calcolabile."""
    west, south, east, north = bbox
    n = 50
    xs = np.linspace(west, east, n)
    ys = np.linspace(south, north, n)
    edge_lons = np.concatenate([xs, np.full(n, east), xs[::-1], np.full(n, west)])
    edge_lats = np.concatenate([np.full(n, south), ys, np.full(n, north), ys[::-1]])
    pts = projection.transform_points(ccrs.PlateCarree(), edge_lons, edge_lats)
    finite = np.isfinite(pts[:, 0]) & np.isfinite(pts[:, 1])
    if not finite.any():
        return None
    dx = pts[finite, 0].max() - pts[finite, 0].min()
    dy = pts[finite, 1].max() - pts[finite, 1].min()
    if dx <= 0 or dy <= 0:
        return None
    return float(dy / dx)


def _set_viewport_from_bbox(ax, bbox: list[float], projection: ccrs.CRS) -> None:
    """Imposta xlim/ylim campionando densamente i bordi della bbox geografica.

    `ax.set_extent(bbox, crs=PlateCarree)` di cartopy si basa su un sampling
    interno che, con proiezioni coniche (Lambert, Albers), sottostima
    l'estensione verticale. Fix: campioniamo N punti lungo ogni edge della bbox
    in lat/lon, li proiettiamo, e usiamo il minimum bounding rectangle.

    Per proiezioni polari (NorthPolarStereo/SouthPolarStereo), xlim/ylim non
    funziona — usiamo direttamente ax.set_extent con PlateCarree.
    """
    if _is_polar_projection(projection):
        # ax.set_extent expects (west, east, south, north); our bbox is (west, south, east, north)
        west, south, east, north = bbox
        ax.set_extent([west, east, south, north], crs=ccrs.PlateCarree())
        return

    west, south, east, north = bbox
    n = 50
    xs = np.linspace(west, east, n)
    ys = np.linspace(south, north, n)
    edge_lons = np.concatenate([xs, np.full(n, east), xs[::-1], np.full(n, west)])
    edge_lats = np.concatenate([np.full(n, south), ys, np.full(n, north), ys[::-1]])
    pts = projection.transform_points(ccrs.PlateCarree(), edge_lons, edge_lats)
    finite = np.isfinite(pts[:, 0]) & np.isfinite(pts[:, 1])
    if not finite.any():
        ax.set_extent(bbox, crs=ccrs.PlateCarree())
        return
    xmin, xmax = pts[finite, 0].min(), pts[finite, 0].max()
    ymin, ymax = pts[finite, 1].min(), pts[finite, 1].max()
    ax.set_xlim(xmin, xmax)
    ax.set_ylim(ymin, ymax)


# ── Geometry ↔ matplotlib path conversion ────────────────────────────────────

def _geometry_to_paths(geom: BaseGeometry) -> list[MplPath]:
    """Converte una geometry Shapely a una lista di MplPath."""
    paths = []
    if isinstance(geom, Polygon):
        return [_polygon_to_path(geom)]
    if isinstance(geom, MultiPolygon):
        for poly in geom.geoms:
            paths.append(_polygon_to_path(poly))
        return paths
    logger.warning(f"Geometry type {geom.geom_type} non supportato in V0.2")
    return []


def _polygon_to_path(poly: Polygon) -> MplPath:
    """Converte un Polygon Shapely a MplPath (con eventuali holes)."""
    vertices = list(poly.exterior.coords)
    codes = [MplPath.MOVETO] + [MplPath.LINETO] * (len(vertices) - 2) + [MplPath.CLOSEPOLY]
    for interior in poly.interiors:
        coords = list(interior.coords)
        vertices.extend(coords)
        codes.extend([MplPath.MOVETO] + [MplPath.LINETO] * (len(coords) - 2) + [MplPath.CLOSEPOLY])
    return MplPath(vertices, codes)


# ── DSL layer utilities ───────────────────────────────────────────────────────

def _collect_ref_targets(layers: list[dict[str, Any]]) -> set[str]:
    """Linea 3 D4-PoC-2: identifica layer-id ref-targeted da altri layer.

    Scan tutte le `composition.operands[*].ref` e `composition.line_ref` dei
    zone layer. Ritorna il set di layer_id referenziati.
    """
    refs: set[str] = set()
    for layer in layers:
        comp = layer.get("composition") if isinstance(layer, dict) else None
        if not isinstance(comp, dict):
            continue
        line_ref = comp.get("line_ref")
        if isinstance(line_ref, str) and line_ref.startswith("ref:"):
            refs.add(line_ref[len("ref:"):])
        operands = comp.get("operands") or []
        for op in operands:
            if not isinstance(op, dict):
                continue
            ref_val = op.get("ref")
            if isinstance(ref_val, str) and ref_val.startswith("ref:"):
                refs.add(ref_val[len("ref:"):])
    return refs


def _taggable_artists(fig, ax) -> list:
    """Artists a layer may create — used to tag with the layer id (SVG <g id>)."""
    out: list = []
    for seq in (
        ax.patches, ax.texts, ax.lines, ax.collections, ax.images,
        fig.texts, fig.patches, fig.legends, getattr(fig, "artists", []),
    ):
        out.extend(list(seq))
    return out


# ── Water/land classification ─────────────────────────────────────────────────

def _point_is_water(x: float, y: float, natural_earth) -> bool:
    """True se il punto (lon, lat) WGS84 non cade in nessun polygon country."""
    from shapely.geometry import Point
    pt = Point(x, y)
    for geom in natural_earth.by_iso3.values():
        try:
            if geom.contains(pt):
                return False
        except Exception:  # noqa: BLE001
            continue
    return True

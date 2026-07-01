"""Data-driven territorial-control resolution.

Porta nel motore il metodo validato sugli script di replica (Siria/Libia): il
controllo per fazione si DERIVA da unità amministrative REALI, non si disegna.

Pipeline (deterministica, niente random):
1. ogni unità admin viene assegnata a una fazione — per `units` espliciti
   (tabella autoritativa) oppure per ancora di controllo più vicina (euristica);
2. clip di ogni unità al confine del paese;
3. dissolve per fazione;
4. border-snap per ADIACENZA: la sottile striscia `country - union(fazioni)`
   (mismatch fra dataset / unità non assegnate) va alla fazione con cui confina
   di più → bordo esterno = confine nazionale, niente cuciture, niente buffer
   (che arrotonderebbe ogni bordo).

`AdminLoader` recupera i confini admin da geoBoundaries (gbOpen, CC-BY) con cache
su disco: dopo il primo fetch è offline e deterministico.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from shapely.geometry import Point
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

logger = logging.getLogger(__name__)


class AdminResolutionError(Exception):
    """Confini admin non disponibili (né in cache né recuperabili)."""


class AdminLoader:
    """Carica confini amministrativi geoBoundaries (gbOpen) con cache locale."""

    API = "https://www.geoboundaries.org/api/current/gbOpen/{iso3}/ADM{level}/"

    def __init__(self, cache_dir: str | Path, *, allow_network: bool = True):
        self.cache_dir = Path(cache_dir)
        self.allow_network = allow_network

    def _cache_path(self, iso3: str, level: int) -> Path:
        return self.cache_dir / iso3.upper() / f"ADM{level}.geojson"

    def load(self, iso3: str, level: int):
        """Ritorna un GeoDataFrame delle unità ADM<level> per il paese iso3."""
        import geopandas as gpd

        path = self._cache_path(iso3, level)
        if not path.is_file():
            self._fetch(iso3, level, path)
        return gpd.read_file(path)

    def _fetch(self, iso3: str, level: int, dest: Path) -> None:
        if not self.allow_network:
            raise AdminResolutionError(
                f"Confini ADM{level} per {iso3} non in cache ({dest}) e network disabilitato."
            )
        import ssl
        import urllib.request

        # Build an SSL context with a real CA bundle. Bare urlopen relies on the
        # interpreter's default trust store, which is empty on python.org macOS
        # builds (and other minimal runtimes) → every HTTPS fetch dies with
        # CERTIFICATE_VERIFY_FAILED, silently disabling the control layer for any
        # non-cached country. certifi (a hard dep via geopandas/pyogrio) ships a
        # bundle; fall back to the system default if it is somehow absent.
        try:
            import certifi

            ctx: ssl.SSLContext | None = ssl.create_default_context(cafile=certifi.where())
        except Exception:  # noqa: BLE001 — degrade to default trust store
            ctx = None

        api = self.API.format(iso3=iso3.upper(), level=level)
        try:
            with urllib.request.urlopen(api, timeout=20, context=ctx) as r:  # noqa: S310
                meta = json.loads(r.read())
            gj_url = meta["gjDownloadURL"]
            with urllib.request.urlopen(gj_url, timeout=60, context=ctx) as r:  # noqa: S310
                payload = r.read()
        except Exception as e:  # noqa: BLE001
            raise AdminResolutionError(
                f"Fetch geoBoundaries ADM{level} {iso3} fallito: {e}"
            ) from e
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(payload)
        logger.info("Cache confini admin: %s ADM%d -> %s", iso3, level, dest)


def resolve_control(
    country_geom: BaseGeometry,
    admin_gdf,
    factions: list[dict[str, Any]],
    *,
    name_field: str = "shapeName",
) -> dict[str, BaseGeometry]:
    """Risolve il controllo per fazione su unità admin reali.

    Args:
        country_geom: poligono nazionale (confine esterno, es. Natural Earth).
        admin_gdf: GeoDataFrame delle unità admin (geoBoundaries).
        factions: lista di dict con `id` e (almeno uno di):
            - `units`: lista di nomi unità (match esatto su `name_field`) — tabella
              autoritativa;
            - `anchors`: lista di [lon, lat] — assegnazione per città più vicina.
            La fazione speciale con `id` in {"uncontrolled","white"} cattura il
            non-controllato (deserto): viene risolta ma NON ritornata, così resta
            sfondo. Le altre fazioni senza unità → geometria vuota.
        name_field: colonna dei nomi unità nel GeoDataFrame.

    Returns:
        dict faction_id -> geometry (esclude le fazioni uncontrolled/white).
    """
    country = country_geom.buffer(0)
    # Indici di assegnazione.
    explicit: dict[str, str] = {}
    anchor_pts: list[tuple[Point, str]] = []
    for f in factions:
        fid = f["id"]
        for u in f.get("units", []) or []:
            explicit[str(u)] = fid
        for lonlat in f.get("anchors", []) or []:
            anchor_pts.append((Point(lonlat[0], lonlat[1]), fid))

    def assign(unit_geom: BaseGeometry, unit_name: str) -> str | None:
        if unit_name in explicit:
            return explicit[unit_name]
        if not anchor_pts:
            return None
        rp = unit_geom.representative_point()
        best, bd = None, float("inf")
        for p, fid in anchor_pts:
            d = rp.distance(p)
            if d < bd:
                bd, best = d, fid
        return best

    parts: dict[str, list[BaseGeometry]] = {f["id"]: [] for f in factions}
    for row in admin_gdf.itertuples():
        unit = getattr(row, "geometry").buffer(0).intersection(country)
        if unit.is_empty:
            continue
        fid = assign(unit, str(getattr(row, name_field, "")))
        if fid is not None:
            parts.setdefault(fid, []).append(unit)

    final: dict[str, BaseGeometry | None] = {
        fid: (unary_union(geoms).buffer(0) if geoms else None) for fid, geoms in parts.items()
    }

    # Border-snap per adiacenza (no buffer): riempi country - union(fazioni).
    present = [g for g in final.values() if g is not None and not g.is_empty]
    if present:
        ribbon = country.difference(unary_union(present)).buffer(0)
        pieces = (
            list(ribbon.geoms) if ribbon.geom_type == "MultiPolygon"
            else ([ribbon] if not ribbon.is_empty else [])
        )
        for piece in pieces:
            if piece.area <= 0:
                continue
            best, best_len = None, -1.0
            for fid, geom in final.items():
                if geom is None or geom.is_empty:
                    continue
                shared = piece.boundary.intersection(geom.boundary)
                length = shared.length if not shared.is_empty else 0.0
                if length > best_len:
                    best_len, best = length, fid
            if best is not None:
                final[best] = unary_union([final[best], piece]).buffer(0)

    _UNCONTROLLED = {"uncontrolled", "white", "none"}
    return {
        fid: g for fid, g in final.items()
        if g is not None and not g.is_empty and fid.lower() not in _UNCONTROLLED
    }


# Cache dei confini admin geoBoundaries (vendorizzati al primo fetch).
_GEOBOUNDARIES_DIR = Path(__file__).resolve().parents[2] / "registry" / "substrates" / "geoboundaries"


def _load_control_table(spec: Any, base_dir: str | None) -> dict[str, str]:
    """Carica una tabella autoritativa {nome_unità: faction_id} da path o url.

    È l'interfaccia del connettore dati: una pipeline esterna (ACLED, Liveuamap,
    curatela manuale) produce questo JSON per una data, e il motore lo consuma."""
    import urllib.request

    if isinstance(spec, str):
        spec = {"url": spec} if spec.startswith(("http://", "https://")) else {"path": spec}
    if "url" in spec:
        with urllib.request.urlopen(spec["url"], timeout=30) as r:  # noqa: S310
            data = json.loads(r.read())
    else:
        p = Path(spec["path"])
        if not p.is_absolute() and base_dir:
            p = Path(base_dir) / p
        data = json.loads(p.read_text(encoding="utf-8"))
    return {str(k): str(v) for k, v in data.items()}


def _normalize_anchors(factions: list[dict[str, Any]], resolver, warnings: list[str]) -> list[dict[str, Any]]:
    """Risolve gli anchor dati come EntityRef (es. 'entity:osm:misrata') a [lon, lat].

    Così l'AI può NOMINARE le città (cosa che sa fare) invece di ricordare le
    coordinate; il motore le risolve dal substrato."""
    out = []
    for f in factions:
        g = dict(f)
        coords = []
        for a in f.get("anchors") or []:
            if isinstance(a, str):
                try:
                    rp = resolver.resolve(a).geometry.representative_point()
                    coords.append([rp.x, rp.y])
                except Exception as e:  # noqa: BLE001
                    warnings.append(f"anchor {a!r} non risolto ({e}) — ignorato")
            else:
                coords.append(a)
        g["anchors"] = coords
        out.append(g)
    return out


def render_control(ax, layer: dict[str, Any], theme, resolver, *, allow_network: bool = True,
                   base_dir: str | None = None) -> list[str]:
    """Renderizza un layer `control`. Ritorna warning non-fatali."""
    from gesta_renderer._render_zone import _fill_geoms, _stroke_geoms

    warnings: list[str] = []
    src = layer["admin_source"]
    country_ref, level = src["country"], int(src["level"])

    # Confine nazionale (Natural Earth via resolver) + unità admin (geoBoundaries).
    iso3 = country_ref.split(":")[-1]
    country = resolver.resolve(country_ref).geometry
    loader = AdminLoader(_GEOBOUNDARIES_DIR, allow_network=allow_network)
    admin = loader.load(iso3, level)

    # #1 anchors per nome-città; #3 tabella di controllo autoritativa (unità→fazione).
    factions = _normalize_anchors(layer["factions"], resolver, warnings)
    if "control_table" in layer:
        try:
            table = _load_control_table(layer["control_table"], base_dir)
            by_faction: dict[str, list[str]] = {}
            for unit, fid in table.items():
                by_faction.setdefault(fid, []).append(unit)
            for f in factions:
                f["units"] = list(f.get("units") or []) + by_faction.get(f["id"], [])
        except Exception as e:  # noqa: BLE001
            warnings.append(f"control_table non caricabile ({e}) — uso solo anchors/units")

    geoms = resolve_control(country, admin, factions)

    style = layer.get("style") or {}
    fill_opacity = float(style.get("fill_opacity", 0.5))
    outline_enum = style.get("outline", "solid")
    from gesta_renderer._render_zone import _OUTLINE_TO_LINESTYLE
    linestyle = _OUTLINE_TO_LINESTYLE.get(outline_enum, "-")
    by_id = {f["id"]: f for f in factions}

    for fid, geom in geoms.items():
        spec = by_id.get(fid, {})
        fill = theme.color(spec.get("fill") or "state_default")
        edge = theme.color(spec.get("fill") or "border_default")
        polys = [geom]
        _fill_geoms(ax, polys, facecolor=fill, edgecolor="none",
                    linewidth=0.0, alpha=fill_opacity, linestyle=linestyle)
        if outline_enum != "none":
            _stroke_geoms(ax, polys, edgecolor=edge, linewidth=float(style.get("outline_width", 1.0)),
                          linestyle=linestyle)
    return warnings


def _norm_name(s: str) -> str:
    """Normalizza un nome unità admin per il match (case/accent/space-insensitive)."""
    import unicodedata

    s = unicodedata.normalize("NFKD", str(s))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(s.lower().split())


def render_admin_choropleth(ax, layer: dict[str, Any], theme, resolver, *,
                            allow_network: bool = True, base_dir: str | None = None) -> list[str]:
    """Renderizza un `admin-choropleth`: choropleth su unità admin reali (geoBoundaries).

    Carica le unità ADM<level> del paese, le matcha (case/accent-insensitive) alle
    chiavi di `values`, e riusa il color-engine di zone choropleth
    (`_render_choropleth_members`) per quantitative (rampa classata) e qualitative
    (palette categoriale). Le unità senza dato restano neutre. Ritorna warning."""
    from gesta_renderer._render_zone import _render_choropleth_members

    warnings: list[str] = []
    src = layer["admin_source"]
    iso3 = str(src["country"]).split(":")[-1]
    level = int(src["level"])
    name_field = src.get("name_field", "shapeName")

    loader = AdminLoader(_GEOBOUNDARIES_DIR, allow_network=allow_network)
    admin = loader.load(iso3, level)

    raw_values: dict[str, Any] = layer.get("values") or {}
    norm_values = {_norm_name(k): v for k, v in raw_values.items()}

    resolved_members: list[tuple[BaseGeometry, dict[str, Any]]] = []
    matched_keys: set[str] = set()
    for _, row in admin.iterrows():
        geom = row.geometry
        if geom is None or geom.is_empty:
            continue
        unit_name = row.get(name_field) if hasattr(row, "get") else row[name_field]
        key = _norm_name(unit_name or "")
        # Only matched units carry a value/label. An unmatched unit must stay a NEUTRAL
        # member (empty dict) — never fall back to its own name as a category, or every
        # no-data unit becomes its own qualitative category (38 "categories" for the US).
        member: dict[str, Any] = {}
        if key in norm_values:
            member["value"] = norm_values[key]
            member["label"] = unit_name
            matched_keys.add(key)
        resolved_members.append((geom, member))

    matched = len(matched_keys)
    if matched == 0:
        sample = [str(getattr(r, name_field, r.get(name_field, "?")) if hasattr(r, "get") else r[name_field])
                  for _, r in admin.head(8).iterrows()]
        warnings.append(
            f"admin-choropleth: nessuna delle {len(raw_values)} chiavi `values` corrisponde alle "
            f"unità ADM{level} di {iso3}. Nomi unità disponibili (esempi): {sample}. "
            f"Usa i nomi geoBoundaries (shapeName)."
        )
    elif matched < len(norm_values):
        unmatched = [k for k in raw_values if _norm_name(k) not in matched_keys]
        warnings.append(
            f"admin-choropleth: {len(unmatched)} chiave/i `values` non corrispondono ad alcuna "
            f"unità ADM{level} di {iso3} e sono ignorate: {unmatched[:10]}."
        )

    subtype = layer.get("subtype", "choropleth-quantitative")
    style = layer.get("style") or {}
    fill_opacity = float(style.get("fill_opacity", 0.85))
    outline_color = theme.color("border_default")
    outline_width = float(style.get("outline_width", 0.4))
    warnings += _render_choropleth_members(
        ax, layer, theme, subtype, resolved_members,
        outline_color, outline_width, fill_opacity,
    )
    return warnings

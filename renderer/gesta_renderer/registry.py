"""Resolver del registry Gesta.

Risolve qualified id (`namespace/name@version`) a file YAML nel registry locale.
V0.1 supporta solo registry locale (`../registry/`); V1.1 aggiungerà fetch remoto
con cache.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gesta_renderer.loader import load_yaml

logger = logging.getLogger(__name__)

_QUALIFIED_ID_PATTERN = re.compile(
    r"^(?P<namespace>[a-z][a-z0-9-]*)/(?P<name>[a-z][a-z0-9-]*)@(?P<version>[0-9]+\.[0-9]+(?:\.[0-9]+)?)$"
)

# Path al registry — risale dal package alla root del repo
_PACKAGE_ROOT = Path(__file__).resolve().parent.parent.parent
_REGISTRY_DIR = _PACKAGE_ROOT / "registry"


class RegistryError(Exception):
    """Errore di risoluzione di un asset nel registry."""


@dataclass(frozen=True)
class QualifiedId:
    """Identificatore qualificato di un asset (classe o schema).

    Esempio: `gesta-core/continental-narrative@1.0` → namespace='gesta-core',
    name='continental-narrative', version='1.0'.
    """

    namespace: str
    name: str
    version: str

    @classmethod
    def parse(cls, s: str) -> QualifiedId:
        """Parse di una stringa qualified id.

        Raises:
            RegistryError: stringa non valida.
        """
        m = _QUALIFIED_ID_PATTERN.match(s)
        if not m:
            raise RegistryError(
                f"Qualified id invalido: {s!r}. "
                f"Atteso: <namespace>/<name>@<version> (es. gesta-core/continental-narrative@1.0)"
            )
        return cls(
            namespace=m.group("namespace"),
            name=m.group("name"),
            version=m.group("version"),
        )

    def __str__(self) -> str:
        return f"{self.namespace}/{self.name}@{self.version}"


class Registry:
    """Registry locale di classi, schemi, substrati.

    V0.1: solo lookup locale via filesystem.
    V1.1: aggiunta cache + fetch remoto.
    """

    def __init__(self, root: str | Path | None = None):
        """Inizializza il registry.

        Args:
            root: Path alla directory `registry/`. Default: trovato automaticamente
                relativo al package.
        """
        self.root = Path(root) if root is not None else _REGISTRY_DIR
        if not self.root.is_dir():
            raise RegistryError(
                f"Registry directory non trovata: {self.root}. "
                f"Verificare che registry/ sia presente nel repo."
            )

    def resolve_class(self, qid: str | QualifiedId) -> dict[str, Any]:
        """Risolve una classe e restituisce il contenuto del file YAML.

        Args:
            qid: Qualified id stringa o oggetto.

        Returns:
            Dict del file classe.

        Raises:
            RegistryError: classe non trovata o non valida.
        """
        return self._resolve_asset("classes", qid, expected_suffix=".gesta-class.yaml")

    def load_theme(self, qid: str | QualifiedId) -> dict[str, Any]:
        """Risolve un tema (`registry/themes/<ns>/<name>@<ver>.gesta-theme.yaml`).

        Lo skin visivo (palette/tipografia/features), applicabile a una mappa via
        il campo `theme` del documento, sovrascrive il tema di default della classe.
        """
        return self._resolve_asset("themes", qid, expected_suffix=".gesta-theme.yaml")

    def resolve_schema(self, qid: str | QualifiedId) -> dict[str, Any]:
        """Risolve uno schema map-type e restituisce il contenuto del file YAML."""
        return self._resolve_asset("schemas", qid, expected_suffix=".gesta-schema.yaml")

    def _resolve_asset(
        self,
        category: str,
        qid: str | QualifiedId,
        expected_suffix: str,
    ) -> dict[str, Any]:
        if isinstance(qid, str):
            qid = QualifiedId.parse(qid)

        # Path: registry/<category>/<namespace>/<name>@<version><suffix>
        candidates = [
            self.root / category / qid.namespace / f"{qid.name}@{qid.version}{expected_suffix}",
            # Tentativo con .0 patch (es. @1.0 → @1.0.0)
            self.root
            / category
            / qid.namespace
            / f"{qid.name}@{qid.version}.0{expected_suffix}",
        ]

        for candidate in candidates:
            if candidate.is_file():
                return load_yaml(candidate)

        raise RegistryError(
            f"{category[:-1].capitalize()} non trovato nel registry: {qid}. "
            f"Tentati: {[str(c.relative_to(self.root)) for c in candidates]}"
        )

    def load_substrate_disputed_territories(
        self, detail_level: str = "continental"
    ) -> dict[str, Any]:
        """Carica il substrato dei territori contesi.

        Risolve i `geometry_ref` referenziando file GeoJSON esterni in
        `disputed-territories/geometries/`. Le chiavi del `geometry_ref`
        sono **livelli di dettaglio astratti** (non nomi di risoluzione
        di un fornitore specifico):

            - `local`     — scala urbana / battaglia, ~1:1M (OSM-served, V0.4+)
            - `regional`  — scala sub-country, ~1:10M (NE 10m oggi)
            - `continental` — scala country/multi-country, ~1:50M (NE 50m)
            - `world`     — scala globo, ~1:110M (NE non distribuisce disputed
                            a questa scala — fallback automatico a continental)

        Schema `geometry_ref`:
        ```json
        "geometry_ref": {
          "regional": "geometries/<id>-10m.geojson",
          "continental": "geometries/<id>-50m.geojson"
        }
        ```

        Il fatto che oggi `regional`/`continental` siano serviti da Natural
        Earth è un dettaglio del *provider* (dichiarato nel `_provenance`
        del file GeoJSON), non dello schema. Quando OSM arriverà come
        provider di `local`, lo schema non cambia forma — si estende.

        Fallback: se il `detail_level` richiesto non è disponibile, prova
        nell'ordine richiesto → continental → regional → local. Skip
        silenzioso se nessuno è presente.

        Args:
            detail_level: livello di dettaglio astratto (`local`, `regional`,
                `continental`, `world`). Il chiamante mappa la propria
                resolution del basemap a detail_level.

        Returns:
            dict con `territories[].geometry` popolato dove possibile, +
            `territories[]._geometry_detail_level` (livello effettivamente usato).
        """
        path = self.root / "substrates" / "disputed-territories" / "v1.json"
        if not path.is_file():
            raise RegistryError(f"Substrate disputed-territories non trovato: {path}")
        import json
        with path.open(encoding="utf-8") as f:
            data = json.load(f)
        base_dir = path.parent
        # Cascata di fallback per detail_level
        fallback_order = [detail_level, "continental", "regional", "local"]
        seen = set()
        fallback_order = [r for r in fallback_order if not (r in seen or seen.add(r))]

        for territory in data.get("territories", []):
            if "geometry" not in territory:
                ref = territory.get("geometry_ref")
                if ref:
                    chosen_path = None
                    chosen_level = None
                    # Sorgente primaria (V0.3.1 — vedi NE-CROSSWALK-CANDIDATE.md):
                    # Natural Earth disputed_areas keyed-by-WIKIDATAID. NE è un
                    # geometry provider nella cascata, NON un motore semantico:
                    # i `modes` restano Gesta-native. Si attiva solo se l'entry
                    # dichiara `geometry_ref.natural_earth` (additivo, dormiente
                    # finché il crosswalk non è validato).
                    if isinstance(ref, dict) and isinstance(ref.get("natural_earth"), dict):
                        ne_geom, ne_prov = self._resolve_ne_disputed_geometry(
                            ref["natural_earth"], detail_level
                        )
                        if ne_geom is not None:
                            territory["geometry"] = ne_geom
                            territory["_geometry_provenance"] = ne_prov
                            territory["_geometry_detail_level"] = "natural_earth"
                    if isinstance(ref, str):
                        chosen_path = base_dir / ref
                        chosen_level = "legacy"
                    elif isinstance(ref, dict) and "geometry" not in territory:
                        # Fallback ai GeoJSON curati (i buchi NE: Tibet, Xinjiang, …).
                        for lvl in fallback_order:
                            if lvl in ref:
                                candidate = base_dir / ref[lvl]
                                if candidate.is_file():
                                    chosen_path = candidate
                                    chosen_level = lvl
                                    break
                    if chosen_path is not None and chosen_path.is_file():
                        with chosen_path.open(encoding="utf-8") as gf:
                            feature = json.load(gf)
                        territory["geometry"] = feature.get("geometry")
                        props = feature.get("properties", {})
                        territory["_geometry_provenance"] = props.get("_provenance")
                        territory["_geometry_detail_level"] = chosen_level

            # Linea 2 D8.1: popola sub_geometries se presenti (per
            # tri-partition rendering, es. Kashmir azad/jammu/aksai-chin).
            sub_geoms = territory.get("sub_geometries")
            if isinstance(sub_geoms, dict):
                for sub_id, sub_data in sub_geoms.items():
                    if not isinstance(sub_data, dict) or "geometry" in sub_data:
                        continue
                    sub_chosen_path = None
                    sub_chosen_level = None
                    for lvl in fallback_order:
                        if lvl in sub_data:
                            candidate = base_dir / sub_data[lvl]
                            if candidate.is_file():
                                sub_chosen_path = candidate
                                sub_chosen_level = lvl
                                break
                    if sub_chosen_path is None or not sub_chosen_path.is_file():
                        continue
                    with sub_chosen_path.open(encoding="utf-8") as gf:
                        sub_feature = json.load(gf)
                    sub_data["geometry"] = sub_feature.get("geometry")
                    sub_data["_geometry_detail_level"] = sub_chosen_level
        return data

    # NE disputed_areas scale per detail_level astratto. 50m usa il layer
    # "breakaway_disputed_areas"; 10m/110m usano "disputed_areas".
    _NE_DISPUTED_SHP = {
        "10m": ("disputed_10m", "ne_10m_admin_0_disputed_areas.shp"),
        "50m": ("disputed_50m", "ne_50m_admin_0_breakaway_disputed_areas.shp"),
        "110m": ("disputed_110m", "ne_110m_admin_0_disputed_areas.shp"),
    }
    _NE_DETAIL_FOR_LEVEL = {
        "local": "10m", "regional": "10m", "continental": "50m", "world": "110m",
    }

    def _resolve_ne_disputed_geometry(
        self, spec: dict[str, Any], detail_level: str
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Estrae una geometria dal layer NE disputed_areas via `spec`.

        spec: {"wikidataid": "Q7835", "detail"?: "10m"|"50m"|"110m",
               "name"?: <substring BRK_NAME/NAME per i feature senza WIKIDATAID>,
               "sovereign"?: <substring SOVEREIGNT/ADMIN per il caso LoC≠claim/POV>}

        Le feature che matchano vengono unite (union). Ritorna `(geometry_dict,
        provenance)` o `(None, None)` se shapefile assente o nessun match — il
        chiamante ricade allora sui GeoJSON curati. NE è qui un *provider*: la
        semantica (modes, sovereign_colors) resta nel substrato Gesta.
        """
        scale = spec.get("detail") or self._NE_DETAIL_FOR_LEVEL.get(detail_level, "50m")
        entry = self._NE_DISPUTED_SHP.get(scale)
        if entry is None:
            return None, None
        shp = self.root / "substrates" / "natural-earth" / entry[0] / entry[1]
        if not shp.is_file():
            logger.warning("NE disputed shapefile assente a scala %s: %s", scale, shp)
            return None, None
        try:
            import geopandas as gpd  # lazy: il path offline-puro non lo richiede
            from shapely.geometry import mapping as shapely_mapping
            from shapely.ops import unary_union
        except ImportError as e:  # pragma: no cover
            logger.warning("geopandas/shapely non disponibili per NE disputed: %s", e)
            return None, None

        gdf = gpd.read_file(shp)
        sel = gdf
        wd = spec.get("wikidataid")
        wds = spec.get("wikidataids")  # lista, per territori con poligoni multi-id (es. Donbass)
        if "WIKIDATAID" in sel.columns:
            if wds:
                wanted = {str(x) for x in wds}
                sel = sel[sel["WIKIDATAID"].astype(str).isin(wanted)]
            elif wd:
                sel = sel[sel["WIKIDATAID"].astype(str) == str(wd)]
        name = spec.get("name")
        if name:
            cols = [c for c in ("BRK_NAME", "NAME", "NAME_EN") if c in sel.columns]
            mask = False
            for c in cols:
                mask = mask | sel[c].astype(str).str.contains(name, case=False, na=False)
            sel = sel[mask]
        sov = spec.get("sovereign")
        if sov:
            cols = [c for c in ("SOVEREIGNT", "ADMIN") if c in sel.columns]
            mask = False
            for c in cols:
                mask = mask | sel[c].astype(str).str.contains(sov, case=False, na=False)
            sel = sel[mask]
        if len(sel) == 0:
            logger.warning("NE disputed: nessun match per spec=%r a scala %s", spec, scale)
            return None, None
        geom = unary_union(list(sel.geometry))
        prov = {
            "source": f"natural-earth-{scale}",
            "layer": entry[1].replace(".shp", ""),
            "wikidataid": wd or wds,
            "n_features": int(len(sel)),
            "filters": {k: spec[k] for k in ("name", "sovereign") if spec.get(k)},
        }
        return shapely_mapping(geom), prov


    def load_substrate_contested_toponyms(self) -> dict[str, Any]:
        """Carica il substrato dei toponimi controversi."""
        path = self.root / "substrates" / "contested-toponyms" / "v1.json"
        if not path.is_file():
            raise RegistryError(f"Substrate contested-toponyms non trovato: {path}")
        import json
        with path.open(encoding="utf-8") as f:
            return json.load(f)

    def list_classes(self, namespace: str = "gesta-core") -> list[QualifiedId]:
        """Elenca le classi disponibili in un namespace."""
        return self._list_assets("classes", namespace, ".gesta-class.yaml")

    def list_schemas(self, namespace: str = "gesta-core") -> list[QualifiedId]:
        """Elenca gli schemi map-type disponibili in un namespace."""
        return self._list_assets("schemas", namespace, ".gesta-schema.yaml")

    def _list_assets(self, category: str, namespace: str, suffix: str) -> list[QualifiedId]:
        ns_dir = self.root / category / namespace
        if not ns_dir.is_dir():
            return []
        results: list[QualifiedId] = []
        for f in ns_dir.iterdir():
            if not f.name.endswith(suffix):
                continue
            stem = f.name[: -len(suffix)]
            # stem = "<name>@<version>"
            if "@" not in stem:
                continue
            name, version = stem.rsplit("@", 1)
            try:
                results.append(QualifiedId(namespace=namespace, name=name, version=version))
            except (ValueError, RegistryError):
                continue
        return sorted(results, key=lambda q: (q.name, q.version))


# Mapping NE resolution → detail_level. Usato dal renderer/CLI per tradurre
# la `basemap.substrate.base` del fixture nel livello di dettaglio astratto.
NE_RESOLUTION_TO_DETAIL_LEVEL = {
    "10m": "regional",
    "50m": "continental",
    "110m": "world",
}


def ne_resolution_to_detail_level(resolution: str) -> str:
    """Converte una resolution Natural Earth in detail_level astratto."""
    return NE_RESOLUTION_TO_DETAIL_LEVEL.get(resolution, "continental")

"""Geocoding providers per la cascata dell'EntityResolver.

Foundation del "salto data-driven" (docs/data-driven-leap-study.md, Area 1) e
giunzione di **estensibilità di terze parti**: chiunque può agganciare il proprio
gazetteer/DB implementando il Protocol `GeocodingProvider` (entity_resolver.py) e
registrandolo, senza modificare il core. Due meccanismi:

1. **Clona la repo e aggiungi un mattoncino** → decoratore `@register_geocoding_provider("name")`
   su una factory; poi `create_geocoding_provider("name", **config)` o composizione
   per-nome via config.
2. **Installa un pacchetto-plugin via pip** → `discover_entry_point_providers()` carica
   le factory pubblicate sotto l'entry-point group `gesta_maps.geocoding_providers`,
   zero modifiche al core.

Provider Gesta di default: `GeoNamesLocalProvider` (terza via dello studio: dump
GeoNames locale in SQLite — offline, privato, riproducibile, no-lock-in, no ES).
Pelias/WHG/API a pagamento si aggiungono come ulteriori provider che implementano
lo stesso Protocol.
"""

from __future__ import annotations

import csv
import json
import logging
import sqlite3
from collections.abc import Callable
from pathlib import Path

from shapely.geometry import Point, shape

from gesta_renderer.entity_resolver import GeocodingProvider, ResolvedEntity

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Registry — "clona la repo e aggiungi un mattoncino"
# --------------------------------------------------------------------------- #

#: name → factory che costruisce un GeocodingProvider da config.
_PROVIDER_REGISTRY: dict[str, Callable[..., GeocodingProvider]] = {}


def register_geocoding_provider(
    name: str,
) -> Callable[[Callable[..., GeocodingProvider]], Callable[..., GeocodingProvider]]:
    """Decoratore per registrare una factory di provider sotto un nome.

    Uso (in repo o in un mattoncino aggiunto clonando):
        @register_geocoding_provider("my-gazetteer")
        def _make(**config) -> GeocodingProvider:
            return MyProvider(**config)
    """

    def deco(factory: Callable[..., GeocodingProvider]) -> Callable[..., GeocodingProvider]:
        if name in _PROVIDER_REGISTRY:
            logger.warning("Geocoding provider %r già registrato: sovrascrivo.", name)
        _PROVIDER_REGISTRY[name] = factory
        return factory

    return deco


def create_geocoding_provider(name: str, **config) -> GeocodingProvider:
    """Costruisce un provider registrato per nome. Solleva KeyError se ignoto."""
    if name not in _PROVIDER_REGISTRY:
        raise KeyError(
            f"Geocoding provider {name!r} non registrato. Disponibili: "
            f"{available_providers()}. Registra una factory con "
            f"@register_geocoding_provider({name!r}) o installa un plugin che la pubblica."
        )
    return _PROVIDER_REGISTRY[name](**config)


def available_providers() -> list[str]:
    """Nomi dei provider attualmente registrati (in ordine alfabetico)."""
    return sorted(_PROVIDER_REGISTRY)


def default_substrates_root() -> Path:
    """Cartella `registry/substrates/` (risale dal package alla root del repo)."""
    return Path(__file__).resolve().parents[2] / "registry" / "substrates"


def default_geocoding_providers(
    substrates_root: str | Path | None = None,
) -> list[GeocodingProvider]:
    """Cascata di default auto-rilevata dai substrati presenti su disco.

    - `geonames/geonames.sqlite` presente → `GeoNamesLocalProvider` (moderno).
    - `whg/whg.sqlite` presente → `WHGLocalProvider` (storico).
    - Provider di terze parti pubblicati via entry-points, se la loro factory è
      invocabile **senza argomenti** (contratto per l'auto-caricamento; quelle
      che richiedono config vanno cablate esplicitamente).

    Vuota se nessun DB è presente → comportamento storico invariato (es. in CI/
    test senza substrati). I provider sono prefix-scoped (`geonames:`/`whg:`) e la
    cascata scatta solo dopo un miss del built-in, quindi aggiungere provider
    non altera mai una risoluzione già riuscita.
    """
    root = Path(substrates_root) if substrates_root else default_substrates_root()
    providers: list[GeocodingProvider] = []

    geonames_db = root / "geonames" / "geonames.sqlite"
    if geonames_db.exists():
        providers.append(GeoNamesLocalProvider(geonames_db))
    whg_db = root / "whg" / "whg.sqlite"
    if whg_db.exists():
        providers.append(WHGLocalProvider(whg_db))

    for name in discover_entry_point_providers():
        try:
            providers.append(create_geocoding_provider(name))
        except TypeError:
            logger.info(
                "Provider plugin %r richiede config: non auto-caricato "
                "(cablalo esplicitamente via fallback_providers).", name,
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("Provider plugin %r non istanziato: %s", name, e)

    return providers


def discover_entry_point_providers(
    group: str = "gesta_maps.geocoding_providers",
) -> list[str]:
    """Scopre e registra provider pubblicati da pacchetti-plugin via entry-points.

    Un plugin installato via pip dichiara nel suo pyproject:
        [project.entry-points."gesta_maps.geocoding_providers"]
        my-gazetteer = "my_pkg.module:make_provider"
    e questa funzione lo registra nel registry senza modifiche al core. Difensiva:
    se entry-points non disponibili o un plugin fallisce il load, logga e prosegue.

    Returns: i nomi dei provider scoperti e registrati in questa chiamata.
    """
    discovered: list[str] = []
    try:
        from importlib.metadata import entry_points
    except Exception:  # noqa: BLE001 — ambiente senza importlib.metadata
        return discovered
    try:
        eps = entry_points(group=group)
    except TypeError:
        # Python <3.10 API: entry_points() ritorna un dict-like
        eps = entry_points().get(group, [])  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        return discovered
    for ep in eps:
        try:
            factory = ep.load()
            register_geocoding_provider(ep.name)(factory)
            discovered.append(ep.name)
        except Exception as e:  # noqa: BLE001 — un plugin difettoso non abortisce l'avvio
            logger.warning("Plugin geocoding %r non caricato: %s", ep.name, e)
    return discovered


# --------------------------------------------------------------------------- #
# GeoNames local provider — la "terza via" dello studio
# --------------------------------------------------------------------------- #

#: Colonne del dump GeoNames `allCountries.txt` (TSV, no header). Vedi
#: https://download.geonames.org/export/dump/ — "geoname" table.
_GEONAMES_COLS = {
    "geonameid": 0, "name": 1, "asciiname": 2, "alternatenames": 3,
    "latitude": 4, "longitude": 5, "feature_class": 6, "feature_code": 7,
    "country_code": 8, "population": 14,
}


#: Codici `isolanguage` di GeoNames che NON sono nomi toponomastici (link, codici
#: aeroportuali, postali, Wikidata id, ecc.): esclusi dall'indice dei nomi.
_ALT_NAME_LANG_BLOCKLIST = {
    "link", "wkdt", "iata", "icao", "faac", "tcid", "unlc", "post", "phon", "piny",
}


def build_geonames_sqlite(
    tsv_path: str | Path,
    db_path: str | Path,
    alt_names_path: str | Path | None = None,
) -> int:
    """Costruisce un indice SQLite da un dump GeoNames TSV (`allCountries.txt`
    o un estratto). Idempotente: ricrea le tabelle. Ritorna il numero di luoghi.

    Se `alt_names_path` è dato (dump `alternateNamesV2.txt`), indicizza anche i
    **nomi alternati/storici** — è la via SCALABILE per la risoluzione di toponimi
    d'epoca ("Austerlitz" → Slavkov u Brna): bulk, locale, no export manuale. Per
    tenere la tabella piccola, ingerisce SOLO gli alternate name dei geonameid già
    presenti in `places` (filtro). Lo stesso DB pinnato → riproducibilità.

    Usabile col dump completo (~12M righe, ops) o con estratti/fixture di test.
    """
    tsv_path = Path(tsv_path)
    db_path = Path(db_path)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("DROP TABLE IF EXISTS places")
        # name/asciiname COLLATE NOCASE → match case-insensitive sull'indice.
        conn.execute(
            """
            CREATE TABLE places (
                geonameid     INTEGER PRIMARY KEY,
                name          TEXT COLLATE NOCASE,
                asciiname     TEXT COLLATE NOCASE,
                lat           REAL,
                lon           REAL,
                feature_class TEXT,
                country_code  TEXT,
                population    INTEGER
            )
            """
        )
        rows = 0
        with open(tsv_path, encoding="utf-8", newline="") as fh:
            reader = csv.reader(fh, delimiter="\t", quoting=csv.QUOTE_NONE)
            batch = []
            for rec in reader:
                if len(rec) <= _GEONAMES_COLS["population"]:
                    continue  # riga malformata
                try:
                    batch.append((
                        int(rec[_GEONAMES_COLS["geonameid"]]),
                        rec[_GEONAMES_COLS["name"]],
                        rec[_GEONAMES_COLS["asciiname"]],
                        float(rec[_GEONAMES_COLS["latitude"]]),
                        float(rec[_GEONAMES_COLS["longitude"]]),
                        rec[_GEONAMES_COLS["feature_class"]],
                        rec[_GEONAMES_COLS["country_code"]],
                        int(rec[_GEONAMES_COLS["population"]] or 0),
                    ))
                except (ValueError, IndexError):
                    continue
                if len(batch) >= 10000:
                    conn.executemany("INSERT OR REPLACE INTO places VALUES (?,?,?,?,?,?,?,?)", batch)
                    rows += len(batch)
                    batch = []
            if batch:
                conn.executemany("INSERT OR REPLACE INTO places VALUES (?,?,?,?,?,?,?,?)", batch)
                rows += len(batch)
        conn.execute("CREATE INDEX idx_name ON places(name COLLATE NOCASE)")
        conn.execute("CREATE INDEX idx_asciiname ON places(asciiname COLLATE NOCASE)")
        conn.commit()

        if alt_names_path is not None:
            _ingest_alternate_names(conn, Path(alt_names_path))
        return rows
    finally:
        conn.close()


# alternateNamesV2.txt: alternateNameId, geonameid, isolanguage, alternate_name,
# isPreferredName, isShortName, isColloquial, isHistoric, from, to
_ALT_COLS = {"geonameid": 1, "lang": 2, "name": 3, "is_historic": 7, "dfrom": 8, "dto": 9}


def _ingest_alternate_names(conn: sqlite3.Connection, alt_path: Path) -> int:
    """Indicizza i nomi alternati/storici per i SOLI geonameid già in `places`."""
    known = {row[0] for row in conn.execute("SELECT geonameid FROM places")}
    conn.execute("DROP TABLE IF EXISTS alt_names")
    conn.execute(
        """
        CREATE TABLE alt_names (
            geonameid   INTEGER,
            name        TEXT COLLATE NOCASE,
            is_historic INTEGER,
            lang        TEXT
        )
        """
    )
    rows = 0
    with open(alt_path, encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh, delimiter="\t", quoting=csv.QUOTE_NONE)
        batch = []
        for rec in reader:
            if len(rec) <= _ALT_COLS["name"]:
                continue
            try:
                gid = int(rec[_ALT_COLS["geonameid"]])
            except ValueError:
                continue
            if gid not in known:
                continue
            name = rec[_ALT_COLS["name"]]
            lang = rec[_ALT_COLS["lang"]]
            if not name or lang in _ALT_NAME_LANG_BLOCKLIST:
                continue
            is_hist = 1 if (len(rec) > _ALT_COLS["is_historic"]
                            and rec[_ALT_COLS["is_historic"]] == "1") else 0
            batch.append((gid, name, is_hist, lang))
            if len(batch) >= 10000:
                conn.executemany("INSERT INTO alt_names VALUES (?,?,?,?)", batch)
                rows += len(batch)
                batch = []
        if batch:
            conn.executemany("INSERT INTO alt_names VALUES (?,?,?,?)", batch)
            rows += len(batch)
    conn.execute("CREATE INDEX idx_alt_name ON alt_names(name COLLATE NOCASE)")
    conn.commit()
    return rows


class GeoNamesLocalProvider:
    """Provider di geocoding su dump GeoNames locale (SQLite). Implementa il
    Protocol `GeocodingProvider`.

    Gestisce due forme di ref:
    - `entity:geonames:<id>` — lookup esatto per geonameid (deterministico).
    - `entity:geonames:name:<query>` — name-based; disambigua scegliendo la
      voce a popolazione maggiore (deterministico dato un dump pinnato).

    Ritorna `None` per ref che non gli competono o nomi non trovati → la cascata
    prova il provider successivo. Modern-only: i nomi storici (es. "Austerlitz"
    per "Slavkov u Brna") sono compito del provider storico (WHG).
    """

    name = "geonames-local"
    _PREFIX = "geonames:"

    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)

    def _connect(self) -> sqlite3.Connection:
        # check_same_thread=False: il renderer può girare in thread di un server.
        return sqlite3.connect(self.db_path, check_same_thread=False)

    def resolve(self, entity_ref: str) -> ResolvedEntity | None:
        ref = entity_ref
        if ref.startswith("entity:"):
            ref = ref[len("entity:"):]
        if not ref.startswith(self._PREFIX):
            return None  # non è un ref geonames → passo
        payload = ref[len(self._PREFIX):]

        conn = self._connect()
        try:
            if payload.startswith("name:"):
                query = payload[len("name:"):].strip()
                # Unisce match sul nome canonico E sui nomi alternati/storici,
                # scegliendo la voce a popolazione maggiore. Così "Austerlitz"
                # (nome storico di Slavkov u Brna, pop. 6500) batte l'omonimo
                # villaggio olandese che si chiama letteralmente "Austerlitz".
                # La disambiguazione fine per contesto resta al layer AI. La
                # tabella alt_names è assente in un DB senza alternateNames →
                # fallback al solo match canonico.
                try:
                    row = conn.execute(
                        """
                        SELECT geonameid, name, lat, lon FROM (
                            SELECT geonameid, name, lat, lon, population FROM places
                            WHERE name = ? OR asciiname = ?
                            UNION
                            SELECT p.geonameid, p.name, p.lat, p.lon, p.population
                            FROM alt_names a JOIN places p ON p.geonameid = a.geonameid
                            WHERE a.name = ?
                        )
                        ORDER BY population DESC, geonameid ASC
                        LIMIT 1
                        """,
                        (query, query, query),
                    ).fetchone()
                except sqlite3.OperationalError:
                    row = conn.execute(
                        """
                        SELECT geonameid, name, lat, lon FROM places
                        WHERE name = ? OR asciiname = ?
                        ORDER BY population DESC, geonameid ASC
                        LIMIT 1
                        """,
                        (query, query),
                    ).fetchone()
            else:
                try:
                    gid = int(payload)
                except ValueError:
                    return None
                row = conn.execute(
                    "SELECT geonameid, name, lat, lon FROM places WHERE geonameid = ?",
                    (gid,),
                ).fetchone()
        finally:
            conn.close()

        if row is None:
            return None
        geonameid, name, lat, lon = row
        return ResolvedEntity(
            entity_ref=entity_ref,
            canonical_id=f"geonames:{geonameid}",
            source=self.name,
            geometry=Point(lon, lat),
            name=name,
        )


@register_geocoding_provider("geonames-local")
def _make_geonames_local(db_path: str | Path, **_ignored) -> GeocodingProvider:
    """Factory registrata: `create_geocoding_provider("geonames-local", db_path=...)`."""
    return GeoNamesLocalProvider(db_path)


# --------------------------------------------------------------------------- #
# World Historical Gazetteer (WHG) local provider — provider STORICO
# --------------------------------------------------------------------------- #
# Lo studio (Area 1) raccomanda WHG per i toponimi d'epoca: è ciò che risolve
# "Austerlitz" → geometria, anche se il nome moderno è "Slavkov u Brna". Stesso
# pattern locale/riproducibile della terza via, ma su Linked Places Format (LPF,
# GeoJSON temporale): il match avviene su TUTTE le forme di nome (titolo +
# varianti storiche/multilingue), non solo sul nome canonico moderno.


def build_whg_sqlite(lpf_path: str | Path, db_path: str | Path) -> int:
    """Costruisce un indice SQLite da un dataset WHG in Linked Places Format
    (FeatureCollection GeoJSON/JSON-LD). Idempotente. Ritorna il numero di luoghi.

    Per ogni Feature estrae: id (`@id`/`id`), titolo (`properties.title`), tutte
    le forme di nome (titolo + `names[].toponym`), e un punto rappresentativo
    della geometria (representative_point, fallback centroid). Le forme di nome
    finiscono in una tabella separata `names` (molti-a-uno) così il lookup per
    nome storico trova il luogo. Un dataset pinnato → riproducibilità.
    """
    lpf_path = Path(lpf_path)
    db_path = Path(db_path)
    data = json.loads(lpf_path.read_text(encoding="utf-8"))
    features = data.get("features", []) if isinstance(data, dict) else []

    conn = sqlite3.connect(db_path)
    try:
        conn.execute("DROP TABLE IF EXISTS whg_places")
        conn.execute("DROP TABLE IF EXISTS whg_names")
        conn.execute(
            "CREATE TABLE whg_places (place_id TEXT PRIMARY KEY, title TEXT, lat REAL, lon REAL)"
        )
        conn.execute(
            "CREATE TABLE whg_names (place_id TEXT, name TEXT COLLATE NOCASE)"
        )
        n_places = 0
        for feat in features:
            if not isinstance(feat, dict):
                continue
            pid = str(feat.get("@id") or feat.get("id") or "")
            if not pid:
                continue
            geom_json = feat.get("geometry")
            if not geom_json:
                continue
            try:
                geom = shape(geom_json)
                pt = geom.representative_point()
            except Exception:  # noqa: BLE001 — geometrie LPF eterogenee (GeometryCollection ecc.)
                try:
                    pt = shape(geom_json).centroid
                except Exception:  # noqa: BLE001
                    continue
            title = (feat.get("properties") or {}).get("title") or pid
            names = {title}
            for nm in feat.get("names") or []:
                if isinstance(nm, dict):
                    t = nm.get("toponym") or nm.get("citation")
                    if t:
                        names.add(t)
            conn.execute(
                "INSERT OR REPLACE INTO whg_places VALUES (?,?,?,?)",
                (pid, title, pt.y, pt.x),
            )
            conn.executemany(
                "INSERT INTO whg_names VALUES (?,?)",
                [(pid, nm) for nm in names],
            )
            n_places += 1
        conn.execute("CREATE INDEX idx_whg_name ON whg_names(name COLLATE NOCASE)")
        conn.commit()
        return n_places
    finally:
        conn.close()


class WHGLocalProvider:
    """Provider storico su dataset WHG locale (SQLite da LPF). Implementa il
    Protocol `GeocodingProvider`.

    Forme di ref:
    - `entity:whg:<id>` — lookup esatto per place id WHG.
    - `entity:whg:name:<query>` — match su QUALSIASI forma di nome (titolo o
      variante storica/multilingue): è il path che risolve "Austerlitz" alla
      geometria di Slavkov u Brna.

    Ritorna `None` per ref non-suoi o nomi non trovati → la cascata prosegue.
    """

    name = "whg-local"
    _PREFIX = "whg:"

    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path, check_same_thread=False)

    def resolve(self, entity_ref: str) -> ResolvedEntity | None:
        ref = entity_ref
        if ref.startswith("entity:"):
            ref = ref[len("entity:"):]
        if not ref.startswith(self._PREFIX):
            return None
        payload = ref[len(self._PREFIX):]

        conn = self._connect()
        try:
            if payload.startswith("name:"):
                query = payload[len("name:"):].strip()
                row = conn.execute(
                    """
                    SELECT p.place_id, p.title, p.lat, p.lon
                    FROM whg_names n JOIN whg_places p ON p.place_id = n.place_id
                    WHERE n.name = ?
                    ORDER BY p.place_id ASC
                    LIMIT 1
                    """,
                    (query,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT place_id, title, lat, lon FROM whg_places WHERE place_id = ?",
                    (payload,),
                ).fetchone()
        finally:
            conn.close()

        if row is None:
            return None
        place_id, title, lat, lon = row
        return ResolvedEntity(
            entity_ref=entity_ref,
            canonical_id=f"whg:{place_id}",
            source=self.name,
            geometry=Point(lon, lat),
            name=title,
        )


@register_geocoding_provider("whg-local")
def _make_whg_local(db_path: str | Path, **_ignored) -> GeocodingProvider:
    """Factory registrata: `create_geocoding_provider("whg-local", db_path=...)`."""
    return WHGLocalProvider(db_path)


# --------------------------------------------------------------------------- #
# Online geocoders — SNAPSHOT-ONLY (NON nella cascata di render-time)          #
# --------------------------------------------------------------------------- #
#
# Decisione di design (2026-06-10, con Jack): il geocoding online gira UNA VOLTA
# in uno step di snapshot (`gesta geocode`) che scrive coordinate + provenienza
# nel DSL; il renderer resta offline-puro, preservando il core bet
# (stesso DSL → stessa mappa). Questi provider quindi NON sono mai aggiunti a
# `default_geocoding_providers()`: li usa solo il tool di snapshot.
#
# Risolvono il ref `entity:geo:name:<query>` (prefisso `geo:` = "geocoda online")
# in un Point. La disambiguazione fine resta umana: lo snapshot mostra un diff
# rivedibile con la confidence prima di scrivere.

_GEO_PREFIX = "geo:"


def parse_geo_query(entity_ref: str) -> str | None:
    """Estrae la query da un ref `entity:geo:name:<query>` (o `entity:geo:<query>`).

    Ritorna None se il ref non è un riferimento di geocoding online.
    """
    ref = entity_ref
    if ref.startswith("entity:"):
        ref = ref[len("entity:"):]
    if not ref.startswith(_GEO_PREFIX):
        return None
    payload = ref[len(_GEO_PREFIX):]
    if payload.startswith("name:"):
        payload = payload[len("name:"):]
    return payload.strip() or None


def _ssl_context():
    """An SSL context trusting certifi's CA bundle when available.

    Works around stock-Python installs (notably macOS python.org) that ship without
    a usable system trust store, where urllib raises CERTIFICATE_VERIFY_FAILED. Falls
    back to the default context if certifi isn't installed.
    """
    import ssl

    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:  # noqa: BLE001
        return ssl.create_default_context()


def _http_get_json(url: str, user_agent: str, timeout: float):
    """GET JSON con User-Agent identificante. Eccezioni propagate al chiamante."""
    import urllib.request

    req = urllib.request.Request(url, headers={"User-Agent": user_agent})
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8"))


class NominatimProvider:
    """Geocoder online OSM/Nominatim (default). Implementa `GeocodingProvider`.

    Policy d'uso Nominatim: max ~1 req/s, User-Agent identificante obbligatorio,
    niente uso massivo sul server pubblico. Lo snapshot batcha con un ritardo.
    Per volumi maggiori puntare `base_url` a un'istanza self-host.
    """

    name = "nominatim"

    def __init__(
        self,
        *,
        base_url: str = "https://nominatim.openstreetmap.org/search",
        user_agent: str = "GestaMaps/1.0 (geocoding snapshot; +https://gesta-maps.com)",
        timeout: float = 15.0,
    ):
        self.base_url = base_url
        self.user_agent = user_agent
        self.timeout = timeout

    def resolve(self, entity_ref: str) -> ResolvedEntity | None:
        from urllib.parse import urlencode

        query = parse_geo_query(entity_ref)
        if not query:
            return None  # non è un ref di geocoding → passo
        url = f"{self.base_url}?{urlencode({'q': query, 'format': 'jsonv2', 'limit': 1})}"
        data = _http_get_json(url, self.user_agent, self.timeout)
        if not data:
            return None
        top = data[0]
        try:
            lon, lat = float(top["lon"]), float(top["lat"])
        except (KeyError, ValueError, TypeError):
            return None
        importance = top.get("importance")
        confidence = float(importance) if isinstance(importance, (int, float)) else None
        return ResolvedEntity(
            entity_ref=entity_ref,
            canonical_id=f"geo:{query}",
            source=self.name,
            geometry=Point(lon, lat),
            name=top.get("display_name", query),
            provider_name=self.name,
            confidence=confidence,
            # OSM taxonomy: addresstype (country/state/city/…) is most reliable;
            # fall back to the feature type (sea/strait/bay/…). Used to drop areas.
            feature_kind=top.get("addresstype") or top.get("type"),
        )


class PeliasProvider:
    """Geocoder online Pelias (self-host o geocode.earth). `GeocodingProvider`.

    No-lock-in: stessa interfaccia di Nominatim. `base_url` punta a un'istanza
    Pelias (`/v1/search`); `api_key` opzionale per il servizio gestito.
    """

    name = "pelias"

    def __init__(
        self,
        *,
        base_url: str = "https://api.geocode.earth/v1/search",
        api_key: str | None = None,
        user_agent: str = "GestaMaps/1.0 (geocoding snapshot; +https://gesta-maps.com)",
        timeout: float = 15.0,
    ):
        self.base_url = base_url
        self.api_key = api_key
        self.user_agent = user_agent
        self.timeout = timeout

    def resolve(self, entity_ref: str) -> ResolvedEntity | None:
        from urllib.parse import urlencode

        query = parse_geo_query(entity_ref)
        if not query:
            return None
        params = {"text": query, "size": 1}
        if self.api_key:
            params["api_key"] = self.api_key
        url = f"{self.base_url}?{urlencode(params)}"
        data = _http_get_json(url, self.user_agent, self.timeout)
        features = (data or {}).get("features") or []
        if not features:
            return None
        top = features[0]
        coords = (top.get("geometry") or {}).get("coordinates")
        if not coords or len(coords) < 2:
            return None
        lon, lat = float(coords[0]), float(coords[1])
        props = top.get("properties") or {}
        conf = props.get("confidence")
        return ResolvedEntity(
            entity_ref=entity_ref,
            canonical_id=f"geo:{query}",
            source=self.name,
            geometry=Point(lon, lat),
            name=props.get("label", query),
            provider_name=self.name,
            confidence=float(conf) if isinstance(conf, (int, float)) else None,
        )


@register_geocoding_provider("nominatim")
def _make_nominatim(**config) -> GeocodingProvider:
    """Factory: `create_geocoding_provider("nominatim", base_url=..., user_agent=...)`."""
    return NominatimProvider(**config)


@register_geocoding_provider("pelias")
def _make_pelias(**config) -> GeocodingProvider:
    """Factory: `create_geocoding_provider("pelias", base_url=..., api_key=...)`."""
    return PeliasProvider(**config)

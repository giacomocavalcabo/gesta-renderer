"""Entity resolver: `entity:XXX` → geometry WGS84.

V0.2 supporta:
- `entity:<ISO3>` e `entity:<ISO2>` per stati (via Natural Earth 110m)
- `entity:<ADM0_A3>` (forma esplicita ISO alpha-3)

V0.3 (Linea 2 D2, in corso) aggiunge:
- `entity:osm:<slug>` — OSM name-based via curated table (vedi `substrate_osm.py`).
- `entity:osm:<type>/<id>` — OSM id-based: schema-valid, runtime rimandato a V0.4.
- `entity:disputed-territories:<id>` — schema-valid in D1, runtime wire-up in D3.

V2 aggiunge:
- `entity:historical:<id>` — entità politiche storiche curate (registry/substrates/historical/)

V0.4+ aggiungerà:
- `entity:osm:<type>/<id>` runtime resolution
- `entity:pleiades:<id>`, `entity:facility:<name>`, `entity:region:<name>` (speculativi)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from shapely.geometry.base import BaseGeometry

from gesta_renderer.substrate_disputed import (
    DisputedTerritoriesSubstrate,
    get_disputed_substrate,
)
from gesta_renderer.substrate_historical import (
    HistoricalRegistry,
    HistoricalSubstrate,
    get_historical_registry,
    get_historical_substrate,
)
from gesta_renderer.substrate_loader import NaturalEarthLoader, get_natural_earth
from gesta_renderer.substrate_osm import OSMSubstrate, get_osm_substrate

logger = logging.getLogger(__name__)


class EntityResolutionError(Exception):
    """Errore base di risoluzione di un'entità."""


class EntityNotFoundError(EntityResolutionError):
    """Entità non trovata o geometry mancante — layer skip-able (ADR 0011).

    Raised when the entity_ref is syntactically valid but the entity or its
    geometry cannot be resolved at runtime (missing geometry file, unknown ISO
    code, slug not in curated table). This is a recoverable failure: the
    renderer skips the layer/member with a warning instead of aborting the
    entire map render.

    Contrast with EntityResolutionError (base) which is raised for structural
    DSL problems that reach the resolver despite schema validation.
    """


@dataclass
class ResolvedEntity:
    """Risultato della risoluzione di un'entità."""

    entity_ref: str  # input originale (es. "entity:ITA")
    canonical_id: str  # forma normalizzata (es. "ITA")
    source: str  # substrato di provenienza (es. "natural-earth-110m")
    geometry: BaseGeometry
    name: str | None = None  # display name (es. "Italy")
    provider_name: str = "built-in"  # provider nella cascata (§B.11 esteso)
    confidence: float | None = None  # 0..1, popolato dai geocoder online (snapshot gating)
    feature_kind: str | None = None  # tassonomia del geocoder (es. "city", "country", "sea")
    # Provenance (V3 — pluggable historical libraries): carried from a library
    # manifest so the renderer can auto-attribute and gate non-commercial data.
    license: str | None = None
    attribution: str | None = None
    commercial_ok: bool | None = None
    year_start: int | None = None  # validity interval (historical libraries)
    year_end: int | None = None


@runtime_checkable
class GeocodingProvider(Protocol):
    """Provider di geocoding per la cascata di fallback dell'EntityResolver.

    Foundation del "salto data-driven" (vedi docs/data-driven-leap-study.md §Area 1):
    il resolver attuale risolve solo ~78 voci curate + ISO + disputed. Per scalare
    a centinaia di toponimi (da PDF/web) serve una cascata no-lock-in: provider
    open-source self-host primari (Pelias moderno, World Historical Gazetteer per
    lo storico) + API a pagamento come ultimo fallback, dietro un'unica interfaccia.

    Contratto:
    - `resolve()` ritorna una `ResolvedEntity` se sa risolvere il ref, altrimenti
      `None` (la cascata prova il provider successivo). "Non trovato" si segnala
      con `None`, **non** con un'eccezione.
    - Se un provider solleva, l'EntityResolver logga e passa al successivo — un
      provider difettoso/offline non abortisce la catena.
    - Il campo `source` della `ResolvedEntity` deve identificare il provider, così
      la provenienza per-feature (canon §B.11 esteso) sa da dove viene la geometria.
    """

    name: str

    def resolve(self, entity_ref: str) -> ResolvedEntity | None: ...


# Aliases comuni alpha-2 → alpha-3 per i casi dove ISO_A2 = "-99" in Natural Earth
# (Natural Earth ha buchi nei codici alpha-2 per alcuni paesi disputati o di
# riconoscimento parziale). Tabella curata manualmente per V0.2.
_ALPHA2_TO_ALPHA3_OVERRIDE = {
    "FR": "FRA",
    "NO": "NOR",
    "XK": "KOS",   # Kosovo
    "GR": "GRC",
    "CY": "CYP",
    "RS": "SRB",   # Serbia
    "PS": "PSX",   # Palestine, alpha-3 IETF region (Natural Earth usa PSX o WBN)
    # Custom code dai disputed-territories
    "TR-N": None,  # Repubblica Turca di Cipro Nord — non in Natural Earth 110m
    "EH": "ESH",   # Western Sahara — Natural Earth ha ESH
}

# ISO 3166-1 alpha-3 → codice Natural Earth quando NE usa un codice non-standard.
# South Sudan ha ISO ufficiale SSD ma il Natural Earth in uso lo indicizza come SDS
# → entity:SSD falliva su ogni mappa africana (c32/c34/c41).
_ISO3_TO_NE_CODE = {
    "SSD": "SDS",
}


class EntityResolver:
    """Risolve `entity:XXX` a geometry WGS84.

    V0.3 (Linea 2): dispatcher su prefix. Supporta:
    - `entity:<ISO_CODE>` → Natural Earth.
    - `entity:osm:<slug>` → OSM curated substrate (D2 wired).
    - `entity:osm:<type>/<id>` → schema-valid, runtime rimandato a V0.4
      (errore esplicito con suggerimento di usare lo slug).
    - `entity:disputed-territories:<id>` → schema-valid (D1), runtime
      rimandato a D3 (errore esplicito).

    Pattern Linea 1 / ADR 0005: errori sempre espliciti, no silent failure.
    """

    def __init__(
        self,
        natural_earth: NaturalEarthLoader | None = None,
        osm_substrate: OSMSubstrate | None = None,
        disputed_substrate: DisputedTerritoriesSubstrate | None = None,
        historical_substrate: HistoricalSubstrate | None = None,
        historical_registry: "HistoricalRegistry | None" = None,
        fallback_providers: list[GeocodingProvider] | None = None,
    ):
        self.natural_earth = natural_earth or get_natural_earth("110m")
        self.osm_substrate = osm_substrate or get_osm_substrate()
        self.disputed_substrate = (
            disputed_substrate or get_disputed_substrate()
        )
        self.historical_substrate = historical_substrate
        # A bare HistoricalSubstrate (legacy/test injection) is wrapped as a
        # single-library registry; otherwise use the discovered bundled registry.
        if historical_registry is not None:
            self.historical_registry = historical_registry
        elif historical_substrate is not None:
            self.historical_registry = HistoricalRegistry.from_substrate(
                historical_substrate
            )
        else:
            self.historical_registry = get_historical_registry()
        # Cascata di fallback (no-lock-in): provata in ordine SOLO quando il
        # dispatch built-in non trova l'entità. Vuota di default → comportamento
        # storico invariato. Vedi GeocodingProvider e docs/data-driven-leap-study.md.
        self.fallback_providers: list[GeocodingProvider] = list(
            fallback_providers or []
        )
        # Every successfully-resolved entity is recorded so the renderer can
        # auto-attribute and gate non-commercial substrate data (V3, provenance
        # enforcement). Append-only; dedup happens downstream.
        self.used_entities: list[ResolvedEntity] = []

    def resolve(self, entity_ref: str) -> ResolvedEntity:
        """Risolve una entity_ref string.

        Prima tenta il dispatch built-in (ISO/Natural Earth, OSM curated,
        disputed). Se questo solleva `EntityNotFoundError`, prova in ordine i
        `fallback_providers` registrati (cascata no-lock-in): il primo che
        ritorna una `ResolvedEntity` vince. Se nessuno risolve, ri-solleva
        l'errore originale del built-in.

        Args:
            entity_ref: stringa nel formato `entity:XXX` (es. `entity:ITA`,
                `entity:osm:mont-saint-jean`,
                `entity:disputed-territories:crimea`).
                Per V0.2 retrocompat accetta anche solo `XXX` (legacy).

        Returns:
            ResolvedEntity con geometry.

        Raises:
            EntityResolutionError: entità non risolvibile né da built-in né da
                alcun fallback provider.
        """
        try:
            resolved = self._resolve_builtin(entity_ref)
        except EntityNotFoundError:
            resolved = self._try_fallback_providers(entity_ref)
            if resolved is None:
                raise  # nessun provider ha risolto → ri-solleva l'errore built-in
        self.used_entities.append(resolved)
        return resolved

    def _try_fallback_providers(self, entity_ref: str) -> ResolvedEntity | None:
        """Prova i provider di fallback in ordine. Primo non-None vince.

        Un provider che solleva viene loggato e saltato (non abortisce la
        catena): un geocoder offline/difettoso non deve rompere il render.
        """
        for provider in self.fallback_providers:
            pname = getattr(provider, "name", provider.__class__.__name__)
            try:
                resolved = provider.resolve(entity_ref)
            except Exception as e:  # noqa: BLE001 — un provider non deve abortire la catena
                logger.warning(
                    "Geocoding provider %r ha sollevato su %r: %s — provo il successivo.",
                    pname, entity_ref, e,
                )
                continue
            if resolved is not None:
                logger.info("Entità %r risolta dal provider %r.", entity_ref, pname)
                resolved.provider_name = pname
                return resolved
        return None

    def _resolve_builtin(self, entity_ref: str) -> ResolvedEntity:
        """Dispatch built-in storico (ISO/Natural Earth, OSM curated, disputed)."""
        original = entity_ref
        # Normalizza: rimuovi prefisso "entity:" se presente
        if entity_ref.startswith("entity:"):
            entity_ref = entity_ref[len("entity:"):]

        # Dispatcher su prefix (V0.3 Linea 2 D2).
        if entity_ref.startswith("osm:"):
            return self._resolve_osm(entity_ref[len("osm:"):], original)
        if entity_ref.startswith("disputed-territories:"):
            return self._resolve_disputed(
                entity_ref[len("disputed-territories:"):], original
            )
        if entity_ref.startswith("historical:"):
            return self._resolve_historical(
                entity_ref[len("historical:"):], original
            )
        if entity_ref.startswith("geo:"):
            # Placeholder di geocoding online: il renderer è offline-puro per
            # design (core bet: stesso DSL → stessa mappa). Va materializzato
            # prima del render. Se un provider online È cablato in
            # fallback_providers, la cascata lo risolverà comunque dopo questo
            # raise; altrimenti l'utente riceve un messaggio azionabile.
            raise EntityNotFoundError(
                f"Ref di geocoding online {original!r} non materializzato: il "
                f"renderer non interroga la rete. Esegui `gesta geocode <file>` "
                f"per sostituirlo con coordinates + source (snapshot), poi "
                f"ri-renderizza."
            )

        # Forme storiche con ":" interno non più gestite qui — coperte sopra.
        if ":" in entity_ref:
            sub_source = entity_ref.split(":", 1)[0]
            raise EntityNotFoundError(
                f"Sub-source {sub_source!r} non supportato (ref {original!r}). "
                f"Sub-source attivi V0.3+: entity:<ISO>, entity:osm:<slug>, "
                f"entity:disputed-territories:<id>, entity:historical:<id>."
            )

        code = entity_ref.upper()

        # Override alpha-2 → alpha-3 quando Natural Earth non ha ISO_A2
        if code in _ALPHA2_TO_ALPHA3_OVERRIDE:
            mapped = _ALPHA2_TO_ALPHA3_OVERRIDE[code]
            if mapped is None:
                raise EntityNotFoundError(
                    f"Entità {original!r}: codice {code!r} non in Natural Earth "
                    f"(territorio conteso o riconoscimento limitato). "
                    f"Usare entity:disputed-territories:<id> o coordinates dirette."
                )
            code = mapped

        # ISO3 → Natural-Earth code alias (es. SSD → SDS) quando NE è non-standard.
        code = _ISO3_TO_NE_CODE.get(code, code)

        geom = self.natural_earth.get(code)
        if geom is None:
            raise EntityNotFoundError(
                f"Entità {original!r}: ISO code {code!r} non trovato in Natural Earth. "
                f"Verificare il codice ISO 3166-1 o usare coordinates dirette."
            )

        # Recupera display name se possibile
        attrs = self.natural_earth.country_attributes.get(code, {})
        name = attrs.get("NAME") or attrs.get("NAME_LONG")

        return ResolvedEntity(
            entity_ref=original,
            canonical_id=code,
            source="natural-earth-110m",
            geometry=geom,
            name=name,
        )

    def _resolve_osm(self, ref: str, original: str) -> ResolvedEntity:
        """Risolve la parte dopo `entity:osm:`.

        Dispatch:
        - `way/<id>`, `relation/<id>`, `node/<id>` → id-based, rimandato V0.4.
        - `<slug>` (kebab-case) → name-based, lookup nella curated table.
        """
        if "/" in ref:
            osm_type, _, osm_id = ref.partition("/")
            raise EntityResolutionError(
                f"Entity {original!r}: id-based OSM resolution "
                f"(entity:osm:{osm_type}/{osm_id}) is schema-valid in V0.3 "
                f"but runtime resolution is deferred to V0.4 (ADR 0009 "
                f"§Tradeoff). Use name-based slug instead: add an entry to "
                f"registry/substrates/osm/slug-curated.yaml mapping a slug "
                f"to this OSM id, then reference it as entity:osm:<slug>."
            )
        try:
            geom, entry = self.osm_substrate.resolve_slug(ref)
        except KeyError as e:
            raise EntityNotFoundError(str(e)) from e
        return ResolvedEntity(
            entity_ref=original,
            canonical_id=f"osm:{ref}",
            source=f"osm-curated v{self.osm_substrate.version}",
            geometry=geom,
            name=entry.name_full,
        )

    def _resolve_disputed(self, t_id: str, original: str) -> ResolvedEntity:
        """Risolve la parte dopo `entity:disputed-territories:`.

        Lookup nel substrate `disputed-territories/v1.json` via il wrapper
        `DisputedTerritoriesSubstrate`. Coesistenza con
        `disambiguation_state`: questa funzione ritorna SOLO la geometria;
        lo styling/lessico del territorio resta governato dal disambig mode
        applicato.
        """
        try:
            geom, entry = self.disputed_substrate.resolve_id(t_id)
        except KeyError as e:
            raise EntityNotFoundError(str(e)) from e
        except RuntimeError as e:
            raise EntityNotFoundError(str(e)) from e
        return ResolvedEntity(
            entity_ref=original,
            canonical_id=f"disputed-territories:{t_id}",
            source=f"disputed-territories v{self.disputed_substrate.version}",
            geometry=geom,
            name=entry.display_name("en"),
        )

    def _resolve_historical(self, h_id: str, original: str) -> ResolvedEntity:
        """Risolve la parte dopo `entity:historical:`.

        Accetta sia la forma namespaced `<libreria>/<id>` sia un id flat
        (cercato fra tutte le librerie, retrocompat col layout pre-namespacing).
        La provenienza (license/attribution/commercial_ok) viene dal manifest
        della libreria. Substrato vuoto/id ignoto → `EntityNotFoundError` con
        hint su come popolare o usare `geometry_source`.
        """
        try:
            res = self.historical_registry.resolve(h_id)
        except KeyError as e:
            raise EntityNotFoundError(str(e)) from e
        prov = res.provenance
        return ResolvedEntity(
            entity_ref=original,
            canonical_id=f"historical:{h_id}",
            source=prov.source,
            geometry=res.geometry,
            name=res.entry.display_name("en"),
            license=prov.license,
            attribution=prov.attribution,
            commercial_ok=prov.commercial_ok,
            year_start=res.year_start,
            year_end=res.year_end,
        )

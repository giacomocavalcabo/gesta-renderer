"""Self-explanation surface (pre-launch gate): how_to(feature).

A capability is not real until the user — or the AI agent driving the MCP —
can discover *how to use it from the product itself*, not from the docs. This
module is the single source of that guidance; MCP and CLI both call it so the
same answer is reachable at every surface. See
docs/feature-self-explanation-principle and docs/historical-geometry-architecture.md.

Guidance that depends on installed data (which historical libraries exist) is
generated from the live registry, so it stays accurate as libraries are added.
"""
from __future__ import annotations

from typing import Any


def _historical_libraries() -> list[dict[str, Any]]:
    """Live list of installed historical libraries + a few example ids."""
    from gesta_renderer.substrate_historical import get_historical_registry

    out: list[dict[str, Any]] = []
    reg = get_historical_registry()
    for ns, lib in sorted(reg.libraries.items()):
        examples = sorted(lib.substrate._list_available())[:4]
        m = lib.manifest
        # Show the clean de-prefixed form (awmc/roman-empire-… not awmc/awmc-…).
        ex_refs = [
            f"entity:historical:{ns}/{e[len(ns) + 1:] if e.startswith(ns + '-') else e}"
            for e in examples
        ]
        out.append({
            "namespace": ns,
            "title": m.get("title", ns),
            "license": m.get("license", "unknown"),
            "commercial_ok": m.get("commercial_ok"),
            "example_refs": ex_refs,
        })
    return out


def _historical_guidance() -> dict[str, Any]:
    libs = _historical_libraries()
    return {
        "feature": "historical",
        "summary": (
            "Disegna l'estensione di una entità politica storica come zone member, "
            "riferendola a una libreria di geometrie d'epoca."
        ),
        "how": [
            "Usa `entity:historical:<libreria>/<id>` in un membro di una zone "
            "(es. subtype influence-sphere).",
            "Imposta `metadata.temporal_reference.value` all'anno della mappa: se "
            "l'epoca della geometria non combacia ricevi una nota di approssimazione.",
            "Non c'è una libreria per il tuo periodo? Porta la tua geometria con "
            "`geometry_source` (vedi how_to('byo')).",
        ],
        "installed_libraries": libs,
        "licensing": (
            "Ogni libreria dichiara licenza e commercial_ok. In modalità commerciale "
            "i dati NonCommercial (es. cshapes) emettono un warning di licenza: usa "
            "una libreria commercial_ok o la tua geometria."
        ),
        "see": "docs/historical-geometry-architecture.md",
    }


def _byo_guidance() -> dict[str, Any]:
    return {
        "feature": "byo",
        "summary": "Foglio bianco: porta la tua geometria GeoJSON (tu hai dati e licenza).",
        "how": [
            "Su una zone usa `geometry_source` con UNO di: "
            "`{path: '<file.geojson>'}`, `{url: 'https://…'}`, `{session: '<key>'}`.",
            "`session` risolve una GeoJSON caricata dall'host (Studio) passata a "
            "render_map(session_store={'<key>': <geojson>}).",
            "Per una libreria intera installabile, deposita manifest.yaml + index.yaml "
            "+ geometries/ sotto una cartella namespace e referenziala come "
            "entity:historical:<tuo-ns>/<id>.",
        ],
        "see": "docs/historical-geometry-architecture.md",
    }


def _zone_guidance() -> dict[str, Any]:
    return {
        "feature": "zone",
        "summary": "Area tematica: sfera d'influenza, controllo, blocco, area contesa.",
        "how": [
            "Layer `type: zone` con un `subtype` (es. influence-sphere, control, "
            "control-contested) e UNO di: `members` (lista di entity_ref), "
            "`composition` (operazione spaziale), `geometry_source` (GeoJSON esterno).",
            "`members` con più entità le dissolve in un'unica area (union).",
            "Per aree libere usa `composition` (convex-hull/concave-hull/buffer/…) su "
            "entity_ref o coordinate, oppure `geometry_source` (vedi how_to('byo')).",
        ],
        "see": "docs/dsl-design.md",
    }


def _control_guidance() -> dict[str, Any]:
    return {
        "feature": "control",
        "summary": "Zone di controllo territoriale data-driven su unità amministrative reali.",
        "how": [
            "Layer `type: control` con fazioni ancorate; le anchor di default sono "
            "coordinate `[lon,lat]` (il gazetteer città non copre tutto).",
            "Usa `focus`/`clip` per non sconfinare oltre il paese o in mare.",
            "Per choropleth per stato/provincia/contea usa invece `admin-choropleth` "
            "(how_to('choropleth')).",
        ],
        "see": "docs/dsl-design.md",
    }


def _choropleth_guidance() -> dict[str, Any]:
    return {
        "feature": "choropleth",
        "summary": "Mappa a gradiente per valore (quantitativa) o categoria (qualitativa).",
        "how": [
            "Zone choropleth: `members` con `value` numerico (rampa) o stringa "
            "(categoria) + `scheme`. Opz. `scheme.base` per la tinta della rampa.",
            "Sub-nazionale: `type: admin-choropleth` con `admin_source: {country, "
            "level}` + `values: {nome-unità: valore}` su unità geoBoundaries reali.",
            "Qualitativo → legenda swatch automatica; quantitativo → rampa chiaro→scuro.",
        ],
        "see": "docs/dsl-design.md",
    }


def _disambiguation_guidance() -> dict[str, Any]:
    return {
        "feature": "disambiguation",
        "summary": "Scelte territoriali/terminologiche contese rese esplicite (Crimea, Taiwan, …).",
        "how": [
            "Le ambiguità sono nodi di prima classe: il documento dichiara la modalità "
            "scelta per ogni territorio conteso invece di assumere.",
            "Lo scanner di contestazione avvisa quando una mappa tocca un territorio "
            "conteso senza dichiarare la modalità.",
        ],
        "see": "docs/disambiguations.md",
    }


def _projection_guidance() -> dict[str, Any]:
    from gesta_renderer._render_projection import _APPROXIMATED_PROJECTIONS, _PROJECTION_MAP

    return {
        "feature": "projection",
        "summary": "Proiezione cartografica del basemap.",
        "how": [
            "`basemap.projection: {type, centered_on:[lon,lat]}`.",
            "Per estensioni polari usa il template viewport `arctic`/`antarctic` "
            "(promuove ad azimuthal-polar automaticamente).",
        ],
        "supported": sorted(_PROJECTION_MAP),
        "approximated": _APPROXIMATED_PROJECTIONS,  # rese come proxy visivo + nota
        "see": "docs/dsl-design.md",
    }


def _export_guidance() -> dict[str, Any]:
    return {
        "feature": "export",
        "summary": "Formati di output della mappa.",
        "how": [
            "Renderer/CLI: `-o mappa.{svg|png|pdf|jpg}`.",
            "PDF e SVG sono vettoriali (qualità di stampa); PNG/JPG raster a `--dpi`.",
        ],
        "formats": ["svg", "png", "pdf", "jpg"],
        "see": "renderer/gesta_renderer/renderer.py (render_to_file)",
    }


_FEATURES = {
    "historical": _historical_guidance,
    "byo": _byo_guidance,
    "geometry_source": _byo_guidance,
    "zone": _zone_guidance,
    "control": _control_guidance,
    "choropleth": _choropleth_guidance,
    "admin-choropleth": _choropleth_guidance,
    "disambiguation": _disambiguation_guidance,
    "projection": _projection_guidance,
    "export": _export_guidance,
}


def how_to(feature: str | None = None) -> dict[str, Any]:
    """Explain how to use a feature. With no argument, list what can be explained.

    Returns a structured dict (machine- and human-readable) so an agent can act
    on it directly.
    """
    if not feature:
        return {
            "features": sorted(set(_FEATURES)),
            "hint": "Call how_to('<feature>') for step-by-step guidance.",
        }
    key = feature.strip().lower()
    if key in _FEATURES:
        return _FEATURES[key]()
    return {
        "error": f"Nessuna guida per {feature!r}.",
        "features": sorted(set(_FEATURES)),
    }

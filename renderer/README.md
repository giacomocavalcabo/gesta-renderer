# Gesta Renderer

**Versione:** 0.2.4
**Status:** Phase 3.2 — renderer deterministico funzionante per zone, marker, line, label, cartouche-title.

## Cosa fa

- **Parse + Validate** YAML → JSON Schema check (3 schemi: map, class, schema)
- **Resolve** qualified id (`gesta-core/continental-narrative@1.0`) → file YAML del registry
- **Disambiguation** profile della classe + override `disambiguation_state`
- **Entity resolution** verso substrato Natural Earth 110m (singleton, indici ISO3/ISO2)
- **Render** matplotlib + cartopy → SVG / PNG / PDF / JPG
  - Basemap con political boundaries (Natural Earth)
  - **Zone**: fill + outline per (type, subtype) via render_hints della classe
  - **Marker** (V0.2.2): icon enum + size enum + color, label con placement
  - **Line** (V0.2.3): stroke pattern (solid/dashed/dotted/dash-dot), arrowhead per movement-arrow
  - **Label**: typography da classe, `representative_point()` per MultiPolygon (label sulla terra, non in mare)
  - **Cartouche-title**: titolo + sottotitolo della figura
- **Font bundle OFL** (V0.2.4): Inter, Cormorant Garamond, Cinzel registrati al module load. Cross-platform deterministic. Vedi [ADR 0004](../docs/decisions/0004-font-bundle-ofl.md).
- **Determinismo**: `svg.hashsalt` fisso, metadata stripping → stesso input ⇒ stesso byte-output.

## Cosa NON fa ancora (V0.2.4)

- **Annotation rendering** (testo libero ancorato) — V0.3
- **Inset** (detail-zoom / locator) — V0.3
- **Choropleth quantitative** (scheme dinamico da dati) — V0.3
- **Marker `anchor+bearing+distance_m`** position (richiede `pyproj.Geod`) — V0.3
- **Line waypoints / shape: curved / shape: stylized** — V0.3+
- **Status `historical`/`destroyed`** desaturazione/marker speciale — V0.3
- **Disputed territories overlay geometry** (Crimea con pattern dashed quando mode = `contested_neutral`) — V0.3
- **Contestation scanner** ([ADR 0003](../docs/decisions/0003-contestation-scanner-backlog.md)) — V0.3
- **Hand-drawn filter** (Rough.js-style) — V0.4 (post-processing SVG)
- **AI integration** (Studio prompt + structured output) — Phase 4

## Architettura

```
gesta_renderer/
├── __init__.py
├── loader.py            # YAML → dict, detect_format_type
├── validator.py         # JSON Schema validation (3 schemi)
├── registry.py          # QualifiedId, lookup namespace/name@version
├── disambiguation.py    # profile + state → decisioni con substrati
├── substrate_loader.py  # Natural Earth 110m singleton, indici ISO3/ISO2
├── entity_resolver.py   # entity:XXX → geometry (alpha-2 ↔ alpha-3 alias)
├── theme_resolver.py    # palette + render_hints + fallback colors
├── renderer.py          # matplotlib + cartopy, viewport sampling, dispatch layer
├── models.py            # Pydantic models (light)
├── cli.py               # typer: gesta validate/resolve/render/info
└── fonts/               # OFL bundle (V0.2.4)
    ├── Inter[opsz,wght].ttf
    ├── CormorantGaramond[wght].ttf
    ├── Cinzel[wght].ttf
    └── *-OFL.txt        # licenze

tests/
├── fixtures/
│   ├── minimal.gesta.yaml
│   ├── markers.gesta.yaml
│   └── lines.gesta.yaml
├── test_loader.py
├── test_validator.py
├── test_registry.py
├── test_disambiguation.py
└── test_renderer.py     # smoke + regression + determinism + font bundle
```

## Install

```bash
cd renderer/
pip install -e .[dev]
```

Su macOS Python 3.13 SSL: il workaround per Natural Earth è già in `substrate_loader.py` — i file shapefile sono in `../registry/substrates/natural-earth/110m/`, scaricati a mano via curl. Non serve azione utente.

## Uso CLI

```bash
# Valida un file qualunque (map / class / schema)
gesta validate path/to/file.gesta.yaml

# Risolve una mappa: applica classe, disambiguazioni, mostra report
gesta resolve path/to/map.gesta.yaml

# Render (SVG default, PNG/PDF/JPG via estensione)
gesta render path/to/map.gesta.yaml -o out.svg
gesta render path/to/map.gesta.yaml -o out.png --dpi 200

# Info sul registry (classi + schemi + substrati)
gesta info

# Versione
gesta --version
```

## Sviluppo

```bash
# Test (27 test al momento)
pytest

# Lint
ruff check .

# Format check
ruff format --check .
```

## Riferimenti

- [Architettura generale](../docs/architecture.md)
- [Decisioni V1](../docs/decisioni-v1.md)
- [Format spec mappa](../docs/gesta-format-spec-v1.md)
- [Format spec classe](../docs/gesta-class-spec-v1.md)
- [Format spec schema](../docs/gesta-schema-spec-v1.md)
- [ADR 0001 — Stack Python](../docs/decisions/0001-stack-python.md)
- [ADR 0002 — Rendering stack matplotlib + cartopy](../docs/decisions/0002-rendering-stack.md)
- [ADR 0003 — Contestation scanner backlog](../docs/decisions/0003-contestation-scanner-backlog.md)
- [ADR 0004 — Font bundle OFL](../docs/decisions/0004-font-bundle-ofl.md)

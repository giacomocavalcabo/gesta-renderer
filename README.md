# Gesta Renderer

Deterministic renderer for **Gesta Carta** thematic maps. It turns a declarative
map document (the Gesta DSL — see [`format-spec/`](format-spec/)) into an SVG/PNG
map. The renderer is the reproducible core of Gesta Carta: the same document
always yields the same map, and geographic accuracy is guaranteed by the renderer
and its data, not by any AI.

- **Declarative in, pixels out.** You describe *what the map contains* (zones,
  arrows, markers, annotations, a theme); the renderer resolves named entities
  (`Russia`, `Black Sea`) to geometry and draws them.
- **Deterministic & reproducible.** No randomness, no network at render time —
  the geocoding is a snapshot. Same document → same map.
- **Data-agnostic.** The engine ships **without** cartographic data (see below).

## Status

`v0.2.x` — matplotlib + cartopy rendering, zone/marker/line/annotation elements,
theme system, bundled OFL fonts. APIs may still change before `v1`.

## Data is not bundled

This repository contains **code and the format spec only** — no cartographic
datasets. At render time the engine reads substrates from a `registry/substrates/`
directory resolved as a sibling of the repo root (e.g. `natural-earth/`,
`geoboundaries/`, `geonames/`). Provide your own, from sources whose licences you
accept — for example:

- **Natural Earth** — public domain — https://www.naturalearthdata.com
- **geoBoundaries** — CC BY 4.0 — https://www.geoboundaries.org
- **GeoNames** — CC BY 4.0 — https://www.geonames.org

Each substrate is described by a manifest the loader reads; see
`gesta_renderer/substrate_loader.py` for the expected layout. Because the data is
BYO, respect each source's licence and attribution requirements in your outputs.

## Install

```bash
pip install -e "renderer[simplify]"
```

Rendering needs the system GEOS/PROJ libraries (via `cartopy`/`pyproj`). On
Debian/Ubuntu: `apt-get install libgeos-c1v5 proj-bin proj-data`.

## The format

The Gesta DSL is specified as JSON Schema in [`format-spec/v1/`](format-spec/v1):
`map.schema.json` (the document + typed operations), `class.schema.json`,
`theme.schema.json`, `schema.schema.json`.

## Fonts

The bundled fonts (Inter, Cormorant Garamond, Cinzel) are licensed under the SIL
Open Font License; their OFL texts sit next to the files in
`gesta_renderer/fonts/`.

## Licence

**Dual-licensed:**

- **Open source:** [GNU AGPL-3.0-or-later](LICENSE). You may use, modify and
  redistribute under the AGPL — including the network-use (§13) obligation: if you
  run a modified version as a network service, you must offer users its source.
- **Commercial:** if the AGPL doesn't fit your use (e.g. a closed-source product
  or SaaS), a commercial licence is available. Contact **hello@gestacarta.eu**.

© Giacomo Cavalcabò / Gesta Carta.

"""Renderer smoke + regression tests.

V0.2.1 — viewport sampling fix per proiezioni coniche
V0.2.2 — marker rendering
V0.2.3 — line rendering + arrowhead
V0.2.4 — bundle font OFL (Inter, Cormorant Garamond, Cinzel)
V0.3.0 — disambiguation overlay (Crimea, 4 mode) + auto-generated legend
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

# Headless matplotlib backend per CI
os.environ.setdefault("MPLBACKEND", "Agg")

from gesta_renderer.disambiguation import resolve_disambiguation  # noqa: E402
from gesta_renderer.loader import load_yaml  # noqa: E402
from gesta_renderer.registry import Registry  # noqa: E402
from gesta_renderer.renderer import render_document, save_render  # noqa: E402
from gesta_renderer.theme_resolver import resolve_theme  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures"


def _render_fixture_to_result(fixture_path):
    doc = load_yaml(fixture_path) if not isinstance(fixture_path, dict) else fixture_path
    registry = Registry()
    class_doc = registry.resolve_class(doc["class"])
    theme = resolve_theme(class_doc, overrides=doc.get("overrides"))
    disambig_report = resolve_disambiguation(doc, class_doc, registry)
    from gesta_renderer.registry import ne_resolution_to_detail_level
    basemap_substrate = (
        doc.get("map_region", {}).get("basemap", {}).get("substrate") or {}
    ).get("base", "natural-earth-50m")
    ne_resolution = (
        basemap_substrate.removeprefix("natural-earth-")
        if basemap_substrate.startswith("natural-earth-")
        else "50m"
    )
    detail_level = ne_resolution_to_detail_level(ne_resolution)
    try:
        territories_data = registry.load_substrate_disputed_territories(
            detail_level=detail_level
        )
    except Exception:  # noqa: BLE001
        territories_data = None
    return render_document(
        doc, class_doc, theme,
        disambiguation_report=disambig_report,
        territories_data=territories_data,
    )


def _figure_label_texts(result) -> set[str]:
    """Tutte le stringhe di testo (label/annotation/title) rese nella figura.

    Check robusto e indipendente dal byte-stream SVG: con l'halo (path_effects,
    cartographic-canon §B.8) matplotlib renderizza le label come glyph-path e
    non emette più il commento `<!-- label -->` nell'SVG (il testo non era
    comunque selezionabile: svg.fonttype='path' di default). La presenza del
    label va quindi verificata sugli artist Text della figura, non nei bytes.
    """
    texts: set[str] = set()
    for ax in result.figure.axes:
        for t in ax.texts:
            texts.add(t.get_text())
    return texts


def _render_fixture(fixture_path: Path, out_path: Path) -> tuple[Path, int, int]:
    result = _render_fixture_to_result(fixture_path)
    saved = save_render(result, out_path, dpi=100)
    return saved, result.layers_rendered, len(result.layers_skipped)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_minimal_renders_without_errors(tmp_path):
    """Smoke: minimal renderizza zone+label+title senza eccezioni.

    Regression V0.2.1: bbox [-10, 35, 50, 70] in Lambert centered_on [20, 50]
    deve includere Italia (precedentemente croppata).
    """
    out = tmp_path / "minimal.svg"
    saved, rendered, skipped = _render_fixture(FIXTURES / "minimal.gesta.yaml", out)
    assert saved.exists()
    assert saved.stat().st_size > 0
    assert rendered >= 3, f"Attesi almeno 3 layer renderizzati, ottenuti {rendered}"
    assert skipped == 0, f"Layer skipped non attesi: {skipped}"


def test_markers_render(tmp_path):
    """Smoke V0.2.2: tutti i marker (city, military-base, event) renderizzano."""
    out = tmp_path / "markers.svg"
    saved, rendered, skipped = _render_fixture(FIXTURES / "markers.gesta.yaml", out)
    assert saved.exists()
    assert skipped == 0
    # 6 marker + 1 cartouche-title
    assert rendered == 7, f"Attesi 7 layer, ottenuti {rendered}"
    texts = _figure_label_texts(_render_fixture_to_result(FIXTURES / "markers.gesta.yaml"))
    for label in ("Sevastopol", "Istanbul", "Odessa"):
        assert label in texts, f"Label '{label}' non reso nella figura"


def test_lines_render(tmp_path):
    """Smoke V0.2.3: line con points e con anchor_start+anchor_end, frecce, label."""
    out = tmp_path / "lines.svg"
    saved, rendered, skipped = _render_fixture(FIXTURES / "lines.gesta.yaml", out)
    assert saved.exists()
    assert skipped == 0
    # 4 line + 1 cartouche-title
    assert rendered == 5, f"Attesi 5 layer, ottenuti {rendered}"
    texts = _figure_label_texts(_render_fixture_to_result(FIXTURES / "lines.gesta.yaml"))
    for label in ("Line of contact", "Attacco navale", "Gasdotto", "Rotta commerciale"):
        assert label in texts, f"Label line '{label}' non reso nella figura"


def test_bundled_fonts_are_registered():
    """V0.2.4: Inter, Cormorant Garamond, Cinzel devono essere registrati
    dopo l'import del renderer.

    Senza bundle, matplotlib fa silent fallback al primo font di sistema,
    rendendo il render non riproducibile cross-platform.
    """
    import matplotlib.font_manager as fm

    # Trigger del modulo renderer (idempotente)
    from gesta_renderer import renderer  # noqa: F401

    for font_name in ("Inter", "Cormorant Garamond", "Cinzel"):
        path = fm.findfont(font_name, fallback_to_default=False)
        assert "gesta_renderer/fonts" in path, (
            f"Font '{font_name}' non risolto dal bundle: {path}"
        )


def test_disambiguation_overlay_distinguishes_modes(tmp_path):
    """V0.3.0 Test 2 di Jack: 4 fixture Crimea con mode diverso producono
    4 SVG visivamente distinti (hash diversi).
    """
    modes = ("de_facto_post_2014", "de_jure_un", "contested_neutral", "dual_name")
    hashes = {}
    for m in modes:
        out = tmp_path / f"crimea-{m}.svg"
        fx = FIXTURES / "crimea-disambig" / f"{m}.gesta.yaml"
        _render_fixture(fx, out)
        hashes[m] = _sha256(out)
    # Tutti e 4 i mode devono produrre output distinto
    unique = set(hashes.values())
    assert len(unique) == 4, (
        f"Atteso 4 hash distinti per i 4 mode di Crimea, ottenuti {len(unique)}: {hashes}"
    )


def test_disambiguation_legend_auto_generated(tmp_path):
    """Linea 2 D8.1-fix2 (2026-06-02): cartouche-legend è ora color-key
    strutturata (quadrato colorato + mode label). Le sources sono pezzo
    cartografico separato (`subtype: source-credit`, Krygier-Wood §Map
    Pieces) e finiscono nel SVG solo se la fixture dichiara quel cartouche.
    Questa fixture ha solo `cartouche: legend` → il SVG contiene mode label
    + title, non sources.
    """
    out = tmp_path / "crimea-de-facto.svg"
    fx = FIXTURES / "crimea-disambig" / "de_facto_post_2014.gesta.yaml"
    _render_fixture(fx, out)
    content = out.read_text(encoding="utf-8")
    # Il mode label deve apparire nella legenda (color-key)
    assert "Crimea" in content
    assert "Federazione Russa" in content
    # Title del cartouche-legend
    assert "Disambiguazioni applicate" in content


def test_disambig_inline_label_suppression_flag(tmp_path):
    """Suppressione della label inline disambig: quando il documento ha una
    cartouche-legend auto_generated, l'overlay function deve essere chiamato
    con suppress_inline_label=True e non chiamare ax.annotate per la label
    interna al polygon.

    Regression: il caso Mar Nero, label "Crimea — RU de facto / UA de jure"
    sovrapposta ai marker Sevastopol/Novorossiysk del cluster centrale.
    """
    import cartopy.crs as ccrs
    import matplotlib.pyplot as plt

    from gesta_renderer.disambiguation import DisambiguationDecision, DisambiguationReport
    from gesta_renderer.renderer import _render_disambiguation_overlays
    from gesta_renderer.theme_resolver import resolve_theme

    registry = Registry()
    class_doc = registry.resolve_class("gesta-core/clinical-precise@1.0")
    theme = resolve_theme(class_doc)
    territories_data = registry.load_substrate_disputed_territories(
        detail_level="continental"
    )

    decision = DisambiguationDecision(
        entity_id="crimea",
        entity_type="territory",
        mode_id="dual_name",
        mode_label="Crimea — RU de facto / UA de jure",
        source="explicit",
    )
    report = DisambiguationReport(decisions=[decision])

    def _count_annotate_calls(suppress: bool) -> int:
        fig = plt.figure()
        ax = fig.add_subplot(1, 1, 1, projection=ccrs.PlateCarree())
        ax.set_extent([28, 38, 42, 48], crs=ccrs.PlateCarree())
        calls = []
        original = ax.annotate

        def wrapped(*args, **kwargs):
            calls.append(args)
            return original(*args, **kwargs)

        ax.annotate = wrapped
        _render_disambiguation_overlays(
            ax, report, territories_data, theme, suppress_inline_label=suppress
        )
        plt.close(fig)
        return len(calls)

    annotate_calls_unsuppressed = _count_annotate_calls(suppress=False)
    annotate_calls_suppressed = _count_annotate_calls(suppress=True)

    assert annotate_calls_unsuppressed > annotate_calls_suppressed, (
        f"suppress=True deve produrre meno chiamate ax.annotate. "
        f"unsuppressed={annotate_calls_unsuppressed}, suppressed={annotate_calls_suppressed}"
    )
    assert annotate_calls_suppressed == 0, (
        f"suppress=True deve azzerare le label inline. Trovate {annotate_calls_suppressed}."
    )


def test_typography_autoscale_country_labels():
    """Round A.1 — typography scale-aware automatica per toponym-country.

    Point-in-polygon su Natural Earth → size in base ad area / bbox_area:
      ≥ 8%  → primary
      2-8%  → secondary
      < 2%  → tertiary

    Test su un caso noto: bbox Mar Nero [17, 33, 50, 56] (area 759 deg²).
    - Ucraina (≈60° area, ~8%) → primary o secondary
    - Polonia (≈38° area, ~5%) → secondary
    - Romania (≈26° area, ~3.4%) → secondary
    - Quando il point non è in nessun polygon → None (fallback default classe)
    """
    from gesta_renderer.renderer import _resolve_country_label_size_autoscale
    from gesta_renderer.substrate_loader import get_natural_earth

    ne = get_natural_earth("50m")
    bbox = [17, 33, 50, 56]

    # Punto in mare aperto (Mar Nero, fuori da ogni country) → None
    sea_size = _resolve_country_label_size_autoscale((33.5, 43.0), ne, bbox)
    assert sea_size is None, f"Atteso None per punto in mare, ottenuto {sea_size}"

    # Punto in Romania → secondary (paese medio per la scena)
    ro_size = _resolve_country_label_size_autoscale((25.5, 46.0), ne, bbox)
    assert ro_size in ("primary", "secondary"), f"Romania: atteso primary o secondary, ottenuto {ro_size}"

    # Bbox area 0 → None (degenerate)
    degenerate_size = _resolve_country_label_size_autoscale(
        (30.0, 50.0), ne, [0, 0, 0, 0]
    )
    assert degenerate_size is None


def test_label_typography_layer_overrides_class_hint():
    """Quando layer.typography.size è esplicito, vince sul render_hint
    della classe E sull'autoscale. Onora il pattern §override autoriale.
    """
    import cartopy.crs as ccrs
    import matplotlib.pyplot as plt

    from gesta_renderer.entity_resolver import EntityResolver
    from gesta_renderer.renderer import _render_label
    from gesta_renderer.substrate_loader import get_natural_earth
    from gesta_renderer.theme_resolver import resolve_theme

    registry = Registry()
    class_doc = registry.resolve_class("gesta-core/clinical-precise@1.0")
    theme = resolve_theme(class_doc)
    resolver = EntityResolver(natural_earth=get_natural_earth("110m"))

    fig = plt.figure()
    ax = fig.add_subplot(1, 1, 1, projection=ccrs.PlateCarree())
    ax.set_extent([17, 50, 33, 56], crs=ccrs.PlateCarree())

    # Layer con typography.size: tertiary esplicito su country grande (Ucraina)
    # Senza override sarebbe primary; con override è tertiary.
    layer = {
        "id": "lbl-test",
        "type": "label",
        "subtype": "toponym-country",
        "text": "TEST",
        "anchor": {"coordinates": [31.5, 49.5]},
        "typography": {"size": "tertiary"},
    }
    _render_label(ax, layer, theme, resolver, ccrs.PlateCarree(), bbox=[17, 33, 50, 56])
    # Cerca il Text creato
    test_texts = [t for t in ax.texts if t.get_text() == "TEST"]
    assert len(test_texts) == 1
    # tertiary in clinical-precise = 9pt
    assert test_texts[0].get_fontsize() == theme.typography["sizes"]["tertiary"]
    plt.close(fig)


def test_render_hint_family_covers_substrate():
    """Regression: ogni `render` hint nel substrate disputed-territories
    deve essere mappato in `_RENDER_HINT_FAMILY` del renderer.

    Senza questo test, l'aggiunta di un nuovo territorio con un render hint
    non noto cade silenziosamente nel fallback "pattern" — la disambiguazione
    resta visibile (è il punto del fallback) ma l'autore del substrate non si
    accorge che il renderer non sta onorando la sua intent specifica.
    """
    from gesta_renderer.renderer import _RENDER_HINT_FAMILY

    registry = Registry()
    data = registry.load_substrate_disputed_territories(detail_level="continental")
    missing: list[str] = []
    for t in data.get("territories", []):
        for mode_name, mode_data in (t.get("modes") or {}).items():
            hint = mode_data.get("render")
            if hint and hint not in _RENDER_HINT_FAMILY:
                missing.append(f"{t['id']}.{mode_name} → {hint!r}")
    assert not missing, (
        f"{len(missing)} render hint non mappati in _RENDER_HINT_FAMILY:\n  "
        + "\n  ".join(missing)
    )


def test_renders_are_deterministic(tmp_path):
    """Regression: stesso input → stesso SVG byte-per-byte (Test 3 Jack)."""
    for fixture_name in (
        "markers.gesta.yaml",
        "lines.gesta.yaml",
        "crimea-disambig/dual_name.gesta.yaml",
    ):
        out1 = tmp_path / f"det-1-{fixture_name.replace('/', '_')}.svg"
        out2 = tmp_path / f"det-2-{fixture_name.replace('/', '_')}.svg"
        _render_fixture(FIXTURES / fixture_name, out1)
        _render_fixture(FIXTURES / fixture_name, out2)
        assert _sha256(out1) == _sha256(out2), f"Render non deterministico per {fixture_name}"


# === Data-layer (pezzo ② salto data-driven): tabella → N feature ============= #
# Vedi docs/data-driven-leap-study.md §Area 3. Usa ref ISO (Natural Earth) →
# deterministico, indipendente dal DB GeoNames locale.

def test_data_layer_expands_table_to_features():
    result = _render_fixture_to_result(FIXTURES / "data-layer.gesta.yaml")
    # Il data-layer conta come 1 layer logico reso.
    assert result.layers_rendered >= 1
    # Ma genera 3 feature: le 3 label devono essere nella figura.
    texts = _figure_label_texts(result)
    for name in ("Italy", "France", "Spain"):
        assert name in texts, f"feature {name!r} non generata dal data-layer"


def test_data_layer_features_get_stable_per_feature_gid():
    """Ogni feature generata è taggata con id stabile 'layer_id:id_key' (editabilità)."""
    result = _render_fixture_to_result(FIXTURES / "data-layer.gesta.yaml")
    gids = set()
    for ax in result.figure.axes:
        for art in ax.get_children():
            gid = art.get_gid()
            if gid:
                gids.add(gid)
    for expected in ("states:ITA", "states:FRA", "states:ESP"):
        assert expected in gids, f"gid per-feature {expected!r} mancante (trovati: {sorted(g for g in gids if g.startswith('states'))})"


def test_graduated_area_scale():
    """Helper graduated-symbol: estremi → MIN/MAX, monotòno, degenerato → mid."""
    from gesta_renderer.renderer import (
        _graduated_area, _GRADUATED_AREA_MIN, _GRADUATED_AREA_MAX,
    )
    assert _graduated_area(0, 0, 10) == _GRADUATED_AREA_MIN
    assert _graduated_area(10, 0, 10) == _GRADUATED_AREA_MAX
    assert _GRADUATED_AREA_MIN < _graduated_area(5, 0, 10) < _GRADUATED_AREA_MAX
    # vmax <= vmin (tutti uguali) → area intermedia, niente divisione per zero
    assert _graduated_area(5, 5, 5) == (_GRADUATED_AREA_MIN + _GRADUATED_AREA_MAX) / 2


def test_data_layer_color_and_size_encoding():
    """color (categoriale → tinta) e size (quantitativo → area) producono
    marker con facecolor e dimensioni distinti."""
    result = _render_fixture_to_result(FIXTURES / "data-layer-encoding.gesta.yaml")
    # 4 scatter (un PathCollection per marker)
    collections = [c for ax in result.figure.axes for c in ax.collections]
    assert len(collections) >= 4, f"attese >=4 scatter, trovate {len(collections)}"
    facecolors = {tuple(c.get_facecolor()[0]) for c in collections if len(c.get_facecolor())}
    sizes = {float(c.get_sizes()[0]) for c in collections if len(c.get_sizes())}
    # 2 gruppi (south/west) → >=2 tinte; 4 popolazioni distinte → >=2 aree
    assert len(facecolors) >= 2, f"atteso >=2 tinte distinte, trovate {len(facecolors)}"
    assert len(sizes) >= 2, f"attese >=2 aree distinte (graduated), trovate {len(sizes)}"


def test_sequential_color_ramp():
    """Rampa choropleth: valore basso → tinta più chiara del valore alto."""
    from gesta_renderer.renderer import _sequential_color
    base = "#8B2E3F"
    lo = _sequential_color(0, 0, 10, base)
    hi = _sequential_color(10, 0, 10, base)
    def _lum(h): h = h.lstrip("#"); return sum(int(h[i:i+2], 16) for i in (0, 2, 4))
    assert _lum(lo) > _lum(hi), "il valore basso deve essere più chiaro dell'alto"


def test_data_layer_zone_choropleth():
    """mark: zone + color quantitativo → zone con fill di valore distinti (choropleth)."""
    result = _render_fixture_to_result(FIXTURES / "data-layer-choropleth.gesta.yaml")
    assert result.layers_rendered >= 1
    # Le zone del data-layer sono taggate con gid 'choro:<iso>'.
    fills = []
    for ax in result.figure.axes:
        for art in ax.get_children():
            gid = art.get_gid()
            if gid and gid.startswith("choro:") and hasattr(art, "get_facecolor"):
                fc = art.get_facecolor()
                fills.append(tuple(fc[0]) if hasattr(fc, "__len__") and len(fc) and hasattr(fc[0], "__len__") else tuple(fc))
    assert len(fills) >= 4, f"attese >=4 zone taggate, trovate {len(fills)}"
    assert len({f for f in fills}) >= 2, f"atteso >=2 fill di valore distinti, trovati {len(set(fills))}"


def test_choropleth_colorbar_added():
    """Choropleth quantitativo genera automaticamente una colorbar inset (§B.10)."""
    result = _render_fixture_to_result(FIXTURES / "data-layer-choropleth.gesta.yaml")
    main_ax = result.figure.axes[0]
    # ax.inset_axes su GeoAxes registra l'inset in ax.child_axes, non in figure.axes.
    assert len(main_ax.child_axes) >= 1, (
        f"attesa >=1 child_axes (colorbar), trovati {len(main_ax.child_axes)}"
    )
    # L'inset colorbar deve avere esattamente 2 ytick (min e max).
    cbar_ax = next(
        (a for a in main_ax.child_axes if len(a.get_yticks()) == 2), None
    )
    assert cbar_ax is not None, "nessun child_axes con 2 ytick trovato (colorbar assente?)"
    # Le etichette corrispondono ai valori del fixture (min=9 ESP, max=84 DEU).
    labels = [t.get_text() for t in cbar_ax.get_yticklabels()]
    assert "9" in labels and "84" in labels, f"etichette colorbar inattese: {labels}"


def test_choropleth_colorbar_suppressed_by_show_legend_false():
    """show_legend: false sopprime la colorbar automatica."""
    import yaml
    with open(FIXTURES / "data-layer-choropleth.gesta.yaml") as f:
        doc = yaml.safe_load(f)
    # Inietta show_legend: false sul layer
    doc["map_region"]["layers"][0]["show_legend"] = False
    result = _render_fixture_to_result(doc)
    # Senza colorbar il GeoAxes non ha child_axes.
    main_ax = result.figure.axes[0]
    assert len(main_ax.child_axes) == 0, (
        f"atteso 0 child_axes (no colorbar), trovati {len(main_ax.child_axes)}"
    )


def test_data_layer_mark_line():
    """mark: line + encoding.from/to → frecce tra entità con gid stabili per-feature."""
    result = _render_fixture_to_result(FIXTURES / "data-layer-lines.gesta.yaml")
    assert result.layers_rendered >= 1
    # Ogni riga produce almeno un artista taggato 'flows:<id>'.
    gids = set()
    for ax in result.figure.axes:
        for art in ax.get_children():
            gid = art.get_gid()
            if gid and gid.startswith("flows:"):
                gids.add(gid)
    assert len(gids) >= 5, f"attesi >=5 gid flows:*, trovati: {gids}"


def test_data_layer_mark_line_color_encoding():
    """mark: line + encoding.color → linee con colori distinti per categoria."""
    result = _render_fixture_to_result(FIXTURES / "data-layer-lines.gesta.yaml")
    # Recupera i colori delle Line2D taggate come flows:*
    colors = set()
    for ax in result.figure.axes:
        for art in ax.get_children():
            gid = art.get_gid()
            if gid and gid.startswith("flows:") and hasattr(art, "get_color"):
                colors.add(art.get_color())
    # 3 categorie di route (land/air/sea) → almeno 2 colori distinti
    assert len(colors) >= 2, f"attesi >=2 colori distinti per route, trovati: {colors}"


def test_data_layer_mark_line_graduated_stroke():
    """mark: line + encoding.size → stroke_width graduate (linee più spesse per volumi maggiori)."""
    result = _render_fixture_to_result(FIXTURES / "data-layer-lines.gesta.yaml")
    widths = []
    for ax in result.figure.axes:
        for art in ax.get_children():
            gid = art.get_gid()
            if gid and gid.startswith("flows:") and hasattr(art, "get_linewidth"):
                widths.append(art.get_linewidth())
    assert len(widths) >= 2, "nessuna Line2D graduata trovata"
    assert min(widths) < max(widths), "stroke_width non graduate: tutti uguali"


def test_provenance_per_feature():
    """Blocker 3 — ogni feature risolta porta FeatureProvenance con source/provider."""
    from gesta_renderer.renderer import FeatureProvenance
    from gesta_renderer.pipeline import render_map
    r = render_map(FIXTURES / "data-layer-lines.gesta.yaml")
    prov = r.result.provenance
    # 5 frecce × 2 endpoint = 10 record
    assert len(prov) == 10, f"attesi 10 provenance record (5×2 endpoint), trovati {len(prov)}"
    # Tutti built-in (nessun fallback provider configurato nel test)
    providers = {p.provider for p in prov}
    assert providers == {"built-in"}, f"provider inattesi: {providers}"
    # Tutti da Natural Earth
    sources = {p.source for p in prov}
    assert sources == {"natural-earth-110m"}, f"substrati inattesi: {sources}"
    # Ogni record ha feature_id e entity_ref
    for p in prov:
        assert p.feature_id.startswith("flows:"), f"feature_id inatteso: {p.feature_id}"
        assert p.entity_ref.startswith("entity:"), f"entity_ref inatteso: {p.entity_ref}"


def test_resolution_stats_in_summary():
    """Blocker 3 — resolution_stats nel summary del pipeline (non-silenzioso)."""
    from gesta_renderer.pipeline import render_map
    r = render_map(FIXTURES / "data-layer-choropleth.gesta.yaml")
    stats = r.summary.get("resolution_stats")
    assert stats is not None, "resolution_stats assente dal summary"
    assert stats["features_resolved"] == 4, f"attese 4 feature risolte, trovate {stats['features_resolved']}"
    assert stats["features_skipped"] == 0, f"attese 0 skipped, trovate {stats['features_skipped']}"
    assert "built-in" in stats["by_provider"], "built-in assente da by_provider"
    assert stats["by_provider"]["built-in"] == 4


def test_provenance_in_summary():
    """Blocker 3 — provenance list nel summary, ogni entry ha campi attesi."""
    from gesta_renderer.pipeline import render_map
    r = render_map(FIXTURES / "data-layer-choropleth.gesta.yaml")
    prov_list = r.summary.get("provenance", [])
    assert len(prov_list) == 4, f"attesi 4 record provenance nel summary, trovati {len(prov_list)}"
    first = prov_list[0]
    for key in ("feature_id", "entity_ref", "source", "provider", "layer_id"):
        assert key in first, f"campo {key!r} assente dal record provenance"


def test_simplify_zone_geometries_reduces_vertices():
    """Blocker 4 — _simplify_zone_geometries riduce il numero di vertici."""
    from gesta_renderer.renderer import _simplify_zone_geometries
    from gesta_renderer.substrate_loader import get_natural_earth

    ne = get_natural_earth("110m")
    codes = ["DEU", "FRA", "ITA", "ESP", "POL", "ROU", "SWE", "NOR",
             "NLD", "BEL", "DNK", "AUT", "CZE", "FIN", "BGR",
             "HUN", "SVK", "GRC", "PRT", "HRV"]
    geoms = {c: ne.get(c) for c in codes if ne.get(c)}
    assert len(geoms) >= 15, f"troppo pochi paesi risolti: {len(geoms)}"

    def count_coords(g):
        if hasattr(g, "geoms"):
            return sum(len(sub.exterior.coords) for sub in g.geoms if hasattr(sub, "exterior"))
        return len(g.exterior.coords) if hasattr(g, "exterior") else 0

    before = sum(count_coords(g) for g in geoms.values())
    simplified = _simplify_zone_geometries(geoms, tolerance=1.0)
    after = sum(count_coords(g) for g in simplified.values())

    assert set(simplified.keys()) == set(geoms.keys()), "chiavi mancanti dopo semplificazione"
    assert after < before, f"semplificazione non ha ridotto vertici: before={before}, after={after}"
    assert after > 0, "semplificazione ha prodotto geometrie vuote"


def test_simplify_auto_threshold_dense_fixture():
    """Blocker 4 — fixture con 20 paesi attiva simplify automatico, render completo."""
    from gesta_renderer.pipeline import render_map

    r = render_map(FIXTURES / "data-layer-choropleth-dense.gesta.yaml")
    stats = r.summary["resolution_stats"]
    assert stats["features_resolved"] == 20, f"attese 20 feature risolte, trovate {stats['features_resolved']}"
    assert stats["features_skipped"] == 0
    assert r.result.layers_rendered == 1


def test_simplify_false_skips_simplification():
    """simplify: false disabilita la semplificazione anche sopra soglia."""
    import yaml
    with open(FIXTURES / "data-layer-choropleth-dense.gesta.yaml") as f:
        doc = yaml.safe_load(f)
    doc["map_region"]["layers"][0]["simplify"] = False
    result = _render_fixture_to_result(doc)
    assert result.layers_rendered == 1


def test_simplify_explicit_tolerance():
    """simplify: true + simplify_tolerance esplicito renderizza correttamente."""
    import yaml
    with open(FIXTURES / "data-layer-choropleth-dense.gesta.yaml") as f:
        doc = yaml.safe_load(f)
    doc["map_region"]["layers"][0]["simplify"] = True
    doc["map_region"]["layers"][0]["simplify_tolerance"] = 0.5
    result = _render_fixture_to_result(doc)
    assert result.layers_rendered == 1

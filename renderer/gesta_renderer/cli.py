"""CLI Gesta (entry point: `gesta`).

Comandi:
    gesta validate <file>     — valida sintatticamente un .gesta.yaml/.gesta-class.yaml/.gesta-schema.yaml
    gesta resolve <map>        — risolve classe + disambiguazioni di una mappa
    gesta info                 — info sul registry locale
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from gesta_renderer import __version__
from gesta_renderer.contestation_scanner import scan_contestation
from gesta_renderer.disambiguation import resolve_disambiguation
from gesta_renderer.loader import LoaderError, detect_format_type, load_yaml
from gesta_renderer.registry import Registry, RegistryError
from gesta_renderer.renderer import render_document, save_render
from gesta_renderer.resolvability import check_entity_resolvability
from gesta_renderer.theme_resolver import resolve_theme
from gesta_renderer.validator import ValidationError, validate_document

app = typer.Typer(
    name="gesta",
    help="Renderer Gesta Maps — validazione, risoluzione, rendering (V1).",
    no_args_is_help=True,
    add_completion=False,
)

console = Console()
err_console = Console(stderr=True, style="red")


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"gesta {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version", "-v", callback=_version_callback, is_eager=True, help="Versione."
        ),
    ] = False,
) -> None:
    """Renderer Gesta Maps."""


@app.command()
def validate(
    file: Annotated[Path, typer.Argument(exists=True, help="Path al file .yaml")],
    skip_resolve_check: Annotated[
        bool,
        typer.Option(
            "--skip-resolve-check",
            help="Salta il dry-run di entity resolvability (solo schema sintattico).",
        ),
    ] = False,
) -> None:
    """Valida un file Gesta: schema sintattico + (per le mappe) dry-run di entity resolvability.

    Lo schema valida la *sintassi*. Il dry-run verifica che ogni `entity_ref`
    dichiarato sia *risolvibile* a runtime — previene il pattern "confident
    failure" in cui un ref sintatticamente valido ma semanticamente ignoto
    viene saltato silenziosamente al render.
    """
    try:
        doc = load_yaml(file)
    except LoaderError as e:
        err_console.print(f"✗ Errore di caricamento: {e}")
        raise typer.Exit(1) from e

    try:
        format_type = detect_format_type(doc)
    except LoaderError as e:
        err_console.print(f"✗ {e}")
        raise typer.Exit(1) from e

    report = validate_document(doc, format_type=format_type)

    if not report.valid:
        err_console.print(
            f"✗ {file.name} ha {len(report.errors)} errore/i di validazione "
            f"contro lo schema [bold]{report.format_type}[/bold]:"
        )
        for issue in report.errors[:20]:
            err_console.print(f"  • {issue}")
        if len(report.errors) > 20:
            err_console.print(f"  ... e altri {len(report.errors) - 20}")
        raise typer.Exit(1)

    # Schema OK. Dry-run resolvability solo per documenti di tipo map.
    if format_type == "map" and not skip_resolve_check:
        resolve_report = check_entity_resolvability(doc)
        if not resolve_report.is_clean:
            err_console.print(
                f"✗ {file.name} ha {len(resolve_report.errors)} entity_ref non risolvibile/i "
                f"(schema OK, ma resolver runtime non li conosce):"
            )
            for e in resolve_report.errors:
                err_console.print(f"  • {e}")
            err_console.print(
                "\n[dim]Sub-source supportati in V1.0: entity:<ISO_CODE>. "
                "Usa --skip-resolve-check per saltare questa verifica.[/dim]"
            )
            raise typer.Exit(1)

    console.print(
        f"[green]✓[/green] {file.name} è un valido [bold]{report.format_type}[/bold]"
    )
    if report.warnings:
        for w in report.warnings:
            console.print(f"  [yellow]⚠[/yellow] {w}")


@app.command()
def resolve(
    file: Annotated[Path, typer.Argument(exists=True, help="Path al file mappa .gesta.yaml")],
    no_scan: Annotated[
        bool,
        typer.Option(
            "--no-scan",
            help="Disabilita il contestation scanner (territori contesi non dichiarati).",
        ),
    ] = False,
) -> None:
    """Risolve una mappa: applica classe, disambiguazioni, mostra report dettagliato."""
    try:
        doc = load_yaml(file)
    except LoaderError as e:
        err_console.print(f"✗ Errore di caricamento: {e}")
        raise typer.Exit(1) from e

    # Verifica sia una mappa
    ft = doc.get("format_type")
    if ft != "map":
        err_console.print(
            f"✗ {file.name} ha format_type={ft!r}. resolve funziona solo su mappe."
        )
        raise typer.Exit(1)

    # Validate first
    val_report = validate_document(doc, format_type="map")
    if not val_report.valid:
        err_console.print(
            f"✗ Il documento non passa validation ({len(val_report.errors)} errori). "
            f"Usa 'gesta validate' per i dettagli."
        )
        raise typer.Exit(1)

    # Resolve class
    try:
        registry = Registry()
    except RegistryError as e:
        err_console.print(f"✗ Registry non disponibile: {e}")
        raise typer.Exit(1) from e

    class_qid = doc["class"]
    try:
        class_doc = registry.resolve_class(class_qid)
    except RegistryError as e:
        err_console.print(f"✗ Risoluzione classe fallita: {e}")
        raise typer.Exit(1) from e

    # Resolve schema if present
    schema_doc = None
    schema_qid = doc.get("schema")
    if schema_qid:
        try:
            schema_doc = registry.resolve_schema(schema_qid)
        except RegistryError as e:
            err_console.print(f"⚠ Risoluzione schema fallita: {e}")

    # Resolve disambiguation
    disambig_report = resolve_disambiguation(doc, class_doc, registry)

    # Contestation scan (opt-out via --no-scan)
    contest_report = None
    if not no_scan:
        try:
            territories_data = registry.load_substrate_disputed_territories()
        except RegistryError as e:
            err_console.print(f"⚠ Contestation scanner: substrato non disponibile ({e})")
            territories_data = None
        if territories_data is not None:
            contest_report = scan_contestation(doc, class_doc, territories_data)

    # === Output report ===
    console.print()
    console.print(f"[bold]Mappa:[/bold] {file.name}")
    console.print(f"[bold]Id:[/bold] {doc['id']}")
    console.print(f"[bold]Titolo:[/bold] {doc['metadata']['title']}")
    console.print()

    console.print(f"[bold]Class risolta:[/bold] {class_qid}")
    console.print(f"  display_name: {class_doc.get('display_name')}")
    console.print(f"  description: {class_doc.get('description', '').strip().splitlines()[0] if class_doc.get('description') else '—'}")
    console.print()

    if schema_doc:
        console.print(f"[bold]Schema risolto:[/bold] {schema_qid}")
        console.print(f"  display_name: {schema_doc.get('display_name')}")
        console.print()

    # Disambiguation table
    if disambig_report.decisions:
        console.print(f"[bold]Disambiguazioni applicate:[/bold] {len(disambig_report.decisions)}")
        table = Table(show_header=True, header_style="bold")
        table.add_column("Entity")
        table.add_column("Type")
        table.add_column("Mode")
        table.add_column("Source", style="dim")
        table.add_column("Label")
        for d in disambig_report.decisions:
            table.add_row(
                d.entity_id,
                d.entity_type,
                d.mode_id,
                d.source,
                d.mode_label[:50],
            )
        console.print(table)
    else:
        console.print("[bold]Disambiguazioni applicate:[/bold] nessuna")

    if disambig_report.missing:
        console.print(
            f"\n[yellow]⚠ {len(disambig_report.missing)} entità senza scelta (ASK_ALWAYS o non risolte):[/yellow]"
        )
        for m in disambig_report.missing:
            console.print(f"  • {m}")

    if disambig_report.errors:
        err_console.print(f"\n✗ {len(disambig_report.errors)} errori di disambiguazione:")
        for e in disambig_report.errors:
            err_console.print(f"  • {e}")
        raise typer.Exit(1)

    # Contestation report (territori contesi non dichiarati)
    if contest_report is not None:
        if contest_report.warnings:
            console.print(
                f"\n[yellow]⚠ Contestation scanner: {len(contest_report.warnings)} warning[/yellow]"
            )
            for w in contest_report.warnings:
                console.print(f"  [yellow]•[/yellow] {w}")
        if contest_report.errors:
            err_console.print(
                f"\n✗ Contestation scanner: {len(contest_report.errors)} errori"
            )
            for e in contest_report.errors:
                err_console.print(f"  • {e}")
            raise typer.Exit(1)

    # Layer summary
    layers = doc["map_region"].get("layers", [])
    console.print(f"\n[bold]Layer:[/bold] {len(layers)}")
    by_type: dict[str, int] = {}
    for layer in layers:
        t = layer.get("type", "?")
        by_type[t] = by_type.get(t, 0) + 1
    for t, n in sorted(by_type.items()):
        console.print(f"  {t}: {n}")

    console.print("\n[green]✓ Risoluzione completata.[/green]")


@app.command()
def render(
    file: Annotated[Path, typer.Argument(exists=True, help="Path al file mappa .gesta.yaml")],
    output: Annotated[
        Path,
        typer.Option("--output", "-o", help="Path output (.svg | .png | .pdf | .jpg)"),
    ] = Path("out.svg"),
    dpi: Annotated[int, typer.Option(help="DPI per output raster")] = 200,
    no_scan: Annotated[
        bool,
        typer.Option(
            "--no-scan",
            help="Disabilita il contestation scanner (territori contesi non dichiarati).",
        ),
    ] = False,
) -> None:
    """Renderizza una mappa Gesta in immagine (via render_map — pipeline unica, ADR 0014)."""
    from gesta_renderer.pipeline import RenderMapError, render_map

    try:
        # ne_default="50m": the CLI keeps its historical finer substrate-detail
        # fallback for maps that omit substrate.base (Jack's call, 2026-06-08).
        # The Studio surface keeps render_map's engine default (110m). Both are
        # typed params of the ONE pipeline — not divergent reimplementations.
        rm = render_map(file, input_mode="strict", scan=not no_scan, ne_default="50m")
    except LoaderError as e:
        err_console.print(f"✗ Errore di caricamento: {e}")
        raise typer.Exit(1) from e
    except RenderMapError as e:
        label = {
            "validate": "Documento non passa validation",
            "class": "Risoluzione classe fallita",
            "disambiguation": "Errori di disambiguazione",
            "contestation": "Contestation scanner (usa --no-scan per saltare)",
        }.get(e.stage, f"Render fallito ({e.stage})")
        err_console.print(f"✗ {label}:")
        for m in e.messages[:8]:
            err_console.print(f"  • {m}")
        raise typer.Exit(1) from e

    # Contestation warnings (gli errori hanno già abortito dentro render_map)
    for w in rm.summary.get("contestation_warnings", []):
        console.print(f"[yellow]⚠[/yellow] {w}")

    console.print(f"[bold]Rendering[/bold] {file.name}")
    console.print(f"  class: {rm.theme.class_id}")
    console.print(f"  output: {output} (dpi={dpi})")
    console.print(f"  size: {rm.theme.preferred_size[0]}×{rm.theme.preferred_size[1]}")

    out_path = save_render(rm.result, output, dpi=dpi)

    console.print(
        f"\n[green]✓[/green] Renderizzati {rm.result.layers_rendered} layer · "
        f"saltati {len(rm.result.layers_skipped)}"
    )
    if rm.result.layers_skipped:
        for lid, lt, reason in rm.result.layers_skipped[:5]:
            console.print(f"  [yellow]⚠[/yellow] {lid} ({lt}): {reason}")
    if rm.result.warnings:
        for w in rm.result.warnings[:5]:
            console.print(f"  [yellow]⚠[/yellow] {w}")
    console.print(f"\nOutput: {out_path.resolve()}")


@app.command()
def geocode(
    file: Annotated[Path, typer.Argument(exists=True, help="Path al file mappa .gesta.yaml")],
    provider: Annotated[
        str, typer.Option("--provider", "-p", help="Geocoder: nominatim (default) | pelias")
    ] = "nominatim",
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Output (default: <file>.geocoded.yaml). Ignorato con --apply."),
    ] = None,
    apply: Annotated[
        bool, typer.Option("--apply", help="Riscrive il file di input invece di crearne uno nuovo.")
    ] = False,
    auto: Annotated[
        bool,
        typer.Option("--auto/--no-auto", help="Auto-discovery: geocoda anche i ref name-based non risolti offline."),
    ] = True,
    min_confidence: Annotated[
        float | None, typer.Option("--min-confidence", help="Soglia: sotto, il geocode è segnalato ma non scritto.")
    ] = None,
    base_url: Annotated[
        str | None, typer.Option("--base-url", help="URL del servizio (self-host Nominatim/Pelias).")
    ] = None,
    api_key: Annotated[
        str | None, typer.Option("--api-key", help="API key (Pelias gestito).")
    ] = None,
) -> None:
    """Snapshot di geocoding online: materializza i toponimi `entity:geo:name:` (e,
    con --auto, i nomi non risolti offline) in `coordinates` + `source` nel DSL.

    Il renderer resta offline-puro: stesso DSL → stessa mappa. Per default scrive un
    nuovo file <name>.geocoded.yaml da rivedere (diff) prima di committare.

    La riscrittura è round-trip (ruamel.yaml): commenti, ordine e stile dei nodi non
    geocodati restano intatti, così il diff mostra solo gli anchor materializzati.
    """
    from gesta_renderer.entity_resolver import EntityResolver
    from gesta_renderer.geocode_snapshot import geocode_document
    from gesta_renderer.geocoding_providers import create_geocoding_provider
    from gesta_renderer.loader import dump_yaml_roundtrip, load_yaml_roundtrip

    try:
        doc = load_yaml_roundtrip(file)
    except LoaderError as e:
        err_console.print(f"✗ Errore di caricamento: {e}")
        raise typer.Exit(1) from e

    cfg: dict = {}
    if base_url:
        cfg["base_url"] = base_url
    if api_key:
        cfg["api_key"] = api_key
    try:
        geocoder = create_geocoding_provider(provider, **cfg)
    except (KeyError, TypeError) as e:
        err_console.print(f"✗ Provider {provider!r} non valido: {e}")
        raise typer.Exit(1) from e

    resolver = EntityResolver() if auto else None
    # Politeness: il server pubblico Nominatim chiede max ~1 req/s.
    delay = 1.0 if provider == "nominatim" and not base_url else 0.0

    console.print(f"[bold]Geocoding[/bold] {file.name} — provider: {provider}, auto: {auto}")
    new_doc, report = geocode_document(
        doc, geocoder, resolver=resolver,
        min_confidence=min_confidence, request_delay=delay,
    )

    if not report.proposals and not report.not_found:
        console.print("[green]✓[/green] Nessun toponimo da geocodare (niente ref `entity:geo:name:` né nomi non risolti).")
        raise typer.Exit()

    table = Table(title="Proposte di geocoding")
    table.add_column("layer")
    table.add_column("anchor")
    table.add_column("query")
    table.add_column("→ lon, lat")
    table.add_column("conf")
    table.add_column("stato")
    for p in report.proposals:
        state = "[green]applicato[/green]" if p.applied else f"[yellow]saltato[/yellow] ({p.reason})"
        conf = f"{p.confidence:.2f}" if p.confidence is not None else "—"
        table.add_row(p.layer_id, p.location, p.query, f"{p.lon:.4f}, {p.lat:.4f}", conf, state)
    console.print(table)
    for lid, ref in report.not_found:
        console.print(f"  [red]✗[/red] {lid}: {ref} non trovato dal geocoder")

    if not report.applied:
        console.print("[yellow]Nessuna modifica applicata.[/yellow]")
        raise typer.Exit()

    target = file if apply else (out or file.with_suffix(".geocoded.yaml"))
    dump_yaml_roundtrip(new_doc, target)
    console.print(
        f"\n[green]✓[/green] {len(report.applied)} anchor materializzati → "
        f"[bold]{target}[/bold]"
    )
    if not apply:
        console.print(f"  Rivedi il diff: [dim]git diff --no-index {file} {target}[/dim]")


@app.command()
def info() -> None:
    """Mostra info sul registry locale."""
    try:
        registry = Registry()
    except RegistryError as e:
        err_console.print(f"✗ {e}")
        raise typer.Exit(1) from e

    console.print(f"\n[bold]Registry path:[/bold] {registry.root}")
    console.print()

    classes = registry.list_classes("gesta-core")
    console.print(f"[bold]Classi disponibili in 'gesta-core':[/bold] {len(classes)}")
    for q in classes:
        console.print(f"  • {q}")

    schemas = registry.list_schemas("gesta-core")
    console.print(f"\n[bold]Schemi map-type in 'gesta-core':[/bold] {len(schemas)}")
    for q in schemas:
        console.print(f"  • {q}")

    # Substrati
    try:
        terr = registry.load_substrate_disputed_territories()
        topo = registry.load_substrate_contested_toponyms()
        console.print(
            f"\n[bold]Substrati canonici:[/bold]\n"
            f"  • disputed-territories: {len(terr.get('territories', []))} entità\n"
            f"  • contested-toponyms: {len(topo.get('toponyms', []))} entità"
        )
    except RegistryError as e:
        err_console.print(f"⚠ {e}")


@app.command()
def extract(
    file: Annotated[Path, typer.Argument(exists=True, help="Fonte testuale (.txt/.md) da cui estrarre la bozza.")],
    out: Annotated[
        Path | None, typer.Option("--out", help="Output (default: <file>.draft.gesta.yaml).")
    ] = None,
    historical: Annotated[
        bool, typer.Option("--historical", help="Usa il gazetteer storico (entity:whg:name:) invece di entity:geo:name:.")
    ] = False,
    class_id: Annotated[
        str, typer.Option("--class", help="Classe della bozza.")
    ] = "gesta-core/continental-narrative@1.0",
) -> None:
    """Estrae una BOZZA DSL editabile da una fonte testuale (§12.2 / C2).

    Offline-puro: usa l'estrattore euristico (deterministico). Ogni nodo è
    provenance-stamped (confidenza + frase + hash fonte). I toponimi diventano
    `entity:geo:name:` (online, da materializzare con `gesta geocode`) o
    `entity:whg:name:` (--historical). La bozza si corregge poi a mano o via Studio.
    """
    from gesta_renderer.loader import dump_yaml_roundtrip
    from gesta_renderer.prose_extract import extract_to_draft, source_fingerprint

    try:
        prose = file.read_text(encoding="utf-8")
    except OSError as e:
        err_console.print(f"✗ Impossibile leggere {file}: {e}")
        raise typer.Exit(1) from e

    fp = source_fingerprint(prose)
    draft = extract_to_draft(
        prose, historical=historical, class_id=class_id,
        title=f"Bozza da {file.name}", doc_id=f"draft-{file.stem.lower()[:40]}",
    )
    layers = draft["map_region"]["layers"]
    nm = sum(1 for L in layers if L["type"] == "marker")
    nl = sum(1 for L in layers if L["type"] == "line")

    target = out or file.with_suffix(".draft.gesta.yaml")
    dump_yaml_roundtrip(draft, target)
    console.print(
        f"[green]✓[/green] Bozza estratta: [bold]{nm}[/bold] marker, [bold]{nl}[/bold] line "
        f"({fp['char_count']} char, {fp['hash']}) → [bold]{target}[/bold]"
    )
    console.print(
        "  [dim]Toponimi non risolti finché non li geocodi (`gesta geocode`) o, --historical, "
        "non costruisci la whg.sqlite. È una BOZZA: correggi/rimuovi i falsi positivi.[/dim]"
    )


if __name__ == "__main__":
    app()

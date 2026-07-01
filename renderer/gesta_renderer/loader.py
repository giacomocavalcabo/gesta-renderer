"""YAML loader per file Gesta (mappa, classe, schema map-type).

Il path di sola lettura/validazione usa PyYAML (`load_yaml`): veloce, dict puri.
Il path di riscrittura (snapshot di geocoding, edit autoriali) usa ruamel.yaml in
modalità round-trip (`load_yaml_roundtrip` / `dump_yaml_roundtrip`) per preservare
commenti, ordine e stile dei file scritti a mano: il diff resta i nodi cambiati,
non il churn cosmetico di una ri-serializzazione canonica.
"""

from __future__ import annotations

from io import StringIO
from pathlib import Path
from typing import Any

import yaml


class LoaderError(Exception):
    """Errore durante il caricamento o parsing di un file YAML."""


def load_yaml(path: str | Path) -> dict[str, Any]:
    """Carica un file YAML e restituisce un dizionario.

    Args:
        path: Path al file YAML.

    Returns:
        Dict con il contenuto parsato.

    Raises:
        LoaderError: file non esistente, non leggibile, YAML invalido, o root non dict.
    """
    p = Path(path)
    if not p.is_file():
        raise LoaderError(f"File non trovato: {p}")

    try:
        text = p.read_text(encoding="utf-8")
    except OSError as e:
        raise LoaderError(f"Impossibile leggere {p}: {e}") from e

    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise LoaderError(f"YAML invalido in {p}: {e}") from e

    if not isinstance(data, dict):
        raise LoaderError(
            f"Il root di {p} non è un mapping YAML (è {type(data).__name__})"
        )

    return data


def _roundtrip_yaml():
    """A ruamel YAML instance tuned for round-trip preservation of Gesta docs."""
    try:
        from ruamel.yaml import YAML
    except ModuleNotFoundError as e:  # pragma: no cover - dependency guard
        raise LoaderError(
            "ruamel.yaml è richiesto per la riscrittura round-trip "
            "(preservazione commenti). Installa con: pip install 'ruamel.yaml>=0.18'."
        ) from e
    y = YAML()  # round-trip mode by default
    y.preserve_quotes = True
    y.allow_unicode = True
    y.width = 4096  # non spezzare le righe lunghe (note, fonti)
    y.indent(mapping=2, sequence=4, offset=2)
    return y


def load_yaml_roundtrip(path: str | Path) -> Any:
    """Carica un file YAML preservando commenti, ordine e stile (ruamel round-trip).

    Da usare SOLO sui path che riscrivono il file (geocode snapshot, edit autoriali):
    le mutazioni sulla struttura restituita, ri-dumpata con `dump_yaml_roundtrip`,
    conservano tutto ciò che non è stato toccato. Per la sola lettura/validazione
    usa `load_yaml` (più veloce, dict puri).

    Raises:
        LoaderError: file mancante/illeggibile, YAML invalido, root non mapping,
        o ruamel.yaml non installato.
    """
    p = Path(path)
    if not p.is_file():
        raise LoaderError(f"File non trovato: {p}")
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as e:
        raise LoaderError(f"Impossibile leggere {p}: {e}") from e
    y = _roundtrip_yaml()
    try:
        data = y.load(text)
    except Exception as e:  # noqa: BLE001 - ruamel solleva varianti di YAMLError
        raise LoaderError(f"YAML invalido in {p}: {e}") from e
    if not isinstance(data, dict):
        raise LoaderError(
            f"Il root di {p} non è un mapping YAML (è {type(data).__name__})"
        )
    return data


def dump_yaml_roundtrip(doc: Any, path: str | Path) -> None:
    """Scrive `doc` preservando commenti/ordine/stile dei nodi non toccati.

    `doc` dovrebbe provenire da `load_yaml_roundtrip` (CommentedMap); i nodi
    sostituiti con dict/list Python puri vengono emessi in stile a blocchi —
    è il delta atteso, non churn cosmetico sull'intero file.
    """
    y = _roundtrip_yaml()
    buf = StringIO()
    y.dump(doc, buf)
    Path(path).write_text(buf.getvalue(), encoding="utf-8")


def detect_format_type(doc: dict[str, Any]) -> str:
    """Determina il format_type del documento.

    Returns:
        Uno di: 'map' | 'class' | 'schema'.

    Raises:
        LoaderError: campo format_type mancante o invalido.
    """
    ft = doc.get("format_type")
    if ft not in ("map", "class", "schema"):
        raise LoaderError(
            f"format_type mancante o invalido: {ft!r}. Atteso: map | class | schema."
        )
    return ft

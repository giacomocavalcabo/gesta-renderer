"""Pydantic data models per i tipi base del formato Gesta.

V0.1: modelli leggeri per parsing tipizzato dei documenti mappa.
Validazione strutturale delegata a `validator.py` (JSON Schema).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class GestaModel(BaseModel):
    """Base per tutti i modelli Gesta."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)


# === METADATA ===


class TemporalReference(GestaModel):
    type: Literal["instant", "range", "unspecified"]
    value: str | None = None  # per instant
    start: str | None = None  # per range
    end: str | None = None  # per range
    description: str | None = None  # per unspecified


class Source(GestaModel):
    name: str
    url: str | None = None
    type: str | None = None


class Metadata(GestaModel):
    title: str
    subtitle: str | None = None
    series_marker: str | None = None
    authors: list[str]
    organization: str | None = None
    publication_date: str
    language: str
    temporal_reference: TemporalReference
    sources: list[Source] = Field(default_factory=list)


# === DOCUMENT TOP-LEVEL ===


class MapDocument(GestaModel):
    """Modello permissivo del documento mappa.

    Per V0.1 non modelliamo tutti i layer/basemap in dettaglio — la validazione
    profonda è fatta dal JSON Schema. Questo modello serve per accesso tipizzato
    ai campi top-level.
    """

    gesta_version: str
    format_type: Literal["map"]
    id: str
    class_: str = Field(alias="class")
    schema_: str | None = Field(default=None, alias="schema")
    overrides: dict[str, Any] = Field(default_factory=dict)
    metadata: Metadata
    disambiguation_state: dict[str, str] = Field(default_factory=dict)
    map_region: dict[str, Any]
    provenance: dict[str, Any] | None = None

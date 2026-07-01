"""Historical polygons substrate — V2.

Exposes `registry/substrates/historical/geometries/<id>.geojson` as
resolvable entity_ref (`entity:historical:<id>`) for `EntityResolver`.

The geometries/ directory ships empty. Populate via:
  - scripts/import_cshapes.py  → CSHAPES 2.0 batch import (1886–2019)
  - Manual GeoJSON contribution per entity
  - geometry_source.path/url in DSL (bypasses this substrate entirely)

An unknown id yields a clear `EntityNotFoundError` directing the user
to the data pipeline. An empty substrate directory is a valid state —
it means "no preset data yet, use geometry_source instead."
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shapely.geometry import shape as shapely_shape
from shapely.geometry.base import BaseGeometry

logger = logging.getLogger(__name__)

_SUBSTRATE_DIR: Path | None = None


def _default_substrate_dir() -> Path:
    return Path(__file__).parent.parent.parent / "registry" / "substrates" / "historical"


def get_historical_substrate(substrate_dir: Path | None = None) -> "HistoricalSubstrate":
    return HistoricalSubstrate(substrate_dir or _default_substrate_dir())


class HistoricalEntry:
    __slots__ = ("historical_id", "label_en", "label_it", "source", "license")

    def __init__(self, historical_id: str, meta: dict[str, Any]) -> None:
        self.historical_id = historical_id
        self.label_en = meta.get("label_en", historical_id)
        self.label_it = meta.get("label_it") or self.label_en
        self.source = meta.get("source", "unknown")
        self.license = meta.get("license", "unknown")

    def display_name(self, lang: str = "en") -> str:
        return self.label_it if lang == "it" else self.label_en


class HistoricalSubstrate:
    """File-based lookup for entity:historical:<id> references."""

    def __init__(self, substrate_dir: Path) -> None:
        self._dir = substrate_dir
        self._geometries_dir = substrate_dir / "geometries"

    def resolve_id(self, historical_id: str) -> tuple[BaseGeometry, HistoricalEntry]:
        """Load GeoJSON for `historical_id` from geometries/.

        Returns:
            (Shapely geometry, HistoricalEntry metadata)

        Raises:
            KeyError: if the id is not found (triggers EntityNotFoundError in caller).
        """
        geojson_path = self._geometries_dir / f"{historical_id}.geojson"
        if not geojson_path.exists():
            available = self._list_available()
            hint = (
                f"Available: {', '.join(available[:10])}" if available
                else "No historical entities loaded yet — "
                     "populate registry/substrates/historical/geometries/ "
                     "or use geometry_source.path/url in the DSL."
            )
            raise KeyError(
                f"Historical entity {historical_id!r} not found. {hint}"
            )
        try:
            data = json.loads(geojson_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise KeyError(
                f"Historical entity {historical_id!r}: invalid GeoJSON ({geojson_path}): {e}"
            )

        geom_data = data if data.get("type") not in ("Feature", "FeatureCollection") else (
            data["geometry"] if data.get("type") == "Feature"
            else _union_feature_collection(data)
        )
        if geom_data is None:
            raise KeyError(f"Historical entity {historical_id!r}: GeoJSON has null geometry.")

        try:
            geom = shapely_shape(geom_data)
        except Exception as e:  # noqa: BLE001
            raise KeyError(
                f"Historical entity {historical_id!r}: cannot parse geometry: {e}"
            )

        meta = data.get("properties") or {}
        entry = HistoricalEntry(historical_id, meta)
        return geom, entry

    def _list_available(self) -> list[str]:
        if not self._geometries_dir.exists():
            return []
        return sorted(p.stem for p in self._geometries_dir.glob("*.geojson"))


# ---------------------------------------------------------------------------
# Pluggable registry — V3. A *library* is a namespaced HistoricalSubstrate plus
# a manifest.yaml carrying provenance (license/attribution/commercial_ok). The
# registry discovers libraries under a root and resolves
# `entity:historical:<ns>/<id>` (namespaced) or a bare `<id>` (flat, searched
# across libraries for backward-compat with the pre-namespacing layout).
# See docs/historical-geometry-architecture.md.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Provenance:
    """Where a resolved geometry comes from + whether it is commercially safe.

    Carried from a library's manifest.yaml to every geometry it yields, so the
    renderer can auto-emit attribution and gate non-commercial data.
    """

    source: str = "historical-substrate"
    license: str | None = None
    attribution: str | None = None
    commercial_ok: bool | None = None
    namespace: str | None = None


@dataclass
class HistoricalResolution:
    """Result of resolving a historical ref through the registry."""

    geometry: BaseGeometry
    entry: "HistoricalEntry"
    provenance: Provenance
    year_start: int | None = None  # validity interval from the library index.yaml
    year_end: int | None = None


class HistoricalLibrary:
    """One namespaced library: a HistoricalSubstrate + manifest provenance."""

    def __init__(self, namespace: str, substrate: "HistoricalSubstrate", manifest: dict[str, Any]):
        self.namespace = namespace
        self.substrate = substrate
        self.manifest = manifest or {}
        # Per-entity year metadata from the library's index.yaml (id → (start, end)),
        # used for the temporal-approximation note (V3, phase 3). Best-effort.
        self._years: dict[str, tuple[int | None, int | None]] = {}
        index_path = substrate._dir / "index.yaml"
        if index_path.is_file():
            import yaml
            try:
                idx = yaml.safe_load(index_path.read_text(encoding="utf-8")) or {}
                for ent in idx.get("entities", []):
                    if isinstance(ent, dict) and "id" in ent:
                        ys, ye = ent.get("year_start"), ent.get("year_end")
                        self._years[ent["id"]] = (
                            int(ys) if ys is not None else None,
                            int(ye) if ye is not None else None,
                        )
            except Exception:  # noqa: BLE001 — metadata is best-effort, never fatal
                pass

    def years_for(self, local_id: str) -> tuple[int | None, int | None]:
        if local_id in self._years:
            return self._years[local_id]
        return self._years.get(f"{self.namespace}-{local_id}", (None, None))

    @property
    def provenance(self) -> Provenance:
        m = self.manifest
        return Provenance(
            source=m.get("source", "historical-substrate"),
            license=m.get("license"),
            attribution=m.get("attribution"),
            commercial_ok=m.get("commercial_ok"),
            namespace=self.namespace,
        )

    def resolve_local(self, local_id: str) -> tuple[BaseGeometry, "HistoricalEntry"]:
        """Resolve an id within this library, tolerating the redundant
        `<ns>-<id>` filename form so `awmc/roman-empire-ce-117-extent` works as
        well as `awmc/awmc-roman-empire-ce-117-extent`."""
        try:
            return self.substrate.resolve_id(local_id)
        except KeyError:
            prefixed = f"{self.namespace}-{local_id}"
            if prefixed != local_id:
                return self.substrate.resolve_id(prefixed)
            raise


class HistoricalRegistry:
    """Discovers and resolves namespaced historical-geometry libraries."""

    def __init__(self, libraries: list[HistoricalLibrary]):
        self._libraries = {lib.namespace: lib for lib in libraries}
        # Deterministic flat-search order: alphabetical by namespace.
        self._flat_order = sorted(self._libraries)

    @property
    def libraries(self) -> dict[str, HistoricalLibrary]:
        return dict(self._libraries)

    @staticmethod
    def _discover_libraries(root: Path) -> list[HistoricalLibrary]:
        """Libraries under one root: a flat geometries/ dir → namespace `core`,
        plus every sub-directory carrying a manifest.yaml."""
        libraries: list[HistoricalLibrary] = []
        if (root / "geometries").is_dir():
            libraries.append(HistoricalLibrary("core", HistoricalSubstrate(root), {}))
        if root.is_dir():
            for child in sorted(root.iterdir()):
                manifest_path = child / "manifest.yaml"
                if child.is_dir() and manifest_path.is_file():
                    import yaml
                    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8")) or {}
                    ns = manifest.get("namespace", child.name)
                    libraries.append(
                        HistoricalLibrary(ns, HistoricalSubstrate(child), manifest)
                    )
        return libraries

    @classmethod
    def from_root(cls, root: Path) -> "HistoricalRegistry":
        """Discover every library under a single root (bundled core)."""
        return cls(cls._discover_libraries(root))

    @classmethod
    def from_roots(cls, roots: list[Path]) -> "HistoricalRegistry":
        """Aggregate libraries across roots (bundled first, then installed packs).

        On a namespace collision the earlier (bundled) library wins and a warning
        is logged — a third-party pack must never silently shadow bundled data.
        """
        merged: dict[str, HistoricalLibrary] = {}
        for root in roots:
            for lib in cls._discover_libraries(root):
                if lib.namespace in merged:
                    logger.warning(
                        "Historical library namespace %r at %s collides with an "
                        "earlier library — keeping the first, ignoring %s.",
                        lib.namespace, lib.substrate._dir, root,
                    )
                    continue
                merged[lib.namespace] = lib
        return cls(list(merged.values()))

    @classmethod
    def from_substrate(
        cls, substrate: "HistoricalSubstrate", namespace: str = "core"
    ) -> "HistoricalRegistry":
        """Wrap a single bare substrate (no manifest) — backward-compat for
        callers/tests that inject one HistoricalSubstrate directly."""
        return cls([HistoricalLibrary(namespace, substrate, {})])

    def resolve(self, ref: str) -> HistoricalResolution:
        """Resolve `<ns>/<id>` (namespaced) or a bare `<id>` (flat search).

        Raises KeyError (translated to EntityNotFoundError by the caller) when
        nothing matches.
        """
        if "/" in ref:
            ns, local_id = ref.split("/", 1)
            lib = self._libraries.get(ns)
            if lib is None:
                avail = ", ".join(self._flat_order) or "(none)"
                raise KeyError(
                    f"Historical library {ns!r} not found (ref {ref!r}). "
                    f"Available libraries: {avail}."
                )
            geom, entry = lib.resolve_local(local_id)
            ys, ye = lib.years_for(local_id)
            return HistoricalResolution(geom, entry, lib.provenance, ys, ye)

        # Flat: search libraries in deterministic order; first hit wins.
        last_err: KeyError | None = None
        for ns in self._flat_order:
            lib = self._libraries[ns]
            try:
                geom, entry = lib.resolve_local(ref)
                ys, ye = lib.years_for(ref)
                return HistoricalResolution(geom, entry, lib.provenance, ys, ye)
            except KeyError as e:  # noqa: PERF203 — small, bounded library count
                last_err = e
        if last_err is not None:
            raise last_err
        raise KeyError(
            f"Historical entity {ref!r} not found — no libraries loaded. "
            "Populate registry/substrates/historical/<namespace>/geometries/ "
            "or use geometry_source.path/url in the DSL."
        )


_REGISTRY: HistoricalRegistry | None = None


def _installed_library_roots() -> list[Path]:
    """Roots holding user-installed third-party libraries (phase 6).

    Discovered from `$GESTA_LIBRARIES_DIR` (os.pathsep-separated) and, if it
    exists, the default `~/.gesta/libraries`. Bundled data always takes priority
    over these on a namespace collision (see HistoricalRegistry.from_roots).
    """
    import os

    roots: list[Path] = []
    env = os.environ.get("GESTA_LIBRARIES_DIR")
    if env:
        roots.extend(Path(p).expanduser() for p in env.split(os.pathsep) if p)
    default = Path.home() / ".gesta" / "libraries"
    if default.is_dir():
        roots.append(default)
    return roots


def get_historical_registry(root: Path | None = None) -> HistoricalRegistry:
    """Return the historical registry (lazy singleton): bundled core + any
    user-installed third-party libraries."""
    global _REGISTRY
    if root is not None:
        return HistoricalRegistry.from_root(root)
    if _REGISTRY is None:
        _REGISTRY = HistoricalRegistry.from_roots(
            [_default_substrate_dir(), *_installed_library_roots()]
        )
    return _REGISTRY


def _union_feature_collection(fc: dict[str, Any]) -> dict[str, Any] | None:
    """Union all polygon geometries in a FeatureCollection into one geometry dict."""
    from shapely.ops import unary_union
    geoms = []
    for feat in fc.get("features", []):
        geom_data = feat.get("geometry") if isinstance(feat, dict) else None
        if geom_data:
            try:
                geoms.append(shapely_shape(geom_data))
            except Exception:  # noqa: BLE001
                continue
    if not geoms:
        return None
    import shapely.geometry
    return shapely.geometry.mapping(unary_union(geoms))

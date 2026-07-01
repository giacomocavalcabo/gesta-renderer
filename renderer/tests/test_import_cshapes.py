"""Test suite for scripts/import_cshapes.py (CShapes 2.0 → historical substrate).

Network-free: a synthetic GeoDataFrame stands in for the real CShapes shapefile,
so the date-filtering, slugging, GeoJSON-building and index-merge logic are all
exercised without downloading the (large) dataset. A final test round-trips an
extracted polygon through HistoricalSubstrate to prove the output is resolvable
as entity:historical:<id>.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
from pathlib import Path

os.environ.setdefault("MPLBACKEND", "Agg")

import pytest

geopandas = pytest.importorskip("geopandas")
from shapely.geometry import Polygon

# Import the script module by path (scripts/ is not an installed package).
_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "import_cshapes.py"
_spec = importlib.util.spec_from_file_location("import_cshapes", _SCRIPT)
ic = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ic)


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def test_slugify():
    assert ic.slugify("France") == "france"
    assert ic.slugify("Côte d'Ivoire") == "cote-d-ivoire"
    assert ic.slugify("German Federal Republic") == "german-federal-republic"
    assert ic.slugify("  ") == "unknown"


def test_coerce_date_variants():
    assert ic._coerce_date("1914-08-01") == dt.date(1914, 8, 1)
    assert ic._coerce_date("1886") == dt.date(1886, 1, 1)
    assert ic._coerce_date(dt.date(1920, 1, 1)) == dt.date(1920, 1, 1)
    assert ic._coerce_date(None) is None
    assert ic._coerce_date("NaT") is None


def test_valid_on_interval():
    when = dt.date(1914, 1, 1)
    assert ic.valid_on("1886-01-01", "1919-12-31", when)
    assert not ic.valid_on("1920-01-01", "1939-12-31", when)
    assert not ic.valid_on("1900-01-01", "1910-12-31", when)
    # open bounds
    assert ic.valid_on(None, None, when)
    assert ic.valid_on("1900-01-01", None, when)


def test_entity_id_and_records():
    assert ic.entity_id("France", 1914) == "cshapes-france-1914"
    geom = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}
    feat = ic.feature_record("France", 220, 1914, geom)
    assert feat["type"] == "Feature"
    assert feat["properties"]["label_en"] == "France (1914)"
    assert feat["properties"]["gwcode"] == 220
    assert feat["properties"]["license"] == "CC BY 4.0"
    entry = ic.index_entry("France", 220, 1914)
    assert entry["id"] == "cshapes-france-1914"
    assert entry["year_start"] == entry["year_end"] == 1914


def test_detect_columns():
    cols = ic.detect_columns(["gwcode", "country_name", "gwsdate", "gwedate", "geometry"])
    assert cols == {"name": "country_name", "gwcode": "gwcode",
                    "start": "gwsdate", "end": "gwedate"}
    # alternative casing/naming still detected
    cols2 = ic.detect_columns(["CNTRY_NAME", "GWCODE", "startdate", "enddate"])
    assert cols2["name"] == "CNTRY_NAME"
    assert cols2["start"] == "startdate"


def test_merge_index_dedupes_by_id():
    existing = [{"id": "cshapes-france-1914", "label_en": "old"}]
    new = [
        {"id": "cshapes-france-1914", "label_en": "new"},
        {"id": "cshapes-germany-1914", "label_en": "de"},
    ]
    merged = ic.merge_index(existing, new)
    ids = [e["id"] for e in merged]
    assert ids == ["cshapes-france-1914", "cshapes-germany-1914"]  # sorted, deduped
    assert merged[0]["label_en"] == "new"  # new wins


# ---------------------------------------------------------------------------
# Synthetic GeoDataFrame → extract_snapshot
# ---------------------------------------------------------------------------


@pytest.fixture()
def cshapes_like_gdf():
    """Three states with overlapping validity windows around 1914."""
    rows = [
        # name, gwcode, start, end, polygon
        ("France", 220, "1886-01-01", "2019-12-31", Polygon([(0, 40), (5, 40), (5, 45), (0, 45)])),
        ("Austria-Hungary", 300, "1886-01-01", "1918-11-11", Polygon([(10, 45), (20, 45), (20, 50), (10, 50)])),
        ("Czechoslovakia", 315, "1918-11-12", "1992-12-31", Polygon([(12, 48), (19, 48), (19, 51), (12, 51)])),
    ]
    return geopandas.GeoDataFrame(
        {
            "country_name": [r[0] for r in rows],
            "gwcode": [r[1] for r in rows],
            "gwsdate": [r[2] for r in rows],
            "gwedate": [r[3] for r in rows],
            "geometry": [r[4] for r in rows],
        },
        crs="EPSG:4326",
    )


def test_extract_snapshot_filters_by_date(cshapes_like_gdf):
    cols = ic.detect_columns(cshapes_like_gdf.columns)
    when = dt.date(1914, 1, 1)
    records = ic.extract_snapshot(cshapes_like_gdf, 1914, cols, when)
    ids = sorted(eid for eid, _f, _e in records)
    # France + Austria-Hungary existed in 1914; Czechoslovakia did not yet.
    assert ids == ["cshapes-austria-hungary-1914", "cshapes-france-1914"]


def test_extract_snapshot_post_war(cshapes_like_gdf):
    cols = ic.detect_columns(cshapes_like_gdf.columns)
    records = ic.extract_snapshot(cshapes_like_gdf, 1925, cols, dt.date(1925, 1, 1))
    ids = sorted(eid for eid, _f, _e in records)
    # Austria-Hungary gone; Czechoslovakia now present.
    assert ids == ["cshapes-czechoslovakia-1925", "cshapes-france-1925"]


def test_extract_snapshot_country_filter(cshapes_like_gdf):
    cols = ic.detect_columns(cshapes_like_gdf.columns)
    records = ic.extract_snapshot(
        cshapes_like_gdf, 1914, cols, dt.date(1914, 1, 1), countries={"france"}
    )
    assert [eid for eid, _f, _e in records] == ["cshapes-france-1914"]


# ---------------------------------------------------------------------------
# End-to-end: extracted GeoJSON resolves via HistoricalSubstrate
# ---------------------------------------------------------------------------


def test_extracted_geojson_resolves_in_substrate(cshapes_like_gdf, tmp_path):
    from gesta_renderer.substrate_historical import HistoricalSubstrate

    cols = ic.detect_columns(cshapes_like_gdf.columns)
    records = ic.extract_snapshot(cshapes_like_gdf, 1914, cols, dt.date(1914, 1, 1))

    geoms_dir = tmp_path / "geometries"
    geoms_dir.mkdir()
    for eid, feature, _entry in records:
        (geoms_dir / f"{eid}.geojson").write_text(json.dumps(feature), encoding="utf-8")

    substrate = HistoricalSubstrate(tmp_path)
    geom, entry = substrate.resolve_id("cshapes-france-1914")
    assert geom.area > 0
    assert entry.label_en == "France (1914)"
    assert entry.source.startswith("CShapes")

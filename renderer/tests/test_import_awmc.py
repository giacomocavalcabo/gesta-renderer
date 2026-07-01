"""Test suite for scripts/import_awmc.py (AWMC political_shading → substrate).

Network-free: synthetic GeoJSON files mirroring the AWMC/geodata layout stand in
for a real clone. Exercises slugging, geometry union, timeperiod extraction, dataset
discovery, index merge, and a round-trip through HistoricalSubstrate.
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path

os.environ.setdefault("MPLBACKEND", "Agg")

import pytest

pytest.importorskip("shapely")

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "import_awmc.py"
_spec = importlib.util.spec_from_file_location("import_awmc", _SCRIPT)
ia = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ia)


_SQUARE = {
    "type": "Polygon",
    "coordinates": [[[10.0, 40.0], [20.0, 40.0], [20.0, 50.0], [10.0, 50.0], [10.0, 40.0]]],
}


def _fc(*polys, timeperiod=None):
    feats = []
    for p in polys:
        props = {"timeperiod": timeperiod} if timeperiod else {}
        feats.append({"type": "Feature", "geometry": p, "properties": props})
    return {"type": "FeatureCollection", "features": feats}


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def test_slugify_and_id():
    assert ia.slugify("roman_empire_ce_117_extent") == "roman-empire-ce-117-extent"
    assert ia.awmc_entity_id("herod") == "awmc-herod"


def test_extract_timeperiod():
    fc = _fc(_SQUARE, timeperiod="http://perio.do/p0trgmw8tr4")
    assert ia.extract_timeperiod(fc) == "http://perio.do/p0trgmw8tr4"
    assert ia.extract_timeperiod(_fc(_SQUARE)) is None


def test_geojson_to_feature_unions_and_tags():
    second = {
        "type": "Polygon",
        "coordinates": [[[25.0, 40.0], [30.0, 40.0], [30.0, 45.0], [25.0, 45.0], [25.0, 40.0]]],
    }
    fc = _fc(_SQUARE, second, timeperiod="ancient-uri")
    feat = ia.geojson_to_feature("roman_empire_ce_117_extent", fc)
    assert feat["type"] == "Feature"
    assert feat["properties"]["license"] == "ODbL"
    assert feat["properties"]["label_en"] == "roman empire ce 117 extent"
    assert feat["properties"]["timeperiod"] == "ancient-uri"
    # union covers both squares
    from shapely.geometry import shape, Point
    geom = shape(feat["geometry"])
    assert geom.contains(Point(15.0, 45.0))
    assert geom.contains(Point(27.0, 42.0))


def test_geojson_to_feature_rejects_non_areal():
    line = {"type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [[0, 0], [1, 1]]},
            "properties": {}}
    fc = {"type": "FeatureCollection", "features": [line]}
    with pytest.raises(ValueError, match="no Polygon"):
        ia.geojson_to_feature("roads", fc)


def test_index_entry():
    e = ia.index_entry("herod", "herodian-period")
    assert e["id"] == "awmc-herod"
    assert e["license"] == "ODbL"
    assert e["period"] == "herodian-period"


def test_merge_index_dedupes():
    merged = ia.merge_index(
        [{"id": "awmc-herod", "label_en": "old"}],
        [{"id": "awmc-herod", "label_en": "new"}, {"id": "awmc-persian-extent"}],
    )
    assert [e["id"] for e in merged] == ["awmc-herod", "awmc-persian-extent"]
    assert merged[0]["label_en"] == "new"


# ---------------------------------------------------------------------------
# Discovery on a synthetic AWMC/geodata tree
# ---------------------------------------------------------------------------


@pytest.fixture()
def awmc_tree(tmp_path):
    ps = tmp_path / "Cultural-Data" / "political_shading"
    for name in ("herod", "roman_empire_ce_117_extent"):
        d = ps / name
        d.mkdir(parents=True)
        (d / f"{name}.geojson").write_text(json.dumps(_fc(_SQUARE)), encoding="utf-8")
    return tmp_path


def test_discover_datasets(awmc_tree):
    found = ia.discover_datasets(awmc_tree)
    names = sorted(n for n, _p in found)
    assert names == ["herod", "roman_empire_ce_117_extent"]


def test_discover_accepts_political_shading_dir_directly(awmc_tree):
    ps = awmc_tree / "Cultural-Data" / "political_shading"
    found = ia.discover_datasets(ps)
    assert len(found) == 2


# ---------------------------------------------------------------------------
# End-to-end: imported GeoJSON resolves via HistoricalSubstrate
# ---------------------------------------------------------------------------


def test_imported_geojson_resolves_in_substrate(awmc_tree, tmp_path):
    from gesta_renderer.substrate_historical import HistoricalSubstrate

    found = ia.discover_datasets(awmc_tree)
    geoms_dir = tmp_path / "out" / "geometries"
    geoms_dir.mkdir(parents=True)
    for name, path in found:
        geojson = json.loads(path.read_text())
        feature = ia.geojson_to_feature(name, geojson)
        (geoms_dir / f"{ia.awmc_entity_id(name)}.geojson").write_text(
            json.dumps(feature), encoding="utf-8"
        )

    substrate = HistoricalSubstrate(tmp_path / "out")
    geom, entry = substrate.resolve_id("awmc-herod")
    assert geom.area > 0
    assert entry.source.startswith("AWMC")
    assert entry.license == "ODbL"

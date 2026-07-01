"""Tests for data-driven territorial-control resolution (engine `control`)."""
from __future__ import annotations

import json
import os

os.environ.setdefault("MPLBACKEND", "Agg")

import geopandas as gpd
import pytest
from shapely.geometry import box
from shapely.ops import unary_union

from gesta_renderer.control import AdminLoader, AdminResolutionError, resolve_control


def _grid_country():
    """Un 'paese' 2x2 diviso in 4 unità admin (NW, NE, SW, SE)."""
    country = box(0, 0, 2, 2)
    cells = [box(0, 1, 1, 2), box(1, 1, 2, 2), box(0, 0, 1, 1), box(1, 0, 2, 1)]
    gdf = gpd.GeoDataFrame({"shapeName": ["NW", "NE", "SW", "SE"]}, geometry=cells)
    return country, gdf


def test_explicit_units():
    country, gdf = _grid_country()
    res = resolve_control(country, gdf, [
        {"id": "red", "units": ["NW", "SW"]},
        {"id": "blue", "units": ["NE", "SE"]},
    ])
    assert set(res) == {"red", "blue"}
    assert res["red"].area == pytest.approx(2.0)   # metà ovest
    assert res["blue"].area == pytest.approx(2.0)  # metà est


def test_nearest_anchor_assignment():
    country, gdf = _grid_country()
    res = resolve_control(country, gdf, [
        {"id": "red", "anchors": [[0.5, 1.0]]},   # ovest
        {"id": "blue", "anchors": [[1.5, 1.0]]},  # est
    ])
    assert res["red"].area == pytest.approx(2.0)
    assert res["blue"].area == pytest.approx(2.0)


def test_uncontrolled_excluded():
    country, gdf = _grid_country()
    res = resolve_control(country, gdf, [
        {"id": "red", "units": ["NW"]},
        {"id": "uncontrolled", "units": ["NE", "SW", "SE"]},
    ])
    assert set(res) == {"red"}              # uncontrolled non ritornata (resta sfondo)
    assert res["red"].area == pytest.approx(1.0)


def test_adjacency_snap_fills_to_border():
    """Paese più esteso delle unità admin → la striscia va riempita per adiacenza."""
    _, gdf = _grid_country()
    big = box(-0.1, -0.1, 2.1, 2.1)
    res = resolve_control(big, gdf, [
        {"id": "red", "units": ["NW", "SW"]},
        {"id": "blue", "units": ["NE", "SE"]},
    ])
    u = unary_union(list(res.values())).buffer(0)
    assert u.area == pytest.approx(big.area, rel=1e-6)   # copre fino al confine
    # ogni fazione resta dentro il confine
    assert big.buffer(1e-9).contains(res["red"])
    assert big.buffer(1e-9).contains(res["blue"])


def test_admin_loader_cache_offline(tmp_path):
    (tmp_path / "SYR").mkdir()
    (tmp_path / "SYR" / "ADM1.geojson").write_text(json.dumps({
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "properties": {"shapeName": "X"},
                      "geometry": {"type": "Polygon",
                                   "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]]}}],
    }), encoding="utf-8")
    gdf = AdminLoader(tmp_path, allow_network=False).load("SYR", 1)
    assert len(gdf) == 1 and gdf.iloc[0]["shapeName"] == "X"


def test_admin_loader_no_network_raises(tmp_path):
    with pytest.raises(AdminResolutionError):
        AdminLoader(tmp_path, allow_network=False).load("SYR", 1)


# --- #1: anchors per nome-città (entity_ref) ---

class _FakeResolved:
    def __init__(self, geom):
        self.geometry = geom


class _BoxResolver:
    def resolve(self, ref):
        return _FakeResolved(box(10, 20, 12, 22))  # rep point ~ (11, 21)


class _DeadResolver:
    def resolve(self, ref):
        raise ValueError("not found")


def test_normalize_anchors_resolves_entity_refs():
    from gesta_renderer.control import _normalize_anchors
    warns: list[str] = []
    out = _normalize_anchors(
        [{"id": "a", "anchors": ["entity:osm:x", [5.0, 6.0]]}], _BoxResolver(), warns)
    coords = out[0]["anchors"]
    assert coords[1] == [5.0, 6.0]                       # literal passa
    assert coords[0][0] == pytest.approx(11.0, abs=0.01)  # entity → rep point
    assert coords[0][1] == pytest.approx(21.0, abs=0.01)
    assert warns == []


def test_normalize_anchors_unresolved_warns():
    from gesta_renderer.control import _normalize_anchors
    warns: list[str] = []
    out = _normalize_anchors([{"id": "a", "anchors": ["entity:osm:nope"]}], _DeadResolver(), warns)
    assert out[0]["anchors"] == []
    assert warns and "non risolto" in warns[0]


# --- #3: tabella di controllo autoritativa (connettore) ---

def test_load_control_table_path_and_string(tmp_path):
    from gesta_renderer.control import _load_control_table
    p = tmp_path / "t.json"
    p.write_text(json.dumps({"Idlib": "opp", "Raqqa": "isis"}), encoding="utf-8")
    assert _load_control_table({"path": str(p)}, None) == {"Idlib": "opp", "Raqqa": "isis"}
    assert _load_control_table(str(p), None)["Raqqa"] == "isis"          # forma stringa
    assert _load_control_table("t.json", str(tmp_path))["Idlib"] == "opp"  # path relativo + base_dir

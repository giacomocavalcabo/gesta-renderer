"""C1 — Natural Earth as a geometry provider for disputed territories.

NE disputed_areas is wired into the geometry cascade keyed by WIKIDATAID. It is a
PROVIDER, not a semantic engine: `modes`/`sovereign_colors` stay Gesta-native. The
hook is additive and dormant — only `geometry_ref.natural_earth` entries use it.
"""

from __future__ import annotations

import json
import os

os.environ.setdefault("MPLBACKEND", "Agg")

import pytest

from gesta_renderer.registry import Registry

_REAL_ROOT = Registry().root  # the repo's registry/
_NE_DIR = _REAL_ROOT / "substrates" / "natural-earth"

pytestmark = pytest.mark.skipif(
    not (_NE_DIR / "disputed_10m" / "ne_10m_admin_0_disputed_areas.shp").is_file(),
    reason="NE disputed shapefiles not present",
)


def _temp_registry(tmp_path, territories: list[dict]) -> Registry:
    """A Registry rooted at tmp_path, with NE symlinked from the real registry."""
    sub = tmp_path / "substrates"
    (sub / "disputed-territories").mkdir(parents=True)
    (sub / "natural-earth").symlink_to(_NE_DIR, target_is_directory=True)
    (sub / "disputed-territories" / "v1.json").write_text(
        json.dumps({"version": "test", "territories": territories}), encoding="utf-8"
    )
    return Registry(root=tmp_path)


def test_natural_earth_ref_resolves_geometry(tmp_path):
    reg = _temp_registry(tmp_path, [{
        "id": "crimea",
        "names": {"en": ["Crimea"]},
        "geometry_ref": {"natural_earth": {"wikidataid": "Q7835", "detail": "10m"}},
    }])
    data = reg.load_substrate_disputed_territories(detail_level="regional")
    t = data["territories"][0]
    assert t["geometry"] is not None
    assert t["geometry"]["type"] in ("Polygon", "MultiPolygon")
    assert t["_geometry_detail_level"] == "natural_earth"
    assert t["_geometry_provenance"]["source"] == "natural-earth-10m"
    assert t["_geometry_provenance"]["wikidataid"] == "Q7835"


def test_sovereign_filter_selects_pov_polygon(tmp_path):
    """LoC≠claim escape hatch: a sovereign filter narrows multi-feature WIKIDATAIDs."""
    reg = _temp_registry(tmp_path, [{
        "id": "kashmir",
        "names": {"en": ["Kashmir"]},
        "geometry_ref": {"natural_earth": {"wikidataid": "Q43100", "sovereign": "India", "detail": "10m"}},
    }])
    data = reg.load_substrate_disputed_territories(detail_level="regional")
    prov = data["territories"][0]["_geometry_provenance"]
    assert prov["filters"] == {"sovereign": "India"}


def test_missing_match_falls_back_to_curated_geojson(tmp_path):
    """A bad WIKIDATAID must not crash: cascade falls through to the GeoJSON ref."""
    reg = _temp_registry(tmp_path, [{
        "id": "ghost",
        "names": {"en": ["Ghost"]},
        "geometry_ref": {
            "natural_earth": {"wikidataid": "Q_DOES_NOT_EXIST"},
            "regional": "geometries/does-not-exist.geojson",
        },
    }])
    data = reg.load_substrate_disputed_territories(detail_level="regional")
    # No NE match and no curated file → geometry simply absent, no exception raised.
    assert "geometry" not in data["territories"][0] or data["territories"][0].get("geometry") is None


def test_entries_without_ne_ref_are_untouched(tmp_path):
    """Dormancy: an entry with only a curated ref never touches the NE path."""
    reg = _temp_registry(tmp_path, [{
        "id": "no-ne",
        "names": {"en": ["X"]},
        "geometry_ref": {"regional": "geometries/none.geojson"},
    }])
    data = reg.load_substrate_disputed_territories(detail_level="regional")
    t = data["territories"][0]
    assert t.get("_geometry_detail_level") != "natural_earth"

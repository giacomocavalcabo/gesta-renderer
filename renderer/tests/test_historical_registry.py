"""Pluggable historical-geometry architecture (V3) — phases 1-5.

Covers the registry/namespacing, provenance enforcement, temporal-approximation
note, BYO session geometry, and the historical-basemap resolution match.
See docs/historical-geometry-architecture.md.
"""
from __future__ import annotations

import os

os.environ.setdefault("MPLBACKEND", "Agg")

import tempfile
from pathlib import Path

import yaml

from gesta_renderer import substrate_loader
from gesta_renderer.entity_resolver import EntityResolver
from gesta_renderer.pipeline import render_map


def _doc(*, layer: dict, year: str = "1914-01-01", bbox=None) -> dict:
    bbox = bbox or [18, 12, 50, 45]
    return {
        "gesta_version": "1.0", "format_type": "map", "id": "hist-reg-test",
        "class": "gesta-core/continental-narrative@1.0",
        "metadata": {
            "title": "T", "authors": ["t"], "language": "it",
            "publication_date": "2026-06-17",
            "temporal_reference": {"type": "instant", "value": year},
        },
        "map_region": {
            "basemap": {
                "extent": {"bbox": bbox},
                "projection": {"type": "robinson",
                               "centered_on": [(bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2]},
            },
            "layers": [layer],
        },
    }


def _zone(ref: str) -> dict:
    return {"id": "zone1", "type": "zone", "subtype": "influence-sphere",
            "label": "X", "members": [{"entity_ref": ref}]}


def _render(doc, **kw):
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "m.gesta.yaml"
        p.write_text(yaml.safe_dump(doc), encoding="utf-8")
        return render_map(p, **kw)


# --- Phase 1: namespacing + backward-compat ---------------------------------

def test_namespaced_and_flat_resolve_to_same_geometry():
    r = EntityResolver()
    ns = r.resolve("entity:historical:awmc/roman-empire-ce-117-extent")
    flat = r.resolve("entity:historical:awmc-roman-empire-ce-117-extent")
    assert ns.geometry.equals(flat.geometry)
    assert "awmc" in r.historical_registry.libraries
    assert "cshapes" in r.historical_registry.libraries


def test_namespaced_deprefixed_id_resolves():
    """awmc/<id> works without repeating the `awmc-` filename prefix."""
    r = EntityResolver()
    assert not r.resolve("entity:historical:cshapes/turkey-ottoman-empire-1914").geometry.is_empty


# --- Phase 2: provenance enforcement ----------------------------------------

def test_provenance_license_and_commercial_flag():
    r = EntityResolver()
    awmc = r.resolve("entity:historical:awmc/roman-empire-ce-117-extent")
    cs = r.resolve("entity:historical:cshapes/turkey-ottoman-empire-1914")
    assert awmc.license == "ODbL-1.0" and awmc.commercial_ok is True
    assert cs.license == "CC-BY-NC-SA-4.0" and cs.commercial_ok is False


def test_auto_attribution_collected():
    res = _render(_doc(layer=_zone("entity:historical:awmc/roman-empire-ce-117-extent"),
                       year="0117-01-01", bbox=[-12, 22, 50, 58]))
    assert any("AWMC" in a or "ODbL" in a for a in res.summary["attributions"])


def test_commercial_gate_warns_on_noncommercial_data():
    doc = _doc(layer=_zone("entity:historical:cshapes/turkey-ottoman-empire-1914"))
    warns_commercial = _render(doc, input_mode="ai", commercial=True).summary["warnings"]
    warns_default = _render(doc, input_mode="ai").summary["warnings"]
    assert any("LICENZA" in w for w in warns_commercial)
    assert not any("LICENZA" in w for w in warns_default)  # off by default


def test_commercial_gate_silent_for_commercial_ok_data():
    doc = _doc(layer=_zone("entity:historical:awmc/roman-empire-ce-117-extent"),
               year="0117-01-01", bbox=[-12, 22, 50, 58])
    warns = _render(doc, input_mode="ai", commercial=True).summary["warnings"]
    assert not any("LICENZA" in w for w in warns)


# --- Phase 3: temporal approximation note -----------------------------------

def test_temporal_note_on_epoch_mismatch():
    note = [w for w in _render(_doc(layer=_zone(
        "entity:historical:cshapes/turkey-ottoman-empire-1914"), year="1812-01-01"),
        input_mode="ai").summary["warnings"] if "EPOCA" in w]
    assert note, "expected a temporal-approximation note for 1914 geometry on an 1812 map"


def test_no_temporal_note_when_epoch_matches():
    note = [w for w in _render(_doc(layer=_zone(
        "entity:historical:cshapes/turkey-ottoman-empire-1914"), year="1914-01-01"),
        input_mode="ai").summary["warnings"] if "EPOCA" in w]
    assert not note


# --- Phase 4: BYO session geometry ------------------------------------------

_SESSION_GEOJSON = {"type": "Polygon",
                    "coordinates": [[[24, 37], [27, 37], [27, 40], [24, 40], [24, 37]]]}


def test_byo_session_renders_with_store():
    doc = _doc(layer={"id": "mine", "type": "zone", "subtype": "influence-sphere",
                      "label": "Mia", "geometry_source": {"session": "up"}},
               year="2024-01-01", bbox=[20, 34, 30, 42])
    res = _render(doc, input_mode="strict", session_store={"up": _SESSION_GEOJSON})
    assert res.summary["layers_rendered"] == 1


def test_byo_session_without_store_is_actionable_error():
    doc = _doc(layer={"id": "mine", "type": "zone", "subtype": "influence-sphere",
                      "label": "Mia", "geometry_source": {"session": "up"}},
               year="2024-01-01", bbox=[20, 34, 30, 42])
    warns = _render(doc, input_mode="ai").summary["warnings"]
    assert any("session_store" in w for w in warns)


# --- Phase 5: historical-basemap resolution match ---------------------------

def test_historical_map_bumps_basemap_resolution(monkeypatch):
    seen: list[str] = []
    import gesta_renderer.renderer as R
    real = substrate_loader.get_natural_earth

    def spy(resolution="110m"):
        seen.append(resolution)
        return real(resolution)

    monkeypatch.setattr(R, "get_natural_earth", spy)
    # Ottoman 1914, span ~32° → 50m basemap.
    _render(_doc(layer=_zone("entity:historical:cshapes/turkey-ottoman-empire-1914")),
            input_mode="ai")
    assert "50m" in seen, f"expected 50m basemap for historical map, got {seen}"


# --- Phase 6: installable third-party library packs -------------------------

def test_installed_third_party_library_resolves(tmp_path, monkeypatch):
    """A user library under $GESTA_LIBRARIES_DIR resolves as its own namespace,
    carries its own provenance, and is bundled-data-safe (no shadowing)."""
    import gesta_renderer.substrate_historical as SH
    from gesta_renderer.entity_resolver import EntityResolver

    lib = tmp_path / "mypack"
    (lib / "geometries").mkdir(parents=True)
    (lib / "geometries" / "duchy-1450.geojson").write_text(
        '{"type":"Polygon","coordinates":[[[10,45],[12,45],[12,47],[10,47],[10,45]]]}',
        encoding="utf-8")
    (lib / "manifest.yaml").write_text(yaml.safe_dump({
        "namespace": "mypack", "version": "1.0.0", "title": "My Pack",
        "license": "CC0-1.0", "attribution": "© Me — CC0", "commercial_ok": True}),
        encoding="utf-8")

    monkeypatch.setenv("GESTA_LIBRARIES_DIR", str(tmp_path))
    monkeypatch.setattr(SH, "_REGISTRY", None)  # force re-discovery
    r = EntityResolver()
    assert "mypack" in r.historical_registry.libraries
    assert "awmc" in r.historical_registry.libraries  # bundled still present
    e = r.resolve("entity:historical:mypack/duchy-1450")
    assert not e.geometry.is_empty
    assert e.license == "CC0-1.0" and e.commercial_ok is True
    SH._REGISTRY = None  # don't leak the registry into other tests


# --- Self-explanation surface (pre-launch gate) -----------------------------

def test_how_to_lists_features_and_live_libraries():
    from gesta_renderer.capabilities import how_to

    assert "historical" in how_to()["features"]
    h = how_to("historical")
    libs = {lib["namespace"]: lib for lib in h["installed_libraries"]}
    assert "awmc" in libs and "cshapes" in libs
    # Provenance/licensing must be discoverable from the surface itself.
    assert libs["cshapes"]["commercial_ok"] is False
    assert libs["awmc"]["commercial_ok"] is True
    # Examples use the clean de-prefixed namespaced form.
    assert all("/awmc-" not in r for r in libs["awmc"]["example_refs"])


def test_how_to_unknown_feature_is_actionable():
    from gesta_renderer.capabilities import how_to

    out = how_to("nonsense")
    assert "error" in out and "features" in out


def test_modern_map_keeps_coarse_basemap(monkeypatch):
    seen: list[str] = []
    import gesta_renderer.renderer as R
    real = substrate_loader.get_natural_earth

    def spy(resolution="110m"):
        seen.append(resolution)
        return real(resolution)

    monkeypatch.setattr(R, "get_natural_earth", spy)
    _render(_doc(layer=_zone("entity:ITA"), year="2024-01-01", bbox=[6, 36, 19, 47]),
            input_mode="ai")
    assert seen == ["110m"], f"modern map must stay 110m, got {seen}"

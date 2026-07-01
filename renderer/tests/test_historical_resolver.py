"""C2 foundation — historical place resolution via the WHG provider.

Builds the WHG sqlite from the curated Alexander-campaign LPF and checks that
ancient + modern + translated toponyms all resolve (Gaugamela, Arbela/Erbil, …).
The sqlite is gitignored (built per-deploy); the LPF source is the committed data.
"""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("MPLBACKEND", "Agg")

import pytest

from gesta_renderer.geocoding_providers import WHGLocalProvider, build_whg_sqlite

_LPF = Path(__file__).resolve().parents[2] / "registry" / "substrates" / "whg" / "alexander-campaign.lpf.json"

pytestmark = pytest.mark.skipif(not _LPF.is_file(), reason="Alexander-campaign LPF not present")


@pytest.fixture()
def provider(tmp_path):
    db = tmp_path / "whg.sqlite"
    n = build_whg_sqlite(_LPF, db)
    assert n >= 14
    return WHGLocalProvider(db)


def test_gaugamela_resolves(provider):
    r = provider.resolve("entity:whg:name:Gaugamela")
    assert r is not None and r.geometry is not None
    assert 36.0 < r.geometry.y < 36.7 and 43.0 < r.geometry.x < 43.6


def test_ancient_and_modern_names_hit_same_place(provider):
    """Arbela (ancient) and Erbil (modern) are the same place."""
    a = provider.resolve("entity:whg:name:Arbela")
    b = provider.resolve("entity:whg:name:Erbil")
    assert a and b
    assert abs(a.geometry.y - b.geometry.y) < 0.01 and abs(a.geometry.x - b.geometry.x) < 0.01


def test_translated_toponym_resolves(provider):
    # Italian "Persepoli" → Persepolis; modern Arabic "Sur" → Tyre
    assert provider.resolve("entity:whg:name:Persepoli")
    assert provider.resolve("entity:whg:name:Sur")


def test_unknown_place_returns_none(provider):
    assert provider.resolve("entity:whg:name:Nowhere-Antica") is None


def test_prose_to_rendered_map_end_to_end(tmp_path):
    """C2 full loop, offline: historical prose → draft → resolve via WHG → render.
    Builds the real registry whg.sqlite (gitignored) so the renderer's resolver finds it."""
    from gesta_renderer.loader import dump_yaml_roundtrip
    from gesta_renderer.pipeline import render_map
    from gesta_renderer.prose_extract import extract_to_draft

    build_whg_sqlite(_LPF, _LPF.parent / "whg.sqlite")  # the resolver's default location
    prose = "Da Pella verso Issus. Poi a Tiro. La battaglia presso Gaugamela. Infine Babilonia e Persepolis."
    draft = extract_to_draft(prose, historical=True, title="bozza", doc_id="e2e-draft")
    p = tmp_path / "draft.gesta.yaml"
    dump_yaml_roundtrip(draft, p)
    rm = render_map(p, input_mode="strict", scan=False)
    # the real ancient places resolve + render (a person-name false positive may skip)
    assert rm.summary["layers_rendered"] >= 5

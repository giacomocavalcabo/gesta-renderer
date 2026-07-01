"""#1 — the renderer reads the v0.6 enunciation axes: resolution + coherence."""

from __future__ import annotations

import os

os.environ.setdefault("MPLBACKEND", "Agg")

from gesta_renderer._enunciation import enunciation_warnings, resolve_enunciation_axes


def test_resolves_class_defaults():
    cls = {"enunciation_defaults": {"fact_thesis_ratio": "argumentative",
                                    "rhetorical_economy": "concentrated",
                                    "lexicon_stance": "position"}}
    eff = resolve_enunciation_axes(cls, {})
    assert eff["fact_thesis_ratio"] == "argumentative"
    assert eff["rhetorical_economy"] == "concentrated"
    assert eff["lexicon_stance"] == "position"


def test_document_override_wins():
    cls = {"enunciation_defaults": {"fact_thesis_ratio": "didactic", "lexicon_stance": "convention"}}
    doc = {"overrides": {"enunciation": {"fact_thesis_ratio": "thesis-driven"}}}
    eff = resolve_enunciation_axes(cls, doc)
    assert eff["fact_thesis_ratio"] == "thesis-driven"   # doc wins
    assert eff["lexicon_stance"] == "convention"          # class default kept


def test_missing_everything_is_none_not_crash():
    eff = resolve_enunciation_axes(None, {})
    assert eff["fact_thesis_ratio"] is None
    assert enunciation_warnings(eff) == []


def test_coherent_axes_no_warning():
    eff = {"fact_thesis_ratio": "thesis-driven", "voice": "critical"}
    assert enunciation_warnings(eff) == []


def test_strong_voice_mismatch_warns():
    # a didactic map should not carry a propagandistic voice
    eff = {"fact_thesis_ratio": "didactic", "voice": "propagandistic"}
    w = enunciation_warnings(eff)
    assert len(w) == 1 and "incoerente" in w[0]
    # thesis-driven map with a merely-descriptive voice is contradictory
    assert enunciation_warnings({"fact_thesis_ratio": "thesis-driven", "voice": "descriptive"})


def test_soft_mismatch_does_not_warn():
    # argumentative + editorial is fine; no false positive
    assert enunciation_warnings({"fact_thesis_ratio": "argumentative", "voice": "editorial"}) == []

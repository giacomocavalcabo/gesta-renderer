"""C2 — prose → editable DSL draft.

The extractor produces a VALID DSL draft (it renders) whose nodes carry their
confidence + source span; the user corrects it via typed ops. Tested offline
with the heuristic extractor and the LLM-wrapper (mock generate).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

os.environ.setdefault("MPLBACKEND", "Agg")

import jsonschema

from gesta_renderer.prose_extract import (
    chunk_text,
    extract_to_draft,
    fit_extent_to_coordinates,
    keyword_extractor,
    llm_extractor,
    llm_verifier,
    self_consistent_extractor,
    source_fingerprint,
)


def test_source_fingerprint_is_deterministic_content_hash():
    a, b = source_fingerprint("Crimea"), source_fingerprint("Crimea")
    assert a == b and a["hash"].startswith("sha256:") and a["char_count"] == 6
    assert source_fingerprint("Crimea") != source_fingerprint("Crimee")


def test_long_source_is_chunked_and_deduped():
    big = "Mosca attacca Kiev. " * 40   # capitalised subject → a real relation/line
    assert len(chunk_text(big, 300)) > 1          # chunked
    assert chunk_text("Crimea", 400) == ["Crimea"]  # short stays one
    layers = extract_to_draft(big, max_chars_per_chunk=200)["map_region"]["layers"]
    # the repeated relation collapses to a single line, not 40
    assert sum(1 for L in layers if L["type"] == "line") == 1


def test_source_hash_is_stamped_in_provenance():
    layers = extract_to_draft("Tartus.")["map_region"]["layers"]
    assert any("fonte sha256:" in L["source"]["note"] for L in layers)

_SCHEMA = json.load(open(Path(__file__).resolve().parents[2] / "format-spec" / "v1" / "map.schema.json"))
_V = jsonschema.Draft202012Validator(_SCHEMA)

PROSE = ("L'influenza russa nel Mar Nero si estende dalla Crimea verso la Siria. "
         "Una rotta di rifornimento collega Tartus a Sebastopoli. Tehran sostiene Damasco.")


def test_draft_is_valid_dsl():
    draft = extract_to_draft(PROSE)
    assert not list(_V.iter_errors(draft)), "la bozza deve essere DSL valido"
    assert draft["format_type"] == "map"


def test_markers_and_lines_extracted():
    layers = extract_to_draft(PROSE)["map_region"]["layers"]
    markers = [L for L in layers if L["type"] == "marker"]
    lines = [L for L in layers if L["type"] == "line"]
    labels = {L["label"] for L in markers}
    assert {"Crimea", "Tartus", "Sebastopoli"} <= labels
    assert any(
        l["geometry"]["anchor_start"].endswith("Tehran") and l["geometry"]["anchor_end"].endswith("Damasco")
        for l in lines
    )


def test_every_node_is_provenance_stamped_with_confidence():
    for L in extract_to_draft(PROSE)["map_region"]["layers"]:
        note = L["source"]["note"]
        assert "confidenza" in note and "estratto" in note


def test_article_apostrophe_false_positive_filtered():
    # "L'influenza" must NOT become a place marker
    labels = {L.get("label") for L in extract_to_draft(PROSE)["map_region"]["layers"]}
    assert "L'influenza" not in labels


def test_places_use_geo_refs_not_coordinates():
    """The extractor names places, it does not invent coordinates (constraint 2)."""
    for L in extract_to_draft(PROSE)["map_region"]["layers"]:
        ref = L.get("position", {}).get("entity_ref") or L.get("geometry", {}).get("anchor_start")
        assert ref.startswith("entity:geo:name:")


def test_historical_mode_uses_whg_refs():
    d = extract_to_draft("La battaglia si svolse presso Arbela.", historical=True)
    refs = [L["position"]["entity_ref"] for L in d["map_region"]["layers"] if L["type"] == "marker"]
    assert any(r.startswith("entity:whg:name:") for r in refs)


def test_historical_draft_validates_against_schema():
    """Regression: entity:whg:name: refs must validate (EntityRef is anyOf, not
    oneOf — whg:name overlaps whg:id and oneOf wrongly rejected it)."""
    d = extract_to_draft("Da Pella a Issus, poi Gaugamela.", historical=True)
    assert not list(_V.iter_errors(d))


def test_common_adverbs_not_extracted_as_places():
    layers = extract_to_draft("Poi la flotta partì. Infine arrivò a Tiro.")["map_region"]["layers"]
    labels = {L.get("label") for L in layers}
    assert "Poi" not in labels and "Infine" not in labels
    assert "Tiro" in labels


def test_llm_extractor_parses_json_response():
    # mock LLM returning fenced JSON nodes
    fake = ('```json\n[{"kind":"marker","place":"Kiev","confidence":0.8,"span":"x"},'
            '{"kind":"line","from":"Kiev","to":"Lviv","confidence":0.7,"span":"y"}]\n```')
    draft = extract_to_draft("ignored", extractor=llm_extractor(lambda _p: fake))
    assert not list(_V.iter_errors(draft))
    types = [L["type"] for L in draft["map_region"]["layers"]]
    assert types == ["marker", "line"]


def test_empty_prose_yields_empty_but_valid_draft():
    d = extract_to_draft("")
    assert not list(_V.iter_errors(d))
    assert d["map_region"]["layers"] == []


def test_fit_extent_frames_to_markers_with_padding():
    """After geocoding, the basemap must frame the points (not the whole world),
    else a tight cluster renders as illegible dots on a global map."""
    doc = {
        "map_region": {
            "basemap": {"extent": {"bbox": [-180, -60, 180, 85]}},
            "layers": [
                {"type": "marker", "position": {"coordinates": [37.6, 55.7]}},   # Mosca
                {"type": "marker", "position": {"coordinates": [36.3, 33.5]}},   # Damasco
                {"type": "line", "geometry": {
                    "anchor_start": {"coordinates": [33.5, 44.6]},               # Sebastopoli
                    "anchor_end": {"coordinates": [35.9, 34.9]}}},               # Tartus
            ],
        }
    }
    fit_extent_to_coordinates(doc, pad_frac=0.15, min_pad=1.5)
    minlon, minlat, maxlon, maxlat = doc["map_region"]["basemap"]["extent"]["bbox"]
    # frame encloses all points…
    assert minlon < 33.5 and maxlon > 37.6 and minlat < 33.5 and maxlat > 55.7
    # …but is regional, nowhere near the old world bbox
    assert minlon > 20 and maxlon < 45 and maxlat < 60


def test_self_consistency_drops_flaky_keeps_consistent():
    """Self-consistency vote: a node seen in only 1/3 runs is dropped; a node in 3/3
    stays, with its confidence scaled by the vote fraction."""
    calls = {"n": 0}

    def flaky(_prose):
        calls["n"] += 1
        nodes = [{"kind": "marker", "place": "Mosca", "confidence": 0.9, "span": "x"}]
        if calls["n"] == 1:  # a one-off false positive (e.g. a title word)
            nodes.append({"kind": "marker", "place": "BRIEFING", "confidence": 0.8, "span": "y"})
        return nodes

    nodes = self_consistent_extractor(flaky, runs=3, min_votes=2)("ignored")
    assert {n["place"] for n in nodes} == {"Mosca"}      # BRIEFING (1/3) dropped
    assert calls["n"] == 3
    assert next(n for n in nodes if n["place"] == "Mosca")["confidence"] == 0.9  # 3/3 votes


def test_self_consistency_runs_1_is_noop():
    base = lambda _p: [{"kind": "marker", "place": "Kiev", "confidence": 0.5, "span": "s"}]
    assert self_consistent_extractor(base, runs=1) is base


def test_llm_verifier_drops_non_places():
    nodes = [
        {"kind": "marker", "place": "Mosca", "confidence": 0.9, "span": "x"},
        {"kind": "marker", "place": "BRIEFING", "confidence": 0.8, "span": "y"},
    ]
    kept = llm_verifier(lambda _p: "[true, false]")(nodes, "Mosca sostiene…")
    assert [n["place"] for n in kept] == ["Mosca"]


def test_llm_verifier_keeps_all_on_length_mismatch():
    """Verification is best-effort: a malformed/mismatched verdict never empties a draft."""
    nodes = [{"kind": "marker", "place": "Mosca", "confidence": 0.9, "span": "x"}]
    assert llm_verifier(lambda _p: "[true, false, true]")(nodes, "x") == nodes
    assert llm_verifier(lambda _p: "garbage")(nodes, "x") == nodes


def test_min_confidence_and_verifier_in_extract_to_draft():
    def ext(_prose):
        return [
            {"kind": "marker", "place": "Mosca", "confidence": 0.9, "span": "x"},
            {"kind": "marker", "place": "Dubbio", "confidence": 0.2, "span": "y"},   # below gate
            {"kind": "marker", "place": "BRIEFING", "confidence": 0.9, "span": "z"}, # verifier rejects
        ]
    # gate drops "Dubbio" (0.2 < 0.5); verifier (sees 2 survivors) rejects "BRIEFING"
    d = extract_to_draft(
        "x", extractor=ext, min_confidence=0.5,
        verifier=llm_verifier(lambda _p: "[true, false]"),
    )
    assert {L["label"] for L in d["map_region"]["layers"]} == {"Mosca"}


def test_source_name_stamps_document_lineage():
    """A source name is recorded as document-level provenance (metadata.sources),
    schema-valid — the UI reads it for the 'da <fonte>' lineage chip."""
    d = extract_to_draft("Mosca sostiene Damasco.", source_name="briefing.pdf")
    assert d["metadata"]["sources"] == [{"name": "briefing.pdf", "type": "personal-research"}]
    assert not list(_V.iter_errors(d))
    # absent when no source name → no spurious lineage
    assert "sources" not in extract_to_draft("Mosca.")["metadata"]


def test_fit_extent_noop_without_coordinates():
    """A contemporary draft (only entity:geo:name refs, no coords) keeps its bbox —
    framing waits for the geocode snapshot."""
    doc = {"map_region": {"basemap": {"extent": {"bbox": [-180, -60, 180, 85]}},
                          "layers": [{"type": "marker", "position": {"entity_ref": "entity:geo:name:Mosca"}}]}}
    fit_extent_to_coordinates(doc)
    assert doc["map_region"]["basemap"]["extent"]["bbox"] == [-180, -60, 180, 85]

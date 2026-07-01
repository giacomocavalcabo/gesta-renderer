"""Enunciation-axis resolution + coherence checks (taxonomy v0.6, round 3).

The class carries `enunciation_defaults` (fact_thesis_ratio / rhetorical_economy /
lexicon_stance); a document may override them in `overrides.enunciation`. This
module resolves the *effective* axes (document wins per-field) and emits
non-blocking coherence warnings — the first place the renderer actually *reads*
the axes rather than just letting the schema declare them.

The visual expression of the axes (axis → density / hand-drawn) lives in the
theme system (docs/themes.md §4) and is a separate, deliberate step.
"""

from __future__ import annotations

from typing import Any

# Axis fields that resolve class default → document override.
_AXIS_FIELDS = ("fact_thesis_ratio", "rhetorical_economy", "lexicon_stance")

# Expected voice for each fact/thesis register (VoiceEnum in the schema). Used
# only to flag strong contradictions — not to enforce a 1:1 mapping.
_STRONG_VOICE_MISMATCH = {
    # didactic maps don't editorialise / argue / proselytise
    "didactic": {"critical", "editorial", "propagandistic"},
    # a thesis-driven map is not a neutral description
    "thesis-driven": {"descriptive"},
}


def resolve_enunciation_axes(
    class_doc: dict[str, Any] | None, map_doc: dict[str, Any]
) -> dict[str, Any]:
    """Return the effective enunciation axes: class defaults merged with the
    document's `overrides.enunciation` (document wins per-field).

    Always returns the three axis keys (value or None) plus `voice` when present.
    """
    defaults = (class_doc or {}).get("enunciation_defaults") or {}
    over = ((map_doc.get("overrides") or {}).get("enunciation")) or {}

    effective: dict[str, Any] = {}
    for f in _AXIS_FIELDS:
        effective[f] = over.get(f, defaults.get(f))
    voice = over.get("voice", defaults.get("voice"))
    if voice is not None:
        effective["voice"] = voice
    return effective


def enunciation_warnings(effective: dict[str, Any]) -> list[str]:
    """Non-blocking coherence warnings for the resolved axes.

    Currently checks voice ↔ fact_thesis_ratio (a strong contradiction is worth
    surfacing; a soft mismatch is not). Returns an empty list when coherent.
    """
    warnings: list[str] = []
    ratio = effective.get("fact_thesis_ratio")
    voice = effective.get("voice")
    if ratio and voice and voice in _STRONG_VOICE_MISMATCH.get(ratio, set()):
        warnings.append(
            f"enunciation: fact_thesis_ratio='{ratio}' incoerente con voice='{voice}' "
            f"— una mappa '{ratio}' non porta tipicamente una voce '{voice}'. "
            f"Allinea gli assi o la voce (warning, non errore)."
        )
    return warnings

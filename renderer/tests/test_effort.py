"""Unit tests for studio/backend/effort.py — effort tier mapping + gating."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# Studio backend è fuori dal package renderer → aggiungi al path
sys.path.insert(0, str(Path(__file__).parents[2] / "studio"))

from backend.effort import (  # noqa: E402
    DEFAULT_EFFORT,
    EffortNotAvailable,
    ensure_enabled,
    list_efforts,
    resolve_effort,
)


def test_default_is_standard_and_enabled():
    tier = resolve_effort(None)
    assert tier.id == DEFAULT_EFFORT == "standard"
    assert tier.enabled is True
    # standard uses the server default chain (no override)
    assert tier.models == ()
    ensure_enabled(tier)  # must not raise


def test_unknown_or_blank_effort_falls_back_to_standard():
    for val in ["", "   ", "bogus", None]:
        assert resolve_effort(val).id == "standard"


def test_effort_is_case_insensitive():
    assert resolve_effort("STANDARD").id == "standard"
    assert resolve_effort("  High ").id == "high"


def test_high_and_premium_are_gated():
    for eid in ("high", "premium"):
        tier = resolve_effort(eid)
        assert tier.id == eid
        assert tier.enabled is False
        with pytest.raises(EffortNotAvailable):
            ensure_enabled(tier)


def test_list_efforts_shape_for_frontend():
    efforts = list_efforts()
    ids = [e["id"] for e in efforts]
    assert ids == ["standard", "high", "premium"]  # display order
    for e in efforts:
        assert set(e) == {"id", "label", "enabled", "description"}
    # exactly one enabled tier now (standard)
    assert sum(1 for e in efforts if e["enabled"]) == 1
    assert next(e for e in efforts if e["id"] == "standard")["enabled"] is True

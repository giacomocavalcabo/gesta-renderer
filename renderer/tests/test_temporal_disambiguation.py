"""#6 / N24 — the resolved disambiguation mode must cohere with temporal_reference."""

from __future__ import annotations

import os

os.environ.setdefault("MPLBACKEND", "Agg")

from gesta_renderer.disambiguation import _mode_temporal_warning, _temporal_year


def test_temporal_year_parses_ad_and_bc():
    assert _temporal_year("2024-06-01") == 2024
    assert _temporal_year("-0216-08-02") == -216   # Cannae BC
    assert _temporal_year(None) is None
    assert _temporal_year("not-a-date") is None


def test_anachronistic_mode_warns():
    md = {"valid_from": "2014-03-18"}
    # a 1990 map can't carry crimea's post-2014 de-facto mode
    assert _mode_temporal_warning("crimea", "de_facto_post_2014", md, 1990)
    # a 2022 map can
    assert _mode_temporal_warning("crimea", "de_facto_post_2014", md, 2022) is None


def test_valid_until_upper_bound():
    md = {"valid_until": "1991-12-26"}   # USSR dissolution
    assert _mode_temporal_warning("x", "soviet", md, 2000)         # after → warns
    assert _mode_temporal_warning("x", "soviet", md, 1985) is None  # within → ok


def test_no_temporal_metadata_never_warns():
    assert _mode_temporal_warning("x", "m", {}, 1990) is None
    assert _mode_temporal_warning("x", "m", {"valid_from": "2014"}, None) is None  # doc undated

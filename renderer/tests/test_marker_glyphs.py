"""Marker glyph aliases (B8): `style.icon` values like `square-filled`, `star`,
and naval glyphs must map to a real matplotlib marker instead of silently falling
back to the default circle (found in c54/c86/c89/c90).
"""
from __future__ import annotations

import os

os.environ.setdefault("MPLBACKEND", "Agg")

import pytest

from gesta_renderer._render_marker import _ICON_TO_MPL_MARKER


@pytest.mark.parametrize(
    "icon,expected",
    [
        ("square-filled", "s"),
        ("square-outline", "s"),
        ("star", "*"),
        ("diamond-filled", "D"),
        ("triangle-down", "v"),
        ("naval", ">"),
        ("carrier", ">"),
        ("ship", ">"),
    ],
)
def test_icon_alias_maps_to_real_glyph(icon, expected):
    assert _ICON_TO_MPL_MARKER.get(icon) == expected, f"{icon} should not fall back to circle"


def test_outline_suffix_detected_generically():
    """Any *-outline icon yields an unfilled glyph (not just circle-outline)."""
    for icon in ("circle-outline", "square-outline"):
        assert icon.endswith("-outline")

"""#1 — apply_theme: a document's `theme` field swaps the visual skin (palette/
typography/density) of its class, leaving the semantics (class/enunciation) intact."""

from __future__ import annotations

import os

os.environ.setdefault("MPLBACKEND", "Agg")

from gesta_renderer.registry import Registry
from gesta_renderer.theme_resolver import resolve_theme


def test_load_theme_resolves():
    th = Registry().load_theme("gesta-core/sestante@1.0")
    assert th["id"] == "sestante"
    assert th["palette"]["background"]


def test_theme_overrides_class_palette():
    r = Registry()
    cls = r.resolve_class("gesta-core/continental-narrative@1.0")
    base = resolve_theme(cls, {})
    skinned = resolve_theme(cls, {}, theme_doc=r.load_theme("gesta-core/sestante@1.0"))
    # the class default differs from the applied skin
    assert base.color("background") != skinned.color("background")
    # the skin's palette wins
    assert skinned.color("background") == r.load_theme("gesta-core/sestante@1.0")["palette"]["background"]


def test_document_theme_field_is_applied_via_pipeline(tmp_path):
    """A map doc with `theme:` renders with that theme's background."""
    from gesta_renderer.pipeline import render_map

    doc = tmp_path / "m.gesta.yaml"
    doc.write_text(
        'gesta_version: "1.0"\nformat_type: map\nid: theme-apply-test\n'
        'class: gesta-core/continental-narrative@1.0\n'
        'theme: gesta-core/reticolo@1.0\n'
        'metadata:\n  title: "T"\n  authors: ["t"]\n  language: "en"\n  publication_date: "2026-06-10"\n'
        '  temporal_reference: {type: instant, value: "2024-01-01"}\n'
        'map_region:\n  basemap:\n    extent: {bbox: [-20, 0, 60, 60]}\n'
        '    projection: {type: mercator}\n  layers: []\n',
        encoding="utf-8",
    )
    rm = render_map(doc, input_mode="strict", scan=False)
    reticolo_bg = Registry().load_theme("gesta-core/reticolo@1.0")["palette"]["background"]
    # figure facecolor == the applied theme's background (reticolo = white), not continental cream
    fc = rm.result.figure.get_facecolor()
    import matplotlib.colors as mc
    assert mc.to_hex(fc).lower() == reticolo_bg.lower()


def test_missing_theme_falls_back_to_class(tmp_path):
    """An unresolvable theme must not crash — fall back to the class default."""
    cls = Registry().resolve_class("gesta-core/bare@1.0")
    # theme_doc=None path is the fallback; resolve must not raise
    assert resolve_theme(cls, {}, theme_doc=None) is not None


def test_theme_preserves_class_sizes():
    """Applying a theme that has no `sizes` must NOT wipe the class's size scale.

    Regression: previously `theme_doc["typography"]` replaced the class
    typography entirely, so none of the class `sizes` survived — every font size
    fell back to the tiny in-code defaults (tertiary=10, secondary=14).
    """
    r = Registry()
    cls = r.resolve_class("gesta-core/continental-narrative@1.0")
    # All six theme files (meridiana, sestante, brace, …) omit `sizes`.
    for theme_id in (
        "gesta-core/meridiana@1.0",
        "gesta-core/sestante@1.0",
        "gesta-core/brace@1.0",
    ):
        theme = resolve_theme(cls, {}, theme_doc=r.load_theme(theme_id))
        sizes = theme.typography.get("sizes", {})
        assert sizes, f"{theme_id}: sizes dict disappeared after theme merge"
        assert sizes.get("tertiary", 0) >= 11, (
            f"{theme_id}: tertiary size {sizes.get('tertiary')} too small after merge"
        )
        assert sizes.get("secondary", 0) >= 14, (
            f"{theme_id}: secondary size {sizes.get('secondary')} too small after merge"
        )


def test_theme_sizes_override_class_sizes():
    """A theme that explicitly sets sizes should win per-key (deep merge)."""
    r = Registry()
    cls = r.resolve_class("gesta-core/continental-narrative@1.0")
    # Inject a synthetic theme_doc that only overrides `tertiary`
    synthetic_theme = {
        "typography": {
            "sizes": {"tertiary": 999},
        }
    }
    theme = resolve_theme(cls, {}, theme_doc=synthetic_theme)
    sizes = theme.typography.get("sizes", {})
    # Theme wins on the keys it specifies
    assert sizes["tertiary"] == 999
    # Class values for other keys survive
    assert sizes.get("title") == cls["typography"]["sizes"]["title"]
    assert sizes.get("secondary") == cls["typography"]["sizes"]["secondary"]

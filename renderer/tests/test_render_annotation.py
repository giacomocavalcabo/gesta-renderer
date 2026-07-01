"""Tests for annotation layer rendering (schema v1.5.1 AnnotationLayer).

The annotation layer was schema-defined but unrendered until the renderer gained
_render_annotation. These tests cover the three anchor kinds (feature / free /
margin) and both subtypes (editorial-narrative / prose-block), asserting they
render rather than landing in `layers_skipped`.
"""

from __future__ import annotations

import os

os.environ.setdefault("MPLBACKEND", "Agg")

from gesta_renderer.pipeline import render_map


def _base_doc(layers: list[dict]) -> dict:
    return {
        "gesta_version": "1.0",
        "format_type": "map",
        "id": "annotation-test",
        "class": "gesta-core/bare@1.0",
        "metadata": {
            "title": "annotation test",
            "authors": ["annotation test"],
            "publication_date": "2026-06-12",
            "language": "it",
            "temporal_reference": {"type": "instant", "value": "-0331-10-01"},
        },
        "map_region": {
            "basemap": {
                "extent": {"bbox": [42.9, 36.05, 43.75, 36.7]},
                "projection": {"type": "robinson"},
                "substrate": {"base": "natural-earth-110m"},
                "show_political_boundaries": False,
            },
            "layers": layers,
        },
    }


_MARKER = {
    "id": "m-center",
    "type": "marker",
    "subtype": "military-base",
    "label": "center",
    "position": {"coordinates": [43.35, 36.36]},
    "style": {"icon": "star", "size": "large"},
}


def _skipped_types(res) -> set[str]:
    return {t for (_id, t, _why) in res.result.layers_skipped}


def test_annotation_free_anchor_renders():
    doc = _base_doc([
        {
            "id": "a-free",
            "type": "annotation",
            "subtype": "editorial-narrative",
            "text": "oblique advance: the right wing slides right",
            "anchor": {"type": "free", "coordinates": [43.10, 36.22]},
            "position": "right-of-feature",
        }
    ])
    res = render_map(doc)
    assert res.result.layers_rendered == 1
    assert "annotation" not in _skipped_types(res)


def test_annotation_feature_anchor_renders():
    doc = _base_doc([
        _MARKER,
        {
            "id": "a-feat",
            "type": "annotation",
            "subtype": "editorial-narrative",
            "text": "Darius on his chariot",
            "anchor": {"type": "feature", "target_id": "m-center"},
            "position": "above-feature",
        },
    ])
    res = render_map(doc)
    # marker + annotation both render
    assert res.result.layers_rendered == 2
    assert "annotation" not in _skipped_types(res)


def test_annotation_prose_block_margin_renders():
    doc = _base_doc([
        {
            "id": "a-prose",
            "type": "annotation",
            "subtype": "prose-block",
            "text": "The rightward drift pulls Bessus' cavalry until a gap opens "
                    "between the Persian left and centre; the Companions' wedge "
                    "exploits it in depth, driving at Darius.",
            "anchor": {"type": "margin"},
            "position": "top-left",
            "width_percent": 26,
        }
    ])
    res = render_map(doc)
    assert res.result.layers_rendered == 1
    assert "annotation" not in _skipped_types(res)


def test_editorial_narrative_callout_has_background_panel():
    """Regression: editorial-narrative callouts must get an opaque background panel
    so the text stays readable over saturated zone fills (the glyph halo alone was
    not enough — dark text over dark fills was unreadable in the gallery maps).
    Guards `_callout_box` wiring in the offset path."""
    import matplotlib.text as mtext

    doc = _base_doc([
        {
            "id": "a-callout",
            "type": "annotation",
            "subtype": "editorial-narrative",
            "text": "Controllo de facto russo",  # <40 chars → not wrapped, exact match
            "anchor": {"type": "free", "coordinates": [43.10, 36.22]},
            "position": "above-feature",
        }
    ])
    res = render_map(doc)
    assert res.result.layers_rendered == 1

    boxed = [
        t for t in res.result.figure.findobj(mtext.Text)
        if t.get_bbox_patch() is not None
    ]
    assert any(
        t.get_text() == "Controllo de facto russo" for t in boxed
    ), "editorial-narrative callout is missing its background panel"


def test_callout_box_is_opaque_panel():
    """Unit guard on the callout panel spec: opaque-enough fill + framed box."""
    from gesta_renderer._render_annotation import _callout_box

    class _T:
        def color(self, c):  # noqa: ARG002
            return "#F5EFDD"

    box = _callout_box(_T())
    assert box["alpha"] >= 0.8  # readable over any underlying fill
    assert "round" in box["boxstyle"]
    assert box["facecolor"] == "#F5EFDD"  # theme background, not transparent


def test_annotation_feature_anchor_unresolvable_target_skips_cleanly():
    """A feature anchor pointing at a non-existent layer skips, doesn't crash."""
    doc = _base_doc([
        {
            "id": "a-bad",
            "type": "annotation",
            "subtype": "editorial-narrative",
            "text": "dangling",
            "anchor": {"type": "feature", "target_id": "does-not-exist"},
            "position": "above-feature",
        }
    ])
    res = render_map(doc)
    assert res.result.layers_rendered == 0
    assert "annotation" in _skipped_types(res)

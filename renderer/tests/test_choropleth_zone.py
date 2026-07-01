"""Test suite for per-member choropleth on `zone` layers (authoring path).

Distinct from the table-driven `data-layer` choropleth (test via examples):
here a `zone` with `subtype: choropleth-quantitative|qualitative`, explicit
`members` each carrying a `value`, and an optional `scheme` (ChoroplethScheme)
must colour each member by its own value/category — not flat-fill.

Coverage:
1-3. Classification helpers: equal-interval, quantile, natural-breaks (Jenks), index.
4.   End-to-end render: quantitative zone → multiple distinct member colours.
5.   Qualitative zone → categorical colours.
6.   Members missing `value` → neutral + warning, render still succeeds.
"""

from __future__ import annotations

import os

os.environ.setdefault("MPLBACKEND", "Agg")

from gesta_renderer._render_utils import _class_breaks, _class_index, _jenks_breaks

# ---------------------------------------------------------------------------
# Unit — classification
# ---------------------------------------------------------------------------


def test_equal_interval_breaks():
    """1 — equal-interval splits [0,100] into evenly spaced upper bounds."""
    breaks = _class_breaks([0, 25, 50, 75, 100], method="equal-interval", n_classes=4)
    assert breaks == [25.0, 50.0, 75.0, 100.0]


def test_quantile_breaks_balance_counts():
    """2 — quantile breaks put ~equal counts per class."""
    data = list(range(1, 101))  # 1..100
    breaks = _class_breaks(data, method="quantile", n_classes=4)
    assert len(breaks) == 4
    assert breaks[-1] == 100.0
    # Each class should hold roughly a quarter of the points.
    counts = [0, 0, 0, 0]
    for v in data:
        counts[_class_index(v, breaks)] += 1
    assert max(counts) - min(counts) <= 2


def test_jenks_separates_clusters():
    """3 — natural-breaks isolates two tight clusters into distinct classes."""
    data = [1, 2, 3, 100, 101, 102]
    breaks = _jenks_breaks(data, 2)
    # The break between the clusters must land below 100.
    assert breaks[0] < 100
    assert _class_index(3, breaks) == 0
    assert _class_index(100, breaks) == 1


def test_class_index_clamps_above_max():
    """index of a value above all breaks → last class (no IndexError)."""
    breaks = [10.0, 20.0, 30.0]
    assert _class_index(999.0, breaks) == 2
    assert _class_index(5.0, breaks) == 0


def test_uniform_values_single_class():
    """all-equal values → a single break (no division by zero)."""
    assert _class_breaks([7, 7, 7], method="quantile", n_classes=5) == [7.0]


def test_manual_breaks_honored():
    """method=manual uses the explicit breaks; max is appended if uncovered."""
    breaks = _class_breaks(
        [1.0, 2.5, 3.5, 9.0], method="manual", n_classes=5, manual_breaks=[2, 3, 4]
    )
    # breaks come in sorted; 9.0 > 4 so a final upper bound is appended.
    assert breaks == [2.0, 3.0, 4.0, 9.0]
    assert _class_index(1.0, breaks) == 0
    assert _class_index(3.5, breaks) == 2
    assert _class_index(9.0, breaks) == 3


def test_manual_without_breaks_falls_back():
    """method=manual with no breaks → equal-interval fallback (no crash)."""
    breaks = _class_breaks([0, 50, 100], method="manual", n_classes=4)
    assert breaks == [25.0, 50.0, 75.0, 100.0]


# ---------------------------------------------------------------------------
# Integration — render
# ---------------------------------------------------------------------------

_HEADER = """
gesta_version: "1.0"
format_type: map
id: choropleth-zone-test
class: gesta-core/bare@1.0
metadata:
  title: "Choropleth Zone Test"
  authors: ["test"]
  publication_date: "2026-06-09"
  language: "en"
  temporal_reference:
    type: instant
    value: "2024-01-01"
map_region:
  basemap:
    extent:
      bbox: [-12.0, 35.0, 30.0, 60.0]
    projection:
      type: mercator
    substrate:
      base: natural-earth-110m
  layers:
"""


def _facecolors(figure):
    """Facecolours of the semi-transparent zone patches.

    The basemap substrate also draws opaque (alpha=1.0) country patches on the
    same axes; the zone layers render with fill_opacity < 1, so filtering on
    alpha isolates the choropleth fills from the basemap.
    """
    from matplotlib.patches import PathPatch
    ax = figure.axes[0]
    out = []
    for p in ax.patches:
        if not isinstance(p, PathPatch):
            continue
        fc = p.get_facecolor()
        if fc[3] >= 0.99:  # opaque → basemap substrate, skip
            continue
        out.append(tuple(round(c, 3) for c in fc))
    return out


def test_render_quantitative_zone_varies_colors():
    """4 — choropleth-quantitative zone colours members by value (not flat)."""
    from gesta_renderer.pipeline import render_map

    doc = _HEADER + """
    - id: spending
      type: zone
      subtype: choropleth-quantitative
      label: "Defense %GDP"
      scheme:
        method: natural-breaks
        classes: 4
      members:
        - {entity_ref: "entity:POL", value: 4.1}
        - {entity_ref: "entity:DEU", value: 2.1}
        - {entity_ref: "entity:FRA", value: 2.0}
        - {entity_ref: "entity:ITA", value: 1.5}
        - {entity_ref: "entity:ESP", value: 1.3}
"""
    result = render_map(doc, input_mode="strict", scan=False)
    assert result.result.figure is not None
    assert result.summary["layers_rendered"] >= 1
    colors = set(_facecolors(result.result.figure))
    # A flat fill would give a single colour; graduated colouring gives several.
    assert len(colors) >= 3, f"expected graduated colours, got {colors}"


def test_render_qualitative_zone_distinct_categories():
    """5 — choropleth-qualitative zone gives one colour per category."""
    from gesta_renderer.pipeline import render_map

    doc = _HEADER + """
    - id: blocs
      type: zone
      subtype: choropleth-qualitative
      label: "Bloc"
      members:
        - {entity_ref: "entity:POL", label: "east"}
        - {entity_ref: "entity:DEU", label: "west"}
        - {entity_ref: "entity:FRA", label: "west"}
        - {entity_ref: "entity:ESP", label: "south"}
"""
    result = render_map(doc, input_mode="strict", scan=False)
    colors = _facecolors(result.result.figure)
    # 3 categories (east/west/south) over 4 members → 3 distinct colours,
    # with the two 'west' members sharing one.
    assert len(set(colors)) == 3, f"expected 3 categories, got {set(colors)}"


def test_render_qualitative_zone_string_value_categories():
    """choropleth-qualitative with categorical STRING `value` (not label) gives one
    colour per category. Regression: string `value` was schema-rejected (C1) and the
    render gate only accepted numeric value/label → string categories fell to flat-fill."""
    from gesta_renderer.pipeline import render_map

    doc = _HEADER + """
    - id: align
      type: zone
      subtype: choropleth-qualitative
      label: "Allineamento"
      members:
        - {entity_ref: "entity:POL", value: "NATO"}
        - {entity_ref: "entity:DEU", value: "NATO"}
        - {entity_ref: "entity:SRB", value: "Neutrale"}
        - {entity_ref: "entity:BLR", value: "CSTO"}
"""
    result = render_map(doc, input_mode="strict", scan=False)
    colors = _facecolors(result.result.figure)
    # 3 categories over 4 members → 3 distinct colours (NATO shared by POL+DEU).
    assert len(set(colors)) == 3, f"expected 3 categories, got {set(colors)}"


class _FakeTheme:
    """Minimal theme stub exposing only what the legend renderer touches."""
    background = "#f5f0e8"
    typography = {"family": {"primary": "serif"}}

    palette = {"foreground": "#222222"}

    def color(self, name):
        return self.palette.get(name, name)


def test_categorical_legend_draws_one_swatch_per_category():
    """_render_choropleth_categorical_legend creates an inset with one swatch per category."""
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    from gesta_renderer._render_cartouche import _render_choropleth_categorical_legend

    fig, ax = plt.subplots()
    cats = [("NATO", "#8B2E3F"), ("Neutrale", "#3a6ea5"), ("CSTO", "#5a7d4f")]
    n_before = len(ax.child_axes)
    _render_choropleth_categorical_legend(
        ax, _FakeTheme(), "Allineamento", cats, position="bottom-left",
    )
    assert len(ax.child_axes) == n_before + 1
    leg_ax = ax.child_axes[-1]
    swatches = [p for p in leg_ax.patches if isinstance(p, Rectangle)]
    assert len(swatches) == 3
    labels = {t.get_text() for t in leg_ax.texts}
    assert {"NATO", "Neutrale", "CSTO"} <= labels
    plt.close(fig)


def test_discrete_legend_draws_one_swatch_per_class():
    """_render_choropleth_discrete_legend creates an inset with k swatches.

    Tested in isolation on a plain matplotlib axes — the integration path uses a
    cartopy GeoAxes whose inset_axes does not surface in fig.axes (same reason the
    existing colorbar E2E tests don't assert on legend axes)."""
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    from gesta_renderer._render_cartouche import _render_choropleth_discrete_legend

    fig, ax = plt.subplots()
    breaks = [40.0, 80.0, 120.0, 162.0]  # 4 classes
    class_colors = ["#eee", "#ccc", "#999", "#633"]
    n_before = len(ax.child_axes)
    _render_choropleth_discrete_legend(
        ax, _FakeTheme(), "Debt", breaks, class_colors, vmin=33.0, position="bottom-right",
    )
    # mpl ≥3 registers inset axes under ax.child_axes, not fig.axes.
    assert len(ax.child_axes) == n_before + 1, "expected one inset legend axis"
    leg_ax = ax.child_axes[-1]
    swatches = [p for p in leg_ax.patches if isinstance(p, Rectangle)]
    assert len(swatches) == 4, f"expected 4 swatches, got {len(swatches)}"
    # Lowest class sits at the bottom (range starts at vmin).
    labels = [t.get_text() for t in leg_ax.texts]
    assert any("33" in t for t in labels), f"missing vmin in labels: {labels}"
    plt.close(fig)


def test_classified_choropleth_renders_end_to_end():
    """E2E: a manual-breaks classified zone renders without error."""
    from gesta_renderer.pipeline import render_map

    doc = _HEADER + """
    - id: debt
      type: zone
      subtype: choropleth-quantitative
      label: "Debt"
      scheme:
        method: manual
        breaks: [40, 80, 120]
      members:
        - {entity_ref: "entity:GRC", value: 161.9}
        - {entity_ref: "entity:ITA", value: 137.3}
        - {entity_ref: "entity:DEU", value: 63.6}
        - {entity_ref: "entity:DNK", value: 33.6}
    """
    result = render_map(doc, input_mode="strict", scan=False)
    assert result.result.figure is not None
    assert result.summary["layers_rendered"] >= 1


def test_render_missing_value_warns_not_fatal():
    """6 — a member without `value` is rendered neutral, render still succeeds."""
    from gesta_renderer.pipeline import render_map

    doc = _HEADER + """
    - id: spending
      type: zone
      subtype: choropleth-quantitative
      label: "Partial data"
      scheme:
        method: equal-interval
        classes: 3
      members:
        - {entity_ref: "entity:POL", value: 4.1}
        - {entity_ref: "entity:DEU", value: 2.1}
        - {entity_ref: "entity:FRA"}
"""
    result = render_map(doc, input_mode="strict", scan=False)
    assert result.result.figure is not None
    assert result.summary["layers_rendered"] >= 1
    warns = " ".join(result.result.warnings)
    assert "value" in warns

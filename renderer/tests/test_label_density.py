"""D — label-density warning: surface the O(n²) legibility ceiling, don't hide it.

The placement passes stay correct above the budget; we warn so a slow, overcrowded
map is flagged for upstream aggregation/selection (§A.5) instead of shipped silently.
"""

from __future__ import annotations

import os

os.environ.setdefault("MPLBACKEND", "Agg")

import matplotlib.pyplot as plt

from gesta_renderer._render_label import (
    LEGIBLE_LABEL_BUDGET,
    budget_for_density,
    label_density_warning,
)


def test_density_scales_the_budget():
    """#7 — rhetorical_economy → density → label budget (the real consumer of density)."""
    assert budget_for_density("sparse") < budget_for_density("medium") < budget_for_density("dense") < budget_for_density("dazzling")
    assert budget_for_density(None) == LEGIBLE_LABEL_BUDGET


def test_budget_param_changes_threshold():
    ax = _ax_with_labels(n_markers=120)
    assert label_density_warning(ax, budget=100) is not None   # over medium
    assert label_density_warning(ax, budget=150) is None        # under dense


def _ax_with_labels(n_markers: int = 0, n_countries: int = 0):
    _fig, ax = plt.subplots()
    for i in range(n_markers):
        a = ax.annotate(f"m{i}", (0, 0))
        a._gesta_placement_auto = True
    for i in range(n_countries):
        t = ax.text(0, 0, f"c{i}")
        t._gesta_country_label = True
    return ax


def test_under_budget_is_silent():
    assert label_density_warning(_ax_with_labels(n_markers=LEGIBLE_LABEL_BUDGET)) is None


def test_over_budget_warns_with_count_and_budget():
    n = LEGIBLE_LABEL_BUDGET + 15
    w = label_density_warning(_ax_with_labels(n_markers=n))
    assert w is not None
    assert str(n) in w and str(LEGIBLE_LABEL_BUDGET) in w


def test_marker_and_country_labels_both_count():
    half = LEGIBLE_LABEL_BUDGET // 2
    ax = _ax_with_labels(n_markers=half + 1, n_countries=half + 1)
    assert label_density_warning(ax) is not None


def test_unflagged_text_is_ignored():
    """Plain text artists (titles, legend) must not count toward the budget."""
    _fig, ax = plt.subplots()
    for i in range(LEGIBLE_LABEL_BUDGET + 20):
        ax.text(0, 0, f"plain{i}")  # no _gesta_* flag
    assert label_density_warning(ax) is None

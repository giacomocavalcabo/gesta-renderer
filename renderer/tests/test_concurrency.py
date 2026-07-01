"""Concurrency / isolation tests for the renderer (OO matplotlib migration).

The renderer no longer uses pyplot's global figure manager: each render builds an
isolated Figure with its own Agg canvas. These tests prove (a) the pyplot global
registry stays empty — no shared mutable state — and (b) concurrent renders in a
thread pool all succeed and stay independent.
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor

os.environ.setdefault("MPLBACKEND", "Agg")

from gesta_renderer.pipeline import render_map


def _doc(zone_label: str, iso: str) -> str:
    return f"""
gesta_version: "1.0"
format_type: map
id: concurrency-{iso.lower()}
class: gesta-core/bare@1.0
metadata:
  title: "{zone_label}"
  authors: ["t"]
  publication_date: "2026-06-10"
  language: "en"
  temporal_reference: {{type: instant, value: "2024-01-01"}}
map_region:
  basemap:
    extent: {{bbox: [-12, 35, 30, 60]}}
    projection: {{type: mercator}}
    substrate: {{base: natural-earth-110m}}
  layers:
    - id: zone-{iso.lower()}
      type: zone
      subtype: political-de-facto
      label: "{zone_label}"
      members:
        - {{entity_ref: "entity:{iso}"}}
"""


def test_no_global_pyplot_figures_after_render():
    """A render must NOT register anything in pyplot's global figure manager."""
    import matplotlib.pyplot as plt

    plt.close("all")
    assert plt.get_fignums() == []
    rm = render_map(_doc("France", "FRA"), input_mode="strict", scan=False)
    assert rm.result.figure is not None
    # The OO Figure is unmanaged → the global registry stays empty.
    assert plt.get_fignums() == [], (
        f"render polluted pyplot global state: {plt.get_fignums()}"
    )


def test_concurrent_renders_are_independent():
    """Many renders in a thread pool all succeed and produce distinct figures."""
    specs = [("France", "FRA"), ("Germany", "DEU"), ("Italy", "ITA"),
             ("Spain", "ESP"), ("Poland", "POL"), ("Portugal", "PRT")]
    specs = specs * 2  # 12 concurrent renders

    def _run(spec):
        label, iso = spec
        rm = render_map(_doc(label, iso), input_mode="strict", scan=False)
        return rm.result.figure, rm.summary["layers_rendered"]

    with ThreadPoolExecutor(max_workers=6) as ex:
        results = list(ex.map(_run, specs))

    figures = [f for f, _ in results]
    assert all(f is not None for f in figures)
    assert all(n >= 1 for _, n in results)
    # Each render produced its own Figure object — no sharing/corruption.
    assert len({id(f) for f in figures}) == len(figures)

    import matplotlib.pyplot as plt
    assert plt.get_fignums() == []


def test_render_twice_same_doc_is_stable():
    """Rendering the same doc twice gives independent, equally-valid figures."""
    doc = _doc("France", "FRA")
    a = render_map(doc, input_mode="strict", scan=False)
    b = render_map(doc, input_mode="strict", scan=False)
    assert a.result.figure is not b.result.figure
    assert a.summary["layers_rendered"] == b.summary["layers_rendered"]

"""AI-path repair of an invalid disambiguation mode (the 'russian_annexed_claim_full
on crimea' bug). On input_mode="ai" the engine falls back to the class default and
repairs the document; the strict path (CLI) still hard-fails.
"""

from __future__ import annotations

import os
import textwrap

import pytest
import yaml

os.environ.setdefault("MPLBACKEND", "Agg")

from gesta_renderer.pipeline import RenderMapError, render_map

# crimea given a mode that belongs to eastern-ukraine-occupied → invalid for crimea.
DOC = textwrap.dedent("""\
    gesta_version: "1.0"
    format_type: map
    id: t-disambig-repair
    class: gesta-core/continental-narrative@1.0
    metadata:
      title: "T"
      authors: ["x"]
      publication_date: "2024-01-01"
      language: it
      temporal_reference: {type: instant, value: "2024-01-01"}
    disambiguation_state:
      crimea: russian_annexed_claim_full
    map_region:
      basemap:
        projection: {type: mercator, centered_on: [34.0, 45.0]}
        extent: {bbox: [20.0, 40.0, 50.0, 60.0]}
        substrate:
          base: natural-earth-110m
          features: [disputed-territories-v1]
      layers:
        - id: z1
          type: zone
          subtype: influence-sphere
          label: "X"
          members:
            - entity_ref: "entity:disputed-territories:crimea"
""")


def test_ai_path_repairs_invalid_mode_to_class_default():
    rm = render_map(yaml.safe_load(DOC), input_mode="ai", scan=False)  # must NOT raise
    assert rm.doc["disambiguation_state"]["crimea"] == "dual_name"      # class default
    assert any("non valido" in w for w in rm.warnings)


def test_strict_path_still_errors_on_invalid_mode():
    with pytest.raises(RenderMapError) as exc:
        render_map(yaml.safe_load(DOC), input_mode="strict")
    assert exc.value.stage == "disambiguation"

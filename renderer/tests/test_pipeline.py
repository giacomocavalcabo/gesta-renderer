"""S2 — Pipeline integration tests.

Testa il path completo: YAML string → _sanitize → validate → render → PNG bytes.
Questo è il path reale usato dall'API e non è coperto dai test renderer esistenti,
che partono da fixture pre-validate.

Nessuna I/O di rete. Richiede cartopy/matplotlib (~30s totali).
"""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "studio"))

from backend.render import render_yaml_to_png  # noqa: E402


# ── header template ───────────────────────────────────────────────────────────

_META = textwrap.dedent("""\
    gesta_version: "1.0"
    format_type: map
    id: test-p
    class: gesta-core/continental-narrative@1.0
    metadata:
      title: "Pipeline Test"
      authors: ["Gesta Studio"]
      publication_date: "2024-01-01"
      language: "it"
      temporal_reference:
        type: instant
        value: "2024-01-01"
    map_region:
      basemap:
        projection:
          type: mercator
          centered_on: {centered_on}
        extent:
          bbox: {bbox}
      layers:
""")


def _yaml(layers_yaml: str,
          centered_on: str = "[20.0, 50.0]",
          bbox: str = "[14.0, 44.0, 38.0, 60.0]") -> str:
    """Return a complete map YAML with the given layers block."""
    header = _META.format(centered_on=centered_on, bbox=bbox)
    # Indent each layer line by 4 spaces (under `layers:`)
    indented = "\n".join(
        "    " + ln if ln.strip() else ""
        for ln in textwrap.dedent(layers_yaml).strip().splitlines()
    )
    return header + indented + "\n"


def _zone(entity: str = "entity:POL", label: str = "Zone",
          subtype: str = "influence-sphere", **style_kv) -> str:
    style = ""
    if style_kv:
        style = "style:\n" + "\n".join(f"  {k}: {v!r}" for k, v in style_kv.items())
    return textwrap.dedent(f"""\
        - id: z1
          type: zone
          subtype: {subtype}
          label: "{label}"
          members:
            - entity_ref: "{entity}"
          {style}
    """)


# ── P01  YAML minimale valido ─────────────────────────────────────────────────

def test_p01_minimal_valid_yaml_renders():
    """Pipeline completa senza eccezioni su YAML minimale."""
    yaml_str = _yaml(_zone())
    png_bytes, summary = render_yaml_to_png(yaml_str)
    assert isinstance(png_bytes, bytes)
    assert len(png_bytes) > 1000
    assert summary["layers_rendered"] >= 1


# ── P02  sanitizer dropa campo top-level invalido ─────────────────────────────

def test_p02_theme_top_level_sanitized_and_renders():
    """Sanitizer droppa 'theme:', pipeline non si rompe."""
    yaml_str = textwrap.dedent("""\
        gesta_version: "1.0"
        format_type: map
        id: test-p02
        class: gesta-core/continental-narrative@1.0
        theme: vintage
        metadata:
          title: "Test"
          authors: ["Gesta Studio"]
          publication_date: "2024-01-01"
          language: "it"
          temporal_reference: {type: instant, value: "2024-01-01"}
        map_region:
          basemap:
            projection: {type: mercator, centered_on: [20.0, 50.0]}
            extent: {bbox: [14.0, 44.0, 38.0, 60.0]}
          layers:
            - id: z1
              type: zone
              subtype: influence-sphere
              label: "Zone"
              members:
                - entity_ref: "entity:POL"
    """)
    png_bytes, summary = render_yaml_to_png(yaml_str)
    assert len(png_bytes) > 1000


# ── P03  extent null riparato ─────────────────────────────────────────────────

def test_p03_extent_null_sanitized_and_renders():
    """Sanitizer sostituisce extent:null con world bbox, pipeline OK."""
    yaml_str = textwrap.dedent("""\
        gesta_version: "1.0"
        format_type: map
        id: test-p03
        class: gesta-core/continental-narrative@1.0
        metadata:
          title: "Test"
          authors: ["Gesta Studio"]
          publication_date: "2024-01-01"
          language: "it"
          temporal_reference: {type: instant, value: "2024-01-01"}
        map_region:
          basemap:
            projection: {type: mercator, centered_on: [0.0, 0.0]}
            extent: ~
          layers:
            - id: z1
              type: zone
              subtype: influence-sphere
              label: "Zone"
              members:
                - entity_ref: "entity:DEU"
    """)
    png_bytes, summary = render_yaml_to_png(yaml_str)
    assert len(png_bytes) > 1000


# ── P04  anchor_start oggetto → stringa ───────────────────────────────────────

def test_p04_anchor_start_object_sanitized_and_renders():
    """anchor_start:{entity_ref:...} → stringa piana. Pipeline OK."""
    yaml_str = textwrap.dedent("""\
        gesta_version: "1.0"
        format_type: map
        id: test-p04
        class: gesta-core/continental-narrative@1.0
        metadata:
          title: "Test"
          authors: ["Gesta Studio"]
          publication_date: "2024-01-01"
          language: "it"
          temporal_reference: {type: instant, value: "2024-01-01"}
        map_region:
          basemap:
            projection: {type: mercator, centered_on: [30.0, 50.0]}
            extent: {bbox: [14.0, 44.0, 60.0, 70.0]}
          layers:
            - id: l1
              type: line
              subtype: movement-arrow
              label: "Arrow"
              geometry:
                anchor_start:
                  entity_ref: "entity:RUS"
                anchor_end:
                  entity_ref: "entity:UKR"
    """)
    png_bytes, summary = render_yaml_to_png(yaml_str)
    assert len(png_bytes) > 1000


# ── P05  LCC equatoriale → mercator ──────────────────────────────────────────

def test_p05_lcc_equatorial_sanitized_to_mercator_and_renders():
    """LCC con lat=5° → mercator. Nessun crash proj4."""
    yaml_str = textwrap.dedent("""\
        gesta_version: "1.0"
        format_type: map
        id: test-p05
        class: gesta-core/continental-narrative@1.0
        metadata:
          title: "Test"
          authors: ["Gesta Studio"]
          publication_date: "2024-01-01"
          language: "it"
          temporal_reference: {type: instant, value: "2024-01-01"}
        map_region:
          basemap:
            projection:
              type: lambert-conformal-conic
              centered_on: [20.0, 5.0]
            extent: {bbox: [-20.0, -10.0, 50.0, 20.0]}
          layers:
            - id: z1
              type: zone
              subtype: influence-sphere
              label: "Zone"
              members:
                - entity_ref: "entity:NGA"
    """)
    png_bytes, summary = render_yaml_to_png(yaml_str)
    assert len(png_bytes) > 1000


# ── P06  zone.subtype mancante aggiunto ───────────────────────────────────────

def test_p06_zone_without_subtype_sanitized_and_renders():
    """Sanitizer aggiunge subtype:influence-sphere, pipeline OK."""
    yaml_str = textwrap.dedent("""\
        gesta_version: "1.0"
        format_type: map
        id: test-p06
        class: gesta-core/continental-narrative@1.0
        metadata:
          title: "Test"
          authors: ["Gesta Studio"]
          publication_date: "2024-01-01"
          language: "it"
          temporal_reference: {type: instant, value: "2024-01-01"}
        map_region:
          basemap:
            projection: {type: mercator, centered_on: [20.0, 50.0]}
            extent: {bbox: [14.0, 44.0, 38.0, 60.0]}
          layers:
            - id: z1
              type: zone
              label: "Zone no subtype"
              members:
                - entity_ref: "entity:POL"
    """)
    png_bytes, summary = render_yaml_to_png(yaml_str)
    assert len(png_bytes) > 1000


# ── P07  hex color 3-char → 6-char ────────────────────────────────────────────

def test_p07_hex_3char_color_sanitized_and_renders():
    """#C00 → #CC0000, nessun fallimento regex nel renderer."""
    yaml_str = textwrap.dedent("""\
        gesta_version: "1.0"
        format_type: map
        id: test-p07
        class: gesta-core/continental-narrative@1.0
        metadata:
          title: "Test"
          authors: ["Gesta Studio"]
          publication_date: "2024-01-01"
          language: "it"
          temporal_reference: {type: instant, value: "2024-01-01"}
        map_region:
          basemap:
            projection: {type: mercator, centered_on: [20.0, 50.0]}
            extent: {bbox: [14.0, 44.0, 38.0, 60.0]}
          layers:
            - id: z1
              type: zone
              subtype: influence-sphere
              label: "Zone"
              members:
                - entity_ref: "entity:POL"
              style:
                fill: "#C00"
                fill_opacity: 0.4
    """)
    png_bytes, summary = render_yaml_to_png(yaml_str)
    assert len(png_bytes) > 1000


# ── P08  YAML non valido → eccezione ─────────────────────────────────────────

def test_p08_completely_invalid_yaml_raises():
    """Stringa non-YAML lancia eccezione."""
    with pytest.raises(Exception):
        render_yaml_to_png("hello world this is not yaml at all!!!")


# ── P09  format_type sbagliato → eccezione ────────────────────────────────────

def test_p09_wrong_format_type_raises():
    """format_type:class invece di map → ValidationError."""
    yaml_str = textwrap.dedent("""\
        gesta_version: "1.0"
        format_type: class
        id: test-wrong
        class: gesta-core/continental-narrative@1.0
        metadata:
          title: "Test"
          authors: ["Gesta Studio"]
          publication_date: "2024-01-01"
          language: "it"
    """)
    with pytest.raises(Exception):
        render_yaml_to_png(yaml_str)


# ── P10  zero layer → basemap-only, no crash ──────────────────────────────────

def test_p10_zero_layers_renders_basemap_only():
    """Documento senza layer renderizza solo la basemap."""
    yaml_str = textwrap.dedent("""\
        gesta_version: "1.0"
        format_type: map
        id: test-p10
        class: gesta-core/continental-narrative@1.0
        metadata:
          title: "Empty"
          authors: ["Gesta Studio"]
          publication_date: "2024-01-01"
          language: "it"
          temporal_reference: {type: instant, value: "2024-01-01"}
        map_region:
          basemap:
            projection: {type: mercator, centered_on: [20.0, 50.0]}
            extent: {bbox: [14.0, 44.0, 38.0, 60.0]}
          layers: []
    """)
    png_bytes, summary = render_yaml_to_png(yaml_str)
    assert len(png_bytes) > 1000
    assert summary["layers_rendered"] == 0


# ── P11  entity ref inesistente → layer skippato ─────────────────────────────

def test_p11_nonexistent_entity_ref_skipped():
    """entity:XQZ non esiste → layer skippato, layer valido renderizza."""
    yaml_str = textwrap.dedent("""\
        gesta_version: "1.0"
        format_type: map
        id: test-p11
        class: gesta-core/continental-narrative@1.0
        metadata:
          title: "Test"
          authors: ["Gesta Studio"]
          publication_date: "2024-01-01"
          language: "it"
          temporal_reference: {type: instant, value: "2024-01-01"}
        map_region:
          basemap:
            projection: {type: mercator, centered_on: [20.0, 50.0]}
            extent: {bbox: [14.0, 44.0, 38.0, 60.0]}
          layers:
            - id: z_valid
              type: zone
              subtype: influence-sphere
              label: "Valid Poland"
              members:
                - entity_ref: "entity:POL"
            - id: z_invalid
              type: zone
              subtype: influence-sphere
              label: "Nonexistent"
              members:
                - entity_ref: "entity:XQZ"
    """)
    png_bytes, summary = render_yaml_to_png(yaml_str)
    assert len(png_bytes) > 1000
    assert summary["layers_rendered"] >= 1


# ── P12  render summary ha i campi standard ───────────────────────────────────

def test_p12_render_summary_has_expected_fields():
    """render_yaml_to_png ritorna summary con campi standard."""
    yaml_str = _yaml(_zone("entity:DEU", "Germany"))
    _, summary = render_yaml_to_png(yaml_str)
    assert "layers_rendered" in summary
    assert "layers_skipped" in summary
    assert "warnings" in summary
    assert isinstance(summary["layers_rendered"], int)
    assert isinstance(summary["layers_skipped"], list)


# ── P13  pipeline è deterministica ───────────────────────────────────────────

def test_p13_pipeline_is_deterministic():
    """Stesso YAML → stesso PNG bytes (SHA256 identico)."""
    import hashlib
    yaml_str = _yaml(_zone())
    png1, _ = render_yaml_to_png(yaml_str)
    png2, _ = render_yaml_to_png(yaml_str)
    assert hashlib.sha256(png1).digest() == hashlib.sha256(png2).digest()

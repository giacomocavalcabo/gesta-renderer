"""End-to-end test of the `gesta geocode` CLI with a mocked Nominatim backend.

Network-free: urllib.request.urlopen is monkeypatched to return canned responses,
so the full CLI path (load → geocode → rewrite → write file) is exercised offline.
"""

from __future__ import annotations

import json
import os

os.environ.setdefault("MPLBACKEND", "Agg")

import pytest
import yaml
from typer.testing import CliRunner

from gesta_renderer.cli import app

runner = CliRunner()

_MAP = """
gesta_version: "1.0"
format_type: map
id: geocode-cli-test
class: gesta-core/bare@1.0
metadata:
  title: "Geocode CLI"
  authors: ["t"]
  publication_date: "2026-06-10"
  language: "en"
  temporal_reference: {type: instant, value: "2024-01-01"}
map_region:
  basemap:
    extent: {bbox: [-20, 0, 60, 60]}
    projection: {type: mercator}
  layers:
    - id: m-timbuktu
      type: marker
      subtype: city-other
      label: "Timbuktu"
      position: {entity_ref: "entity:geo:name:Timbuktu"}
"""


class _FakeResp:
    def __init__(self, payload):
        self._p = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._p


@pytest.fixture()
def mock_nominatim(monkeypatch):
    import urllib.request

    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda req, timeout=None, **kwargs: _FakeResp(  # **kwargs absorbs context= (SSL)
            [{"lon": "-3.0074", "lat": "16.7666", "display_name": "Timbuktu, Mali",
              "importance": 0.7}]
        ),
    )


def test_geocode_cli_writes_snapshot(tmp_path, mock_nominatim):
    src = tmp_path / "map.gesta.yaml"
    src.write_text(_MAP, encoding="utf-8")

    # --no-auto keeps it to the explicit entity:geo: ref (no Natural Earth load needed).
    result = runner.invoke(app, ["geocode", str(src), "--no-auto"])
    assert result.exit_code == 0, result.output
    assert "applicato" in result.output

    out = src.with_suffix(".geocoded.yaml")
    assert out.exists(), "snapshot file not written"
    doc = yaml.safe_load(out.read_text())
    pos = doc["map_region"]["layers"][0]["position"]
    assert pos == {"coordinates": [-3.0074, 16.7666]}
    src_layer = doc["map_region"]["layers"][0]
    assert src_layer["source"]["accessed"]  # provenance stamped
    assert "nominatim" in src_layer["source"]["note"]

    # original untouched (snapshot writes a new file by default)
    orig = yaml.safe_load(src.read_text())
    assert orig["map_region"]["layers"][0]["position"] == {"entity_ref": "entity:geo:name:Timbuktu"}


def test_geocode_cli_apply_overwrites(tmp_path, mock_nominatim):
    src = tmp_path / "map.gesta.yaml"
    src.write_text(_MAP, encoding="utf-8")
    result = runner.invoke(app, ["geocode", str(src), "--no-auto", "--apply"])
    assert result.exit_code == 0, result.output
    doc = yaml.safe_load(src.read_text())
    assert doc["map_region"]["layers"][0]["position"] == {"coordinates": [-3.0074, 16.7666]}


def test_geocode_cli_preserves_comments(tmp_path, mock_nominatim):
    """Round-trip write must keep hand-authored comments and untouched style (F)."""
    annotated = _MAP.replace(
        'position: {entity_ref: "entity:geo:name:Timbuktu"}',
        'position: {entity_ref: "entity:geo:name:Timbuktu"}  # capoluogo storico',
    ).replace("map_region:", "# editorial note: Sahel focus\nmap_region:")
    src = tmp_path / "map.gesta.yaml"
    src.write_text(annotated, encoding="utf-8")

    result = runner.invoke(app, ["geocode", str(src), "--no-auto", "--apply"])
    assert result.exit_code == 0, result.output

    written = src.read_text()
    assert "# editorial note: Sahel focus" in written, "top-level comment dropped"
    assert "# capoluogo storico" in written, "anchor comment dropped"
    # the anchor itself was still materialised
    doc = yaml.safe_load(written)
    assert doc["map_region"]["layers"][0]["position"] == {"coordinates": [-3.0074, 16.7666]}
    # coordinates emitted flow-style (one line, minimal diff)
    assert "coordinates: [-3.0074, 16.7666]" in written


def test_geocode_cli_renders_offline_after_snapshot(tmp_path, mock_nominatim):
    """After snapshot, the rewritten doc renders with NO network access."""
    import urllib.request
    from gesta_renderer.pipeline import render_map

    src = tmp_path / "map.gesta.yaml"
    src.write_text(_MAP, encoding="utf-8")
    runner.invoke(app, ["geocode", str(src), "--no-auto", "--apply"])

    # Hard guarantee: render must not touch the network.
    def _boom(*a, **k):
        raise AssertionError("render hit the network")

    orig = urllib.request.urlopen
    urllib.request.urlopen = _boom
    try:
        rm = render_map(src, input_mode="strict", scan=False)
    finally:
        urllib.request.urlopen = orig
    assert rm.summary["layers_rendered"] >= 1

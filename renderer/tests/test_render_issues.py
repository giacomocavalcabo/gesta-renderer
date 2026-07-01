"""Unit tests for studio/backend/render_issues.py — dev telemetry for skipped layers."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "studio"))

from backend import db, render_issues  # noqa: E402


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    """Point the DB at a temp file and reset the init flag."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_issues.db")
    monkeypatch.setattr(render_issues, "_initialised", False)
    yield


def test_log_issue_persists_and_lists(temp_db):
    render_issues.log_issue(
        created_at=1000,
        skipped=["geometry non risolvibile", "position non risolvibile"],
        briefing="Mappa Donbass 2024",
        n_rendered=4,
        yaml="gesta_version: '1.0'",
        class_id="gesta-core/continental-narrative@1.0",
    )
    issues = render_issues.list_issues()
    assert len(issues) == 1
    row = issues[0]
    assert row["briefing"] == "Mappa Donbass 2024"
    assert row["n_skipped"] == 2
    assert row["n_rendered"] == 4
    assert row["skipped"] == ["geometry non risolvibile", "position non risolvibile"]


def test_log_issue_noop_when_no_skips(temp_db):
    render_issues.log_issue(created_at=1000, skipped=[], briefing="ok map")
    assert render_issues.list_issues() == []


def test_list_issues_newest_first(temp_db):
    render_issues.log_issue(created_at=100, skipped=["a"], briefing="old")
    render_issues.log_issue(created_at=200, skipped=["b"], briefing="new")
    issues = render_issues.list_issues()
    assert [i["briefing"] for i in issues] == ["new", "old"]


def test_log_issue_never_raises_on_db_error(temp_db, monkeypatch):
    # Force a DB failure: telemetry must swallow it, not propagate.
    monkeypatch.setattr(db, "DB_PATH", "/nonexistent-dir/cannot/write.db")
    monkeypatch.setattr(render_issues, "_initialised", False)
    render_issues.log_issue(created_at=1, skipped=["x"], briefing="boom")  # no raise

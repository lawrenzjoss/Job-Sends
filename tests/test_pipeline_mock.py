"""Phase 8: the whole pipeline offline (--mock), failure isolation, and safety defaults end to end."""
from __future__ import annotations

import pathlib

import pytest

import jobpilot.sources as sources_pkg
from jobpilot import db
from jobpilot.approval import decide
from jobpilot.models import JobStatus
from jobpilot.pipeline import run_all
from jobpilot.sources.base import JobSource


@pytest.fixture
def ctx_nopdf(mock_ctx):
    mock_ctx.make_pdf = False        # don't launch Word during tests
    return mock_ctx


def test_run_all_mock_end_to_end(ctx_nopdf):
    results = run_all(ctx_nopdf)
    assert results["fetch"].new == 3
    assert results["score"] == {"scored": 2, "low_fit": 1, "errors": 0}
    assert results["tailor"] == {"tailored": 2, "failed": 0}
    assert results["approvals"]["pending"] == 1 and results["approvals"]["manual"] == 1
    # Approve, then run again with --send: mock mode never emails anyone.
    acme = db.list_jobs(ctx_nopdf.conn, statuses=[JobStatus.PENDING_APPROVAL])[0]
    decide(ctx_nopdf, acme.id, "approve")
    again = run_all(ctx_nopdf, send=True)
    assert again["send_approved"]["sent"] == 0 and again["send_approved"]["blocked"] == 1
    assert db.get_job(ctx_nopdf.conn, acme.id).status == JobStatus.APPROVED
    assert again["fetch"].new == 0 and again["fetch"].duplicates == 3      # never re-processed


def test_failing_source_does_not_stop_run(ctx_nopdf, monkeypatch):
    class Broken(JobSource):
        name = "broken"

        def fetch(self):
            raise RuntimeError("site down")

    from jobpilot.sources.fixture import FixtureSource
    monkeypatch.setattr("jobpilot.pipeline.build_sources", lambda s, only=None: [Broken(s), FixtureSource(s)])
    results = run_all(ctx_nopdf)
    assert results["fetch"].failed_sources == ["broken"]
    assert results["fetch"].new == 3
    assert results["tailor"]["tailored"] == 2


def test_failing_step_does_not_stop_later_steps(ctx_nopdf, monkeypatch):
    def boom(ctx, limit=None):
        raise RuntimeError("scoring exploded")

    monkeypatch.setattr("jobpilot.pipeline.score_jobs", boom)
    results = run_all(ctx_nopdf)
    assert results["score"].startswith("error")
    assert "approvals" in results


def test_every_source_names_its_data_and_none_uses_linkedin():
    folder = pathlib.Path(sources_pkg.__file__).parent
    for f in folder.glob("*.py"):
        if f.name in {"__init__.py", "base.py"}:
            continue
        code = f.read_text(encoding="utf-8")
        assert code.splitlines()[0].startswith("# Data source:"), f"{f.name}: first line must name the data source"
        assert "linkedin.com/jobs" not in code.lower()

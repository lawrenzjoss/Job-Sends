"""Phase 7: report data, CSV export, manual status updates through the CLI."""
from __future__ import annotations

import csv

from jobpilot import db
from jobpilot.approval import request_approvals
from jobpilot.main import main
from jobpilot.models import Job, JobStatus
from jobpilot.pipeline import fetch_jobs, score_jobs, tailor_jobs
from jobpilot.tracker import build_report, export_csv, print_report


def test_report_after_mock_pipeline(mock_ctx, capsys):
    fetch_jobs(mock_ctx)
    score_jobs(mock_ctx)
    tailor_jobs(mock_ctx, pdf=False)
    request_approvals(mock_ctx)
    r = build_report(mock_ctx)
    assert r["status_counts"] == {"pending_approval": 1, "manual": 1, "low_fit": 1}
    assert [j.company for j in r["pending"]] == ["Acme Web Studio"]
    assert [j.company for j in r["manual"]] == ["Southpoint BPO Inc."]
    skills = dict(r["top_missing_skills"])
    assert skills["TypeScript"] == 1 and "CompTIA A+" in skills and "Google Ads" in skills
    print_report(mock_ctx)
    out = capsys.readouterr().out
    assert "Top missing skills" in out and "Apply manually" in out


def test_missing_skills_counted_case_insensitively(ctx):
    for n, skills in enumerate([["Docker", "AWS"], ["docker"], ["DOCKER", "Figma"]]):
        jid = db.insert_job(ctx.conn, Job(source="t", url=f"https://x/{n}", company=f"C{n}", title="Dev"))
        db.update_fields(ctx.conn, jid, missing_skills=skills)
    top = build_report(ctx)["top_missing_skills"]
    assert top[0] == ("Docker", 3)


def test_sent_this_week(ctx):
    jid = db.insert_job(ctx.conn, Job(source="t", url="https://x/1", company="A", title="Dev",
                                      contact_email="a@a.com"), status=JobStatus.APPROVED)
    db.record_send(ctx.conn, jid, "a|dev", "a@a.com", "<id@x>")
    db.set_status(ctx.conn, jid, JobStatus.SENT)
    assert [j["id"] for j in build_report(ctx)["sent_this_week"]] == [jid]


def test_export_csv(ctx, tmp_path):
    jid = db.insert_job(ctx.conn, Job(source="t", url="https://x/1", company="Acme, Inc.", title="Dev"))
    db.update_fields(ctx.conn, jid, missing_skills=["Docker", "AWS"], fit_score=77)
    path = export_csv(ctx, tmp_path / "jobs.csv")
    with path.open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert rows[0]["company"] == "Acme, Inc." and rows[0]["missing_skills"] == "Docker; AWS"
    assert rows[0]["fit_score"] == "77"


def test_cli_mock_run_report_and_status(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("JOBPILOT_HOME", str(tmp_path))
    (tmp_path / "config.yaml").write_text("search:\n  min_fit_score: 70\n", encoding="utf-8")
    for cmd in ("fetch", "score"):
        assert main([cmd, "--mock"]) == 0
    assert main(["status", "1", "interview", "--mock", "--note", "Monday 10am"]) == 0
    assert main(["report", "--mock", "--csv", str(tmp_path / "r.csv")]) == 0
    assert (tmp_path / "r.csv").exists()
    out = capsys.readouterr().out
    assert "interview" in out

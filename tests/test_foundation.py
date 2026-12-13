"""Phase 1: config, DB schema + dedupe, master CV parsing, CLI wiring."""
from __future__ import annotations

from pathlib import Path

import pytest

from jobpilot import db
from jobpilot.config import EnvSettings, load_settings
from jobpilot.cv_parser import parse_master_cv
from jobpilot.main import TEMPLATE_CV, main
from jobpilot.models import Job, JobStatus


def make_job(**kw) -> Job:
    base = dict(source="test", url="https://x.example/1", company="Acme Inc.", title="Web Developer")
    base.update(kw)
    return Job(**base)


# ---------- config ----------

def test_env_defaults_are_safe(monkeypatch):
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("AUTO_SEND", raising=False)
    env = EnvSettings.from_environ()
    assert env.dry_run is True
    assert env.auto_send is False
    assert env.claude_model == "claude-sonnet-5-5"


def test_env_parsing(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "false")
    monkeypatch.setenv("AUTO_SEND", "yes")
    monkeypatch.setenv("CLAUDE_MODEL", "claude-haiku-5-5")
    env = EnvSettings.from_environ()
    assert env.dry_run is False and env.auto_send is True
    assert env.claude_model == "claude-haiku-5-5"


def test_load_settings_reads_repo_config(monkeypatch):
    s = load_settings(load_env_file=False, force_dry_run=True)
    assert s.config.search.min_fit_score == 70
    assert s.config.applications.daily_cap == 5
    assert s.config.sources.remotive is True
    assert s.env.dry_run is True


# ---------- dedupe ----------

def test_normalize_title_and_company():
    assert db.normalize_title("Web Developer (Remote)") == db.normalize_title("web developer - REMOTE")
    assert db.normalize_company("Acme, Inc.") == db.normalize_company("ACME")
    assert db.dedupe_key("Acme Inc", "Web Developer [Hybrid]") == "acme|web developer"


def test_insert_and_dedupe_by_url(ctx):
    assert db.insert_job(ctx.conn, make_job()) is not None
    assert db.insert_job(ctx.conn, make_job(company="Other Co", title="Other")) is None  # same URL


def test_dedupe_by_company_and_title(ctx):
    assert db.insert_job(ctx.conn, make_job()) is not None
    dup = make_job(url="https://y.example/2", company="ACME", title="Web Developer (Remote)")
    assert db.insert_job(ctx.conn, dup) is None
    different_role = make_job(url="https://y.example/3", title="IT Support")
    assert db.insert_job(ctx.conn, different_role) is not None


def test_status_change_is_logged(ctx):
    jid = db.insert_job(ctx.conn, make_job())
    db.set_status(ctx.conn, jid, JobStatus.SCORED, note="scored 80")
    assert db.get_job(ctx.conn, jid).status == JobStatus.SCORED
    hist = ctx.conn.execute("SELECT to_status FROM status_history WHERE job_id=? ORDER BY id", (jid,)).fetchall()
    assert [h[0] for h in hist] == ["found", "scored"]


def test_update_fields_json_roundtrip(ctx):
    jid = db.insert_job(ctx.conn, make_job())
    db.update_fields(ctx.conn, jid, missing_skills=["Docker", "AWS"], fit_score=72)
    row = db.get_job_row(ctx.conn, jid)
    assert row["missing_skills"] == ["Docker", "AWS"] and row["fit_score"] == 72
    with pytest.raises(ValueError):
        db.update_fields(ctx.conn, jid, status="sent")   # status only via set_status


# ---------- master CV ----------

def test_parse_sample_cv(sample_cv):
    assert sample_cv.name == "Maria Santos"
    assert sample_cv.employers == ["Mindanao Digital Solutions", "Davao Medical Center Annex"]
    assert "WordPress" in sample_cv.all_skills
    assert "English (fluent)" in sample_cv.all_skills
    assert sample_cv.certification_names == ["Google IT Support Professional Certificate"]
    assert len(sample_cv.experience[0].bullets) == 4
    assert sample_cv.is_filled()


def test_template_is_detected_as_unfilled():
    cv = parse_master_cv(TEMPLATE_CV.read_text(encoding="utf-8"))
    assert not cv.is_filled()
    assert cv.placeholders()


# ---------- CLI ----------

def test_cli_init_and_list(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setenv("JOBPILOT_HOME", str(tmp_path))
    assert main(["init"]) == 0
    assert (tmp_path / "data" / "master_cv.md").exists()
    assert (tmp_path / "data" / "jobpilot.db").exists()
    assert main(["list"]) == 0
    assert "No jobs yet" in capsys.readouterr().out


def test_cli_status_only_allows_manual_outcomes(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("JOBPILOT_HOME", str(tmp_path))
    main(["init"])
    conn = db.connect(tmp_path / "data" / "jobpilot.db")
    jid = db.insert_job(conn, make_job())
    conn.close()
    assert main(["status", str(jid), "approved"]) == 1      # approval only through approve/review
    assert main(["status", str(jid), "interview", "--note", "call on Monday"]) == 0

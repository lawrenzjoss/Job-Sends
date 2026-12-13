"""Phase 4: the no-fabrication validator, tailoring retry/fail behaviour, rendering."""
from __future__ import annotations

import json

import pytest
from docx import Document

from jobpilot import db
from jobpilot.mock_llm import MockLLM
from jobpilot.models import CoverLetter, JobStatus, TailoredCV
from jobpilot.pipeline import fetch_jobs, score_jobs, tailor_jobs
from jobpilot.validator import Validator


@pytest.fixture
def web_job(sample_jobs):
    return sample_jobs[0]            # Acme Web Studio, Junior Web Developer


@pytest.fixture
def good_cv(sample_cv, web_job) -> TailoredCV:
    return TailoredCV.model_validate(MockLLM()._tailor(web_job, sample_cv))


def variant(cv: TailoredCV, **changes) -> TailoredCV:
    data = cv.model_dump()
    data.update(changes)
    return TailoredCV.model_validate(data)


# ---------- tailored CV ----------

def test_faithful_cv_passes(sample_cv, web_job, good_cv):
    assert Validator(sample_cv, web_job).validate_cv(good_cv) == []


def test_reworded_bullets_and_aliases_pass(sample_cv, web_job, good_cv):
    exp = good_cv.model_dump()["experience"]
    exp[0]["bullets"] = ["Built and maintained 15 WordPress sites for local business clients",
                         "Optimized images and caching, cutting average page load time by 40%"]
    cv = variant(good_cv, experience=exp, skills=["JS", "WordPress", "Node", "English"],
                 summary="Davao City web developer with three years of WordPress and JavaScript work.")
    assert Validator(sample_cv, web_job).validate_cv(cv) == []


def test_invented_skill_fails(sample_cv, web_job, good_cv):
    cv = variant(good_cv, skills=good_cv.skills + ["Docker"])
    problems = Validator(sample_cv, web_job).validate_cv(cv)
    assert any("'Docker' is not in the master CV" in p for p in problems)


def test_job_required_skill_cannot_be_claimed(sample_cv, web_job, good_cv):
    # The job wants TypeScript; the CV does not have it. Mentioning it anywhere must fail.
    cv = variant(good_cv, summary="Web developer skilled in WordPress, JavaScript and TypeScript.")
    problems = Validator(sample_cv, web_job).validate_cv(cv)
    assert any("TypeScript" in p for p in problems)


def test_invented_employer_fails(sample_cv, web_job, good_cv):
    exp = good_cv.model_dump()["experience"]
    exp.append({"title": "Web Developer", "company": "Google", "dates": "2019 - 2020",
                "location": "Remote", "bullets": ["Built websites"]})
    problems = Validator(sample_cv, web_job).validate_cv(variant(good_cv, experience=exp))
    assert any("employer 'Google'" in p for p in problems)


def test_changed_dates_or_title_fail(sample_cv, web_job, good_cv):
    exp = good_cv.model_dump()["experience"]
    exp[0]["dates"] = "Jan 2019 - Present"
    exp[1]["title"] = "IT Manager"
    problems = Validator(sample_cv, web_job).validate_cv(variant(good_cv, experience=exp))
    assert sum("must match the master CV exactly" in p for p in problems) == 2


def test_invented_metric_fails(sample_cv, web_job, good_cv):
    exp = good_cv.model_dump()["experience"]
    exp[0]["bullets"][0] = "Built and maintained 25 WordPress websites, growing client traffic by 200%"
    problems = Validator(sample_cv, web_job).validate_cv(variant(good_cv, experience=exp))
    assert any("'25'" in p for p in problems) and any("'200%'" in p for p in problems)


def test_invented_years_of_experience_fail(sample_cv, web_job, good_cv):
    problems = Validator(sample_cv, web_job).validate_cv(
        variant(good_cv, summary="Web developer with five years of WordPress experience."))
    assert any("'five'" in p for p in problems)


def test_invented_bullet_fails(sample_cv, web_job, good_cv):
    exp = good_cv.model_dump()["experience"]
    exp[0]["bullets"].append("Led a cross-functional squad delivering enterprise mobile banking platforms")
    problems = Validator(sample_cv, web_job).validate_cv(variant(good_cv, experience=exp))
    assert any("not traceable" in p for p in problems)


def test_invented_certification_and_project_fail(sample_cv, web_job, good_cv):
    cv = variant(good_cv, certifications=["CompTIA A+"],
                 projects=[{"name": "E-commerce Platform", "bullets": ["Built a store"]}])
    problems = Validator(sample_cv, web_job).validate_cv(cv)
    assert any("'CompTIA A+' is not in the master CV" in p for p in problems)
    assert any("'E-commerce Platform' is not a project" in p for p in problems)


def test_unknown_organization_in_text_fails(sample_cv, web_job, good_cv):
    problems = Validator(sample_cv, web_job).validate_cv(
        variant(good_cv, summary="Web developer who interned at Accenture Philippines."))
    assert any("Accenture" in p for p in problems)


def test_too_long_fails(sample_cv, web_job, good_cv):
    exp = good_cv.model_dump()["experience"]
    exp[0]["bullets"] = exp[0]["bullets"] * 60
    problems = Validator(sample_cv, web_job, max_pages=1).validate_cv(variant(good_cv, experience=exp))
    assert any(p.startswith("length") for p in problems)


# ---------- cover letter ----------

def letter(salutation="Dear Hiring Team at Acme Web Studio,", paragraphs=None) -> CoverLetter:
    return CoverLetter(salutation=salutation, paragraphs=paragraphs or [
        "I am applying for the Junior Web Developer role at Acme Web Studio. I work as a Web Developer "
        "at Mindanao Digital Solutions in Davao City.",
        "There I built and maintained 15 WordPress websites and cut average page load time by 40%.",
        "I would welcome a conversation about your team. Thank you for your time.",
    ])


def test_letter_passes(sample_cv, web_job):
    assert Validator(sample_cv, web_job).validate_letter(letter(), 250) == []


def test_letter_name_only_if_in_posting(sample_cv, web_job):
    v = Validator(sample_cv, web_job)
    assert v.validate_letter(letter("Dear Jamie Reyes,"), 250) == []      # name is in the posting
    assert any("salutation" in p for p in v.validate_letter(letter("Dear Ms. Johnson,"), 250))


def test_letter_cliches_length_and_fabrication(sample_cv, web_job):
    v = Validator(sample_cv, web_job)
    paras = letter().paragraphs
    assert any("cliché" in p for p in v.validate_letter(letter(paragraphs=[paras[0] + " I am a team player.", *paras[1:]]), 250))
    assert any(p.startswith("length") for p in v.validate_letter(letter(), 30))
    bad = [paras[0], "I also have strong TypeScript and Docker experience from 4 years at Google.", paras[2]]
    problems = v.validate_letter(letter(paragraphs=bad), 250)
    assert any("TypeScript" in p for p in problems) and any("Docker" in p for p in problems)
    assert any("'4'" in p for p in problems) and any("Google" in p for p in problems)


# ---------- pipeline behaviour ----------

def _prepare(mock_ctx):
    fetch_jobs(mock_ctx)
    score_jobs(mock_ctx)


def test_tailor_end_to_end_mock(mock_ctx):
    _prepare(mock_ctx)
    counts = tailor_jobs(mock_ctx, pdf=False)
    assert counts == {"tailored": 2, "failed": 0}
    for job in db.list_jobs(mock_ctx.conn, statuses=[JobStatus.TAILORED]):
        out = mock_ctx.output_dir / job.output_dir.split("\\")[-1].split("/")[-1]
        assert (out / "cv.docx").exists() and (out / "cover_letter.docx").exists()
        data = json.loads((out / "job.json").read_text(encoding="utf-8"))
        assert data["job"]["company"] == job.company and data["tailored_cv"]["skills"]
        text = "\n".join(p.text for p in Document(out / "cv.docx").paragraphs)
        assert "Maria Santos" in text and "Experience" in text and "Education" in text
        assert not Document(out / "cv.docx").tables           # ATS: no tables


def test_fabrication_retried_then_accepted(mock_ctx, sample_cv, sample_jobs):
    _prepare(mock_ctx)
    fake = MockLLM()._tailor(sample_jobs[0], sample_cv)
    fake["skills"] = fake["skills"] + ["Kubernetes"]
    mock_ctx._llm = MockLLM(queue={"tailor": [json.dumps(fake)]})   # 1st reply fabricated, 2nd generated
    acme = [j for j in db.list_jobs(mock_ctx.conn) if j.company == "Acme Web Studio"][0]
    assert tailor_jobs(mock_ctx, job_id=acme.id, pdf=False) == {"tailored": 1, "failed": 0}
    tailor_calls = [c for c in mock_ctx._llm.calls if c["task"] == "tailor"]
    assert len(tailor_calls) == 2
    assert "Kubernetes" in tailor_calls[1]["messages"][-1]["content"]


def test_fabrication_twice_marks_job_failed(mock_ctx, sample_cv, sample_jobs):
    _prepare(mock_ctx)
    fake = MockLLM()._tailor(sample_jobs[0], sample_cv)
    fake["certifications"] = ["AWS Certified Solutions Architect"]
    mock_ctx._llm = MockLLM(queue={"tailor": [json.dumps(fake), json.dumps(fake)]})
    acme = [j for j in db.list_jobs(mock_ctx.conn) if j.company == "Acme Web Studio"][0]
    assert tailor_jobs(mock_ctx, job_id=acme.id, pdf=False) == {"tailored": 0, "failed": 1}
    job = db.get_job(mock_ctx.conn, acme.id)
    assert job.status == JobStatus.FAILED and "AWS Certified" in job.notes

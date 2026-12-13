"""Phase 3: JSON handling, pydantic validation, retry-once, scoring statuses."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from jobpilot import db
from jobpilot.cv_parser import parse_master_cv
from jobpilot.llm import LLMError, LLMRefusal, Usage, complete_json, strip_fences
from jobpilot.main import TEMPLATE_CV
from jobpilot.mock_llm import MockLLM
from jobpilot.models import FitScore, JobStatus
from jobpilot.pipeline import CVNotReady, fetch_jobs, score_jobs

GOOD = {"score": 80, "matched_skills": ["A"], "missing_skills": [], "red_flags": [],
        "reasoning": "ok", "recommendation": "apply"}


def test_strip_fences():
    assert json.loads(strip_fences('```json\n{"a": 1}\n```')) == {"a": 1}
    assert json.loads(strip_fences('Here you go:\n{"a": {"b": 2}}\nThanks')) == {"a": {"b": 2}}
    assert json.loads(strip_fences('{"a": 1}')) == {"a": 1}


def test_fitscore_validation():
    FitScore.model_validate(GOOD)
    with pytest.raises(ValidationError):
        FitScore.model_validate({**GOOD, "score": 120})
    with pytest.raises(ValidationError):
        FitScore.model_validate({**GOOD, "recommendation": "definitely"})
    with pytest.raises(ValidationError):
        FitScore.model_validate({k: v for k, v in GOOD.items() if k != "reasoning"})


def test_complete_json_retries_once_then_succeeds():
    llm = MockLLM(queue={"score": ["not json at all", "```json\n" + json.dumps(GOOD) + "\n```"]})
    out = complete_json(llm, FitScore, task="score", system="s", user="u")
    assert out.score == 80
    assert len(llm.calls) == 2
    # The retry tells the model what was wrong.
    assert "rejected" in llm.calls[1]["messages"][-1]["content"]


def test_complete_json_gives_up_after_two_attempts():
    llm = MockLLM(queue={"score": ["{bad", json.dumps({**GOOD, "score": 500})]})
    with pytest.raises(LLMError):
        complete_json(llm, FitScore, task="score", system="s", user="u")
    assert len(llm.calls) == 2


def test_usage_cost():
    u = Usage()
    u.add("claude-sonnet-5-5", SimpleNamespace(input_tokens=1_000_000, output_tokens=100_000,
                                               cache_read_input_tokens=0, cache_creation_input_tokens=0))
    assert u.cost_usd == pytest.approx(3.0)
    assert u.calls == 1


def test_mock_scoring_sets_statuses(mock_ctx):
    fetch_jobs(mock_ctx)
    counts = score_jobs(mock_ctx)
    assert counts == {"scored": 2, "low_fit": 1, "errors": 0}
    by_company = {j.company: j for j in db.list_jobs(mock_ctx.conn)}
    assert by_company["Acme Web Studio"].status == JobStatus.SCORED
    assert by_company["GrowthLab Asia"].status == JobStatus.LOW_FIT
    row = db.get_job_row(mock_ctx.conn, by_company["Southpoint BPO Inc."].id)
    assert "CompTIA A+" in row["missing_skills"]


def test_refusal_marks_job_failed(mock_ctx):
    class RefusingLLM(MockLLM):
        def complete(self, **kw):
            raise LLMRefusal("model declined (test)")

    fetch_jobs(mock_ctx)
    mock_ctx._llm = RefusingLLM()
    counts = score_jobs(mock_ctx, limit=1)
    assert counts["errors"] == 1
    assert len(db.list_jobs(mock_ctx.conn, statuses=[JobStatus.FAILED])) == 1


def test_scoring_refuses_unfilled_cv(ctx):
    ctx._cv = parse_master_cv(TEMPLATE_CV.read_text(encoding="utf-8"))
    with pytest.raises(CVNotReady):
        score_jobs(ctx)

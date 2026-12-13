"""LLM fit scoring: how well does a job match the master CV? Honest, gap-penalizing scores."""
from __future__ import annotations

import re

from .cv_parser import MasterCV
from .llm import LLMClient, complete_json
from .models import FitScore, Job

MAX_DESCRIPTION_CHARS = 12000

SCORING_SYSTEM = """You are a strict, honest recruiter screening one job posting against one candidate's CV.

Score how well the candidate fits the job from 0 to 100:
- 85-100: meets essentially all requirements with direct, demonstrated experience.
- 70-84: meets the core requirements; a few nice-to-haves missing.
- 50-69: partial fit; one or more core requirements missing or only loosely related.
- 0-49: poor fit (different field, much more seniority or experience required, key skills absent).

Rules:
- Judge only from the CV below. Never assume skills, tools, years or credentials the CV does not show.
- Penalize real gaps: required years of experience, required certifications, required tools, language
  or location requirements the candidate does not meet. Do not inflate the score to be encouraging.
- matched_skills: requirements of the job the CV clearly shows (use the job's wording where accurate).
- missing_skills: requirements or strong preferences of the job the CV does not show. Short names
  such as "Google Ads" or "CompTIA A+", one per item.
- red_flags: problems with the posting or the fit (e.g. unpaid trial work, requires relocation or
  on-site outside the candidate's area, asks for payment, vague company, timezone conflict).
- recommendation: "apply" if score >= 70 and no serious red flag, "maybe" for 50-69 or minor
  concerns, otherwise "skip".
- reasoning: 2-4 plain sentences explaining the score.

Reply with ONE JSON object and nothing else, exactly this shape:
{"score": 0, "matched_skills": [], "missing_skills": [], "red_flags": [], "reasoning": "", "recommendation": "apply"}

The candidate is based in Davao City, Philippines and is open to local, hybrid (Davao) and remote roles.

<candidate_cv>
{cv}
</candidate_cv>"""


def cv_for_prompt(cv: MasterCV) -> str:
    return re.sub(r"<!--.*?-->", "", cv.raw, flags=re.S).strip()


def job_for_prompt(job: Job) -> str:
    desc = job.description
    if len(desc) > MAX_DESCRIPTION_CHARS:
        desc = desc[:MAX_DESCRIPTION_CHARS] + "\n[description truncated]"
    return (f"<job>\nTitle: {job.title}\nCompany: {job.company}\nLocation: {job.location or 'not stated'}\n"
            f"Source: {job.source}\nURL: {job.url}\n\n{desc}\n</job>")


def score_job(llm: LLMClient, cv: MasterCV, job: Job, effort: str = "low") -> FitScore:
    return complete_json(
        llm, FitScore,
        task="score",
        system=SCORING_SYSTEM.replace("{cv}", cv_for_prompt(cv)),
        user=f"Score this job for the candidate.\n\n{job_for_prompt(job)}",
        effort=effort,
        max_tokens=4000,
        meta={"job": job, "cv": cv},
    )

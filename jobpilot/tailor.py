"""LLM CV tailoring, checked by the no-fabrication validator."""
from __future__ import annotations

from .cv_parser import MasterCV
from .llm import LLMClient, complete_json
from .models import Job, TailoredCV
from .scorer import cv_for_prompt, job_for_prompt
from .validator import WORDS_PER_PAGE, Validator

TAILOR_SYSTEM = """You tailor a candidate's CV to one job posting. You are an editor, not an author.

ABSOLUTE RULES:
1. Use only facts present in the master CV below. Every skill, tool, employer, job title, date,
   degree, certification, number and achievement you output must already be in the master CV.
2. You may: reorder sections, entries and bullets; rewrite the summary; reword bullets for clarity;
   leave out less relevant content; mirror the job's keywords ONLY where they truthfully describe
   what the master CV already says (e.g. "version control" for Git).
3. Never add skills, experience, tools, metrics, responsibilities or credentials the candidate does
   not have, even if the job requires them. If the job needs something missing, leave it out.
4. Copy each experience entry's title, company and dates exactly as written in the master CV.
5. Skills must be copied from the master CV's Skills section (same names), ordered by relevance.
6. Project names and certification names must be copied exactly from the master CV.
7. Keep every number exactly as in the master CV. Do not round, estimate or add numbers.
8. Keep it within {max_pages} page(s): about {max_words} words total across summary, skills and bullets.

OUTPUT: one JSON object, no markdown, no commentary, exactly this shape:
{
  "summary": "2-4 sentences, rewritten for this job, using only master CV facts",
  "skills": ["most relevant skill first", "..."],
  "experience": [{"title": "", "company": "", "dates": "", "location": "", "bullets": [""]}],
  "projects": [{"name": "", "bullets": [""]}],
  "certifications": ["exact certification name"],
  "achievements": ["achievement as in the master CV"]
}

<master_cv>
{cv}
</master_cv>"""


def tailor_cv(llm: LLMClient, cv: MasterCV, job: Job, *, fit_notes: str = "", max_pages: int = 2,
              effort: str = "medium") -> TailoredCV:
    validator = Validator(cv, job, max_pages=max_pages)
    system = (TAILOR_SYSTEM.replace("{max_pages}", str(max_pages))
              .replace("{max_words}", str(WORDS_PER_PAGE * max_pages - 50))
              .replace("{cv}", cv_for_prompt(cv)))
    user = (f"Tailor the CV for this job.\n\n{job_for_prompt(job)}\n\n"
            f"{fit_notes}\n\nRemember: if the job asks for something the master CV does not show, omit it.")
    return complete_json(llm, TailoredCV, task="tailor", system=system, user=user, effort=effort,
                         max_tokens=8000, extra_check=validator.validate_cv, meta={"job": job, "cv": cv})

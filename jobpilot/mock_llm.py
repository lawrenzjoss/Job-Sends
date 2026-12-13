"""Offline stand-in for Claude, used by --mock and the tests. No network, no cost.

- score: canned replies from tests/fixtures/mock_llm/score/<company-slug>.json, or a simple
  keyword-overlap estimate for unknown jobs.
- tailor / cover_letter: built only from the master CV, so they always pass the validator.
- Tests can queue exact replies per task (e.g. a fabricated CV) with `queue`.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict

from .context import FIXTURES_DIR
from .cv_parser import MasterCV
from .llm import Usage
from .models import Job

CANNED_DIR = FIXTURES_DIR / "mock_llm"


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _mentions(text: str, phrase: str) -> bool:
    base = re.sub(r"\s*\(.*?\)", "", phrase).strip()
    return bool(base) and re.search(rf"(?<![A-Za-z0-9]){re.escape(base.lower())}(?![A-Za-z0-9])",
                                    text.lower()) is not None


class MockLLM:
    def __init__(self, queue: dict[str, list[str]] | None = None):
        self.usage = Usage()
        self.queue: dict[str, list[str]] = defaultdict(list, {k: list(v) for k, v in (queue or {}).items()})
        self.calls: list[dict] = []

    def complete(self, *, task: str, system: str, messages: list[dict], effort: str,
                 max_tokens: int, meta: dict | None = None) -> str:
        meta = meta or {}
        self.calls.append({"task": task, "messages": messages, "meta": meta})
        self.usage.calls += 1
        self.usage.input_tokens += (len(system) + sum(len(str(m["content"])) for m in messages)) // 4
        if self.queue[task]:
            reply = self.queue[task].pop(0)
        else:
            reply = json.dumps(getattr(self, f"_{task}")(meta["job"], meta["cv"]))
        self.usage.output_tokens += len(reply) // 4
        return reply

    # ---- generators ----
    def _score(self, job: Job, cv: MasterCV) -> dict:
        canned = CANNED_DIR / "score" / f"{slug(job.company)}.json"
        if canned.exists():
            return json.loads(canned.read_text(encoding="utf-8"))
        matched = [s for s in cv.all_skills if _mentions(job.description + " " + job.title, s)]
        score = min(95, 35 + 8 * len(matched))
        return {"score": score, "matched_skills": matched, "missing_skills": [], "red_flags": [],
                "reasoning": f"Mock estimate from {len(matched)} CV skills found in the posting.",
                "recommendation": "apply" if score >= 70 else "maybe" if score >= 50 else "skip"}

    def _tailor(self, job: Job, cv: MasterCV) -> dict:
        text = f"{job.title}\n{job.description}"
        relevant = lambda s: _mentions(text, s)  # noqa: E731
        skills = sorted(cv.all_skills, key=lambda s: not relevant(s))
        experience = []
        for e in cv.experience:
            bullets = sorted(e.bullets, key=lambda b: -sum(relevant(s) for s in cv.all_skills if s in b))
            experience.append({"title": e.get(0), "company": e.get(1), "dates": e.get(2),
                               "location": e.get(3), "bullets": bullets})
        return {
            "summary": cv.summary,
            "skills": skills,
            "experience": experience,
            "projects": [{"name": p.get(0), "bullets": p.bullets} for p in cv.projects],
            "certifications": cv.certification_names,
            "achievements": cv.achievements,
        }

    def _cover_letter(self, job: Job, cv: MasterCV) -> dict:
        text = f"{job.title}\n{job.description}"
        matched = [s for s in cv.all_skills if _mentions(text, s)][:4] or cv.all_skills[:3]
        current = cv.experience[0] if cv.experience else None
        role = f"{current.get(0)} at {current.get(1)}" if current else "a professional"
        proof = current.bullets[0].rstrip(".") if current and current.bullets else ""
        title = re.sub(r"\s*\(.*?\)", "", job.title).strip()
        return {
            "salutation": f"Dear Hiring Team at {job.company},",
            "paragraphs": [
                f"I am applying for the {title} position at {job.company}. I currently work as {role}, "
                f"based in {cv.contact.get('location', 'the Philippines')}.",
                f"In my current role I {proof[0].lower() + proof[1:] if proof else 'deliver reliable work'}. "
                f"The skills your posting asks for that I use day to day include {', '.join(matched)}.",
                "I would welcome the chance to discuss how I can help your team. Thank you for your time.",
            ],
            "sign_off": "Sincerely,",
        }

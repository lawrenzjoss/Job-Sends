"""LLM cover letter, checked by the same no-fabrication validator plus length/cliché/name rules."""
from __future__ import annotations

from .config import StyleConfig
from .cv_parser import MasterCV
from .llm import LLMClient, complete_json
from .models import CoverLetter, Job
from .scorer import cv_for_prompt, job_for_prompt
from .validator import CLICHES, Validator

LETTER_SYSTEM = """You write a short cover letter for one candidate and one job.

RULES:
1. Use only facts in the master CV below. Never invent experience, skills, tools, numbers,
   employers or credentials. If the job needs something the candidate lacks, do not claim it
   (you may simply not mention it).
2. Address it to the company. Use a person's name ONLY if that name appears in the job posting;
   otherwise write "Dear Hiring Team at <Company>,".
3. Make 2 or 3 concrete matches between the job's requirements and the candidate's real background
   (specific roles, projects or results from the master CV).
4. Under {max_words} words in total across the paragraphs. 3 or 4 paragraphs.
5. Tone: {tone}. Plain, specific sentences. No clichés, and none of these phrases: {cliches}.
6. Do not include addresses, the date or the signature name; those are added automatically.

OUTPUT: one JSON object, no markdown, no commentary:
{"salutation": "Dear ...,", "paragraphs": ["...", "..."], "sign_off": "Sincerely,"}

<master_cv>
{cv}
</master_cv>"""


def write_cover_letter(llm: LLMClient, cv: MasterCV, job: Job, style: StyleConfig, *,
                       fit_notes: str = "", effort: str = "medium") -> CoverLetter:
    validator = Validator(cv, job)
    system = (LETTER_SYSTEM.replace("{max_words}", str(style.cover_letter_max_words))
              .replace("{tone}", style.cover_letter_tone)
              .replace("{cliches}", "; ".join(f'"{c}"' for c in CLICHES))
              .replace("{cv}", cv_for_prompt(cv)))
    user = f"Write the cover letter for this job.\n\n{job_for_prompt(job)}\n\n{fit_notes}"
    return complete_json(
        llm, CoverLetter, task="cover_letter", system=system, user=user, effort=effort, max_tokens=4000,
        extra_check=lambda letter: validator.validate_letter(letter, style.cover_letter_max_words),
        meta={"job": job, "cv": cv},
    )

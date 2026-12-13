"""Pydantic models: jobs, statuses, and every structured LLM output."""
from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class JobStatus(str, Enum):
    FOUND = "found"
    FILTERED_OUT = "filtered_out"
    SCORED = "scored"
    LOW_FIT = "low_fit"
    TAILORED = "tailored"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REJECTED = "rejected"            # you skipped it
    SENT = "sent"
    MANUAL = "manual"                # no contact email: apply yourself with the ready files
    FAILED = "failed"
    # Outcomes you set by hand after sending (python -m jobpilot status <id> <status>)
    REPLIED = "replied"
    INTERVIEW = "interview"
    OFFER = "offer"
    EMPLOYER_REJECTED = "employer_rejected"


MANUAL_OUTCOMES = {
    JobStatus.REPLIED, JobStatus.INTERVIEW, JobStatus.OFFER, JobStatus.EMPLOYER_REJECTED,
    JobStatus.REJECTED, JobStatus.MANUAL, JobStatus.SENT,
}


class Job(BaseModel):
    """A normalized job posting, whatever source it came from."""

    id: int | None = None
    source: str
    url: str
    company: str
    title: str
    location: str = ""
    description: str = ""
    contact_email: str | None = None
    posted_at: str | None = None      # ISO date/time string if known
    found_at: str | None = None
    fit_score: int | None = None
    fit_reasoning: str | None = None
    status: JobStatus = JobStatus.FOUND
    output_dir: str | None = None
    applied_at: str | None = None
    notes: str | None = None

    @field_validator("company", "title")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("must not be empty")
        return v


# ---------- LLM outputs ----------

class FitScore(BaseModel):
    score: int = Field(ge=0, le=100)
    matched_skills: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    red_flags: list[str] = Field(default_factory=list)
    reasoning: str
    recommendation: Literal["apply", "maybe", "skip"]


class TailoredExperience(BaseModel):
    title: str
    company: str
    dates: str
    location: str = ""
    bullets: list[str] = Field(default_factory=list)


class TailoredProject(BaseModel):
    name: str
    bullets: list[str] = Field(default_factory=list)


class TailoredCV(BaseModel):
    """What the tailoring step may change. Contact and education are copied verbatim."""

    summary: str
    skills: list[str] = Field(min_length=1)
    experience: list[TailoredExperience] = Field(default_factory=list)
    projects: list[TailoredProject] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)
    achievements: list[str] = Field(default_factory=list)


class CoverLetter(BaseModel):
    salutation: str                   # e.g. "Dear Hiring Team at Acme,"
    paragraphs: list[str] = Field(min_length=2, max_length=5)
    sign_off: str = "Sincerely,"

    def word_count(self) -> int:
        return sum(len(p.split()) for p in self.paragraphs)

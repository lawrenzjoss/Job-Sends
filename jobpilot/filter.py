"""Cheap, offline prefilter (keywords, excluded keywords, location, age) run before any LLM call."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from .config import SearchConfig
from .models import Job

REMOTE_WORDS = re.compile(r"\b(remote|work from home|wfh|telecommute|distributed|fully remote|100% remote)\b", re.I)
# Regions that include someone working from the Philippines.
OPEN_REGIONS = re.compile(
    r"\b(worldwide|anywhere|global|globally|international|apac|asia|asia[- ]pacific|southeast asia|sea|"
    r"philippines|ph|manila|cebu|davao|mindanao|gmt\s*\+\s*[5-9]|utc\s*\+\s*[5-9]|pht)\b", re.I)


@dataclass
class FilterResult:
    keep: bool
    reason: str


def _contains(text: str, phrase: str) -> bool:
    """Case-insensitive phrase match on word boundaries ('IT support' does not match 'bit support')."""
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(phrase.lower())}(?![A-Za-z0-9])", text.lower()) is not None


def location_ok(job: Job, locations: list[str]) -> tuple[bool, str]:
    loc = f"{job.location} {job.title}".strip()
    wants_remote = any(l.lower() == "remote" for l in locations)
    for l in locations:
        if l.lower() != "remote" and _contains(loc, l):
            return True, f"location matches {l}"
    if wants_remote and (REMOTE_WORDS.search(loc) or not job.location.strip()):
        # Remote: keep only if not restricted to regions that exclude the Philippines.
        remainder = REMOTE_WORDS.sub(" ", job.location)
        remainder = re.sub(r"[^A-Za-z0-9+ ]", " ", remainder).strip()
        if not remainder or OPEN_REGIONS.search(remainder):
            return True, "remote, open to your region"
        return False, f"remote but restricted to: {remainder}"
    return False, f"location not wanted: {job.location or 'unknown'}"


ABBREVIATIONS = {"senior": ["sr", "snr"], "junior": ["jr"], "manager": ["mgr"]}


def _count(text: str, phrase: str) -> int:
    return len(re.findall(rf"(?<![A-Za-z0-9]){re.escape(phrase.lower())}(?![A-Za-z0-9])", text.lower()))


def keyword_match(job: Job, keywords: list[str], title_only: list[str] | None = None) -> str | None:
    """A keyword counts if it is in the title, or appears at least twice in the description.

    One passing mention ("work with our digital marketing team") is not enough to be relevant.
    """
    for kw in keywords:
        if _contains(job.title, kw) or _count(job.description, kw) >= 2:
            return kw
    for kw in title_only or []:
        if _contains(job.title, kw):
            return kw
    return None


def prefilter(job: Job, cfg: SearchConfig, today: date | None = None) -> FilterResult:
    for kw in cfg.exclude_keywords:
        # Excluded words are checked in the TITLE ("Senior Developer", "Sr. Developer"). Phrases
        # with a digit ("10+ years") are also checked in the description.
        variants = [kw, *ABBREVIATIONS.get(kw.lower(), [])]
        if any(_contains(job.title, v) for v in variants) or (
                re.search(r"\d", kw) and _contains(job.description, kw)):
            return FilterResult(False, f"excluded keyword: {kw}")

    if (cfg.keywords or cfg.title_only_keywords) and not keyword_match(job, cfg.keywords, cfg.title_only_keywords):
        return FilterResult(False, "no search keyword matched")

    ok, why = location_ok(job, cfg.locations)
    if not ok:
        return FilterResult(False, why)

    if job.posted_at and cfg.max_age_days:
        try:
            posted = date.fromisoformat(job.posted_at[:10])
            if posted < (today or date.today()) - timedelta(days=cfg.max_age_days):
                return FilterResult(False, f"older than {cfg.max_age_days} days")
        except ValueError:
            pass
    return FilterResult(True, why)

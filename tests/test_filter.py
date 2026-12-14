"""Prefilter: keywords, excluded keywords, location, age."""
from __future__ import annotations

from datetime import date

from jobpilot.config import SearchConfig
from jobpilot.filter import prefilter
from jobpilot.models import Job

CFG = SearchConfig(
    keywords=["web developer", "software developer", "IT support", "digital marketing"],
    exclude_keywords=["senior", "10+ years", "principal"],
    locations=["Davao", "Philippines", "Remote"],
    max_age_days=30,
)
TODAY = date(2026, 12, 13)


def job(title="Web Developer", location="Remote", description="", posted_at=None) -> Job:
    return Job(source="t", url="https://x/1", company="Acme", title=title, location=location,
               description=description, posted_at=posted_at)


def check(j: Job) -> bool:
    return prefilter(j, CFG, today=TODAY).keep


def test_keyword_required():
    assert check(job(title="Web Developer"))
    assert check(job(title="Helpdesk Technician",
                     description="Provide IT support to staff. Two years of IT support experience."))
    assert not check(job(title="Accountant", description="bookkeeping"))


def test_single_description_mention_is_not_enough():
    assert not check(job(title="Account Executive", description="Work with our digital marketing team."))


def test_keyword_word_boundaries():
    assert not check(job(title="Analyst", description="a bit support of the team"))


def test_excluded_keyword_in_title():
    assert not check(job(title="Senior Web Developer"))
    assert not check(job(title="Principal Software Developer"))
    assert not check(job(title="Sr. Web Developer"))


def test_excluded_word_in_description_is_ignored_but_years_phrase_is_not():
    assert check(job(description="You will learn from senior engineers. Web developer role."))
    assert not check(job(description="Web developer with 10+ years experience"))


def test_location_local_and_philippines():
    assert check(job(location="Davao City, Philippines (Hybrid)"))
    assert check(job(location="Makati, Philippines"))
    assert not check(job(location="Singapore (on-site)"))


def test_remote_regions():
    assert check(job(location="Remote - Worldwide"))
    assert check(job(location="Remote - Anywhere in the World"))
    assert check(job(location="Remote (APAC)"))
    assert check(job(location="Remote"))
    assert check(job(location="Remote - Philippines"))
    assert not check(job(location="Remote - USA Only"))
    assert not check(job(location="Remote - Europe"))


def test_age_limit():
    assert check(job(posted_at="2026-12-01"))
    assert not check(job(posted_at="2026-10-01"))


def test_fixture_jobs_pass(sample_jobs):
    assert all(check(j) for j in sample_jobs)


def test_title_only_keywords():
    cfg = SearchConfig(keywords=["virtual assistant"], title_only_keywords=["salesforce", "excel"],
                       exclude_keywords=[], locations=["Remote"])
    assert prefilter(job(title="Salesforce Admin Assistant"), cfg, today=TODAY).keep
    sales = job(title="Account Executive", description="Use Salesforce daily. Salesforce and Excel skills.")
    assert not prefilter(sales, cfg, today=TODAY).keep

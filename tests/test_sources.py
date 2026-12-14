"""Job sources, parsed from canned responses (no network)."""
from __future__ import annotations

import json

from jobpilot import db
from jobpilot.config import CareerPage
from jobpilot.models import JobStatus
from jobpilot.pipeline import fetch_jobs
from jobpilot.sources.base import extract_contact_email, html_to_text, parse_date
from jobpilot.sources.career_pages import CareerPagesSource, extract_jobpostings
from jobpilot.sources.email_alerts import clean_url, parse_alert_html
from jobpilot.sources.remoteok import RemoteOKSource
from jobpilot.sources.remotive import RemotiveSource
from jobpilot.sources.weworkremotely import WeWorkRemotelySource


class FakeResp:
    def __init__(self, body, status=200):
        self._body = body
        self.status_code = status

    def json(self):
        return self._body if not isinstance(self._body, (str, bytes)) else json.loads(self._body)

    @property
    def text(self):
        return self._body if isinstance(self._body, str) else json.dumps(self._body)

    @property
    def content(self):
        return self.text.encode()

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    def __init__(self, routes: dict):
        self.routes = routes
        self.calls: list[str] = []

    def get(self, url, params=None, timeout=None):
        self.calls.append(url)
        for prefix, body in self.routes.items():
            if url.startswith(prefix):
                return body if isinstance(body, FakeResp) else FakeResp(body)
        return FakeResp("", 404)


# ---------- helpers ----------

def test_extract_contact_email():
    assert extract_contact_email("Send your CV to jobs@acme.example.com today") == "jobs@acme.example.com"
    assert extract_contact_email("no-reply@x.com. Apply: hr@acme.ph") == "hr@acme.ph"
    assert extract_contact_email("logo@2x.png and nothing else") is None
    assert extract_contact_email("email careers [at] acme [dot] com") == "careers@acme.com"
    assert extract_contact_email("") is None
    # Footer addresses with no apply wording nearby are not application emails.
    assert extract_contact_email("Report vulnerabilities to securityreporting@carrot.com") is None
    assert extract_contact_email("Questions? Write to info@acme.com. We are a great team.") is None


def test_html_to_text_and_dates():
    assert html_to_text("<p>Hello</p><ul><li>One</li><li>Two</li></ul>") == "Hello\n- One\n- Two"
    assert parse_date("Tue, 10 Dec 2026 08:00:00 +0000") == "2026-12-10"
    assert parse_date("2026-12-09T10:00:00") == "2026-12-09"
    assert parse_date(1797465600) is not None
    assert parse_date("garbage") is None


# ---------- job boards ----------

def test_remotive(settings):
    body = {"jobs": [{"url": "https://remotive.com/j/1", "company_name": "Acme", "title": "Web Developer",
                      "candidate_required_location": "Worldwide", "description": "<p>Build sites</p>",
                      "publication_date": "2026-12-10T00:00:00"}]}
    settings.config.source_options.remotive_categories = ["software-dev"]
    jobs = RemotiveSource(settings, FakeSession({"https://remotive.com": body})).fetch()
    assert len(jobs) == 1
    assert jobs[0].location == "Remote - Worldwide" and jobs[0].description == "Build sites"


def test_remoteok_skips_legal_notice(settings):
    body = [{"legal": "notice"},
            {"id": 9, "position": "IT Support", "company": "Beta", "location": "",
             "description": "<b>Help</b>", "tags": ["support"], "date": "2026-12-11T00:00:00+00:00",
             "url": "https://remoteok.com/remote-jobs/9"}]
    jobs = RemoteOKSource(settings, FakeSession({"https://remoteok.com": body})).fetch()
    assert [j.title for j in jobs] == ["IT Support"]
    assert "Remote OK" in jobs[0].description


def test_weworkremotely(settings):
    rss = """<?xml version="1.0"?><rss version="2.0"><channel><title>WWR</title>
      <item><title>Gamma Ltd: Software Developer</title><region>Anywhere in the World</region>
      <link>https://weworkremotely.com/remote-jobs/gamma-dev</link>
      <description>&lt;p&gt;Python role&lt;/p&gt;</description>
      <pubDate>Wed, 09 Dec 2026 10:00:00 +0000</pubDate></item></channel></rss>"""
    settings.config.source_options.weworkremotely_feeds = ["https://weworkremotely.com/x.rss"]
    jobs = WeWorkRemotelySource(settings, FakeSession({"https://weworkremotely.com": rss})).fetch()
    assert len(jobs) == 1
    assert (jobs[0].company, jobs[0].title) == ("Gamma Ltd", "Software Developer")
    assert jobs[0].posted_at == "2026-12-09"


def test_one_failing_category_does_not_stop_source(settings):
    settings.config.source_options.remotive_categories = ["a", "b"]
    sess = FakeSession({"https://remotive.com": FakeResp("", 500)})
    assert RemotiveSource(settings, sess).fetch() == []


# ---------- email alerts ----------

def test_parse_alert_html():
    html = """<table><tr><td>
      <a href="https://www.jobstreet.com.ph/job/123?utm_source=alert&jobId=123">Junior Web Developer</a><br>
      Davao Tech Hub<br>Davao City
    </td></tr><tr><td>
      <a href="https://www.linkedin.com/jobs/view/999">LinkedIn Job</a>
    </td></tr><tr><td><a href="https://www.jobstreet.com.ph/unsubscribe">Unsubscribe</a></td></tr></table>"""
    posts = parse_alert_html(html, "JobStreet <alerts@jobstreet.com>")
    assert len(posts) == 1
    p = posts[0]
    assert p["title"] == "Junior Web Developer"
    assert p["company"] == "Davao Tech Hub" and p["location"] == "Davao City"
    assert "utm_source" not in p["url"] and "jobId=123" in p["url"]


def test_clean_url():
    assert clean_url("https://a.com/job/1?utm_medium=x&id=5") == "https://a.com/job/1?id=5"


# ---------- career pages ----------

JSONLD_PAGE = """<html><head><script type="application/ld+json">
{"@context": "https://schema.org", "@type": "JobPosting", "title": "IT Support Specialist",
 "description": "<p>Help our team</p>", "datePosted": "2026-12-05",
 "hiringOrganization": {"@type": "Organization", "name": "Delta Corp"},
 "jobLocation": {"@type": "Place", "address": {"addressLocality": "Davao City", "addressCountry": "PH"}},
 "url": "https://delta.example/careers/it-support"}
</script></head><body></body></html>"""


def test_extract_jobpostings_jsonld():
    jobs = extract_jobpostings(JSONLD_PAGE, "https://delta.example/careers", "Delta")
    assert len(jobs) == 1
    j = jobs[0]
    assert (j.title, j.company, j.location) == ("IT Support Specialist", "Delta Corp", "Davao City, PH")


def test_career_pages_respects_robots(settings, monkeypatch):
    monkeypatch.setattr("jobpilot.sources.career_pages.MIN_DELAY_SECONDS", 0)
    settings.config.sources.career_pages = [CareerPage(name="Delta", url="https://delta.example/careers")]
    sess = FakeSession({
        "https://delta.example/robots.txt": FakeResp("User-agent: *\nDisallow: /careers"),
        "https://delta.example/careers": JSONLD_PAGE,
    })
    assert CareerPagesSource(settings, sess).fetch() == []
    assert "https://delta.example/careers" not in sess.calls

    sess2 = FakeSession({
        "https://delta.example/robots.txt": FakeResp("User-agent: *\nDisallow: /admin"),
        "https://delta.example/careers": JSONLD_PAGE,
    })
    assert len(CareerPagesSource(settings, sess2).fetch()) == 1


# ---------- pipeline fetch ----------

def test_mock_fetch_saves_and_dedupes(mock_ctx):
    s1 = fetch_jobs(mock_ctx)
    assert s1.new == 3 and s1.kept == 3
    acme = [j for j in db.list_jobs(mock_ctx.conn) if j.company == "Acme Web Studio"][0]
    assert acme.contact_email == "careers@acmewebstudio.example.com"
    assert acme.status == JobStatus.FOUND
    s2 = fetch_jobs(mock_ctx)
    assert s2.new == 0 and s2.duplicates == 3


def test_accommodation_and_privacy_addresses_are_not_apply_emails():
    for addr in ["reasonableaccommodations@airbnb.example.com", "accessibleinterviewing@samsara.example.com",
                 "accommodation@pagerduty.example.com", "talentdata.privacy@braze.example.com"]:
        assert extract_contact_email(f"To apply or request help, email {addr}.") is None
    assert extract_contact_email("Send your CV to jobs@acme.example.com") == "jobs@acme.example.com"

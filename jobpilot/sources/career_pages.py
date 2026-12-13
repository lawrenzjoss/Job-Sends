# Data source: company career pages YOU list in config.yaml -> sources.career_pages.
# Politeness rules: robots.txt is checked for every URL (disallowed = skipped), at most one
# request every 5 seconds per site, a descriptive User-Agent, and at most 15 postings per page.
# Prefers schema.org JobPosting JSON-LD (structured data sites publish for search engines).
# Disabled by default (empty list).
from __future__ import annotations

import json
import time
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup
from loguru import logger

from ..config import CareerPage
from ..models import Job
from .base import USER_AGENT, JobSource, html_to_text, parse_date

MIN_DELAY_SECONDS = 5.0
MAX_POSTINGS_PER_PAGE = 15
JOB_WORDS = ("job", "career", "position", "opening", "vacanc", "role")


def _iter_jsonld(soup: BeautifulSoup):
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                if "@graph" in item:
                    stack.extend(item["@graph"])
                yield item


def extract_jobpostings(html: str, page_url: str, company: str) -> list[Job]:
    """Return Jobs from schema.org JobPosting JSON-LD found in the HTML."""
    soup = BeautifulSoup(html, "html.parser")
    jobs = []
    for item in _iter_jsonld(soup):
        types = item.get("@type")
        types = types if isinstance(types, list) else [types]
        if "JobPosting" not in types:
            continue
        org = item.get("hiringOrganization") or {}
        loc = item.get("jobLocation") or {}
        if isinstance(loc, list):
            loc = loc[0] if loc else {}
        addr = (loc.get("address") or {}) if isinstance(loc, dict) else {}
        location = ", ".join(filter(None, [addr.get("addressLocality"), addr.get("addressCountry")
                                           if isinstance(addr.get("addressCountry"), str) else None]))
        if item.get("jobLocationType") == "TELECOMMUTE":
            location = f"Remote {location}".strip()
        try:
            jobs.append(Job(
                source="career_pages",
                url=item.get("url") or page_url,
                company=(org.get("name") if isinstance(org, dict) else None) or company,
                title=item.get("title") or "",
                location=location,
                description=html_to_text(item.get("description")),
                posted_at=parse_date(item.get("datePosted")),
            ))
        except ValueError:
            continue
    return jobs


class CareerPagesSource(JobSource):
    name = "career_pages"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._robots: dict[str, RobotFileParser] = {}
        self._last_hit: dict[str, float] = {}

    def fetch(self) -> list[Job]:
        jobs: list[Job] = []
        for page in self.settings.config.sources.career_pages:
            try:
                jobs.extend(self._fetch_page(page))
            except Exception as e:
                logger.warning("career_pages: {} failed: {}", page.url, e)
        return jobs

    # ---- politeness ----
    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        base = f"{parts.scheme}://{parts.netloc}"
        if base not in self._robots:
            rp = RobotFileParser()
            try:
                resp = self.session.get(base + "/robots.txt", timeout=15)
                rp.parse(resp.text.splitlines() if resp.status_code == 200 else [])
            except Exception:
                rp.parse([])   # unreachable robots.txt: treat as allowed, like most crawlers
            self._robots[base] = rp
        return self._robots[base].can_fetch(USER_AGENT, url)

    def _get(self, url: str) -> str | None:
        if not self.allowed(url):
            logger.info("career_pages: robots.txt disallows {}; skipping", url)
            return None
        host = urlsplit(url).netloc
        wait = MIN_DELAY_SECONDS - (time.monotonic() - self._last_hit.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        self._last_hit[host] = time.monotonic()
        resp = self.session.get(url, timeout=25)
        resp.raise_for_status()
        return resp.text

    # ---- extraction ----
    def _fetch_page(self, page: CareerPage) -> list[Job]:
        html = self._get(page.url)
        if html is None:
            return []
        jobs = extract_jobpostings(html, page.url, page.name)
        if jobs:
            return jobs
        out: list[Job] = []
        for link in self._posting_links(html, page)[:MAX_POSTINGS_PER_PAGE]:
            sub = self._get(link)
            if not sub:
                continue
            found = extract_jobpostings(sub, link, page.name)
            if found:
                out.extend(found)
                continue
            soup = BeautifulSoup(sub, "html.parser")
            h1 = soup.find("h1")
            main = soup.find("main") or soup.body or soup
            try:
                out.append(Job(source=self.name, url=link, company=page.name,
                               title=h1.get_text(" ", strip=True) if h1 else "",
                               description=html_to_text(str(main))[:8000]))
            except ValueError:
                continue
        return out

    def _posting_links(self, html: str, page: CareerPage) -> list[str]:
        soup = BeautifulSoup(html, "html.parser")
        anchors = soup.select(page.link_selector) if page.link_selector else soup.find_all("a", href=True)
        host = urlsplit(page.url).netloc
        links: list[str] = []
        for a in anchors:
            href = a.get("href")
            if not href:
                continue
            full = urljoin(page.url, href).split("#")[0]
            if urlsplit(full).netloc != host or full.rstrip("/") == page.url.rstrip("/"):
                continue
            if page.link_selector or any(w in full.lower() for w in JOB_WORDS):
                if full not in links:
                    links.append(full)
        return links

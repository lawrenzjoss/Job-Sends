# Data source: We Work Remotely public RSS feeds - https://weworkremotely.com/remote-job-rss-feed
# Feeds are published for syndication; we read only the RSS (no page scraping).
from __future__ import annotations

import feedparser
from loguru import logger

from ..models import Job
from .base import JobSource, html_to_text, parse_date

DEFAULT_FEEDS = ["https://weworkremotely.com/categories/remote-programming-jobs.rss"]


class WeWorkRemotelySource(JobSource):
    name = "weworkremotely"

    def fetch(self) -> list[Job]:
        feeds = self.settings.config.source_options.weworkremotely_feeds or DEFAULT_FEEDS
        jobs: list[Job] = []
        for url in feeds:
            try:
                resp = self.session.get(url, timeout=25)
                resp.raise_for_status()
                parsed = feedparser.parse(resp.content)
            except Exception as e:
                logger.warning("weworkremotely: feed {} failed: {}", url, e)
                continue
            for entry in parsed.entries:
                job = self._to_job(entry)
                if job:
                    jobs.append(job)
        return jobs

    def _to_job(self, entry) -> Job | None:
        raw_title = entry.get("title", "")
        # WWR titles look like "Company Name: Job Title"
        company, _, title = raw_title.partition(":")
        if not title:
            company, title = "Unknown", raw_title
        region = entry.get("region") or "Anywhere in the World"
        try:
            return Job(
                source=self.name,
                url=entry.get("link") or entry.get("id"),
                company=company.strip() or "Unknown",
                title=title.strip(),
                location=f"Remote - {region}",
                description=html_to_text(entry.get("summary") or entry.get("description")),
                posted_at=parse_date(entry.get("published")),
            )
        except (ValueError, TypeError) as e:
            logger.debug("weworkremotely: skipped entry: {}", e)
            return None

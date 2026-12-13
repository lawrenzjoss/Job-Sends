# Data source: Remotive public API - https://remotive.com/api/remote-jobs
# Terms: free public API; Remotive asks clients to link back to the job URL and to not
# call it more than a few times a day (this tool calls it once per category per run).
from __future__ import annotations

from loguru import logger

from ..models import Job
from .base import JobSource, html_to_text, parse_date

API_URL = "https://remotive.com/api/remote-jobs"


class RemotiveSource(JobSource):
    name = "remotive"

    def fetch(self) -> list[Job]:
        jobs: list[Job] = []
        categories = self.settings.config.source_options.remotive_categories or [None]
        for cat in categories:
            params = {"category": cat} if cat else {}
            try:
                resp = self.session.get(API_URL, params=params, timeout=25)
                resp.raise_for_status()
                items = resp.json().get("jobs", [])
            except Exception as e:
                logger.warning("remotive: category {} failed: {}", cat, e)
                continue
            for item in items:
                job = self._to_job(item)
                if job:
                    jobs.append(job)
        return jobs

    def _to_job(self, item: dict) -> Job | None:
        try:
            return Job(
                source=self.name,
                url=item["url"],
                company=item.get("company_name") or "Unknown",
                title=item["title"],
                location="Remote - " + (item.get("candidate_required_location") or "Worldwide"),
                description=html_to_text(item.get("description")),
                posted_at=parse_date(item.get("publication_date")),
            )
        except (KeyError, ValueError) as e:
            logger.debug("remotive: skipped item: {}", e)
            return None

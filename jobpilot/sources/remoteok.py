# Data source: Remote OK public API - https://remoteok.com/api
# Terms (first element of the API response): you must link back to the Remote OK job URL
# and mention Remote OK as the source. The job URL is kept in the DB and shown in reports.
from __future__ import annotations

from loguru import logger

from ..models import Job
from .base import JobSource, html_to_text, parse_date

API_URL = "https://remoteok.com/api"


class RemoteOKSource(JobSource):
    name = "remoteok"

    def fetch(self) -> list[Job]:
        try:
            resp = self.session.get(API_URL, timeout=25)
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            logger.warning("remoteok: request failed: {}", e)
            return []
        jobs: list[Job] = []
        for item in data:
            if not isinstance(item, dict) or "position" not in item:
                continue        # first element is the legal notice
            job = self._to_job(item)
            if job:
                jobs.append(job)
        return jobs

    def _to_job(self, item: dict) -> Job | None:
        try:
            tags = ", ".join(item.get("tags") or [])
            desc = html_to_text(item.get("description"))
            if tags:
                desc = f"{desc}\n\nTags: {tags}"
            return Job(
                source=self.name,
                url=item.get("url") or f"https://remoteok.com/remote-jobs/{item['id']}",
                company=item.get("company") or "Unknown",
                title=item["position"],
                location="Remote - " + (item.get("location") or "Worldwide"),
                description=desc + "\n\n(Source: Remote OK)",
                posted_at=parse_date(item.get("date") or item.get("epoch")),
            )
        except (KeyError, ValueError) as e:
            logger.debug("remoteok: skipped item: {}", e)
            return None

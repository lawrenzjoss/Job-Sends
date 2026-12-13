# Data source: local JSON files in tests/fixtures/jobs/ (used by --mock runs and tests; no network).
from __future__ import annotations

import json
from datetime import timedelta

from ..context import FIXTURES_DIR
from ..models import Job
from .base import JobSource


class FixtureSource(JobSource):
    name = "fixture"

    def fetch(self) -> list[Job]:
        files = sorted((FIXTURES_DIR / "jobs").glob("*.json"))
        jobs = [Job.model_validate(json.loads(f.read_text(encoding="utf-8"))) for f in files]
        # Keep fixtures "fresh" so the max-age filter never drops them in future runs.
        recent = (self.settings.now().date() - timedelta(days=3)).isoformat()
        for j in jobs:
            j.posted_at = recent
        return jobs

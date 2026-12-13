from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from jobpilot.config import AppConfig, EnvSettings, Settings
from jobpilot.context import FIXTURES_DIR, make_context
from jobpilot.cv_parser import load_master_cv
from jobpilot.models import Job

# Keep the user's real .env / shell values out of tests.
for _var in ("DRY_RUN", "AUTO_SEND", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "SMTP_PASSWORD",
             "SMTP_USER", "ANTHROPIC_API_KEY", "JOBPILOT_HOME"):
    os.environ.pop(_var, None)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(root=tmp_path, config=AppConfig(), env=EnvSettings())


@pytest.fixture
def mock_settings(tmp_path: Path) -> Settings:
    return Settings(root=tmp_path, config=AppConfig(), env=EnvSettings(), mock=True)


@pytest.fixture
def ctx(settings):
    c = make_context(settings, db_path=":memory:")
    yield c
    c.conn.close()


@pytest.fixture
def mock_ctx(mock_settings):
    c = make_context(mock_settings, db_path=":memory:")
    yield c
    c.conn.close()


@pytest.fixture
def sample_cv():
    return load_master_cv(FIXTURES_DIR / "sample_master_cv.md")


@pytest.fixture
def sample_jobs() -> list[Job]:
    files = sorted((FIXTURES_DIR / "jobs").glob("*.json"))
    return [Job.model_validate(json.loads(f.read_text(encoding="utf-8"))) for f in files]

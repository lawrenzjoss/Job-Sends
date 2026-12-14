"""Load config.yaml and .env into one typed Settings object."""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class SearchConfig(BaseModel):
    keywords: list[str] = Field(default_factory=lambda: [
        "web developer", "software developer", "IT support", "digital marketing"])
    # Tool names that only count when they are in the job TITLE (a sales job that mentions
    # Salesforce twice is not a Salesforce job).
    title_only_keywords: list[str] = Field(default_factory=list)
    exclude_keywords: list[str] = Field(default_factory=lambda: ["senior", "10+ years", "principal"])
    locations: list[str] = Field(default_factory=lambda: ["Davao", "Philippines", "Remote"])
    min_fit_score: int = 70
    max_jobs_per_run: int = 30
    max_age_days: int = 30


class CareerPage(BaseModel):
    name: str
    url: str
    link_selector: str | None = None


class SourcesConfig(BaseModel):
    remotive: bool = True
    weworkremotely: bool = True
    remoteok: bool = True
    email_alerts: bool = False
    career_pages: list[CareerPage] = Field(default_factory=list)


class EmailAlertsConfig(BaseModel):
    folders: list[str] = Field(default_factory=lambda: ["JobAlerts"])
    days_back: int = 3
    mark_as_read: bool = False


class SourceOptions(BaseModel):
    remotive_categories: list[str] = Field(default_factory=lambda: ["software-dev"])
    weworkremotely_feeds: list[str] = Field(default_factory=list)


class ApplicationsConfig(BaseModel):
    daily_cap: int = 5
    require_contact_email: bool = True


class CVConfig(BaseModel):
    master_path: str = "data/master_cv.md"
    template: str = "default"
    max_pages: int = 2


class StyleConfig(BaseModel):
    cover_letter_tone: str = "professional, warm, concise"
    cover_letter_max_words: int = 250


class AppConfig(BaseModel):
    search: SearchConfig = Field(default_factory=SearchConfig)
    sources: SourcesConfig = Field(default_factory=SourcesConfig)
    email_alerts: EmailAlertsConfig = Field(default_factory=EmailAlertsConfig)
    source_options: SourceOptions = Field(default_factory=SourceOptions)
    applications: ApplicationsConfig = Field(default_factory=ApplicationsConfig)
    cv: CVConfig = Field(default_factory=CVConfig)
    style: StyleConfig = Field(default_factory=StyleConfig)


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


class EnvSettings(BaseModel):
    """Values from .env. Secrets are never printed (see `redacted()`)."""

    anthropic_api_key: str = ""
    claude_model: str = "claude-sonnet-5-5"
    claude_effort_score: str = "low"
    claude_effort_tailor: str = "medium"
    claude_refusal_fallback: bool = True
    dry_run: bool = True
    auto_send: bool = False
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    notify_email: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    imap_host: str = "imap.gmail.com"
    imap_user: str = ""
    imap_password: str = ""
    log_level: str = "INFO"
    timezone: str = "Asia/Manila"

    @classmethod
    def from_environ(cls) -> "EnvSettings":
        e = os.environ.get
        return cls(
            anthropic_api_key=e("ANTHROPIC_API_KEY", ""),
            claude_model=e("CLAUDE_MODEL") or "claude-sonnet-5-5",
            claude_effort_score=e("CLAUDE_EFFORT_SCORE") or "low",
            claude_effort_tailor=e("CLAUDE_EFFORT_TAILOR") or "medium",
            claude_refusal_fallback=_bool(e("CLAUDE_REFUSAL_FALLBACK"), True),
            # Safe defaults: DRY_RUN on, AUTO_SEND off, unless explicitly changed.
            dry_run=_bool(e("DRY_RUN"), True),
            auto_send=_bool(e("AUTO_SEND"), False),
            smtp_host=e("SMTP_HOST") or "smtp.gmail.com",
            smtp_port=int(e("SMTP_PORT") or 587),
            smtp_user=e("SMTP_USER", ""),
            smtp_password=e("SMTP_PASSWORD", ""),
            notify_email=e("NOTIFY_EMAIL") or e("SMTP_USER", ""),
            telegram_bot_token=e("TELEGRAM_BOT_TOKEN", ""),
            telegram_chat_id=e("TELEGRAM_CHAT_ID", ""),
            imap_host=e("IMAP_HOST") or "imap.gmail.com",
            imap_user=e("IMAP_USER", ""),
            imap_password=e("IMAP_PASSWORD", ""),
            log_level=e("LOG_LEVEL") or "INFO",
            timezone=e("TIMEZONE") or "Asia/Manila",
        )

    @property
    def telegram_enabled(self) -> bool:
        return bool(self.telegram_bot_token and self.telegram_chat_id)

    @property
    def smtp_enabled(self) -> bool:
        return bool(self.smtp_user and self.smtp_password)


class Settings(BaseModel):
    root: Path
    config: AppConfig
    env: EnvSettings
    mock: bool = False

    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def output_dir(self) -> Path:
        return self.root / "output"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "jobpilot.db"

    @property
    def master_cv_path(self) -> Path:
        p = Path(self.config.cv.master_path)
        return p if p.is_absolute() else self.root / p

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.env.timezone)

    def now(self) -> datetime:
        return datetime.now(self.tz)


def load_settings(
    root: Path | None = None,
    config_path: Path | None = None,
    *,
    mock: bool = False,
    force_dry_run: bool = False,
    load_env_file: bool = True,
) -> Settings:
    """Read .env (if present) and config.yaml from the project root."""
    root = Path(root or os.environ.get("JOBPILOT_HOME") or PROJECT_ROOT).resolve()
    if load_env_file:
        load_dotenv(root / ".env", override=False)
    cfg_file = Path(config_path) if config_path else root / "config.yaml"
    raw: dict = {}
    if cfg_file.exists():
        raw = yaml.safe_load(cfg_file.read_text(encoding="utf-8")) or {}
    config = AppConfig.model_validate(raw)
    env = EnvSettings.from_environ()
    if force_dry_run:
        env.dry_run = True
    return Settings(root=root, config=config, env=env, mock=mock)

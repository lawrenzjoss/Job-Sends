"""Job source plugins. Each is switched on/off in config.yaml -> sources."""
from __future__ import annotations

from ..config import Settings
from .base import JobSource


def build_sources(settings: Settings, only: str | None = None) -> list[JobSource]:
    """Instantiate the enabled sources (or just the fixture source in --mock mode)."""
    if settings.mock:
        from .fixture import FixtureSource
        return [FixtureSource(settings)]

    from .career_pages import CareerPagesSource
    from .email_alerts import EmailAlertsSource
    from .remoteok import RemoteOKSource
    from .remotive import RemotiveSource
    from .weworkremotely import WeWorkRemotelySource

    cfg = settings.config.sources
    enabled: list[tuple[bool, type[JobSource]]] = [
        (cfg.remotive, RemotiveSource),
        (cfg.weworkremotely, WeWorkRemotelySource),
        (cfg.remoteok, RemoteOKSource),
        (cfg.email_alerts, EmailAlertsSource),
        (bool(cfg.career_pages), CareerPagesSource),
    ]
    sources = [cls(settings) for on, cls in enabled if on]
    if only:
        sources = [s for s in sources if s.name == only]
    return sources

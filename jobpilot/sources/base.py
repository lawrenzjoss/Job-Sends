"""Abstract JobSource plus shared helpers: polite HTTP session, HTML-to-text, email extraction."""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from ..config import Settings
from ..models import Job

USER_AGENT = "jobpilot/0.1 (personal job-search tool; respects robots.txt)"
TIMEOUT = 25


class JobSource(ABC):
    """A plugin that returns normalized Job objects. One failing source never stops the run."""

    name: str = "base"

    def __init__(self, settings: Settings, session: requests.Session | None = None):
        self.settings = settings
        self.session = session or make_session()

    @abstractmethod
    def fetch(self) -> list[Job]:
        ...


def make_session() -> requests.Session:
    """requests session with a clear User-Agent and backoff on 429/5xx (honours Retry-After)."""
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json, text/html, */*"})
    retry = Retry(total=3, backoff_factor=2, status_forcelist=(429, 500, 502, 503, 504),
                  allowed_methods=("GET",), respect_retry_after_header=True)
    s.mount("https://", HTTPAdapter(max_retries=retry))
    s.mount("http://", HTTPAdapter(max_retries=retry))
    return s


def html_to_text(html: str | None) -> str:
    if not html:
        return ""
    soup = BeautifulSoup(html, "html.parser")
    for br in soup.find_all(["br"]):
        br.replace_with("\n")
    for tag in soup.find_all(["p", "li", "div", "h1", "h2", "h3", "h4", "tr"]):
        tag.insert_before("\n")
    for li in soup.find_all("li"):
        li.insert_before("- ")
    text = soup.get_text()
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return "\n".join(line.strip() for line in text.splitlines()).strip()


_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_OBFUSCATED_RE = re.compile(
    r"([A-Za-z0-9._%+-]+)\s*[\[\(]\s*at\s*[\]\)]\s*([A-Za-z0-9-]+(?:\s*[\[\(]\s*dot\s*[\]\)]\s*[A-Za-z0-9-]+)+)",
    re.I,
)
_BAD_LOCAL = re.compile(
    r"^(no-?reply|do-?not-?reply|notifications?|mailer-daemon|privacy|unsubscribe|abuse|security|"
    r"securityreporting|legal|press|media|billing|accessibility|dpo|gdpr|compliance|sales|support)", re.I)
# Words that mark a non-application address wherever they appear in the local part,
# e.g. reasonableaccommodations@, accessibleinterviewing@, talentdata.privacy@.
_BAD_LOCAL_ANYWHERE = re.compile(
    r"(accommodat|accessib|privacy|disabilit|gdpr|unsubscribe|no-?reply|donotreply|\beeo|"
    r"interviewing)", re.I)
_BAD_TLD = re.compile(r"\.(png|jpe?g|gif|svg|webp)$", re.I)
_APPLY_HINT = re.compile(r"\b(apply|applying|applications?|send|submit|email|e-mail|cv|resume|résumé|"
                         r"cover letter|portfolio|interested candidates?)\b", re.I)


def extract_contact_email(text: str) -> str | None:
    """The application email in a posting, or None.

    An address only counts when words like 'apply', 'send', 'CV' or 'resume' appear just
    before or after it, so security/legal/support addresses in footers are not picked up.
    No-reply/notification addresses and image filenames such as logo@2x.png are ignored.
    """
    if not text:
        return None
    candidates: list[tuple[int, str]] = []
    for m in _OBFUSCATED_RE.finditer(text):
        domain = re.sub(r"\s*[\[\(]\s*dot\s*[\]\)]\s*", ".", m.group(2), flags=re.I)
        candidates.append((m.start(), f"{m.group(1)}@{domain}"))
    for m in _EMAIL_RE.finditer(text):
        candidates.append((m.start(), m.group(0).rstrip(".")))
    for pos, email in sorted(candidates):
        local = email.split("@")[0]
        if _BAD_LOCAL.match(local) or _BAD_LOCAL_ANYWHERE.search(local) or _BAD_TLD.search(email):
            continue
        window = text[max(0, pos - 150): pos + len(email) + 60]
        if _APPLY_HINT.search(window.replace(email, " ")):
            return email.lower()
    return None


def parse_date(value: str | int | float | None) -> str | None:
    """Return an ISO date (YYYY-MM-DD) from RFC-822, ISO-8601 or epoch input."""
    if value in (None, ""):
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, tz=timezone.utc).date().isoformat()
        v = str(value).strip()
        if re.match(r"^\d{4}-\d{2}-\d{2}", v):
            return v[:10]
        return parsedate_to_datetime(v).date().isoformat()
    except (ValueError, TypeError, OverflowError):
        return None

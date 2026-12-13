# Data source: job-alert emails already in YOUR mailbox (e.g. JobStreet, Indeed, Kalibrr,
# OnlineJobs.ph alerts you subscribed to), read over IMAP from the folders/labels in
# config.yaml -> email_alerts.folders. Disabled by default. Read-only unless mark_as_read is set.
# Links pointing to linkedin.com are skipped: this tool does not automate LinkedIn in any way.
from __future__ import annotations

import email
import imaplib
import re
from datetime import timedelta
from email.message import EmailMessage
from email.policy import default as default_policy
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup
from loguru import logger

from ..models import Job
from .base import JobSource, html_to_text

JOB_LINK_RE = re.compile(r"job|career|vacanc|position|viewjob|opening|apply|/jobs?/", re.I)
SKIP_LINK_RE = re.compile(r"unsubscribe|preferences|settings|privacy|help|terms|mailto:|linkedin\.com|"
                          r"facebook|twitter|instagram|app-store|play\.google|/login|/signin", re.I)
SKIP_TEXT_RE = re.compile(r"^(view all|see all|see more|view more|apply now|unsubscribe|manage|click here)", re.I)


def clean_url(url: str) -> str:
    """Drop utm_* and other common tracking parameters so dedupe by URL works."""
    parts = urlsplit(url)
    q = [(k, v) for k, v in parse_qsl(parts.query) if not k.lower().startswith(("utm_", "trk", "ref", "src"))]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(q), ""))


def parse_alert_html(html: str, sender: str = "") -> list[dict]:
    """Extract postings from one alert email. Returns dicts with title, company, location, url, snippet."""
    soup = BeautifulSoup(html, "html.parser")
    found: dict[str, dict] = {}
    for a in soup.find_all("a", href=True):
        href, text = a["href"].strip(), " ".join(a.get_text(" ").split())
        if not href.startswith("http") or SKIP_LINK_RE.search(href) or not JOB_LINK_RE.search(href):
            continue
        if not (4 <= len(text) <= 120) or SKIP_TEXT_RE.match(text):
            continue
        url = clean_url(href)
        if url in found:
            continue
        container = a.find_parent(["td", "li", "div", "tr"]) or a.parent
        lines = [l.strip() for l in container.get_text("\n").splitlines() if l.strip()]
        after = lines[lines.index(text) + 1:] if text in lines else lines
        after = [l for l in after if l != text and len(l) < 80]
        found[url] = {
            "title": text,
            "company": after[0] if after else f"Unknown (alert from {sender or 'email'})",
            "location": after[1] if len(after) > 1 else "",
            "url": url,
            "snippet": " ".join(lines)[:600],
        }
    return list(found.values())


def _body_html(msg: EmailMessage) -> str:
    part = msg.get_body(preferencelist=("html", "plain"))
    if part is None:
        return ""
    content = part.get_content()
    if part.get_content_type() == "text/plain":
        # Wrap bare URLs so the same link parser works on plain-text alerts.
        content = re.sub(r"(https?://\S+)", r'<a href="\1">\1</a>', content).replace("\n", "<br>")
    return content


class EmailAlertsSource(JobSource):
    name = "email_alerts"

    def fetch(self) -> list[Job]:
        env, cfg = self.settings.env, self.settings.config.email_alerts
        if not (env.imap_user and env.imap_password):
            logger.warning("email_alerts: IMAP_USER / IMAP_PASSWORD not set in .env; skipping")
            return []
        since = (self.settings.now() - timedelta(days=cfg.days_back)).strftime("%d-%b-%Y")
        jobs: list[Job] = []
        with imaplib.IMAP4_SSL(env.imap_host) as imap:
            imap.login(env.imap_user, env.imap_password)
            for folder in cfg.folders:
                status, _ = imap.select(f'"{folder}"', readonly=not cfg.mark_as_read)
                if status != "OK":
                    logger.warning("email_alerts: folder {} not found", folder)
                    continue
                _, data = imap.search(None, "SINCE", since)
                for num in data[0].split():
                    fetch_cmd = "(RFC822)" if cfg.mark_as_read else "(BODY.PEEK[])"
                    _, msg_data = imap.fetch(num, fetch_cmd)
                    if not msg_data or not isinstance(msg_data[0], tuple):
                        continue
                    msg = email.message_from_bytes(msg_data[0][1], policy=default_policy)
                    jobs.extend(self._jobs_from_message(msg))
        return jobs

    def _jobs_from_message(self, msg: EmailMessage) -> list[Job]:
        sender = str(msg.get("From", ""))
        out = []
        for p in parse_alert_html(_body_html(msg), sender):
            try:
                out.append(Job(source=self.name, url=p["url"], company=p["company"], title=p["title"],
                               location=p["location"], description=html_to_text(p["snippet"]),
                               notes=f"From job alert: {sender}"))
            except ValueError:
                continue
        return out

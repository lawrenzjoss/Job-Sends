"""Email sending (Gmail SMTP + App Password) with every safety gate: approval, DRY_RUN, daily cap, no repeats."""
from __future__ import annotations

import smtplib
import socket
import sqlite3
import time
from datetime import timezone
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path

from loguru import logger

from . import db
from .approval import job_files, summary_text
from .config import EnvSettings
from .context import Context
from .models import Job, JobStatus

TEMPORARY_ERRORS = (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError, socket.timeout,
                    ConnectionError, TimeoutError)


class SendBlocked(Exception):
    """A safety gate stopped this send (not an error in the job itself)."""


# ---------------------------------------------------------------- SMTP

def smtp_send(env: EnvSettings, msg: EmailMessage, attempts: int = 3) -> None:
    """Send with retry on temporary failures (disconnects, timeouts, 4xx). 5xx errors are not retried."""
    for attempt in range(1, attempts + 1):
        try:
            with smtplib.SMTP(env.smtp_host, env.smtp_port, timeout=60) as s:
                s.starttls()
                s.login(env.smtp_user, env.smtp_password)
                s.send_message(msg)
            return
        except smtplib.SMTPResponseException as e:
            if 400 <= e.smtp_code < 500 and attempt < attempts:
                logger.warning("SMTP temporary error {} (attempt {}); retrying", e.smtp_code, attempt)
            else:
                raise
        except TEMPORARY_ERRORS as e:
            if attempt == attempts:
                raise
            logger.warning("SMTP connection problem ({}) (attempt {}); retrying", e, attempt)
        time.sleep(5 * attempt)


def _attach(msg: EmailMessage, path: Path, filename: str) -> None:
    subtype = "pdf" if path.suffix == ".pdf" else "vnd.openxmlformats-officedocument.wordprocessingml.document"
    msg.add_attachment(path.read_bytes(), maintype="application", subtype=subtype, filename=filename)


# ---------------------------------------------------------------- application email

def build_application_email(ctx: Context, job: Job) -> EmailMessage:
    env, cv = ctx.settings.env, ctx.cv
    name = cv.name
    out = Path(job.output_dir or "")
    pdfs = [out / "cv.pdf", out / "cover_letter.pdf"]
    missing = [p.name for p in pdfs if not p.exists()]
    if missing:
        raise SendBlocked(f"PDF files missing ({', '.join(missing)}); applications are sent as PDF only")

    msg = EmailMessage()
    msg["From"] = formataddr((name, env.smtp_user))
    msg["To"] = job.contact_email
    if cv.email and cv.email.lower() != env.smtp_user.lower():
        msg["Reply-To"] = cv.email
    msg["Subject"] = f"Application for {job.title} - {name}"
    domain = env.smtp_user.split("@")[-1] if "@" in env.smtp_user else None
    msg["Message-ID"] = make_msgid(domain=domain)
    phone = cv.contact.get("phone", "")
    msg.set_content(
        f"Dear Hiring Team,\n\n"
        f"Please find attached my CV and cover letter for the {job.title} position at {job.company}.\n\n"
        f"Thank you for your time and consideration. I look forward to hearing from you.\n\n"
        f"Best regards,\n{name}\n{phone}\n{cv.email}\n".replace("\n\n\n", "\n\n")
    )
    safe = "_".join(name.split()) or "Applicant"
    _attach(msg, pdfs[0], f"{safe}_CV.pdf")
    _attach(msg, pdfs[1], f"{safe}_Cover_Letter.pdf")
    return msg


def sends_today(ctx: Context) -> int:
    midnight = ctx.settings.now().replace(hour=0, minute=0, second=0, microsecond=0)
    return db.count_sends_since(ctx.conn, midnight.astimezone(timezone.utc).isoformat(timespec="seconds"))


def send_one(ctx: Context, job: Job, transport=smtp_send) -> str:
    """Send one approved application. Returns the Message-ID. Raises SendBlocked if a gate says no."""
    if job.status != JobStatus.APPROVED:
        raise SendBlocked(f"job {job.id} is {job.status.value}, not approved")
    if not job.contact_email:
        raise SendBlocked("no contact email")
    key = db.dedupe_key(job.company, job.title)
    if db.already_sent(ctx.conn, job.id, key):
        raise SendBlocked("an application for this job / company+role was already sent")
    msg = build_application_email(ctx, job)
    if ctx.dry_run:
        preview = Path(job.output_dir) / "email_preview.txt"
        preview.write_text(
            f"DRY RUN - not sent\nTo: {msg['To']}\nSubject: {msg['Subject']}\n"
            f"Attachments: {', '.join(p.get_filename() for p in msg.iter_attachments())}\n\n"
            f"{msg.get_body(preferencelist=('plain',)).get_content()}", encoding="utf-8")
        raise SendBlocked(f"DRY_RUN: would send to {msg['To']} ('{msg['Subject']}'); preview at {preview}")
    cap = ctx.settings.config.applications.daily_cap
    if sends_today(ctx) >= cap:
        raise SendBlocked(f"daily cap of {cap} reached")

    # Reserve first: if we crash after the SMTP call, the row stays and blocks any second send.
    message_id = msg["Message-ID"]
    try:
        db.record_send(ctx.conn, job.id, key, job.contact_email, message_id)
    except sqlite3.IntegrityError as e:
        raise SendBlocked(f"already sent (database guard): {e}") from e
    try:
        transport(ctx.settings.env, msg)
    except Exception:
        ctx.conn.execute("DELETE FROM sends WHERE job_id = ?", (job.id,))
        ctx.conn.execute("UPDATE jobs SET applied_at = NULL, message_id = NULL WHERE id = ?", (job.id,))
        ctx.conn.commit()
        raise
    db.set_status(ctx.conn, job.id, JobStatus.SENT, note=f"sent to {job.contact_email} ({message_id})")
    return message_id


def send_approved(ctx: Context, job_id: int | None = None, transport=smtp_send) -> dict[str, int]:
    jobs = ([db.get_job(ctx.conn, job_id)] if job_id else
            db.list_jobs(ctx.conn, statuses=[JobStatus.APPROVED], order="fit_score DESC"))
    jobs = [j for j in jobs if j]
    counts = {"sent": 0, "blocked": 0, "failed": 0, "manual": 0}
    if not jobs:
        logger.info("No approved jobs to send.")
        return counts
    if not ctx.dry_run and not ctx.settings.env.smtp_enabled:
        logger.error("SMTP_USER / SMTP_PASSWORD missing in .env; cannot send.")
        return counts
    for job in jobs:
        if job.status == JobStatus.APPROVED and not job.contact_email:
            db.set_status(ctx.conn, job.id, JobStatus.MANUAL, note="no contact email: apply manually")
            counts["manual"] += 1
            continue
        try:
            mid = send_one(ctx, job, transport=transport)
            counts["sent"] += 1
            logger.info("Sent #{} {} @ {} -> {} ({})", job.id, job.title, job.company, job.contact_email, mid)
        except SendBlocked as e:
            counts["blocked"] += 1
            logger.info("Not sent #{}: {}", job.id, e)
            if "daily cap" in str(e):
                break
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, smtplib.SMTPDataError) as e:
            counts["failed"] += 1
            db.set_status(ctx.conn, job.id, JobStatus.FAILED, note=f"send refused: {e}")
            logger.error("Send refused for #{}: {}", job.id, e)
        except smtplib.SMTPAuthenticationError as e:
            logger.error("Gmail rejected the login ({}). Check SMTP_USER and the App Password.", e.smtp_code)
            break
        except Exception as e:
            counts["failed"] += 1
            logger.error("Send failed for #{} (stays approved, will retry next run): {}", job.id, e)
    return counts


def send_test(ctx: Context, job_id: int, to: str, transport=smtp_send) -> None:
    """Email the exact application for a job to YOU (subject prefixed [TEST]). Changes nothing in the DB."""
    job = db.get_job(ctx.conn, job_id)
    if job is None or not job.output_dir:
        raise SendBlocked(f"job {job_id} has no generated files yet")
    if not ctx.settings.env.smtp_enabled:
        raise SendBlocked("SMTP_USER / SMTP_PASSWORD missing in .env")
    msg = build_application_email(ctx, job.model_copy(update={"contact_email": to}))
    msg.replace_header("Subject", "[TEST] " + msg["Subject"])
    transport(ctx.settings.env, msg)


# ---------------------------------------------------------------- approval email to yourself

def send_approval_email(ctx: Context, jobs: list[Job], transport=smtp_send) -> None:
    env = ctx.settings.env
    msg = EmailMessage()
    msg["From"] = formataddr(("jobpilot", env.smtp_user))
    msg["To"] = env.notify_email
    msg["Subject"] = f"jobpilot: {len(jobs)} job(s) ready for your review"
    parts = [summary_text(ctx, job, db.get_job_row(ctx.conn, job.id) or {}) for job in jobs]
    msg.set_content(
        "\n\n".join(parts)
        + "\n\nApprove:  python -m jobpilot approve <id>\nReject:   python -m jobpilot approve <id> --reject\n"
          "Or review all: python -m jobpilot review\n"
    )
    total = 0
    for job in jobs:
        for f in job_files(job):
            size = f.stat().st_size
            if total + size < 20_000_000:          # stay under Gmail's 25 MB limit
                _attach(msg, f, f"{job.id}_{f.name}")
                total += size
    transport(env, msg)

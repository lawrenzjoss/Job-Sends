"""Human approval: request approvals (Telegram, or email fallback, or console), record decisions."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from loguru import logger

from . import db
from .context import Context
from .models import Job, JobStatus

APPROVABLE = {JobStatus.PENDING_APPROVAL, JobStatus.TAILORED}


def job_files(job: Job) -> list[Path]:
    """The application files to show/send: PDFs if they exist, otherwise the .docx files."""
    if not job.output_dir:
        return []
    out = Path(job.output_dir)
    files = []
    for stem in ("cv", "cover_letter"):
        pdf, docx = out / f"{stem}.pdf", out / f"{stem}.docx"
        files.append(pdf if pdf.exists() else docx)
    return [f for f in files if f.exists()]


def needs_manual(ctx: Context, job: Job) -> bool:
    return ctx.settings.config.applications.require_contact_email and not job.contact_email


def summary_text(ctx: Context, job: Job, row: dict) -> str:
    lines = [f"#{job.id} {job.title}", f"{job.company} | {job.location or 'location not stated'}",
             f"Fit: {job.fit_score}/100"]
    if row.get("fit_reasoning"):
        lines.append(f"Why: {row['fit_reasoning']}")
    if row.get("missing_skills"):
        lines.append("Missing: " + ", ".join(row["missing_skills"]))
    if row.get("red_flags"):
        lines.append("Red flags: " + ", ".join(row["red_flags"]))
    lines.append(f"Link: {job.url}")
    if needs_manual(ctx, job):
        lines.append("No contact email: apply yourself with the attached files (status: manual).")
    else:
        lines.append(f"Will be sent to: {job.contact_email}")
        if ctx.dry_run:
            lines.append("DRY_RUN is on: approving records your decision but sends nothing.")
    return "\n".join(lines)


def request_approvals(ctx: Context, resend: bool = False) -> dict[str, int]:
    """Move tailored jobs to pending_approval (or manual) and notify you."""
    statuses = [JobStatus.TAILORED] + ([JobStatus.PENDING_APPROVAL] if resend else [])
    jobs = db.list_jobs(ctx.conn, statuses=statuses, order="fit_score DESC")
    counts = {"pending": 0, "manual": 0, "auto_approved": 0}
    if not jobs:
        logger.info("No tailored jobs waiting for approval.")
        return counts

    for job in jobs:
        if needs_manual(ctx, job):
            db.set_status(ctx.conn, job.id, JobStatus.MANUAL, note="no contact email: apply manually")
            counts["manual"] += 1
        elif job.status != JobStatus.PENDING_APPROVAL:
            db.set_status(ctx.conn, job.id, JobStatus.PENDING_APPROVAL)
            counts["pending"] += 1
    jobs = [db.get_job(ctx.conn, j.id) for j in jobs]

    channel = notify(ctx, jobs)
    logger.info("Approval requests via {}: {} pending, {} manual", channel, counts["pending"], counts["manual"])

    # AUTO_SEND is opt-in only. It approves on your behalf; sending is still capped and DRY_RUN still applies.
    if ctx.settings.env.auto_send and not ctx.settings.mock:
        for job in jobs:
            if job.status == JobStatus.PENDING_APPROVAL:
                decide(ctx, job.id, "approve", via="AUTO_SEND")
                counts["auto_approved"] += 1
    return counts


def notify(ctx: Context, jobs: list[Job]) -> str:
    """Send the approval requests through the best available channel. Returns the channel name."""
    env = ctx.settings.env
    if not ctx.settings.mock and env.telegram_enabled:
        try:
            from .telegram_bot import send_approval_requests
            send_approval_requests(ctx, jobs)
            return "telegram"
        except Exception as e:
            logger.error("Telegram failed ({}); falling back to email.", e)
    if not ctx.settings.mock and env.smtp_enabled and env.notify_email:
        try:
            from .sender import send_approval_email
            send_approval_email(ctx, jobs)
            return "email"
        except Exception as e:
            logger.error("Approval email failed ({}); printing to console instead.", e)
    print_requests(ctx, jobs)
    return "console"


def print_requests(ctx: Context, jobs: list[Job]) -> None:
    for job in jobs:
        row = db.get_job_row(ctx.conn, job.id) or {}
        print("-" * 70)
        print(summary_text(ctx, job, row))
        for f in job_files(job):
            print(f"File: {f}")
    print("-" * 70)
    print("Approve with: python -m jobpilot approve <id>   (or: python -m jobpilot review)")


def decide(ctx: Context, job_id: int, decision: str, via: str = "cli") -> bool:
    """Record your decision. decision is 'approve', 'reject' or 'later'. Returns False if not allowed."""
    job = db.get_job(ctx.conn, job_id)
    if job is None:
        print(f"No job with id {job_id}")
        return False
    if job.status not in APPROVABLE:
        print(f"Job {job_id} is '{job.status.value}', not waiting for approval.")
        return False
    if decision == "approve":
        if needs_manual(ctx, job):
            db.set_status(ctx.conn, job_id, JobStatus.MANUAL, note=f"approved via {via}; no contact email")
            print(f"Job {job_id} has no contact email -> manual. Apply at {job.url}")
            return True
        db.set_status(ctx.conn, job_id, JobStatus.APPROVED, note=f"approved via {via}")
        tail = " (DRY_RUN: nothing will be emailed)" if ctx.dry_run else "; run `python -m jobpilot send`"
        print(f"Job {job_id} approved{tail}")
    elif decision == "reject":
        db.set_status(ctx.conn, job_id, JobStatus.REJECTED, note=f"skipped via {via}")
        print(f"Job {job_id} skipped.")
    elif decision == "later":
        if job.status == JobStatus.TAILORED:
            db.set_status(ctx.conn, job_id, JobStatus.PENDING_APPROVAL, note=f"edit later via {via}")
        print(f"Job {job_id} kept pending. Files: {job.output_dir}")
    else:
        raise ValueError(decision)
    return True


def _open_folder(path: str) -> None:
    try:
        if sys.platform == "win32":
            os.startfile(path)  # noqa: S606 - opens Explorer on your own output folder
        else:
            subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", path], check=False)
    except Exception as e:
        print(f"Could not open folder: {e}")


def interactive_review(ctx: Context, input_fn=input) -> dict[str, int]:
    """Terminal review: go through pending jobs one by one."""
    jobs = db.list_jobs(ctx.conn, statuses=[JobStatus.PENDING_APPROVAL, JobStatus.TAILORED], order="fit_score DESC")
    counts = {"approved": 0, "rejected": 0, "skipped": 0}
    if not jobs:
        print("Nothing waiting for approval.")
        return counts
    for i, job in enumerate(jobs, 1):
        row = db.get_job_row(ctx.conn, job.id) or {}
        print("=" * 70)
        print(f"[{i}/{len(jobs)}]")
        print(summary_text(ctx, job, row))
        print(f"Files: {job.output_dir}")
        while True:
            choice = input_fn("[a]pprove  [r]eject  [l]ater  [o]pen folder  [q]uit > ").strip().lower()
            if choice == "o" and job.output_dir:
                _open_folder(job.output_dir)
                continue
            break
        if choice == "a":
            decide(ctx, job.id, "approve", via="review")
            counts["approved"] += 1
        elif choice == "r":
            decide(ctx, job.id, "reject", via="review")
            counts["rejected"] += 1
        elif choice == "q":
            break
        else:
            decide(ctx, job.id, "later", via="review")
            counts["skipped"] += 1
    return counts

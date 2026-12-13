"""Status listing, job details, reports and CSV export."""
from __future__ import annotations

import csv
from collections import Counter
from datetime import timedelta, timezone
from pathlib import Path

from rich.console import Console
from rich.table import Table

from . import db
from .context import Context
from .models import JobStatus

console = Console()


def print_job_list(ctx: Context, statuses: list[JobStatus] | None = None, limit: int = 50) -> None:
    jobs = db.list_jobs(ctx.conn, statuses=statuses, limit=limit, order="id DESC")
    if not jobs:
        console.print("No jobs yet. Run `python -m jobpilot fetch`.")
        return
    t = Table(title=f"Jobs ({len(jobs)})", show_lines=False)
    for col in ("ID", "Status", "Score", "Company", "Title", "Source", "Email"):
        t.add_column(col, overflow="fold")
    for j in jobs:
        t.add_row(str(j.id), j.status.value, "" if j.fit_score is None else str(j.fit_score),
                  j.company, j.title, j.source, j.contact_email or "-")
    console.print(t)


def print_job_detail(ctx: Context, job_id: int) -> bool:
    row = db.get_job_row(ctx.conn, job_id)
    if not row:
        console.print(f"No job with id {job_id}")
        return False
    console.rule(f"[bold]#{row['id']} {row['title']} @ {row['company']}")
    for key in ("status", "fit_score", "source", "location", "url", "contact_email", "posted_at",
                "found_at", "applied_at", "message_id", "output_dir"):
        if row.get(key) not in (None, ""):
            console.print(f"[cyan]{key}[/]: {row[key]}")
    for key in ("matched_skills", "missing_skills", "red_flags"):
        if row.get(key):
            console.print(f"[cyan]{key}[/]: {', '.join(row[key])}")
    if row.get("fit_reasoning"):
        console.print(f"[cyan]reasoning[/]: {row['fit_reasoning']}")
    if row.get("notes"):
        console.print(f"[cyan]notes[/]:\n{row['notes']}")
    return True


def build_report(ctx: Context, top_n: int = 15) -> dict:
    """All report numbers as plain data (used by print_report and tests)."""
    conn = ctx.conn
    now = ctx.settings.now()
    week_start = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    week_utc = week_start.astimezone(timezone.utc).isoformat(timespec="seconds")
    status_counts = dict(conn.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status").fetchall())

    sent_week = [dict(r) for r in conn.execute(
        "SELECT id, company, title, contact_email, applied_at FROM jobs "
        "WHERE applied_at IS NOT NULL AND applied_at >= ? ORDER BY applied_at", (week_utc,))]
    pending = db.list_jobs(conn, statuses=[JobStatus.PENDING_APPROVAL, JobStatus.TAILORED], order="fit_score DESC")
    approved = db.list_jobs(conn, statuses=[JobStatus.APPROVED], order="fit_score DESC")
    manual = db.list_jobs(conn, statuses=[JobStatus.MANUAL], order="fit_score DESC")

    missing: Counter[str] = Counter()
    display: dict[str, str] = {}
    for row in db.all_rows(conn):
        for skill in row.get("missing_skills") or []:
            key = skill.strip().lower()
            if key:
                missing[key] += 1
                display.setdefault(key, skill.strip())
    top_missing = [(display[k], n) for k, n in missing.most_common(top_n)]

    week_runs = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(llm_calls),0), COALESCE(SUM(input_tokens),0), "
        "COALESCE(SUM(output_tokens),0), COALESCE(SUM(cost_usd),0) FROM runs WHERE started_at >= ?",
        (week_utc,)).fetchone()
    total_cost = conn.execute("SELECT COALESCE(SUM(cost_usd),0) FROM runs").fetchone()[0]
    return {
        "status_counts": status_counts,
        "sent_this_week": sent_week,
        "pending": pending,
        "approved_waiting": approved,
        "manual": manual,
        "top_missing_skills": top_missing,
        "usage_week": dict(zip(["runs", "calls", "input_tokens", "output_tokens", "cost_usd"], week_runs)),
        "usage_total_cost": total_cost,
        "dry_run": ctx.dry_run,
    }


def print_report(ctx: Context) -> None:
    r = build_report(ctx)
    title = "jobpilot report" + (" (MOCK DATA)" if ctx.settings.mock else "")
    console.rule(f"[bold]{title}")
    if r["dry_run"]:
        console.print("[yellow]DRY_RUN is on: no applications are emailed.[/]")

    t = Table(title="Jobs by status")
    t.add_column("Status")
    t.add_column("Count", justify="right")
    for st in JobStatus:
        if r["status_counts"].get(st.value):
            t.add_row(st.value, str(r["status_counts"][st.value]))
    console.print(t if r["status_counts"] else "No jobs yet.")

    def job_table(title: str, jobs, cols: list[tuple[str, callable]]) -> None:
        if not jobs:
            return
        tb = Table(title=f"{title} ({len(jobs)})")
        for name, _ in cols:
            tb.add_column(name, overflow="fold")
        for j in jobs:
            tb.add_row(*[str(fn(j)) for _, fn in cols])
        console.print(tb)

    job_table("Sent this week", r["sent_this_week"], [
        ("ID", lambda j: j["id"]), ("Company", lambda j: j["company"]), ("Title", lambda j: j["title"]),
        ("To", lambda j: j["contact_email"]), ("Sent (UTC)", lambda j: j["applied_at"])])
    job_table("Waiting for your approval", r["pending"], [
        ("ID", lambda j: j.id), ("Score", lambda j: j.fit_score), ("Company", lambda j: j.company),
        ("Title", lambda j: j.title)])
    job_table("Approved, not sent yet", r["approved_waiting"], [
        ("ID", lambda j: j.id), ("Company", lambda j: j.company), ("Title", lambda j: j.title),
        ("To", lambda j: j.contact_email)])
    job_table("Apply manually (no contact email)", r["manual"], [
        ("ID", lambda j: j.id), ("Company", lambda j: j.company), ("Title", lambda j: j.title),
        ("Apply link", lambda j: j.url), ("Files", lambda j: j.output_dir or "-")])

    if r["top_missing_skills"]:
        tm = Table(title="Top missing skills (what to learn next)")
        tm.add_column("Skill")
        tm.add_column("Jobs asking", justify="right")
        for skill, n in r["top_missing_skills"]:
            tm.add_row(skill, str(n))
        console.print(tm)

    u = r["usage_week"]
    console.print(f"Claude usage this week: {u['calls']} calls, {u['input_tokens']:,} in / "
                  f"{u['output_tokens']:,} out tokens, est. ${u['cost_usd']:.4f} "
                  f"(all time ${r['usage_total_cost']:.4f})")


CSV_FIELDS = ["id", "status", "fit_score", "company", "title", "location", "source", "url",
              "contact_email", "posted_at", "found_at", "applied_at", "message_id", "output_dir",
              "matched_skills", "missing_skills", "red_flags", "fit_reasoning", "notes"]


def export_csv(ctx: Context, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as f:   # utf-8-sig opens cleanly in Excel
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore")
        w.writeheader()
        for row in db.all_rows(ctx.conn):
            for k in ("matched_skills", "missing_skills", "red_flags"):
                row[k] = "; ".join(row.get(k) or [])
            w.writerow(row)
    return path

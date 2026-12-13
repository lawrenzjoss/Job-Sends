"""Orchestration of the pipeline steps. Each step isolates failures per source / per job."""
from __future__ import annotations

from dataclasses import dataclass, field

from loguru import logger

from . import db
from .context import Context
from .filter import prefilter
from .models import JobStatus
from .sources import build_sources
from .sources.base import extract_contact_email


@dataclass
class FetchSummary:
    fetched: int = 0
    new: int = 0
    kept: int = 0
    filtered: int = 0
    duplicates: int = 0
    failed_sources: list[str] = field(default_factory=list)


def fetch_jobs(ctx: Context, only_source: str | None = None) -> FetchSummary:
    summary = FetchSummary()
    sources = build_sources(ctx.settings, only=only_source)
    if not sources:
        logger.warning("No sources enabled (check config.yaml -> sources).")
    for source in sources:
        try:
            jobs = source.fetch()
        except Exception as e:
            logger.error("Source {} failed: {}", source.name, e)
            summary.failed_sources.append(source.name)
            continue
        logger.info("{}: {} postings", source.name, len(jobs))
        summary.fetched += len(jobs)
        for job in jobs:
            try:
                _store(ctx, job, summary)
            except Exception as e:
                logger.warning("Could not store {} ({}): {}", job.title, job.url, e)
    logger.info("Fetch done: {} fetched, {} new ({} kept, {} filtered out), {} duplicates",
                summary.fetched, summary.new, summary.kept, summary.filtered, summary.duplicates)
    return summary


class CVNotReady(RuntimeError):
    pass


def require_filled_cv(ctx: Context) -> None:
    """Refuse to call Claude with the unfilled template: it would produce useless (or invented) output."""
    if not ctx.cv.is_filled():
        raise CVNotReady(
            f"{ctx.master_cv_path} still contains placeholders such as {ctx.cv.placeholders()[:3]}. "
            "Fill in your master CV first (or try the pipeline with --mock)."
        )


def score_jobs(ctx: Context, limit: int | None = None) -> dict[str, int]:
    from .llm import LLMError, LLMRefusal
    from .scorer import score_job

    require_filled_cv(ctx)
    cfg = ctx.settings.config.search
    limit = min(limit or cfg.max_jobs_per_run, cfg.max_jobs_per_run)
    jobs = db.list_jobs(ctx.conn, statuses=[JobStatus.FOUND], limit=limit)
    counts = {"scored": 0, "low_fit": 0, "errors": 0}
    logger.info("Scoring {} job(s) (min fit score {})", len(jobs), cfg.min_fit_score)
    for job in jobs:
        try:
            fit = score_job(ctx.llm, ctx.cv, job, effort=ctx.settings.env.claude_effort_score)
        except LLMRefusal as e:
            db.set_status(ctx.conn, job.id, JobStatus.FAILED, note=f"scoring: {e}")
            counts["errors"] += 1
            continue
        except LLMError as e:
            # Transient (network, rate limit, bad JSON twice): leave as 'found' to retry next run.
            logger.error("Scoring job {} failed: {}", job.id, e)
            counts["errors"] += 1
            continue
        db.update_fields(ctx.conn, job.id, fit_score=fit.score, fit_reasoning=fit.reasoning,
                         matched_skills=fit.matched_skills, missing_skills=fit.missing_skills,
                         red_flags=fit.red_flags)
        good = fit.score >= cfg.min_fit_score
        status = JobStatus.SCORED if good else JobStatus.LOW_FIT
        db.set_status(ctx.conn, job.id, status, note=f"fit {fit.score} ({fit.recommendation})")
        counts["scored" if good else "low_fit"] += 1
        logger.info("  #{} {} @ {}: {} -> {}", job.id, job.title, job.company, fit.score, status.value)
    return counts


def _fit_notes(row: dict) -> str:
    parts = []
    if row.get("matched_skills"):
        parts.append("Screening found these matches: " + ", ".join(row["matched_skills"]))
    if row.get("missing_skills"):
        parts.append("The candidate LACKS these (do not claim them): " + ", ".join(row["missing_skills"]))
    return "\n".join(parts)


def tailor_jobs(ctx: Context, job_id: int | None = None, limit: int | None = None,
                pdf: bool | None = None) -> dict[str, int]:
    from .cover_letter import write_cover_letter
    from .llm import LLMError
    from .render import convert_to_pdf, folder_name, render_cover_letter, render_cv, write_job_json
    from .tailor import tailor_cv

    require_filled_cv(ctx)
    cfg = ctx.settings.config
    pdf = ctx.make_pdf if pdf is None else pdf
    if job_id is not None:
        job = db.get_job(ctx.conn, job_id)
        jobs = [job] if job else []
        if job and job.status not in (JobStatus.SCORED, JobStatus.FAILED, JobStatus.TAILORED, JobStatus.LOW_FIT):
            logger.warning("Job {} is {}; tailoring anyway because you asked for it by id.", job_id, job.status.value)
    else:
        jobs = db.list_jobs(ctx.conn, statuses=[JobStatus.SCORED], order="fit_score DESC",
                            limit=min(limit or cfg.search.max_jobs_per_run, cfg.search.max_jobs_per_run))
    counts = {"tailored": 0, "failed": 0}
    pdf_warning_shown = False
    effort = ctx.settings.env.claude_effort_tailor
    for job in jobs:
        row = db.get_job_row(ctx.conn, job.id) or {}
        notes = _fit_notes(row)
        try:
            tailored = tailor_cv(ctx.llm, ctx.cv, job, fit_notes=notes, max_pages=cfg.cv.max_pages, effort=effort)
            letter = write_cover_letter(ctx.llm, ctx.cv, job, cfg.style, fit_notes=notes, effort=effort)
        except LLMError as e:
            logger.error("Job {} failed validation/generation: {}", job.id, e)
            db.set_status(ctx.conn, job.id, JobStatus.FAILED, note=f"tailoring failed: {e}")
            counts["failed"] += 1
            continue

        now = ctx.settings.now()
        out = ctx.output_dir / folder_name(job, now)
        docs = [render_cv(ctx.cv, tailored, out / "cv.docx"),
                render_cover_letter(ctx.cv, letter, job, now, out / "cover_letter.docx")]
        problem = None
        if pdf:
            _, problem = convert_to_pdf(docs)
            if problem and not pdf_warning_shown:
                logger.warning(problem)
                pdf_warning_shown = True
        write_job_json(out / "job.json", {
            "job": job.model_dump(mode="json"),
            "fit": {k: row.get(k) for k in ("fit_score", "fit_reasoning", "matched_skills",
                                             "missing_skills", "red_flags")},
            "tailored_cv": tailored.model_dump(),
            "cover_letter": letter.model_dump(),
            "generated_at": now.isoformat(),
            "model": "mock" if ctx.settings.mock else ctx.settings.env.claude_model,
            "pdf": problem is None and pdf,
        })
        db.update_fields(ctx.conn, job.id, output_dir=str(out))
        db.set_status(ctx.conn, job.id, JobStatus.TAILORED, note=f"files in {out.name}")
        counts["tailored"] += 1
        logger.info("  #{} tailored -> {}", job.id, out)
    return counts


def run_all(ctx: Context, send: bool = False) -> dict[str, object]:
    """fetch -> score -> tailor -> approval requests (and, with send=True, email jobs you approved).

    Every step is isolated: a failure is logged and the next step still runs.
    """
    from .approval import request_approvals

    results: dict[str, object] = {}
    env = ctx.settings.env

    def step(name: str, fn):
        try:
            results[name] = fn()
        except CVNotReady as e:
            logger.error(str(e))
            results[name] = "skipped: master CV not filled in"
        except Exception as e:
            logger.exception("Step {} failed: {}", name, e)
            results[name] = f"error: {e}"

    if env.telegram_bot_token and not ctx.settings.mock:
        from .telegram_bot import run_listener
        step("telegram_taps", lambda: run_listener(ctx, minutes=0))
    if send:
        from .sender import send_approved
        step("send_approved", lambda: send_approved(ctx))
    step("fetch", lambda: fetch_jobs(ctx))
    step("score", lambda: score_jobs(ctx))
    step("tailor", lambda: tailor_jobs(ctx))
    step("approvals", lambda: request_approvals(ctx))
    logger.info("run-all finished: {}", {k: v for k, v in results.items()})
    return results


def _store(ctx: Context, job, summary: FetchSummary) -> None:
    if not job.contact_email:
        job.contact_email = extract_contact_email(job.description)
    if db.is_duplicate(ctx.conn, job):
        summary.duplicates += 1
        return
    result = prefilter(job, ctx.settings.config.search, today=ctx.settings.now().date())
    status = JobStatus.FOUND if result.keep else JobStatus.FILTERED_OUT
    job.notes = "\n".join(filter(None, [job.notes, f"prefilter: {result.reason}"]))
    if db.insert_job(ctx.conn, job, status=status) is None:
        summary.duplicates += 1
        return
    summary.new += 1
    if result.keep:
        summary.kept += 1
    else:
        summary.filtered += 1

"""Command-line entry point: python -m jobpilot <command> [options]."""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from loguru import logger

from . import db
from .config import PROJECT_ROOT, load_settings
from .context import Context, make_context
from .logging_setup import setup_logging
from .models import MANUAL_OUTCOMES, JobStatus

TEMPLATE_CV = PROJECT_ROOT / "templates" / "master_cv.template.md"


# ---------------------------------------------------------------- commands

def cmd_init(ctx: Context, args: argparse.Namespace) -> int:
    target = ctx.settings.master_cv_path
    if target.exists():
        print(f"Master CV already exists: {target}")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(TEMPLATE_CV, target)
        print(f"Created master CV template: {target}")
    env_file = ctx.settings.root / ".env"
    if not env_file.exists():
        print("No .env yet: copy .env.example to .env and fill it in.")
    print(f"Database ready: {ctx.settings.db_path if not ctx.settings.mock else 'mock DB'}")
    print("Next: fill in data/master_cv.md, then run `python -m jobpilot run-all --mock`.")
    return 0


def cmd_fetch(ctx: Context, args: argparse.Namespace) -> int:
    from .pipeline import fetch_jobs
    fetch_jobs(ctx, only_source=args.source)
    return 0


def cmd_score(ctx: Context, args: argparse.Namespace) -> int:
    from .pipeline import score_jobs
    score_jobs(ctx, limit=args.limit)
    return 0


def cmd_tailor(ctx: Context, args: argparse.Namespace) -> int:
    from .pipeline import tailor_jobs
    tailor_jobs(ctx, job_id=args.job_id, limit=args.limit)
    return 0


def cmd_notify(ctx: Context, args: argparse.Namespace) -> int:
    from .approval import request_approvals
    request_approvals(ctx, resend=args.resend)
    return 0


def cmd_approve(ctx: Context, args: argparse.Namespace) -> int:
    from .approval import decide
    decision = "reject" if args.reject else "later" if args.later else "approve"
    return 0 if decide(ctx, args.job_id, decision, via="cli") else 1


def cmd_review(ctx: Context, args: argparse.Namespace) -> int:
    from .approval import interactive_review
    interactive_review(ctx)
    return 0


def cmd_bot(ctx: Context, args: argparse.Namespace) -> int:
    from .telegram_bot import run_listener
    run_listener(ctx, minutes=args.minutes)
    return 0


def cmd_send(ctx: Context, args: argparse.Namespace) -> int:
    from .sender import SendBlocked, send_approved, send_test
    if args.test_to:
        if not args.job_id:
            print("--test-to needs --job-id")
            return 1
        try:
            send_test(ctx, args.job_id, args.test_to)
        except SendBlocked as e:
            print(f"Test not sent: {e}")
            return 1
        print(f"Test application for job {args.job_id} sent to {args.test_to}. Nothing recorded.")
        return 0
    send_approved(ctx, job_id=args.job_id)
    return 0


def cmd_run_all(ctx: Context, args: argparse.Namespace) -> int:
    from .pipeline import run_all
    results = run_all(ctx, send=args.send)
    failed = [k for k, v in results.items() if isinstance(v, str) and v.startswith("error")]
    return 1 if failed else 0


def cmd_report(ctx: Context, args: argparse.Namespace) -> int:
    from .tracker import export_csv, print_report
    print_report(ctx)
    if args.csv:
        path = export_csv(ctx, Path(args.csv))
        print(f"CSV written: {path}")
    return 0


def cmd_export(ctx: Context, args: argparse.Namespace) -> int:
    from .tracker import export_csv
    path = export_csv(ctx, Path(args.path))
    print(f"CSV written: {path}")
    return 0


def cmd_list(ctx: Context, args: argparse.Namespace) -> int:
    from .tracker import print_job_list
    statuses = [JobStatus(s) for s in args.status] if args.status else None
    print_job_list(ctx, statuses=statuses, limit=args.limit)
    return 0


def cmd_show(ctx: Context, args: argparse.Namespace) -> int:
    from .tracker import print_job_detail
    return 0 if print_job_detail(ctx, args.job_id) else 1


def cmd_status(ctx: Context, args: argparse.Namespace) -> int:
    status = JobStatus(args.new_status)
    if status not in MANUAL_OUTCOMES:
        allowed = ", ".join(sorted(s.value for s in MANUAL_OUTCOMES))
        print(f"You can set these statuses by hand: {allowed}")
        return 1
    if status == JobStatus.SENT:
        print("Note: marking as sent by hand (e.g. you applied through a website). No email is sent.")
    if not db.get_job(ctx.conn, args.job_id):
        print(f"No job with id {args.job_id}")
        return 1
    db.set_status(ctx.conn, args.job_id, status, note=args.note or f"set by hand to {status.value}")
    print(f"Job {args.job_id} -> {status.value}")
    return 0


def cmd_web(ctx: Context, args: argparse.Namespace) -> int:
    from .web.app import serve
    serve(ctx.settings, port=args.port, open_browser=not args.no_browser)
    return 0


# ---------------------------------------------------------------- parser

def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--mock", action="store_true",
                        help="offline run: fixture jobs, fixture CV, mocked Claude, separate DB; never sends")
    common.add_argument("--dry-run", action="store_true", help="force DRY_RUN for this run")
    common.add_argument("--config", type=Path, help="path to config.yaml")
    common.add_argument("-v", "--verbose", action="store_true", help="debug logging")

    p = argparse.ArgumentParser(prog="python -m jobpilot",
                                description="Find, score, tailor and send job applications (with your approval).")
    sub = p.add_subparsers(dest="command", required=True, metavar="command")

    def add(name: str, func, help_: str) -> argparse.ArgumentParser:
        sp = sub.add_parser(name, parents=[common], help=help_, description=help_)
        sp.set_defaults(func=func)
        return sp

    add("init", cmd_init, "create data/master_cv.md template and the database")
    sp = add("fetch", cmd_fetch, "fetch jobs from enabled sources, prefilter and save")
    sp.add_argument("--source", help="only this source (e.g. remotive)")
    sp = add("score", cmd_score, "score found jobs against your master CV")
    sp.add_argument("--limit", type=int)
    sp = add("tailor", cmd_tailor, "tailor CV + cover letter for scored jobs")
    sp.add_argument("--job-id", type=int)
    sp.add_argument("--limit", type=int)
    sp = add("notify", cmd_notify, "send approval requests (Telegram or email) for tailored jobs")
    sp.add_argument("--resend", action="store_true", help="also resend jobs already pending approval")
    sp = add("approve", cmd_approve, "approve (or reject) one job")
    sp.add_argument("job_id", type=int)
    g = sp.add_mutually_exclusive_group()
    g.add_argument("--reject", action="store_true")
    g.add_argument("--later", action="store_true", help="keep pending")
    add("review", cmd_review, "interactively review pending jobs in the terminal")
    sp = add("bot", cmd_bot, "listen for Telegram button presses")
    sp.add_argument("--minutes", type=float, default=0,
                    help="stop after N minutes (0 = process waiting presses and exit; -1 = run until Ctrl+C)")
    sp = add("send", cmd_send, "email approved applications (respects DRY_RUN and the daily cap)")
    sp.add_argument("--job-id", type=int)
    sp.add_argument("--test-to", metavar="YOUR_EMAIL",
                    help="send this job's application to yourself only (subject [TEST]); records nothing")
    sp = add("run-all", cmd_run_all, "fetch, score, tailor and request approvals in one go")
    sp.add_argument("--send", action="store_true",
                    help="first email jobs you have ALREADY approved (still DRY_RUN- and cap-limited)")
    sp = add("web", cmd_web, "open the review website on this computer (http://127.0.0.1:8765)")
    sp.add_argument("--port", type=int, default=8765)
    sp.add_argument("--no-browser", action="store_true", help="don't open the browser automatically")
    sp = add("report", cmd_report, "summary report")
    sp.add_argument("--csv", help="also export all jobs to this CSV file")
    sp = add("export", cmd_export, "export all jobs to CSV")
    sp.add_argument("path")
    sp = add("list", cmd_list, "list jobs")
    sp.add_argument("--status", nargs="*", choices=[s.value for s in JobStatus])
    sp.add_argument("--limit", type=int, default=50)
    sp = add("show", cmd_show, "show one job in detail")
    sp.add_argument("job_id", type=int)
    sp = add("status", cmd_status, "set a job's status by hand (replied, interview, offer, ...)")
    sp.add_argument("job_id", type=int)
    sp.add_argument("new_status", choices=[s.value for s in JobStatus])
    sp.add_argument("--note")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = load_settings(config_path=args.config, mock=args.mock, force_dry_run=args.dry_run)
    setup_logging(settings.logs_dir, "DEBUG" if args.verbose else settings.env.log_level)
    ctx = make_context(settings)
    if settings.mock:
        logger.info("MOCK mode: fixture data, mocked Claude, separate DB, no emails to employers.")
    elif ctx.dry_run and args.command in {"send", "run-all"}:
        logger.info("DRY_RUN is on: nothing will be emailed to employers.")
    ctx.begin(args.command)
    try:
        return args.func(ctx, args)
    except KeyboardInterrupt:
        print("Interrupted.")
        return 130
    except Exception as e:  # last-resort guard so scheduled runs log the cause
        from .pipeline import CVNotReady
        if isinstance(e, (FileNotFoundError, CVNotReady)):
            logger.error(str(e))
            return 2
        logger.exception("Command {} failed: {}", args.command, e)
        return 1
    finally:
        ctx.end()
        ctx.conn.close()


if __name__ == "__main__":
    sys.exit(main())

"""Local website: start the agent, review each tailored CV next to its job posting, approve or skip.

Runs only on 127.0.0.1 (your computer). Approve goes through the same gates as the CLI:
decide() -> send_one(), so DRY_RUN, the daily cap and never-apply-twice all still apply.
"""
from __future__ import annotations

import json
import secrets
import smtplib
from pathlib import Path

from flask import (Flask, abort, flash, g, jsonify, redirect, render_template, request,
                   send_from_directory, url_for)

from .. import db
from ..approval import decide, needs_manual
from ..config import Settings
from ..context import Context, make_context
from ..models import JobStatus
from .worker import AgentWorker

REVIEWABLE = [JobStatus.PENDING_APPROVAL, JobStatus.TAILORED]
FILES = {"cv.pdf", "cv.docx", "cover_letter.pdf", "cover_letter.docx", "email_preview.txt"}
HISTORY_GROUPS = [
    ("Waiting for your review", [JobStatus.PENDING_APPROVAL, JobStatus.TAILORED]),
    ("Apply yourself (no email in the posting)", [JobStatus.MANUAL]),
    ("Approved, not sent yet", [JobStatus.APPROVED]),
    ("Sent / applied", [JobStatus.SENT, JobStatus.REPLIED, JobStatus.INTERVIEW, JobStatus.OFFER]),
    ("Skipped", [JobStatus.REJECTED]),
    ("Low fit", [JobStatus.LOW_FIT]),
    ("Failed", [JobStatus.FAILED]),
]
LOCAL_HOSTS = {"127.0.0.1", "localhost"}


def create_app(settings: Settings, db_path: Path | str | None = None, make_pdf: bool = True) -> Flask:
    app = Flask(__name__)
    app.secret_key = secrets.token_hex(32)
    token = secrets.token_urlsafe(24)
    worker = AgentWorker(settings, db_path=db_path, make_pdf=make_pdf)
    deferred: set[int] = set()            # "decide later" for this session: shown again after the rest
    app.config.update(JOBPILOT_SETTINGS=settings, JOBPILOT_WORKER=worker, JOBPILOT_TOKEN=token)
    # Job links come from outside feeds: only ever link to http(s) URLs.
    app.jinja_env.filters["safe_url"] = lambda u: u if str(u).lower().startswith(("http://", "https://")) else "#"

    # ---- per-request context ----
    def ctx() -> Context:
        if "ctx" not in g:
            g.ctx = make_context(settings, db_path)
            g.ctx.make_pdf = make_pdf
        return g.ctx

    @app.teardown_appcontext
    def _close(_exc):
        c = g.pop("ctx", None)
        if c is not None:
            c.conn.close()

    @app.before_request
    def _guard():
        # Only answer to this computer (blocks DNS-rebinding tricks), and only accept forms we served.
        host = (request.host or "").rsplit(":", 1)[0].strip("[]")
        if host not in LOCAL_HOSTS and not app.testing:
            abort(403)
        if request.method == "POST" and request.form.get("token") != token:
            abort(400, "Form expired: reload the page and try again.")

    @app.context_processor
    def _globals():
        c = ctx()
        mode = "MOCK" if settings.mock else ("DRY RUN" if c.dry_run else "LIVE")
        pending = db.list_jobs(c.conn, statuses=REVIEWABLE)
        return {"token": token, "mode": mode, "pending_count": len(pending), "agent": worker.snapshot()}

    # ---- pages ----
    @app.get("/")
    def index():
        c = ctx()
        cfg = settings.config
        cv_ready = c.master_cv_path.exists() and c.cv.is_filled()
        return render_template("index.html", cfg=cfg, cv_ready=cv_ready,
                               model="mock" if settings.mock else settings.env.claude_model)

    @app.post("/agent/start")
    def agent_start():
        if not worker.start():
            flash("The agent is already running.", "info")
        return redirect(url_for("index"))

    @app.post("/agent/stop")
    def agent_stop():
        worker.stop()
        flash("Stopping after the current job.", "info")
        return redirect(url_for("index"))

    @app.get("/api/status")
    def api_status():
        c = ctx()
        snap = worker.snapshot()
        snap["pending"] = len(db.list_jobs(c.conn, statuses=REVIEWABLE))
        return jsonify(snap)

    @app.get("/review")
    def review_next():
        c = ctx()
        queue = db.list_jobs(c.conn, statuses=REVIEWABLE, order="fit_score DESC")
        fresh = [j for j in queue if j.id not in deferred]
        if not fresh and queue:
            deferred.clear()
            fresh = queue
        if not fresh:
            return render_template("review_empty.html")
        return _render_review(c, fresh[0].id, position=(1, len(fresh)))

    @app.get("/review/<int:job_id>")
    def review(job_id: int):
        return _render_review(ctx(), job_id)

    def _render_review(c: Context, job_id: int, position: tuple[int, int] | None = None):
        job = db.get_job(c.conn, job_id)
        if job is None:
            abort(404)
        row = db.get_job_row(c.conn, job_id) or {}
        data = _job_json(job)
        out = Path(job.output_dir) if job.output_dir else None
        files = {name: bool(out and (out / name).exists()) for name in FILES}
        from ..render import _contact_line
        cv = c.cv if data else None
        return render_template(
            "review.html", job=job, row=row, data=data, files=files, cv=cv,
            contact_line=_contact_line(cv) if cv else "",
            position=position, reviewable=job.status in REVIEWABLE, manual=needs_manual(c, job),
            smtp_ready=settings.env.smtp_enabled, dry_run=c.dry_run)

    @app.post("/review/<int:job_id>")
    def review_decide(job_id: int):
        c = ctx()
        action = request.form.get("action")
        job = db.get_job(c.conn, job_id)
        if job is None:
            abort(404)
        if action == "later":
            deferred.add(job_id)
            return redirect(url_for("review_next"))
        if action == "skip":
            decide(c, job_id, "reject", via="web")
            flash(f"Skipped: {job.title} at {job.company}.", "info")
            return redirect(url_for("review_next"))
        if action != "approve":
            abort(400)
        if not decide(c, job_id, "approve", via="web"):
            flash(f"Job {job_id} is no longer waiting for approval.", "error")
            return redirect(url_for("review_next"))
        job = db.get_job(c.conn, job_id)
        if job.status == JobStatus.MANUAL:
            flash(f"Approved: {job.title} at {job.company}. This posting has no email address, so apply "
                  "on their site: download your files below, open the application page, then press "
                  "'I applied'.", "info")
            return redirect(url_for("review", job_id=job_id))
        else:
            _send_now(c, job)
        return redirect(url_for("review_next"))

    def _send_now(c: Context, job) -> None:
        from ..sender import SendBlocked, send_one
        if not c.dry_run and not settings.env.smtp_enabled:
            flash("Approved, but Gmail isn't set up in .env (SMTP_USER / SMTP_PASSWORD), so nothing was "
                  "sent. It will go out with `python -m jobpilot send` once Gmail is set up.", "error")
            return
        try:
            send_one(c, job)
            flash(f"Applied: emailed your CV and cover letter to {job.contact_email}.", "success")
        except SendBlocked as e:
            msg = str(e)
            if msg.startswith("DRY_RUN"):
                flash(f"DRY RUN: approved, but nothing was emailed. It would have gone to {job.contact_email}. "
                      "See the email preview in History.", "info")
            else:
                flash(f"Approved, not sent: {msg}.", "error")
        except smtplib.SMTPAuthenticationError:
            flash("Gmail rejected the login. Check SMTP_USER and the App Password in .env. "
                  "The job stays approved.", "error")
        except Exception as e:
            flash(f"Sending failed ({e}). The job stays approved; try `python -m jobpilot send` later.", "error")

    @app.post("/job/<int:job_id>/applied")
    def mark_applied(job_id: int):
        c = ctx()
        job = db.get_job(c.conn, job_id)
        if job is None or job.status != JobStatus.MANUAL:
            abort(400)
        db.set_status(c.conn, job_id, JobStatus.SENT, note="applied on the company's site (marked on the website)")
        flash(f"Marked as applied: {job.title} at {job.company}.", "success")
        return redirect(url_for("history") if request.form.get("back") == "history" else url_for("review_next"))

    @app.get("/files/<int:job_id>/<name>")
    def job_file(job_id: int, name: str):
        job = db.get_job(ctx().conn, job_id)
        if name not in FILES or job is None or not job.output_dir:
            abort(404)
        out = Path(job.output_dir)
        if not (out / name).exists():
            abort(404)
        return send_from_directory(out, name, as_attachment=request.args.get("download") == "1")

    @app.get("/history")
    def history():
        c = ctx()
        groups = []
        for label, statuses in HISTORY_GROUPS:
            jobs = db.list_jobs(c.conn, statuses=statuses, order="fit_score DESC")
            if jobs:
                groups.append((label, jobs))
        return render_template("history.html", groups=groups)

    return app


def _job_json(job) -> dict | None:
    if not job.output_dir:
        return None
    p = Path(job.output_dir) / "job.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def serve(settings: Settings, port: int = 8765, open_browser: bool = True) -> None:
    import threading
    import webbrowser

    app = create_app(settings)
    url = f"http://127.0.0.1:{port}/"
    print(f"jobpilot website: {url}  (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app.run(host="127.0.0.1", port=port, threaded=True, use_reloader=False)

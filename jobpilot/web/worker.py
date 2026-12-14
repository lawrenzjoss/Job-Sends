"""Background agent the website starts: fetch -> (score one job -> tailor it if it fits) -> repeat.

Each fitting job is put in the review queue (pending_approval) as soon as its CV is ready, so
you can start reviewing while the agent keeps looking. Nothing is ever sent from here: sending
happens only when you press Approve on the review page.
"""
from __future__ import annotations

import threading
from collections import deque
from datetime import datetime
from pathlib import Path

from loguru import logger

from .. import db
from ..config import Settings
from ..context import make_context
from ..models import JobStatus

MAX_CONSECUTIVE_ERRORS = 3


class AgentWorker:
    def __init__(self, settings: Settings, db_path: Path | str | None = None, make_pdf: bool = True):
        self.settings = settings
        self.db_path = db_path
        self.make_pdf = make_pdf
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self.log: deque[str] = deque(maxlen=200)
        self.state: dict = self._fresh_state()

    @staticmethod
    def _fresh_state() -> dict:
        return {"running": False, "stage": "idle", "started_at": None, "finished_at": None, "error": None,
                "counts": {"fetched": 0, "new": 0, "kept": 0, "scored": 0, "good_fit": 0, "low_fit": 0,
                           "tailored": 0, "failed": 0}}

    # ---- control ----
    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> bool:
        """Start a run in the background. Returns False if one is already running."""
        with self._lock:
            if self.running:
                return False
            self._stop.clear()
            self.log.clear()
            self.state = self._fresh_state()
            self.state.update(running=True, stage="starting", started_at=datetime.now().isoformat(timespec="seconds"))
            self._thread = threading.Thread(target=self.run_sync, name="jobpilot-agent", daemon=True)
            self._thread.start()
            return True

    def stop(self) -> None:
        self._stop.set()

    def snapshot(self) -> dict:
        return {**self.state, "counts": dict(self.state["counts"]), "log": list(self.log)[-40:],
                "running": self.running or self.state["running"]}

    # ---- the run itself ----
    def _note(self, msg: str) -> None:
        self.log.append(f"{datetime.now():%H:%M:%S}  {msg}")

    def run_sync(self) -> None:
        """Do one full run in the calling thread (tests call this directly)."""
        from ..pipeline import CVNotReady, fetch_jobs, require_filled_cv, score_jobs, tailor_jobs

        self.state["running"] = True
        me = threading.get_ident()
        sink = logger.add(lambda m: self._note(m.record["message"]), level="INFO",
                          filter=lambda r: r["thread"].id == me, format="{message}")
        ctx = make_context(self.settings, self.db_path)
        ctx.make_pdf = self.make_pdf
        ctx.begin("web")
        c = self.state["counts"]
        try:
            self.state["stage"] = "searching job sites"
            s = fetch_jobs(ctx)
            c.update(fetched=s.fetched, new=s.new, kept=s.kept)
            require_filled_cv(ctx)

            # Jobs that already fit from an earlier run but were never tailored.
            self._tailor_waiting(ctx, tailor_jobs)

            limit = ctx.settings.config.search.max_jobs_per_run
            errors_in_a_row = 0
            while not self._stop.is_set() and c["scored"] < limit:
                self.state["stage"] = f"scoring jobs ({c['scored']} done)"
                r = score_jobs(ctx, limit=1)
                if not any(r.values()):
                    break                                   # nothing left to score
                if r["errors"]:
                    errors_in_a_row += 1
                    c["failed"] += r["errors"]
                    if errors_in_a_row >= MAX_CONSECUTIVE_ERRORS:
                        self.state["error"] = "Claude calls keep failing; stopped. Check the log and your API credit."
                        break
                    continue
                errors_in_a_row = 0
                c["scored"] += 1
                c["good_fit"] += r["scored"]
                c["low_fit"] += r["low_fit"]
                if r["scored"]:
                    self._tailor_waiting(ctx, tailor_jobs)
            self.state["stage"] = "stopped" if self._stop.is_set() else "done"
        except CVNotReady as e:
            self.state.update(stage="error", error=str(e))
        except Exception as e:  # keep the website alive whatever happens
            logger.exception("Agent run failed: {}", e)
            self.state.update(stage="error", error=str(e))
        finally:
            ctx.end()
            ctx.conn.close()
            logger.remove(sink)
            self.state.update(running=False, finished_at=datetime.now().isoformat(timespec="seconds"))

    def _tailor_waiting(self, ctx, tailor_jobs) -> None:
        for job in db.list_jobs(ctx.conn, statuses=[JobStatus.SCORED], order="fit_score DESC"):
            if self._stop.is_set():
                return
            self.state["stage"] = f"writing CV for {job.title} @ {job.company}"
            r = tailor_jobs(ctx, job_id=job.id)
            if r["tailored"]:
                self.state["counts"]["tailored"] += 1
                db.set_status(ctx.conn, job.id, JobStatus.PENDING_APPROVAL, note="ready for review on the website")
            self.state["counts"]["failed"] += r["failed"]

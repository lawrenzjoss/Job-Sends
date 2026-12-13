"""Runtime context shared by every command: settings, DB connection, LLM client, run bookkeeping."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from loguru import logger

from . import db
from .config import PROJECT_ROOT, Settings

if TYPE_CHECKING:
    from .cv_parser import MasterCV
    from .llm import LLMClient

FIXTURES_DIR = PROJECT_ROOT / "tests" / "fixtures"


@dataclass
class Context:
    settings: Settings
    conn: sqlite3.Connection
    run_id: int | None = None
    make_pdf: bool = True          # tests turn this off to avoid launching Word
    _llm: "LLMClient | None" = field(default=None, repr=False)
    _cv: "MasterCV | None" = field(default=None, repr=False)

    # ---- paths (mock runs use their own DB and output folder) ----
    @property
    def output_dir(self) -> Path:
        base = self.settings.output_dir
        return base / "_mock" if self.settings.mock else base

    @property
    def master_cv_path(self) -> Path:
        if self.settings.mock:
            return FIXTURES_DIR / "sample_master_cv.md"
        return self.settings.master_cv_path

    @property
    def dry_run(self) -> bool:
        return self.settings.env.dry_run or self.settings.mock

    @property
    def llm(self) -> "LLMClient":
        if self._llm is None:
            from .llm import make_llm
            self._llm = make_llm(self.settings)
        return self._llm

    @property
    def cv(self) -> "MasterCV":
        if self._cv is None:
            from .cv_parser import load_master_cv
            self._cv = load_master_cv(self.master_cv_path)
            if not self._cv.is_filled():
                logger.warning(
                    "Master CV at {} still has placeholders ({} left). Fill it in before real runs.",
                    self.master_cv_path, len(self._cv.placeholders()),
                )
        return self._cv

    # ---- run bookkeeping ----
    def begin(self, command: str) -> None:
        self.run_id = db.start_run(self.conn, command)

    def end(self, notes: str | None = None) -> None:
        if self.run_id is None:
            return
        u = self._llm.usage if self._llm else None
        db.finish_run(
            self.conn, self.run_id,
            llm_calls=u.calls if u else 0,
            input_tokens=u.input_tokens if u else 0,
            output_tokens=u.output_tokens if u else 0,
            cost_usd=u.cost_usd if u else 0.0,
            notes=notes,
        )
        if u and u.calls:
            logger.info("Token usage this run: {} calls, {} in / {} out tokens, est. ${:.4f}",
                        u.calls, u.input_tokens, u.output_tokens, u.cost_usd)


def make_context(settings: Settings, db_path: Path | str | None = None) -> Context:
    if db_path is None:
        db_path = settings.data_dir / ("jobpilot.mock.db" if settings.mock else "jobpilot.db")
    conn = db.connect(db_path)
    return Context(settings=settings, conn=conn)

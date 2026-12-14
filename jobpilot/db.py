"""SQLite storage: jobs, status history, sends, runs (token usage), small key-value store."""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .models import Job, JobStatus

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    source          TEXT NOT NULL,
    url             TEXT NOT NULL UNIQUE,
    dedupe_key      TEXT NOT NULL UNIQUE,
    company         TEXT NOT NULL,
    title           TEXT NOT NULL,
    location        TEXT DEFAULT '',
    description     TEXT DEFAULT '',
    contact_email   TEXT,
    posted_at       TEXT,
    found_at        TEXT NOT NULL,
    fit_score       INTEGER,
    fit_reasoning   TEXT,
    matched_skills  TEXT,          -- JSON list
    missing_skills  TEXT,          -- JSON list
    red_flags       TEXT,          -- JSON list
    status          TEXT NOT NULL DEFAULT 'found',
    output_dir      TEXT,
    applied_at      TEXT,
    message_id      TEXT,
    notes           TEXT,
    updated_at      TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);

CREATE TABLE IF NOT EXISTS status_history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id      INTEGER NOT NULL REFERENCES jobs(id),
    from_status TEXT,
    to_status   TEXT NOT NULL,
    note        TEXT,
    at          TEXT NOT NULL
);

-- One row per real email to an employer. UNIQUE(job_id) and UNIQUE(dedupe_key)
-- make a second application to the same job or company+role impossible.
CREATE TABLE IF NOT EXISTS sends (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id      INTEGER NOT NULL UNIQUE REFERENCES jobs(id),
    dedupe_key  TEXT NOT NULL UNIQUE,
    to_email    TEXT NOT NULL,
    message_id  TEXT,
    sent_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    command        TEXT NOT NULL,
    started_at     TEXT NOT NULL,
    finished_at    TEXT,
    llm_calls      INTEGER DEFAULT 0,
    input_tokens   INTEGER DEFAULT 0,
    output_tokens  INTEGER DEFAULT 0,
    cost_usd       REAL DEFAULT 0,
    notes          TEXT
);

CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""

JSON_FIELDS = {"matched_skills", "missing_skills", "red_flags"}
UPDATABLE = {
    "fit_score", "fit_reasoning", "matched_skills", "missing_skills", "red_flags",
    "output_dir", "applied_at", "message_id", "notes", "contact_email",
}

_COMPANY_SUFFIXES = r"\b(inc|incorporated|llc|ltd|limited|corp|corporation|co|company|gmbh|pty|plc|ph|opc)\b"
_TITLE_NOISE = r"\((?:[^)]*)\)|\[(?:[^\]]*)\]|\b(remote|hybrid|onsite|on-site|wfh|work from home|urgent|hiring)\b"


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _squash(text: str) -> str:
    text = re.sub(r"[^a-z0-9+#]+", " ", text.lower())
    return re.sub(r"\s+", " ", text).strip()


def normalize_company(company: str) -> str:
    return _squash(re.sub(_COMPANY_SUFFIXES, " ", company.lower()))


def normalize_title(title: str) -> str:
    """Lowercase, drop bracketed tags and work-mode words, collapse punctuation.

    'Web Developer (Remote) - PH' and 'web developer – ph' map to the same key.
    """
    t = re.sub(_TITLE_NOISE, " ", title.lower())
    return _squash(t)


def dedupe_key(company: str, title: str) -> str:
    return f"{normalize_company(company)}|{normalize_title(title)}"


def connect(path: Path | str) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15)
    conn.row_factory = sqlite3.Row
    if str(path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")   # the website reads while the agent writes
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    for f in JSON_FIELDS:
        if d.get(f):
            d[f] = json.loads(d[f])
        else:
            d[f] = []
    return d


def row_to_job(row: sqlite3.Row) -> Job:
    d = _row_to_dict(row)
    return Job.model_validate({k: v for k, v in d.items() if k in Job.model_fields})


def is_duplicate(conn: sqlite3.Connection, job: Job) -> bool:
    cur = conn.execute(
        "SELECT 1 FROM jobs WHERE url = ? OR dedupe_key = ? LIMIT 1",
        (job.url.strip(), dedupe_key(job.company, job.title)),
    )
    return cur.fetchone() is not None


def insert_job(conn: sqlite3.Connection, job: Job, status: JobStatus | None = None) -> int | None:
    """Insert a job. Returns the new id, or None if it is a duplicate (by URL or company+title)."""
    if is_duplicate(conn, job):
        return None
    st = (status or job.status).value
    now = utcnow_iso()
    try:
        cur = conn.execute(
            """INSERT INTO jobs (source, url, dedupe_key, company, title, location, description,
                   contact_email, posted_at, found_at, status, notes, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (job.source, job.url.strip(), dedupe_key(job.company, job.title), job.company,
             job.title, job.location, job.description, job.contact_email, job.posted_at,
             now, st, job.notes, now),
        )
    except sqlite3.IntegrityError:
        return None
    conn.execute(
        "INSERT INTO status_history (job_id, from_status, to_status, note, at) VALUES (?,?,?,?,?)",
        (cur.lastrowid, None, st, "inserted", now),
    )
    conn.commit()
    return int(cur.lastrowid)


def get_job(conn: sqlite3.Connection, job_id: int) -> Job | None:
    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return row_to_job(row) if row else None


def get_job_row(conn: sqlite3.Connection, job_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return _row_to_dict(row) if row else None


def list_jobs(
    conn: sqlite3.Connection,
    statuses: Iterable[JobStatus | str] | None = None,
    limit: int | None = None,
    order: str = "id ASC",
) -> list[Job]:
    sql = "SELECT * FROM jobs"
    params: list[Any] = []
    if statuses:
        vals = [s.value if isinstance(s, JobStatus) else s for s in statuses]
        sql += f" WHERE status IN ({','.join('?' * len(vals))})"
        params.extend(vals)
    if order not in {"id ASC", "id DESC", "fit_score DESC"}:
        order = "id ASC"
    sql += f" ORDER BY {order}"
    if limit:
        sql += " LIMIT ?"
        params.append(int(limit))
    return [row_to_job(r) for r in conn.execute(sql, params).fetchall()]


def all_rows(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [_row_to_dict(r) for r in conn.execute("SELECT * FROM jobs ORDER BY id").fetchall()]


def set_status(conn: sqlite3.Connection, job_id: int, status: JobStatus, note: str | None = None) -> None:
    row = conn.execute("SELECT status, notes FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if row is None:
        raise KeyError(f"job {job_id} not found")
    now = utcnow_iso()
    notes = row["notes"]
    if note:
        notes = f"{notes}\n{note}" if notes else note
    conn.execute(
        "UPDATE jobs SET status = ?, notes = ?, updated_at = ? WHERE id = ?",
        (status.value, notes, now, job_id),
    )
    conn.execute(
        "INSERT INTO status_history (job_id, from_status, to_status, note, at) VALUES (?,?,?,?,?)",
        (job_id, row["status"], status.value, note, now),
    )
    conn.commit()


def update_fields(conn: sqlite3.Connection, job_id: int, **fields: Any) -> None:
    bad = set(fields) - UPDATABLE
    if bad:
        raise ValueError(f"cannot update fields: {bad}")
    if not fields:
        return
    vals = [json.dumps(v) if k in JSON_FIELDS else v for k, v in fields.items()]
    cols = ", ".join(f"{k} = ?" for k in fields)
    conn.execute(f"UPDATE jobs SET {cols}, updated_at = ? WHERE id = ?", (*vals, utcnow_iso(), job_id))
    conn.commit()


# ---------- sends ----------

def already_sent(conn: sqlite3.Connection, job_id: int, key: str) -> bool:
    cur = conn.execute("SELECT 1 FROM sends WHERE job_id = ? OR dedupe_key = ?", (job_id, key))
    return cur.fetchone() is not None


def count_sends_since(conn: sqlite3.Connection, since_iso_utc: str) -> int:
    return conn.execute("SELECT COUNT(*) FROM sends WHERE sent_at >= ?", (since_iso_utc,)).fetchone()[0]


def record_send(conn: sqlite3.Connection, job_id: int, key: str, to_email: str, message_id: str) -> str:
    now = utcnow_iso()
    conn.execute(
        "INSERT INTO sends (job_id, dedupe_key, to_email, message_id, sent_at) VALUES (?,?,?,?,?)",
        (job_id, key, to_email, message_id, now),
    )
    conn.execute(
        "UPDATE jobs SET applied_at = ?, message_id = ?, updated_at = ? WHERE id = ?",
        (now, message_id, now, job_id),
    )
    conn.commit()
    return now


# ---------- runs (token usage) ----------

def start_run(conn: sqlite3.Connection, command: str) -> int:
    cur = conn.execute("INSERT INTO runs (command, started_at) VALUES (?, ?)", (command, utcnow_iso()))
    conn.commit()
    return int(cur.lastrowid)


def finish_run(conn: sqlite3.Connection, run_id: int, *, llm_calls: int, input_tokens: int,
               output_tokens: int, cost_usd: float, notes: str | None = None) -> None:
    conn.execute(
        """UPDATE runs SET finished_at = ?, llm_calls = ?, input_tokens = ?, output_tokens = ?,
               cost_usd = ?, notes = ? WHERE id = ?""",
        (utcnow_iso(), llm_calls, input_tokens, output_tokens, cost_usd, notes, run_id),
    )
    conn.commit()


# ---------- key-value ----------

def kv_get(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def kv_set(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                 (key, value))
    conn.commit()

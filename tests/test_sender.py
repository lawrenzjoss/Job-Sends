"""Phase 6: sending gates - approval, DRY_RUN, daily cap, never twice, PDFs only, retries."""
from __future__ import annotations

import smtplib
from pathlib import Path

import pytest

from jobpilot import db
from jobpilot.context import FIXTURES_DIR
from jobpilot.cv_parser import load_master_cv
from jobpilot.models import Job, JobStatus
from jobpilot.sender import SendBlocked, send_approved, send_one, smtp_send


class Outbox:
    def __init__(self, fail_with: Exception | None = None):
        self.messages, self.fail_with = [], fail_with

    def __call__(self, env, msg):
        if self.fail_with:
            raise self.fail_with
        self.messages.append(msg)


@pytest.fixture
def live_ctx(ctx):
    """A non-mock context with DRY_RUN off and SMTP 'configured' (transport is faked in tests)."""
    ctx._cv = load_master_cv(FIXTURES_DIR / "sample_master_cv.md")
    env = ctx.settings.env
    env.dry_run = False
    env.smtp_user, env.smtp_password = "maria.sender@gmail.com", "app-password"
    return ctx


def approved_job(ctx, tmp_path: Path, n: int, company="Acme", title=None, email="hr@acme.example.com",
                 pdf=True) -> Job:
    out = tmp_path / f"job{n}"
    out.mkdir()
    if pdf:
        (out / "cv.pdf").write_bytes(b"%PDF-1.4 cv")
        (out / "cover_letter.pdf").write_bytes(b"%PDF-1.4 letter")
    jid = db.insert_job(ctx.conn, Job(source="t", url=f"https://x/{n}", company=company,
                                      title=title or f"Web Developer {n}", contact_email=email),
                        status=JobStatus.APPROVED)
    db.update_fields(ctx.conn, jid, output_dir=str(out), fit_score=80)
    return db.get_job(ctx.conn, jid)


def test_sends_approved_job(live_ctx, tmp_path):
    job = approved_job(live_ctx, tmp_path, 1, title="Junior Web Developer")
    box = Outbox()
    assert send_approved(live_ctx, transport=box)["sent"] == 1
    msg = box.messages[0]
    assert msg["Subject"] == "Application for Junior Web Developer - Maria Santos"
    assert msg["To"] == "hr@acme.example.com"
    assert [p.get_filename() for p in msg.iter_attachments()] == ["Maria_Santos_CV.pdf",
                                                                 "Maria_Santos_Cover_Letter.pdf"]
    saved = db.get_job(live_ctx.conn, job.id)
    assert saved.status == JobStatus.SENT and saved.applied_at
    assert db.get_job_row(live_ctx.conn, job.id)["message_id"] == msg["Message-ID"]


def test_dry_run_blocks_send(live_ctx, tmp_path):
    live_ctx.settings.env.dry_run = True
    job = approved_job(live_ctx, tmp_path, 1)
    box = Outbox()
    counts = send_approved(live_ctx, transport=box)
    assert counts["sent"] == 0 and counts["blocked"] == 1
    assert box.messages == []
    assert db.get_job(live_ctx.conn, job.id).status == JobStatus.APPROVED
    assert (Path(job.output_dir) / "email_preview.txt").read_text(encoding="utf-8").startswith("DRY RUN")


def test_mock_mode_is_always_dry(mock_ctx, tmp_path):
    mock_ctx.settings.env.dry_run = False                 # even if someone flips it
    mock_ctx._cv = load_master_cv(FIXTURES_DIR / "sample_master_cv.md")
    approved_job(mock_ctx, tmp_path, 1)
    box = Outbox()
    send_approved(mock_ctx, transport=box)
    assert box.messages == []


def test_unapproved_jobs_never_send(live_ctx, tmp_path):
    job = approved_job(live_ctx, tmp_path, 1)
    db.set_status(live_ctx.conn, job.id, JobStatus.PENDING_APPROVAL)
    with pytest.raises(SendBlocked):
        send_one(live_ctx, db.get_job(live_ctx.conn, job.id), transport=Outbox())
    assert send_approved(live_ctx, transport=Outbox())["sent"] == 0   # only 'approved' are picked up


def test_daily_cap(live_ctx, tmp_path):
    live_ctx.settings.config.applications.daily_cap = 2
    for n in range(4):
        approved_job(live_ctx, tmp_path, n, company=f"Company {n}")
    box = Outbox()
    counts = send_approved(live_ctx, transport=box)
    assert counts["sent"] == 2 and len(box.messages) == 2
    assert len(db.list_jobs(live_ctx.conn, statuses=[JobStatus.APPROVED])) == 2   # wait for tomorrow
    assert send_approved(live_ctx, transport=box)["sent"] == 0                   # still capped today


def test_never_twice_same_company_role(live_ctx, tmp_path):
    first = approved_job(live_ctx, tmp_path, 1, company="Acme", title="Web Developer")
    box = Outbox()
    send_approved(live_ctx, transport=box)
    # Same company + role re-posted under another URL and somehow approved again.
    live_ctx.conn.execute("UPDATE jobs SET url = 'https://old' WHERE id = ?", (first.id,))
    live_ctx.conn.execute("UPDATE jobs SET dedupe_key = 'renamed' WHERE id = ?", (first.id,))
    again = approved_job(live_ctx, tmp_path, 2, company="ACME Inc.", title="Web Developer (Remote)")
    counts = send_approved(live_ctx, transport=box)
    assert counts["sent"] == 0 and len(box.messages) == 1
    assert db.get_job(live_ctx.conn, again.id).status == JobStatus.APPROVED


def test_crash_after_send_cannot_double_send(live_ctx, tmp_path):
    job = approved_job(live_ctx, tmp_path, 1)
    box = Outbox()
    send_one(live_ctx, job, transport=box)
    # Simulate a crash that left the status as 'approved' after the email went out.
    live_ctx.conn.execute("UPDATE jobs SET status = 'approved' WHERE id = ?", (job.id,))
    live_ctx.conn.commit()
    assert send_approved(live_ctx, transport=box)["sent"] == 0
    assert len(box.messages) == 1


def test_failed_send_is_rolled_back_and_retried_later(live_ctx, tmp_path):
    job = approved_job(live_ctx, tmp_path, 1)
    counts = send_approved(live_ctx, transport=Outbox(fail_with=smtplib.SMTPServerDisconnected("gone")))
    assert counts["failed"] == 1
    assert db.get_job(live_ctx.conn, job.id).status == JobStatus.APPROVED
    assert live_ctx.conn.execute("SELECT COUNT(*) FROM sends").fetchone()[0] == 0
    assert send_approved(live_ctx, transport=Outbox())["sent"] == 1


def test_recipient_refused_marks_failed(live_ctx, tmp_path):
    job = approved_job(live_ctx, tmp_path, 1)
    err = smtplib.SMTPRecipientsRefused({"hr@acme.example.com": (550, b"no such user")})
    send_approved(live_ctx, transport=Outbox(fail_with=err))
    assert db.get_job(live_ctx.conn, job.id).status == JobStatus.FAILED


def test_no_email_becomes_manual_and_missing_pdf_blocks(live_ctx, tmp_path):
    a = approved_job(live_ctx, tmp_path, 1, email=None)
    b = approved_job(live_ctx, tmp_path, 2, company="Beta", pdf=False)
    counts = send_approved(live_ctx, transport=Outbox())
    assert counts["manual"] == 1 and counts["blocked"] == 1
    assert db.get_job(live_ctx.conn, a.id).status == JobStatus.MANUAL
    assert db.get_job(live_ctx.conn, b.id).status == JobStatus.APPROVED


def test_test_send_goes_only_to_you_and_records_nothing(live_ctx, tmp_path):
    from jobpilot.sender import send_test
    live_ctx.settings.env.dry_run = True
    job = approved_job(live_ctx, tmp_path, 1, title="Web Developer")
    box = Outbox()
    send_test(live_ctx, job.id, "me@gmail.com", transport=box)
    msg = box.messages[0]
    assert msg["To"] == "me@gmail.com" and msg["Subject"].startswith("[TEST] Application for")
    assert db.get_job(live_ctx.conn, job.id).status == JobStatus.APPROVED
    assert live_ctx.conn.execute("SELECT COUNT(*) FROM sends").fetchone()[0] == 0


def test_smtp_retries_temporary_errors(monkeypatch, settings):
    calls = []

    class FakeSMTP:
        def __init__(self, *a, **kw):
            calls.append(1)
            if len(calls) < 3:
                raise smtplib.SMTPConnectError(421, b"try later")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self): ...
        def login(self, u, p): ...
        def send_message(self, m): ...

    monkeypatch.setattr("jobpilot.sender.smtplib.SMTP", FakeSMTP)
    monkeypatch.setattr("jobpilot.sender.time.sleep", lambda s: None)
    smtp_send(settings.env, object())
    assert len(calls) == 3

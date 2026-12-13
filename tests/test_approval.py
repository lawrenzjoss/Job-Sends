"""Phase 5: approval requests, decisions, interactive review, Telegram callbacks, email fallback."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from jobpilot import db
from jobpilot.approval import decide, interactive_review, request_approvals
from jobpilot.models import Job, JobStatus
from jobpilot.pipeline import fetch_jobs, score_jobs, tailor_jobs
from jobpilot.sender import send_approval_email
from jobpilot.telegram_bot import _handle_update, parse_callback


@pytest.fixture
def tailored_mock(mock_ctx):
    fetch_jobs(mock_ctx)
    score_jobs(mock_ctx)
    tailor_jobs(mock_ctx, pdf=False)
    return mock_ctx


def by_company(ctx, name) -> Job:
    return [j for j in db.list_jobs(ctx.conn) if j.company == name][0]


def test_request_approvals_pending_and_manual(tailored_mock, capsys):
    counts = request_approvals(tailored_mock)
    assert counts == {"pending": 1, "manual": 1, "auto_approved": 0}
    assert by_company(tailored_mock, "Acme Web Studio").status == JobStatus.PENDING_APPROVAL
    assert by_company(tailored_mock, "Southpoint BPO Inc.").status == JobStatus.MANUAL
    out = capsys.readouterr().out
    assert "Fit: 84/100" in out and "DRY_RUN is on" in out and "apply yourself" in out


def test_decisions(tailored_mock):
    request_approvals(tailored_mock)
    acme = by_company(tailored_mock, "Acme Web Studio")
    assert decide(tailored_mock, acme.id, "later")
    assert db.get_job(tailored_mock.conn, acme.id).status == JobStatus.PENDING_APPROVAL
    assert decide(tailored_mock, acme.id, "approve")
    assert db.get_job(tailored_mock.conn, acme.id).status == JobStatus.APPROVED
    # Already decided: no second decision, and low_fit jobs can never be approved.
    assert not decide(tailored_mock, acme.id, "reject")
    growth = by_company(tailored_mock, "GrowthLab Asia")
    assert not decide(tailored_mock, growth.id, "approve")
    assert not decide(tailored_mock, 999, "approve")


def test_interactive_review(tailored_mock):
    request_approvals(tailored_mock)
    answers = iter(["r"])
    counts = interactive_review(tailored_mock, input_fn=lambda _: next(answers))
    assert counts == {"approved": 0, "rejected": 1, "skipped": 0}
    assert by_company(tailored_mock, "Acme Web Studio").status == JobStatus.REJECTED


def test_auto_send_off_by_default_and_opt_in(ctx, tmp_path):
    def tailored_job(url, title):
        jid = db.insert_job(ctx.conn, Job(source="t", url=url, company="Acme", title=title,
                                          contact_email="hr@acme.example.com"), status=JobStatus.TAILORED)
        db.update_fields(ctx.conn, jid, output_dir=str(tmp_path), fit_score=80)
        return jid

    j1 = tailored_job("https://x/1", "Web Developer")
    request_approvals(ctx)
    assert db.get_job(ctx.conn, j1).status == JobStatus.PENDING_APPROVAL   # waits for you

    ctx.settings.env.auto_send = True
    j2 = tailored_job("https://x/2", "Software Developer")
    counts = request_approvals(ctx)
    assert counts["auto_approved"] == 1
    assert db.get_job(ctx.conn, j2).status == JobStatus.APPROVED


# ---------- Telegram ----------

class FakeBot:
    def __init__(self):
        self.sent, self.edited = [], []

    async def send_message(self, chat_id, text, **kw):
        self.sent.append((chat_id, text))

    async def edit_message_reply_markup(self, chat_id, message_id, reply_markup=None):
        self.edited.append(message_id)


def callback(chat_id: int, data: str):
    answers = []

    async def answer(text=None):
        answers.append(text)

    q = SimpleNamespace(data=data, message=SimpleNamespace(chat_id=chat_id, message_id=7), answer=answer)
    return SimpleNamespace(message=None, callback_query=q, update_id=1), answers


def test_parse_callback():
    assert parse_callback("ap:12") == ("approve", 12)
    assert parse_callback("rj:3") == ("reject", 3)
    assert parse_callback("xx:3") is None and parse_callback("garbage") is None


def test_telegram_button_approves_only_from_your_chat(tailored_mock):
    request_approvals(tailored_mock)
    tailored_mock.settings.env.telegram_chat_id = "1111"
    acme = by_company(tailored_mock, "Acme Web Studio")
    bot = FakeBot()

    stranger, answers = callback(2222, f"ap:{acme.id}")
    asyncio.run(_handle_update(tailored_mock, bot, stranger))
    assert answers == ["Not allowed."]
    assert db.get_job(tailored_mock.conn, acme.id).status == JobStatus.PENDING_APPROVAL

    mine, answers = callback(1111, f"ap:{acme.id}")
    asyncio.run(_handle_update(tailored_mock, bot, mine))
    assert answers == ["Approved"]
    assert db.get_job(tailored_mock.conn, acme.id).status == JobStatus.APPROVED
    assert bot.edited == [7]                                    # buttons removed after the tap


# ---------- email fallback ----------

def test_approval_email_fallback(tailored_mock):
    request_approvals(tailored_mock)
    env = tailored_mock.settings.env
    env.smtp_user, env.notify_email = "me@gmail.com", "me@gmail.com"
    sent = []
    jobs = db.list_jobs(tailored_mock.conn, statuses=[JobStatus.PENDING_APPROVAL, JobStatus.MANUAL])
    send_approval_email(tailored_mock, jobs, transport=lambda e, m: sent.append(m))
    msg = sent[0]
    assert msg["To"] == "me@gmail.com" and "ready for your review" in msg["Subject"]
    names = [p.get_filename() for p in msg.iter_attachments()]
    assert len(names) == 4 and all(n.endswith(".docx") for n in names)   # pdf=False in this fixture
    assert "python -m jobpilot approve" in msg.get_body(preferencelist=("plain",)).get_content()

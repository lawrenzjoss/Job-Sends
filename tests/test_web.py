"""Review website: agent run, side-by-side review, approve/skip, and the safety gates."""
from __future__ import annotations

from pathlib import Path

import pytest

from jobpilot import db
from jobpilot.config import AppConfig, EnvSettings, Settings
from jobpilot.models import JobStatus
from jobpilot.web.app import create_app


@pytest.fixture
def web(tmp_path):
    settings = Settings(root=tmp_path, config=AppConfig(), env=EnvSettings(), mock=True)
    db_path = tmp_path / "web.db"
    app = create_app(settings, db_path=db_path, make_pdf=False)
    app.testing = True
    client = app.test_client()
    token = app.config["JOBPILOT_TOKEN"]
    worker = app.config["JOBPILOT_WORKER"]
    conn = db.connect(db_path)
    yield client, token, worker, conn
    conn.close()


def status_of(conn, title_part: str) -> JobStatus:
    row = conn.execute("SELECT status FROM jobs WHERE title LIKE ?", (f"%{title_part}%",)).fetchone()
    return JobStatus(row[0])


def test_dashboard_loads_in_mock_mode(web):
    client, *_ = web
    r = client.get("/")
    assert r.status_code == 200
    assert b"Start search" in r.data and b"MOCK" in r.data


def test_agent_run_then_review_side_by_side(web):
    client, token, worker, conn = web
    worker.run_sync()
    assert worker.state["stage"] == "done"
    assert worker.state["counts"]["tailored"] == 2          # Acme (84) and Southpoint (74); GrowthLab is low fit

    r = client.get("/review")
    page = r.get_data(as_text=True)
    # Best fit first, with the job description on one side and the tailored CV on the other.
    assert "Junior Web Developer" in page and "Acme Web Studio" in page
    assert "Job description" in page and "Tailored CV" in page and "Cover letter" in page
    assert "Maria Santos" in page                            # HTML CV preview (no PDF in tests)
    assert "1 of 2" in page


def test_approve_in_mock_sends_nothing_and_moves_to_next(web):
    client, token, worker, conn = web
    worker.run_sync()
    acme, out = conn.execute("SELECT id, output_dir FROM jobs WHERE company = 'Acme Web Studio'").fetchone()
    for name in ("cv.pdf", "cover_letter.pdf"):           # tests skip Word; stand-in PDFs
        (Path(out) / name).write_bytes(b"%PDF-1.4 test")

    r = client.post(f"/review/{acme}", data={"token": token, "action": "approve"}, follow_redirects=True)
    page = r.get_data(as_text=True)
    assert "DRY RUN" in page and "nothing was emailed" in page
    assert status_of(conn, "Web Developer") == JobStatus.APPROVED
    assert conn.execute("SELECT COUNT(*) FROM sends").fetchone()[0] == 0
    assert "Southpoint" in page                              # next job is shown right away


def test_approve_without_email_becomes_manual_then_mark_applied(web):
    client, token, worker, conn = web
    worker.run_sync()
    sp = conn.execute("SELECT id FROM jobs WHERE company LIKE 'Southpoint%'").fetchone()[0]

    r = client.post(f"/review/{sp}", data={"token": token, "action": "approve"}, follow_redirects=True)
    page = r.get_data(as_text=True)
    assert "Open application page" in page and "I applied" in page
    assert status_of(conn, "IT Support") == JobStatus.MANUAL

    client.post(f"/job/{sp}/applied", data={"token": token})
    assert status_of(conn, "IT Support") == JobStatus.SENT
    assert conn.execute("SELECT COUNT(*) FROM sends").fetchone()[0] == 0   # nothing was emailed


def test_skip_and_later(web):
    client, token, worker, conn = web
    worker.run_sync()
    acme = conn.execute("SELECT id FROM jobs WHERE company = 'Acme Web Studio'").fetchone()[0]

    r = client.post(f"/review/{acme}", data={"token": token, "action": "later"}, follow_redirects=True)
    assert "Southpoint" in r.get_data(as_text=True)          # deferred job goes to the back of the queue
    assert status_of(conn, "Web Developer") in (JobStatus.PENDING_APPROVAL, JobStatus.TAILORED)

    client.post(f"/review/{acme}", data={"token": token, "action": "skip"})
    assert status_of(conn, "Web Developer") == JobStatus.REJECTED


def test_forms_need_the_page_token(web):
    client, token, worker, conn = web
    worker.run_sync()
    acme = conn.execute("SELECT id FROM jobs WHERE company = 'Acme Web Studio'").fetchone()[0]
    r = client.post(f"/review/{acme}", data={"action": "approve"})
    assert r.status_code == 400
    assert status_of(conn, "Web Developer") == JobStatus.PENDING_APPROVAL
    assert client.post("/agent/start", data={}).status_code == 400


def test_files_route_only_serves_application_files(web):
    client, token, worker, conn = web
    worker.run_sync()
    acme = conn.execute("SELECT id FROM jobs WHERE company = 'Acme Web Studio'").fetchone()[0]
    assert client.get(f"/files/{acme}/cv.docx").status_code == 200
    assert client.get(f"/files/{acme}/job.json").status_code == 404
    assert client.get(f"/files/{acme}/..%2F..%2Fweb.db").status_code == 404


def test_rejects_requests_for_other_hosts(web):
    client, *_ = web
    client.application.testing = False
    try:
        assert client.get("/", headers={"Host": "evil.example.com"}).status_code == 403
        assert client.get("/", headers={"Host": "127.0.0.1:8765"}).status_code == 200
    finally:
        client.application.testing = True


def test_review_empty_and_history(web):
    client, *_ = web
    assert b"Nothing to review" in client.get("/review").data
    assert client.get("/history").status_code == 200


def test_warns_when_pdfs_are_missing(web):
    client, token, worker, conn = web
    worker.run_sync()
    page = client.get("/review").get_data(as_text=True)
    assert "PDFs are missing" in page


def test_copy_cover_letter_text_is_on_the_review_page(web):
    client, token, worker, conn = web
    worker.run_sync()
    page = client.get("/review").get_data(as_text=True)
    assert "Copy cover letter" in page and "const letterText" in page and "Maria Santos" in page

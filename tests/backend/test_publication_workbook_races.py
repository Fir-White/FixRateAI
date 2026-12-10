"""Supported Excel writers and new publication transitions serialize on the book."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic

from sqlalchemy import text

from tests.backend.test_draft_plans import BASE
from tests.backend.test_management import managed
from tests.backend.test_publication import PATH, approve, publishing
from tests.backend.test_publication_workbook_freshness import evidence_draft, supersede
from tests.backend.test_runtime_integration import runtime
from tests.backend.test_workbooks import workbook_site
from tests.fixtures.mixed_year_e2e import snapshot


def wait_for_block(engine, pid):
    deadline = monotonic() + 10
    while monotonic() < deadline:
        with engine.connect() as conn:
            if conn.scalar(text("SELECT cardinality(pg_blocking_pids(:pid))>0"), dict(pid=pid)):
                return
        Event().wait(.02)
    raise AssertionError("Expected a real PostgreSQL lock wait, not merely two running threads")


def test_link_writer_commits_first_and_waiting_approval_rejects_stale_evidence(workbook_site, monkeypatch):
    from app.integration import publication, workbook_source_links

    engine, _, _, _, ids = workbook_site
    chief, record, command, version, link = evidence_draft(workbook_site)
    response = chief.post(f"{BASE}/{record['draft_id']}/publication-proposals", json=command)
    assert response.status_code == 201 and response.json()["can_approve"], response.text
    proposal = response.json()
    writer_holds, release_writer, publisher_attempts = Event(), Event(), Event()
    checked, lock = workbook_source_links._checked_links, publication.lock_book
    pids = {}

    def held_writer(v, *args, **kwargs):
        if kwargs.get("lock"):
            writer_holds.set()
            assert release_writer.wait(15), "Writer release was not signalled"
        return checked(v, *args, **kwargs)

    def tracked_lock(v, book):
        pids["publisher"] = v.session.scalar(text("SELECT pg_backend_pid()"))
        publisher_attempts.set()
        return lock(v, book)

    monkeypatch.setattr(workbook_source_links, "_checked_links", held_writer)
    monkeypatch.setattr(publication, "lock_book", tracked_lock)
    with ThreadPoolExecutor(max_workers=2) as pool:
        writing = pool.submit(supersede, chief, version, link)
        try:
            assert writer_holds.wait(10)
            approving = pool.submit(chief.post, PATH + proposal["proposal_id"] + "/approve", json=dict(
                expected_digest=proposal["proposal_digest"], reason="TEST ONLY explicit approval"))
            assert publisher_attempts.wait(10)
            wait_for_block(engine, pids["publisher"])
        finally:
            release_writer.set()
        writing.result(timeout=15)
        result = approving.result(timeout=15)
    assert result.status_code == 409, result.text
    stored = chief.get(PATH + proposal["proposal_id"]).json()
    assert stored["state"] == "prepared" and stored["approval_token"] is None
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM work_orders WHERE site_id=:site"), dict(site=ids["site"])) == 0
        assert conn.scalar(text("""SELECT count(*) FROM audit_events WHERE site_id=:site
            AND action IN ('approve','publish')"""), dict(site=ids["site"])) == 0


def test_publish_holds_book_until_commit_then_deletion_and_exact_replay_succeed(workbook_site, monkeypatch):
    from app.integration import publication, workbooks

    engine, _, admin, _, ids = workbook_site
    chief, record, command, version, _ = evidence_draft(workbook_site)
    response = chief.post(f"{BASE}/{record['draft_id']}/publication-proposals", json=command)
    assert response.status_code == 201 and response.json()["can_approve"], response.text
    proposal = approve(admin, response.json())
    command = publishing(proposal)
    verified, release_publisher, deleting_attempts = Event(), Event(), Event()
    verify, lock = publication.verify_frozen_evidence, workbooks.lock_book
    pids = {}

    def held_verifier(*args, **kwargs):
        result = verify(*args, **kwargs)
        verified.set()
        assert release_publisher.wait(15), "Publication release was not signalled"
        return result

    def tracked_delete(v, book):
        pids["delete"] = v.session.scalar(text("SELECT pg_backend_pid()"))
        deleting_attempts.set()
        return lock(v, book)

    monkeypatch.setattr(publication, "verify_frozen_evidence", held_verifier)
    monkeypatch.setattr(workbooks, "lock_book", tracked_delete)
    with ThreadPoolExecutor(max_workers=2) as pool:
        publishing_result = pool.submit(chief.post, PATH + proposal["proposal_id"] + "/publish", json=command)
        try:
            assert verified.wait(10)
            deleting = pool.submit(chief.delete, version.rsplit("/versions/", 1)[0], params={"expected_version": 1})
            assert deleting_attempts.wait(10)
            wait_for_block(engine, pids["delete"])
        finally:
            release_publisher.set()
        result = publishing_result.result(timeout=15)
        deleted = deleting.result(timeout=15)
    assert result.status_code == 200 and result.json()["state"] == "published", result.text
    assert deleted.status_code == 204, deleted.text
    # A completed retry must not call the held verifier or require a live book.
    before = snapshot(engine, ids["site"])
    assert chief.post(PATH + proposal["proposal_id"] + "/publish", json=command).json() == result.json()
    assert snapshot(engine, ids["site"]) == before
    with engine.connect() as conn:
        for table in ("draft_publications", "published_catalog_tasks", "published_catalog_obligations",
                      "schedule_entries", "work_orders", "work_assignments", "maintenance_notifications"):
            assert conn.scalar(text(f"SELECT count(*) FROM {table} WHERE site_id=:site"), dict(site=ids["site"])) == 1

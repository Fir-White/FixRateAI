"""Operator retry is scoped, atomic and deliberately not a user API operation."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text

from app.integration import source_revision_worker as worker
from tests.backend.test_management import config, equipment, managed
from tests.backend.test_runtime_integration import PREFIX, runtime

ROOT = Path(__file__).resolve().parents[2]
BASE = PREFIX + "/technical-instructions"


@pytest.fixture
def instruction(managed, monkeypatch):
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", "mvp")
    engine, app, admin, _, ids = managed
    asset = equipment(admin, ids)["equipment_id"]
    chief = admin.chief
    zone = ZoneInfo(chief.get("/api/v1/auth/session").json()["profile"]["timezone"])
    draft = chief.post(f"{PREFIX}/equipment/{asset}/service-configurations",
                       json=config(datetime.now(zone).date(), enabled=False))
    assert draft.status_code == 201, draft.text
    fields = dict(title="Учебная инструкция", document_type="manual",
                  operation_ids=[draft.json()["operation_id"]], equipment_id=asset)
    try:
        yield engine, app, chief, ids["site"], fields
    finally:
        with engine.begin() as conn:
            for name in ("technical_instruction_operations", "technical_instruction_revisions",
                         "technical_instruction_documents"):
                conn.execute(text(f"DELETE FROM {name} WHERE site_id=:site"), ids)


@pytest.mark.parametrize("newer", [False, True], ids=["current", "superseded"])
def test_operator_retry_preserves_scope_and_current_citation(instruction, monkeypatch, newer):
    engine, app, chief, site, fields = instruction
    assert engine.url.host == "127.0.0.1" and engine.url.database.startswith("fixrate_test_")
    contents = {1: "Кварцеведомер: сверить старый журнал.", 2: "Кварцеведомер: проверить текущую ведомость."}
    first = chief.post(BASE, json=dict(fields, request_id=str(uuid4()), content=contents[1]))
    assert first.status_code == 201, first.text
    document = first.json()["document_id"]
    path = f"{BASE}/{document}"
    scope = dict(site=site, doc=document)

    def approve(revision):
        result = chief.post(path + "/approve", json={"expected_revision": revision})
        assert result.status_code == 200, result.text

    def queue_state():
        with engine.connect() as conn:
            return conn.execute(text("""
                SELECT event_id,source_revision,status,published_at FROM source_revision_events
                WHERE site_id=:site AND entity_type='technical_instruction' AND entity_id=:doc
                ORDER BY source_revision
            """), scope).all()

    def audits():
        with engine.connect() as conn:
            return conn.execute(text("""
                SELECT actor_type,actor_user_id,entity_type,entity_id,before_snapshot,after_snapshot
                FROM audit_events WHERE site_id=:site AND action='operator_instruction_index_retry'
            """), scope).all()

    def index_keys():
        with engine.connect() as conn:
            return conn.execute(text("""
                SELECT revision,part_index FROM technical_instruction_search
                WHERE site_id=:site AND document_id=:doc ORDER BY revision,part_index
            """), scope).all()

    def run(*, url=engine.url, target=site, revision=1, confirm=True):
        args = [sys.executable, "-B", str(ROOT / "scripts/release_runtime.py"), "retry-instruction-index",
                "--site-id", str(target), "--document-id", document, "--revision", str(revision)]
        if confirm:
            args += ["--confirm-retry"]
        return subprocess.run(args, cwd=ROOT, env=dict(os.environ, DATABASE_URL=url.render_as_string(hide_password=False)),
                              capture_output=True, text=True, encoding="utf-8", timeout=30)

    def status(result):
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)["status"]

    approve(1)
    index = worker.index_instruction

    def fail_after_index(session, event):
        index(session, event)
        session.execute(text("SELECT 1 / 0"))

    with monkeypatch.context() as fail:
        fail.setattr(worker, "index_instruction", fail_after_index)
        assert worker.process_pending_revisions(app) == 0
    original, = queue_state()
    assert original.status == "failed" and original.published_at is None and index_keys() == []

    if newer:
        edited = chief.post(path + "/revisions", json=dict(
            fields, expected_revision=1, request_id=str(uuid4()), content=contents[2]))
        assert edited.status_code == 201, edited.text
        approve(2)
        assert status(run(revision=2)) == "not_requeued"  # Already pending.
        assert worker.process_pending_revisions(app) == 1
        assert status(run(revision=2)) == "not_requeued"  # Already published.
    else:
        web = chief.post(f"{PREFIX}/source/revisions/{original.event_id}/published")
        assert web.status_code in (403, 404)
        assert run(confirm=False).returncode == 2
        assert run(revision=0).returncode == 2
        assert status(run(target=uuid4())) == "not_requeued"
        with engine.begin() as conn:
            catalog_event = conn.scalar(text("""
                INSERT INTO source_revision_events
                    (site_id,scope,source_revision,entity_type,entity_id,change_type,payload,status)
                VALUES (:site,'instruction',2,'source_import',:doc,'source_revision','{}','failed')
                RETURNING event_id
            """), scope)
        assert status(run(revision=2)) == "not_requeued"
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT status FROM source_revision_events WHERE event_id=:event"),
                               {"event": catalog_event}) == "failed"
        role, password = f"rag_test_{uuid4().hex}", uuid4().hex
        with engine.begin() as conn:
            conn.exec_driver_sql(f"CREATE ROLE {role} LOGIN PASSWORD '{password}'")
        try:
            reader = engine.url.set(username=role, password=password)
            with engine.begin() as conn:
                conn.exec_driver_sql(f"GRANT SELECT ON source_revision_events TO {role}")
            denied = run(url=reader)
            assert denied.returncode == 1 and denied.stdout == "" and "Maintenance failed" in denied.stderr
            assert queue_state() == [original] and audits() == []
            with engine.begin() as conn:
                conn.exec_driver_sql(f"GRANT UPDATE(status) ON source_revision_events TO {role}")
            denied = run(url=reader)  # UPDATE permitted, audit INSERT denied: both must roll back.
            assert denied.returncode == 1 and denied.stdout == "" and "Maintenance failed" in denied.stderr
            assert queue_state() == [original] and audits() == []
        finally:
            with engine.begin() as conn:
                conn.exec_driver_sql(f"DROP OWNED BY {role}")
                conn.exec_driver_sql(f"DROP ROLE {role}")

    before = queue_state()
    assert audits() == [] and before[0] == original
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = sorted(status(future.result()) for future in (pool.submit(run), pool.submit(run)))
    assert outcomes == ["not_requeued", "requeued"]
    pending = queue_state()
    assert pending[0][:2] == original[:2] and pending[0][2:] == ("pending", None)
    assert pending[1:] == before[1:]
    assert audits() == [("system", None, "source_revision_events", original.event_id,
                         {"status": "failed"}, {"status": "pending", "document_id": document, "revision": 1})]
    assert worker.process_pending_revisions(app) == 1
    published = queue_state()
    assert published[0].event_id == original.event_id and published[0].status == "published"
    assert published[0].published_at is not None and published[1:] == before[1:]
    assert status(run()) == "not_requeued" and worker.process_pending_revisions(app) == 0
    assert len(audits()) == 1 and queue_state() == published
    current = 2 if newer else 1
    assert index_keys() == [(revision, 1) for revision in range(1, current + 1)]
    result = chief.get(PREFIX + "/rag/search", params={"q": "Кварцеведомер"}).json()
    assert [(cite["source_revision"], cite["snippet"]) for cite in result["citations"]] == [
        (f"rev-{current}", contents[current])
    ]
    if newer:
        old = chief.get(PREFIX + "/rag/search", params={"q": "Кварцеведомер", "requested_revision": "rev-1"})
        assert old.status_code == 200 and old.json()["citations"] == []

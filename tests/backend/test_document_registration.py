"""Transactional ingestion on the isolated runtime database, without a workspace."""
from hashlib import sha256
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.integration.projections import Views
from app.security.sessions import Principal
from tests.backend.test_document_extraction import source
from tests.backend.test_management import managed
from tests.backend.test_runtime_integration import runtime
from tests.backend.test_workbooks import BASE, CATALOG, workbook_site, upload
from tests.backend.test_assistant import assistant_case, rpc
from tests.backend.test_workbook_editor import office, start


@pytest.fixture
def registration(workbook_site, monkeypatch):
    from app.integration.document_analyses import register_batch
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", "mvp")
    engine, app, admin, _, ids = workbook_site
    principal = Principal(ids["chief"], ids["site"], "chief_engineer", "Test", "test@example.test", "Test", "UTC")

    def register(key, files, who=principal):
        with app.state.factory() as session:
            return register_batch(Views(session, app.state.models, who), key, files)

    try:
        yield register, engine, admin, ids
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM training_site_workers WHERE site_id=:site"), ids)
            conn.execute(text("DELETE FROM training_plan_versions WHERE site_id=:site"), ids)
            conn.execute(text("DELETE FROM document_import_effects WHERE site_id=:site"), ids)
            conn.execute(text("DELETE FROM document_decisions WHERE site_id=:site"), ids)
            conn.execute(text("DELETE FROM workbook_analysis_runs WHERE site_id=:site"), ids)


def test_duplicate_bytes_replay_and_atomic_failure(registration, monkeypatch):
    from app.integration import workbook_grid
    register, engine, _, ids = registration
    monkeypatch.setattr(workbook_grid, "link_registry_rows", lambda *_: pytest.fail("implicit link"))
    content = source()
    files = [("input.xlsx", content), ("alias.xlsx", content)]
    key = uuid4()
    with pytest.raises(HTTPException) as bad:
        register(key, files + [("broken.xlsx", b"not an archive")])
    assert bad.value.status_code == 422
    with engine.connect() as conn:
        assert not conn.scalar(text("SELECT count(*) FROM source_workbooks WHERE site_id=:site"), ids)
    first = register(key, files)
    assert len(first) == 1 and first[0]["source_sha256"] == sha256(content).hexdigest()
    assert register(key, files) == first
    assert register(uuid4(), files) == first
    with pytest.raises(HTTPException) as conflict:
        register(key, files[:1])
    assert conflict.value.status_code == 409
    with engine.connect() as conn:
        for table, expected in (("workbook_analysis_runs", 1), ("source_workbooks", 1), ("planning_workspaces", 0)):
            assert conn.scalar(text(f"SELECT count(*) FROM {table} WHERE site_id=:site"), ids) == expected


def test_reupload_original_not_latest(registration):
    register, engine, admin, ids = registration
    content = source()
    book = upload(admin.chief, content).json()["book_id"]
    updated = content + b"test"
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO source_workbook_versions
            (site_id, book_id, version, sha256, content, created_by, sheet_count)
            VALUES (:site, :book, 2, :sha, :data, :chief, 1)"""),
            dict(ids, book=book, sha=sha256(updated).hexdigest(), data=updated))
    item, = register(uuid4(), [("repeat.xlsx", content)])
    assert item["version"] == 1 and item["book_id"] == book
    assert item["source_sha256"] == sha256(content).hexdigest()
    assert upload(admin.chief, content).json()["version"] == 2
    refusal = admin.chief.delete(f"{BASE}/{book}?expected_version=2")
    assert refusal.status_code == 409 and "DOCUMENT_ANALYSIS" in refusal.text


def test_overlapping_batches_keep_order_and_share_active_runs(registration):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    register, engine, _, ids = registration
    data = source()
    files = [("one.xlsx", data), ("two.xlsx", data + b"two")]
    barrier = Barrier(3)
    key = uuid4()

    def submit(reverse):
        barrier.wait(timeout=10)
        return register(uuid4() if reverse else key, files[::-1] if reverse else files)

    with ThreadPoolExecutor(max_workers=3) as pool:
        first, replay, backwards = pool.map(submit, [False, False, True])
    assert first == replay == backwards[::-1]
    assert [item["source_sha256"] for item in first] == [sha256(blob).hexdigest() for _, blob in files]
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM workbook_analysis_runs WHERE site_id=:site"), ids) == 2


def test_receipt_failure_rolls_back_books_and_jobs(registration, monkeypatch):
    from app.integration import document_analyses
    register, engine, _, ids = registration
    def fail(*_):
        raise RuntimeError("synthetic receipt failure")
    monkeypatch.setattr(document_analyses, "_audit", fail)
    with pytest.raises(RuntimeError, match="synthetic receipt failure"):
        register(uuid4(), [("one.xlsx", source())])
    with engine.connect() as conn:
        for table in ("source_workbooks", "workbook_analysis_runs"):
            assert not conn.scalar(text(f"SELECT count(*) FROM {table} WHERE site_id=:site"), ids)


def test_reused_version_requires_actual_bytes_and_all_aliases_must_be_xlsx(registration):
    register, engine, admin, ids = registration
    content = source()
    with pytest.raises(HTTPException) as bad:
        register(uuid4(), [("source.xlsx", content), ("alias.xlsm", content)])
    assert bad.value.status_code == 422
    book = upload(admin.chief, content).json()["book_id"]
    with engine.begin() as conn:
        conn.execute(text("""UPDATE source_workbook_versions SET content=:damaged
            WHERE site_id=:site AND book_id=:book AND version=1"""), dict(ids,book=book,damaged=content+b"bad"))
    with pytest.raises(HTTPException) as mismatch:
        register(uuid4(), [("same.xlsx", content)])
    assert mismatch.value.status_code == 409


def test_same_access_scope_shares_run_and_disabled_site_denies_replay(registration):
    register, engine, _, ids = registration
    files = [("input.xlsx", source())]
    key = uuid4()
    first = register(key, files)
    actor = uuid4()
    with engine.begin() as conn:
        params = dict(ids, second=actor, email=f"{actor}@example.test")
        conn.execute(text("""INSERT INTO users(user_id,full_name,email,password_hash)
            SELECT :second,'Test chief 2',:email,password_hash FROM users WHERE user_id=:chief"""), params)
        conn.execute(text("""INSERT INTO site_memberships(site_id,user_id,role)
            VALUES (:site,:second,'chief_engineer')"""), params)
    other = Principal(actor, ids["site"], "chief_engineer", "Test", "test@example.test", "Test", "UTC")
    assert register(uuid4(), files, other) == first
    with pytest.raises(HTTPException) as denied:
        register(uuid4(),[*files,("new.xlsx",source()+b"other")],other)
    assert denied.value.status_code==409
    with engine.begin() as conn:
        conn.execute(text("""UPDATE site_memberships SET role='engineer'
            WHERE site_id=:site AND user_id=:chief"""), ids)
    replacement, = register(uuid4(), files, other)
    assert replacement["analysis_id"] != first[0]["analysis_id"]
    with engine.begin() as conn:
        assert conn.scalar(text("""SELECT error_code FROM workbook_analysis_runs
            WHERE site_id=:site AND requested_by=:chief"""), ids) == "ACCESS_REVOKED"
        conn.execute(text("""UPDATE site_memberships SET role='chief_engineer'
            WHERE site_id=:site AND user_id=:chief"""), ids)
    with engine.begin() as conn:
        conn.execute(text("UPDATE sites SET is_active=false WHERE site_id=:site"), ids)
    for request in (key, uuid4()):
        with pytest.raises(HTTPException) as disabled:
            register(request, files)
        assert disabled.value.status_code == 403


def test_unclassified_document_cannot_escape_through_legacy_routes(registration):
    register, _, admin, _ = registration
    client = admin.chief
    content = source()
    shared = upload(client, content + b"shared").json()["book_id"]
    private, = register(uuid4(), [("private.xlsx", content)])
    book = private["book_id"]
    for endpoint in (BASE, BASE + "/schedules"):
        result = client.get(endpoint)
        assert result.status_code == 200 and result.json()["total"] == 1
        assert shared in result.text and book not in result.text and "private.xlsx" not in result.text
    versions = f"{BASE}/{book}/versions"
    for suffix in ("", "/1", "/1/xlsx", "/1/cells", "/1/search?q=test", "/1/diff?base_version=1",
                   "/1/catalog/preview", "/1/schedule-check"):
        assert client.get(versions + suffix).status_code == 404, suffix
    assert upload(client, content).status_code == 404
    for suffix in ("", "/preview"):
        result = client.post(versions + "/from-file" + suffix, files={"file": ("other.xlsx", content)},
                             data={"expected_version":1,"idempotency_key":str(uuid4())})
        assert result.status_code == 404
    copied = client.post(f"{BASE}/{shared}/versions/from-file", files={"file":("same.xlsx", content)},
                         data={"expected_version":1,"idempotency_key":str(uuid4())})
    assert copied.status_code == 409
    assert client.get(f"{BASE}/{shared}/versions/1/xlsx").content == content + b"shared"


def test_private_source_not_exported_by_assistant_or_copied_to_catalog(registration, assistant_case):
    from tests.fixtures.catalog_source import catalog_book
    register, engine, admin, ids = registration
    client = admin.chief
    blob = catalog_book(2)
    private, = register(uuid4(), [("private.xlsx", blob)])
    book = private["book_id"]
    args = dict(path=dict(book_id=book, version=1))
    response = rpc(client, "tools/call", dict(name="workbook_download", arguments=args)).json()
    assert response["result"]["isError"] is True and "/xlsx" not in str(response)
    assert "не найдена" in response["result"]["content"][0]["text"]
    listing = rpc(client, "tools/call", dict(name="workbooks_list", arguments={})).json()
    assert "result" in listing and book not in str(listing)
    files = {"file": ("catalog.xlsx", blob)}
    preview = client.post(CATALOG+"/preview", files=files).raise_for_status().json()
    saved = client.post(CATALOG, data=dict(preview_token=preview["preview_token"]), files=files)
    assert saved.status_code == 409
    with engine.connect() as conn:
        assert not conn.scalar(text("SELECT count(*) FROM regulation_catalog_imports WHERE site_id=:site"), ids)


def test_editor_session_rechecks_full_source_visibility(office):
    from urllib.parse import urlsplit
    module, owner, engine, _, ids, secret, identity, _, _ = office
    session = start(owner, identity)
    url = session["document_config"]["document"]["url"]
    token = module.sign_office_token(secret, {"operation":"download", "payload":{"url":url}})
    headers = {"Authorization":"Bearer "+token}
    assert owner.get(urlsplit(url).path, headers=headers).status_code == 200
    with engine.begin() as conn:
        conn.execute(text("""UPDATE source_workbooks SET analysis_only=true
            WHERE site_id=:site AND book_id=:book"""), dict(ids, book=identity))
    assert owner.get(urlsplit(url).path, headers=headers).status_code == 404
    assert owner.get(f"{BASE}/{identity}/editor-sessions/{session['session_id']}").status_code == 404


def test_registration_does_not_wait_for_parent_book_while_holding_digest(registration):
    from concurrent.futures import ThreadPoolExecutor
    register, engine, admin, ids = registration
    content = source()
    book = upload(admin.chief, content).json()["book_id"]
    with ThreadPoolExecutor(max_workers=1) as pool:
        with engine.begin() as conn:
            conn.execute(text("""UPDATE source_workbooks SET document_type='registry'
                WHERE site_id=:site AND book_id=:book"""), dict(ids,book=book))
            registered, = pool.submit(register, uuid4(), [("same.xlsx", content)]).result(timeout=5)
            assert registered["book_id"] == book


def test_legacy_upload_waits_for_private_registration(registration, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from app.integration import workbooks
    register, _, admin, _ = registration
    content = source()
    original = workbooks.lock_source_digest
    started, competing, resume = Event(), Event(), Event()
    def hold_first(v, checksum, *, sharing):
        if started.is_set():
            competing.set()
            return original(v, checksum, sharing=sharing)
        original(v, checksum, sharing=sharing)
        started.set()
        assert resume.wait(10)
    monkeypatch.setattr(workbooks, "lock_source_digest", hold_first)
    with ThreadPoolExecutor(max_workers=2) as pool:
        private = pool.submit(register, uuid4(), [("private.xlsx",content)])
        try:
            assert started.wait(5)
            legacy = pool.submit(upload, admin.chief, content)
            assert competing.wait(5)
        finally:
            resume.set()
        assert private.result(timeout=5)[0]["version"] == 1
        assert legacy.result(timeout=5).status_code == 404
    assert admin.chief.get(BASE).json()["total"] == 0


def test_existing_exact_historical_version_is_not_latest(registration, workbook_site):
    from app.integration.document_analyses import register_existing
    register, engine, admin, ids = registration
    _, app, _, _, _ = workbook_site
    content = source()
    book = upload(admin.chief, content).json()["book_id"]
    revised = content + b"second"
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO source_workbook_versions
            (site_id,book_id,version,sha256,content,created_by,sheet_count)
            VALUES (:site,:book,2,:sha,:data,:chief,1)"""),
            dict(ids,book=book,sha=sha256(revised).hexdigest(),data=revised))
    principal = Principal(ids["chief"], ids["site"], "chief_engineer", "Test", "test@example.test", "Test", "UTC")
    key = uuid4()
    def existing(checksum):
        with app.state.factory() as session:
            return register_existing(Views(session,app.state.models,principal), key, book, 1, checksum)
    result = existing(sha256(content).hexdigest())
    assert result["version"] == 1 and result["source_sha256"] == sha256(content).hexdigest()
    assert existing(sha256(content).hexdigest()) == result
    with pytest.raises(HTTPException) as bad:
        existing(sha256(revised).hexdigest())
    assert bad.value.status_code == 409


def test_revocation_between_active_lookup_and_receipt_is_not_reused(registration, monkeypatch):
    from app.integration import document_analyses
    register, engine, _, ids = registration
    files = [("one.xlsx",source())]
    first, = register(uuid4(),files)
    actor = uuid4()
    with engine.begin() as conn:
        params = dict(ids,second=actor,email=f"{actor}@example.test")
        conn.execute(text("""INSERT INTO users(user_id,full_name,email,password_hash)
            SELECT :second,'Chief',:email,password_hash FROM users WHERE user_id=:chief"""),params)
        conn.execute(text("INSERT INTO site_memberships(site_id,user_id,role) VALUES (:site,:second,'chief_engineer')"),params)
    other = Principal(actor,ids["site"],"chief_engineer","Test","test@example.test","Test","UTC")
    original = document_analyses._check_run_author
    def revoke(v, run):
        with engine.begin() as conn:
            conn.execute(text("UPDATE site_memberships SET role='engineer' WHERE site_id=:site AND user_id=:chief"),ids)
        return original(v,run)
    monkeypatch.setattr(document_analyses,"_check_run_author",revoke)
    with pytest.raises(HTTPException) as failure:
        register(uuid4(),files,other)
    assert failure.value.status_code == 409
    monkeypatch.setattr(document_analyses,"_check_run_author",original)
    second, = register(uuid4(),files,other)
    assert second["analysis_id"] != first["analysis_id"]


def test_concurrent_delete_reports_conflict_without_losing_source(registration):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from sqlalchemy import event
    register, engine, admin, ids = registration
    content = source()
    book = upload(admin.chief,content).json()["book_id"]
    inserted, release, deleting = Event(), Event(), Event()
    def after_cursor_execute(conn,cursor,statement,parameters,context,executemany):
        if "INSERT INTO workbook_analysis_runs" in statement and not inserted.is_set():
            inserted.set()
            assert release.wait(10)
    def before_cursor_execute(conn,cursor,statement,parameters,context,executemany):
        if "DELETE FROM source_workbooks" in statement: deleting.set()
    event.listen(engine,"after_cursor_execute",after_cursor_execute)
    event.listen(engine,"before_cursor_execute",before_cursor_execute)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            adding = pool.submit(register,uuid4(),[("same.xlsx",content)])
            try:
                assert inserted.wait(5)
                deleting_job = pool.submit(admin.chief.delete,f"{BASE}/{book}?expected_version=1")
                assert deleting.wait(5)
            finally:
                release.set()
            assert adding.result(timeout=10)
            reply = deleting_job.result(timeout=10)
            assert reply.status_code == 409, reply.text
            assert admin.chief.get(f"{BASE}/{book}/versions/1/xlsx").content == content
    finally:
        release.set()
        event.remove(engine,"after_cursor_execute",after_cursor_execute)
        event.remove(engine,"before_cursor_execute",before_cursor_execute)

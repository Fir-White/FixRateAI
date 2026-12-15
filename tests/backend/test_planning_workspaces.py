"""Durable preparation is not a regulation, generated plan or publication."""
from contextlib import closing

import pytest
from sqlalchemy import text

from tests.backend.test_management import join, managed
from tests.backend.test_runtime_integration import PREFIX, runtime


@pytest.fixture
def workspace_site(managed):
    yield managed
    engine, _, _, _, ids = managed
    with engine.begin() as conn:
        if conn.scalar(text("SELECT to_regclass('planning_workspaces')")):
            conn.execute(text("DELETE FROM planning_workspace_commands WHERE site_id=:site"), ids)
            conn.execute(text("DELETE FROM planning_workspaces WHERE site_id=:site"), ids)
        if conn.scalar(text("SELECT to_regclass('source_workbooks')")):
            conn.execute(text("DELETE FROM source_workbooks WHERE site_id=:site"), ids)


def command(**values):
    from uuid import uuid4
    return dict(request_id=str(uuid4()), expected_revision=0,
                title="Подготовка обслуживания", intent="calculate",
                period=None, system_ids=[], source_refs=[]) | values


def domain_counts(engine, ids):
    tables = ("equipment", "maintenance_rules", "planning_draft_versions",
              "work_orders", "work_assignments", "schedule_entries")
    with engine.connect() as conn:
        return {name: conn.scalar(text(f"SELECT count(*) FROM {name} WHERE site_id=:site"), ids)
                for name in tables}


def test_creation_from_stale_site_tab_has_no_effect(workspace_site, monkeypatch):
    from uuid import uuid4
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", "mvp")
    engine, _, admin, _, ids = workspace_site
    reply = admin.chief.post(PREFIX + "/planning-workspaces", json=command(),
                             headers={"X-Expected-Site-Id": str(uuid4())})
    assert reply.status_code == 409
    with engine.connect() as conn:
        for table in ("planning_workspaces", "planning_workspace_commands"):
            assert conn.scalar(text(f"SELECT count(*) FROM {table} WHERE site_id=:site"), ids) == 0


def test_source_removal_receipt_requires_current_source_right(workspace_site, monkeypatch):
    from uuid import uuid4
    from tests.backend.test_workspace_composition import prepared
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", "mvp")
    engine, _, admin, login, ids = workspace_site
    path, _, _ = prepared(workspace_site)
    body = dict(request_id=str(uuid4()), expected_revision=1, source_refs=[])
    assert admin.chief.patch(path, json=body).status_code == 200
    with engine.begin() as conn:
        email = conn.scalar(text("SELECT email FROM users WHERE user_id=:chief"), ids)
        conn.execute(text("UPDATE site_memberships SET role='engineer' WHERE site_id=:site AND user_id=:chief"), ids)
    with closing(login(email)) as engineer:
        assert engineer.get(path).status_code == 200
        assert engineer.patch(path, json=body).status_code == 403
        assert engineer.patch(path, json=dict(request_id=str(uuid4()), expected_revision=2, title="Synthetic")).status_code == 200


def test_preparation_survives_read_retry_and_revision_conflict_without_domain_writes(
        workspace_site, monkeypatch):
    engine, _, admin, _, ids = workspace_site
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", "mvp")
    actor = admin.chief
    base = PREFIX + "/planning-workspaces"
    original = domain_counts(engine, ids)
    body = command()
    created = actor.post(base, json=body)
    assert created.status_code == 201, created.text
    saved = created.json()
    assert saved["revision"] == 1 and saved["period"] is None
    assert saved["source_refs"] == [] and saved["selected_plan"] is None
    assert saved["readiness"]["save_preparation"]["allowed"] is True
    assert saved["readiness"]["schedule"]["status"] == "blocked"
    assert saved["total_person_hours"] is None
    path = base + "/" + saved["workspace_id"]
    assert actor.get(path).json()["period"] is None
    replay = actor.post(base, json=body)
    assert replay.status_code == 201 and replay.json()["workspace_id"] == saved["workspace_id"]
    conflict = actor.post(base, json=body | dict(title="Другое намерение тем же ключом"))
    assert conflict.status_code == 409, conflict.text
    update = command(expected_revision=1, title="Февраль без фиктивных данных")
    update = {k: v for k, v in update.items() if k not in ("intent", "source_refs", "system_ids")}
    update["period"] = dict(kind="month", year=2028, month=2)
    changed = actor.patch(path, json=update)
    assert changed.status_code == 200, changed.text
    result = changed.json()
    assert result["revision"] == 2
    assert result["date_from"] == "2028-02-01"
    assert result["date_to_exclusive"] == "2028-03-01"
    from uuid import uuid4
    assert actor.patch(path, json=update | dict(request_id=str(uuid4()))).status_code == 409
    assert actor.patch(path, json=update).json()["revision"] == 2
    no_op = actor.patch(path, json=dict(request_id=str(uuid4()), expected_revision=2,
                                       title=result["title"]))
    assert no_op.status_code == 200, no_op.text
    assert no_op.json()["revision"] == 2
    assert no_op.json()["updated_at"] == result["updated_at"]
    assert len(actor.get(base).json()["items"]) == 1
    assert domain_counts(engine, ids) == original


def test_preparation_rejects_implicit_period_and_read_only_mutation(workspace_site, monkeypatch):
    _, _, admin, login, _ = workspace_site
    _, address = join(workspace_site, "director")
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", "mvp")
    base = PREFIX + "/planning-workspaces"
    bad = admin.chief.post(base, json=command(period=dict(kind="month", month=1)))
    assert bad.status_code == 422, bad.text
    with closing(login(address)) as reader:
        denied = reader.post(base, json=command())
        assert denied.status_code == 403, denied.text


def test_optional_source_fields_and_year_period_are_normalized_on_patch(workspace_site, monkeypatch):
    from uuid import uuid4
    from app.catalog_excel import write_workbook
    from tests.backend.test_workbooks import upload

    _, _, admin, _, _ = workspace_site
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", "mvp")
    actor = admin.chief
    base = PREFIX + "/planning-workspaces"
    saved = actor.post(base, json=command(period=dict(kind="year", year=2028))).json()
    path = base + "/" + saved["workspace_id"]
    same = actor.patch(path, json=dict(request_id=str(uuid4()), expected_revision=1,
                                      period=dict(kind="year", year=2028)))
    assert same.status_code == 200, same.text
    assert same.json()["revision"] == 1
    uploaded = upload(actor, write_workbook({"Лист": [["Synthetic A"]]})).json()
    attached = actor.patch(path, json=dict(request_id=str(uuid4()), expected_revision=1, source_refs=[
        dict(book_id=uploaded["book_id"], version=uploaded["version"], source_sha256=uploaded["sha256"])]))
    assert attached.status_code == 200, attached.text
    assert attached.json()["source_refs"][0]["sheet"] is None
    assert attached.json()["source_refs"][0]["rows"] is None


def test_deleted_source_locator_does_not_block_adding_another_source(workspace_site, monkeypatch):
    from uuid import uuid4
    from app.catalog_excel import write_workbook
    from tests.backend.test_workbooks import upload, BASE as BOOKS

    engine, _, admin, _, ids = workspace_site
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", "mvp")
    actor = admin.chief
    books = [upload(actor, write_workbook({"Лист": [[f"Synthetic {name}"]]})).json() for name in ("A", "B")]
    refs = [dict(source_kind="workbook", book_id=book["book_id"], version=book["version"],
                 source_sha256=book["sha256"], sheet=None, rows=None) for book in books]
    saved = actor.post(PREFIX + "/planning-workspaces", json=command(source_refs=refs[:1])).json()
    deleted = actor.delete(f"{BOOKS}/{books[0]['book_id']}?expected_version={books[0]['version']}")
    assert deleted.status_code == 204, deleted.text
    before = domain_counts(engine, ids)
    path = PREFIX + "/planning-workspaces/" + saved["workspace_id"]
    result = actor.patch(path, json=dict(request_id=str(uuid4()), expected_revision=1, source_refs=refs))
    assert result.status_code == 200, result.text
    assert result.json()["source_count"] == 2
    assert any(issue["code"] == "SOURCE_UNAVAILABLE" for issue in result.json()["issues"])
    assert domain_counts(engine, ids) == before

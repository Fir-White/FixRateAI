"""The declared director read projection must not grant operational writes."""
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.backend.test_draft_plans import BASE, save
from tests.backend.test_management import managed
from tests.backend.test_runtime_integration import runtime, login
from tests.backend.test_shift_budget_planning_api import setup
from tests.fixtures.shift_budget_e2e import snapshot_shift_budget
from app.assistant.tools import TOOLS
from app.security.permissions import tool_allowed
from tests.backend.test_assistant import rpc


@pytest.mark.parametrize("shift", [False, True])
@pytest.mark.parametrize("permission_profile", ["legacy", "mvp"])
def test_director_reads_only_own_load_with_csrf_and_no_domain_writes(managed, monkeypatch, shift, permission_profile):
    engine, app, _, local_login, ids = managed
    admin, request, person, _ = setup(managed, shift=shift)
    record, _, _ = save(admin, request)
    identity = uuid4()
    email = f"read-load-{identity}@example.test"
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO users(user_id,full_name,email,password_hash)
            SELECT :person,'TEST ONLY load reader',:email,password_hash FROM users WHERE user_id=:actor"""),
            dict(person=identity, email=email, actor=ids["user"]))
        conn.execute(text("INSERT INTO site_memberships(site_id,user_id,role) VALUES (:site,:person,'director')"),
                     dict(site=ids["site"], person=identity))
    url = BASE + f"/{record['draft_id']}/load-preview?revision=1"
    with closing(local_login(email)) as director:
        monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", permission_profile)
        before = snapshot_shift_budget(engine, ids["site"])
        for _ in range(2):
            response = director.post(url)
            assert response.status_code == 200, response.text
            assert response.headers["cache-control"] == "private, no-store"
            data = response.json()
            assert data["record"]["draft_id"] == record["draft_id"] and data["record"]["revision"] == 1
            assert Decimal(data["totals"]["total_person_hours"]) == 3
            assert ("shift_budget_summary" in data) is shift
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: director.post(url), range(2)))
        assert [response.status_code for response in responses] == [200, 200]
        assistant = rpc(director, "tools/call", dict(name="draft_load", arguments=dict(
            path=dict(identity=record["draft_id"]), query=dict(revision=1))))
        assert assistant.status_code == 200 and assistant.json()["result"]["isError"] is False, assistant.text
        assert snapshot_shift_budget(engine, ids["site"]) == before
        assert director.post(url, headers={"X-CSRF-Token": "TEST ONLY incorrect"}).status_code == 403
        csrf = director.headers.pop("x-csrf-token")
        try:
            assert director.post(url).status_code == 403
        finally:
            director.headers["x-csrf-token"] = csrf
        assert director.post(BASE + f"/{uuid4()}/load-preview").status_code == 404
        policy = dict(expected_revision=1, idempotency_key=str(uuid4()), reason="TEST ONLY prohibited mutation",
                      policy=request["policy"])
        assert director.post(BASE + f"/{record['draft_id']}/policy", json=policy).status_code == 403
        root = admin.get(BASE + f"/{record['draft_id']}/occurrences").json()["items"][0]["occurrence_id"]
        segment = admin.get(BASE + f"/{record['draft_id']}/occurrences/{root}/segments").json()["items"][0]
        assert director.post(BASE + f"/{record['draft_id']}/placements", json=dict(
            expected_revision=1, segment_id=segment["segment_id"], start_local="2027-01-02T08:00",
            end_local="2027-01-02T11:00", worker_ids=[person], reason="TEST ONLY prohibited placement")).status_code == 403
        assert director.post(BASE + f"/{record['draft_id']}/optimization-runs", json=dict(
            expected_revision=1, idempotency_key=str(uuid4()), options={})).status_code == 403
        assert director.post(BASE + f"/{record['draft_id']}/publication-proposals", json=dict(
            expected_revision=1, idempotency_key=str(uuid4()), reason="TEST ONLY prohibited release",
            scope_note="TEST ONLY", profiles=[])).status_code == 403
        assert director.post("/api/v1/maintenance/tasks/" + str(uuid4()) + "/assign", json={}).status_code == 403
        noncanonical = record["draft_id"].replace("-", "")
        assert director.post(BASE + f"/{noncanonical}/load-preview").status_code == 403
        assert snapshot_shift_budget(engine, ids["site"]) == before
        # A real existing ID on another object remains undisclosed.
        with closing(login(app, "director")) as foreign:
            assert foreign.post(url).status_code == 404
        with closing(login(app, "executor")) as executor:
            assert executor.post(url).status_code == 403
        with engine.begin() as conn:
            conn.execute(text("UPDATE site_memberships SET is_active=false WHERE site_id=:site AND user_id=:person"),
                         dict(site=ids["site"], person=identity))
        assert director.post(url).status_code == 401
        with engine.begin() as conn:
            conn.execute(text("UPDATE site_memberships SET is_active=true WHERE site_id=:site AND user_id=:person"),
                         dict(site=ids["site"], person=identity))
        monkeypatch.setenv("FIXRATE_ACTIVE_ROLES", "chief_engineer,admin,executor")
        assert director.post(url).status_code == 401


@pytest.mark.parametrize("profile", ["legacy", "mvp"])
def test_director_assistant_load_is_read_only_without_exposing_mutating_plan_tools(monkeypatch, profile):
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", profile)
    tools = {tool.name: tool for tool in TOOLS}
    assert tools["draft_load"].mode == "read"
    assert tool_allowed("director", tools["draft_load"])
    for name in ("draft_policy_edit", "draft_place", "draft_save", "portfolio_save", "task_assign"):
        assert not tool_allowed("director", tools[name])

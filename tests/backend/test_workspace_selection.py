"""Selecting a result changes only the exact workspace pointer, never the plan."""
from contextlib import closing
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from sqlalchemy import text

from tests.backend.test_runtime_integration import runtime, PREFIX, login as role_login
from tests.backend.test_management import managed, join
from tests.backend.test_planning_workspaces import workspace_site
from tests.backend.test_workspace_composition import prepared, portfolio_for
from tests.backend.test_portfolio_plans import save_portfolio, POLICY


def scenario(case,policy=POLICY):
    _,_,admin,_,_=case
    workspace,_,_=prepared(case)
    record,_,_=save_portfolio(admin.chief,portfolio_for(admin.chief,workspace))
    changed=admin.chief.post(PREFIX+f"/draft-plans/{record['draft_id']}/policy",json={
        "expected_revision":1,"idempotency_key":str(uuid4()),"policy":policy,
        "reason":"TEST ONLY explicit second policy revision"})
    assert changed.status_code==200,changed.text
    return workspace,record,changed.json()


def selection(record,*,expected_revision=2,**changes):
    return dict(request_id=str(uuid4()),expected_revision=expected_revision,
                draft_id=record["draft_id"],plan_revision=record["revision"])|changes


def immutable(engine,ids):
    tables=("planning_draft_versions","maintenance_rules","equipment","source_workbook_versions",
            "source_workbook_row_links","schedule_plans","schedule_entries","work_orders","work_assignments","draft_publications",
            "draft_optimization_runs","procurement_sheets","procurement_line_versions")
    with engine.connect() as conn:
        return {name:conn.scalar(text(f"SELECT coalesce(jsonb_agg(to_jsonb(t) ORDER BY to_jsonb(t)::text),'[]'::jsonb) FROM {name} t WHERE site_id=:site"),ids)
                for name in tables}


def test_proposal_checks_frozen_workspace_links_after_row_revision(workspace_site, monkeypatch):
    from datetime import date
    from tests.backend.test_workbook_source_links import _command, _source
    engine, _, admin, login, ids = workspace_site
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", "mvp")
    client = admin.chief
    workspace, ref, target = prepared(workspace_site)
    plan, _, _ = save_portfolio(client, portfolio_for(client, workspace))
    endpoint = PREFIX + f"/draft-plans/{plan['draft_id']}/publication-proposals"
    body = dict(kind="portfolio", expected_revision=1, idempotency_key=str(uuid4()),
                reason="TEST ONLY verify frozen row revision", scope_note="TEST ONLY authorized subset",
                profiles=[], regulations=[dict(binding_id=target["binding_id"],
                    safety_notes="TEST ONLY synthetic safety procedure", engineer_note="TEST ONLY synthetic note")])
    first = client.post(endpoint, json=body)
    assert first.status_code == 201, first.text
    command = _command(_source(extra=74), date(2030, 1, 15), target, rows=(3,), expected_revision=1)
    command["source_sha256"] = ref["source_sha256"]
    command["rows"][0]["supersedes_revision"] = 1
    path = PREFIX + f"/workbooks/{ref['book_id']}/versions/1/preparation/row-links"
    changed = client.post(path, json=dict(command, request_id=str(uuid4())))
    assert changed.status_code == 200, changed.text
    response = client.post(endpoint, json=dict(body, idempotency_key=str(uuid4())))
    assert response.status_code == 409 and "WORKSPACE_SOURCE_STALE" in response.text, response.text
    assert client.post(endpoint, json=body).json()["proposal_id"] == first.json()["proposal_id"]
    with engine.begin() as conn:
        email = conn.scalar(text("SELECT email FROM users WHERE user_id=:chief"), ids)
        conn.execute(text("UPDATE site_memberships SET role='engineer' WHERE site_id=:site AND user_id=:chief"), ids)
    with closing(login(email)) as engineer:
        assert engineer.post(endpoint, json=body).status_code == 403


def test_explicit_revision_survives_reload_noop_and_identical_retry(workspace_site):
    engine,_,admin,_,ids=workspace_site
    workspace,first,second=scenario(workspace_site)
    url=workspace+"/selected-plan"
    assert admin.chief.get(workspace).json()["selected_plan"]["revision"]==1
    before=immutable(engine,ids)
    command=selection(second)
    chosen=admin.chief.post(url,json=command)
    assert chosen.status_code==200,chosen.text
    assert chosen.json()["revision"]==3
    assert chosen.json()["selected_plan"]["revision"]==2
    assert chosen.json()["selected_plan"]["stale"] is False
    assert admin.chief.get(workspace).json()["selected_plan"]["revision"]==2
    assert admin.chief.get(PREFIX+"/planning-workspaces").json()["items"][0]["selected_plan"]["revision"]==2
    assert admin.chief.post(url,json=command).json()["revision"]==3
    assert admin.chief.post(url,json=command|dict(plan_revision=1)).status_code==409
    noop=admin.chief.post(url,json=selection(second,expected_revision=3))
    assert noop.status_code==200,noop.text
    assert noop.json()["revision"]==3 and noop.json()["updated_at"]==chosen.json()["updated_at"]
    older=admin.chief.post(url,json=selection(first,expected_revision=3))
    assert older.status_code==200,older.text
    assert older.json()["revision"]==4 and older.json()["selected_plan"]["revision"]==1
    assert admin.chief.post(url,json=command).json()["selected_plan"]["revision"]==2
    assert admin.chief.get(workspace).json()["selected_plan"]["revision"]==1
    assert immutable(engine,ids)==before
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM audit_events WHERE site_id=:site AND action='select_plan'"),ids)==2


@pytest.mark.parametrize("path",[
    ["workspace_creation"],["input","workspace_scope"],["input","requirements"],["source_digest"],
])
def test_missing_origin_is_not_proved_by_equal_missing_values(workspace_site,path):
    engine,_,admin,_,ids=workspace_site
    workspace,_,second=scenario(workspace_site)
    with engine.begin() as conn:
        conn.execute(text("""UPDATE planning_draft_versions SET source_snapshot=source_snapshot #- CAST(:path AS text[])
            WHERE site_id=:site AND draft_id=:draft"""),dict(ids,draft=second["draft_id"],path=path))
    before=immutable(engine,ids)
    denied=admin.chief.post(workspace+"/selected-plan",json=selection(second))
    assert denied.status_code==409,denied.text
    assert admin.chief.get(workspace).json()["selected_plan"]["revision"]==1
    assert immutable(engine,ids)==before


def test_conflicting_clients_and_audit_failure_cannot_partially_save_selection(workspace_site,monkeypatch):
    from app.integration import workspace_selection
    engine,_,admin,_,ids=workspace_site
    workspace,_,second=scenario(workspace_site)
    before=immutable(engine,ids)
    original=workspace_selection._audit
    def fail(*_args,**_kwargs):
        raise RuntimeError("TEST selection audit rollback")
    monkeypatch.setattr(workspace_selection,"_audit",fail)
    failure=admin.chief.post(workspace+"/selected-plan",json=selection(second))
    assert failure.status_code==500 and failure.json()["error"]["code"]=="INTERNAL_ERROR"
    assert "TEST selection audit rollback" not in failure.text
    assert admin.chief.get(workspace).json()["revision"]==2
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM planning_workspace_commands WHERE site_id=:site AND operation='select_plan'"),ids)==0
    monkeypatch.setattr(workspace_selection,"_audit",original)
    def choose(_):
        return admin.chief.post(workspace+"/selected-plan",json=selection(second)).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(choose,range(2)))==[200,409]
    assert admin.chief.get(workspace).json()["revision"]==3
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM audit_events WHERE site_id=:site AND action='select_plan'"),ids)==1
    assert immutable(engine,ids)==before


def test_real_optimization_descendant_and_historical_choice_keep_frozen_lineage(workspace_site):
    from tests.backend.test_optimization_api import finish
    from tests.backend.test_draft_plans import worker
    engine,app,admin,_,ids=workspace_site
    policy=POLICY|dict(capacity_hours_per_24h=24,capacity_status="confirmed",capacity_confirmed=True,
                      capacity_ref="TEST ONLY explicitly confirmed synthetic 24h capacity",
                      access_mode="unrestricted",access_status="confirmed",access_ref="TEST ONLY explicit fixture access")
    workspace,first,second=scenario(workspace_site,policy)
    for index in range(2):
        worker(workspace_site,f"TEST ONLY selected result worker {index}",starts_at="2030-01-15T00:00:00+05:00",ends_at="2030-01-16T00:00:00+05:00")
    previous=app.state.optimizer
    app.state.optimizer=SimpleNamespace(alive=lambda:True,wake=lambda:None)
    try:
        queued=admin.chief.post(PREFIX+f"/draft-plans/{second['draft_id']}/optimization-runs",json=dict(
            expected_revision=2,idempotency_key=str(uuid4()),options=dict(time_limit_seconds=5)))
        assert queued.status_code==202,queued.text
        run=queued.json()
        result=finish(engine,run["run_id"])
        assert result["result"]["optimized"]["validation"]["status"]=="valid",result["result"]
        applied=admin.chief.post(PREFIX+f"/optimization-runs/{run['run_id']}/apply",json=dict(
            expected_revision=2,kind="optimized",reason="TEST ONLY choose a real calculated result"))
        assert applied.status_code==200,applied.text
        third=applied.json()
        assert third["revision"]==3
        assert admin.chief.get(workspace).json()["selected_plan"]["revision"]==1
        before=immutable(engine,ids)
        chosen=admin.chief.post(workspace+"/selected-plan",json=selection(third))
        assert chosen.status_code==200,chosen.text
        assert chosen.json()["selected_plan"]["revision"]==3
        assert immutable(engine,ids)==before
        historical=admin.chief.post(workspace+"/selected-plan",json=selection(first,expected_revision=3))
        assert historical.status_code==200,historical.text
        assert historical.json()["selected_plan"]["revision"]==1
        assert immutable(engine,ids)==before
    finally:
        app.state.optimizer=previous


def test_assistant_confirmation_uses_selection_endpoint_and_fresh_readback(workspace_site,monkeypatch):
    from tests.backend.test_assistant import thread,proposal,confirm
    engine,_,admin,_,ids=workspace_site
    workspace,_,second=scenario(workspace_site)
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE","mvp")
    before=immutable(engine,ids)
    chat=thread(admin.chief)
    try:
        action=proposal(admin.chief,chat,"planning_workspace_select_plan",dict(
            path={"workspace_id":workspace.rsplit("/",1)[1]},body=selection(second)))
        assert admin.chief.get(workspace).json()["selected_plan"]["revision"]==1
        result=confirm(admin.chief,action).json()
        assert result["status"]=="succeeded",result
        assert result["result"]["verification"]["status"]=="confirmed",result
        assert confirm(admin.chief,action).json()["status"]=="succeeded"
        assert admin.chief.get(workspace).json()["selected_plan"]["revision"]==2
        assert immutable(engine,ids)==before
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM assistant_actions WHERE conversation_id=:chat"),dict(chat=chat))
            conn.execute(text("DELETE FROM assistant_conversations WHERE conversation_id=:chat"),dict(chat=chat))


def test_selection_rejects_stale_workspace_and_unrelated_plan(workspace_site):
    engine,_,admin,_,ids=workspace_site
    workspace,_,second=scenario(workspace_site)
    # Another real Portfolio with identical requirements is still not this draft family.
    original=admin.chief.get(workspace).json()
    from app.schemas.portfolio import PortfolioInput
    with engine.connect() as conn:
        raw=conn.scalar(text("SELECT source_snapshot->'input' FROM planning_draft_versions WHERE site_id=:site AND draft_id=:draft AND revision=1"),
                        dict(ids,draft=second["draft_id"]))
    plain=PortfolioInput.model_validate(raw).model_dump(mode="json",exclude={"workspace_scope"})
    foreign,_,_=save_portfolio(admin.chief,plain)
    before=immutable(engine,ids)
    denied=admin.chief.post(workspace+"/selected-plan",json=selection(foreign))
    assert denied.status_code in (409,422),denied.text
    assert admin.chief.post(workspace+"/selected-plan",json=selection(second,expected_revision=1)).status_code==409
    renamed=admin.chief.patch(workspace,json=dict(request_id=str(uuid4()),expected_revision=2,title="TEST changed preparation"))
    assert renamed.status_code==200,renamed.text
    stale=admin.chief.post(workspace+"/selected-plan",json=selection(second,expected_revision=3))
    assert stale.status_code==409,stale.text
    read=admin.chief.get(workspace).json()
    assert read["selected_plan"]["revision"]==original["selected_plan"]["revision"]
    assert read["selected_plan"]["stale"] is True
    assert immutable(engine,ids)==before


def test_current_roles_site_and_revocation_are_checked_before_replay(workspace_site,monkeypatch):
    engine,app,admin,login,ids=workspace_site
    workspace,_,second=scenario(workspace_site)
    _,address=join(workspace_site,"director")
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE","mvp")
    url=workspace+"/selected-plan"
    before=immutable(engine,ids)
    with closing(login(address)) as reader:
        assert reader.post(url,json=selection(second)).status_code==403
    with closing(role_login(app,"chief_engineer")) as other:
        assert other.post(url,json=selection(second)).status_code==404
    command=selection(second)
    result=admin.chief.post(url,json=command)
    assert result.status_code==200,result.text
    with engine.begin() as conn:
        conn.execute(text("UPDATE site_memberships SET is_active=false WHERE site_id=:site AND user_id=:chief"),ids)
    denied=admin.chief.post(url,json=command)
    assert denied.status_code==401,denied.text
    assert denied.json()["error"]["code"]=="UNAUTHENTICATED"
    assert immutable(engine,ids)==before

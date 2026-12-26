"""Exact selected rows are a scope, never an implicit selection of the site."""
from datetime import date
from hashlib import sha256
from uuid import uuid4

from sqlalchemy import text

from tests.backend.test_planning_workspaces import workspace_site, command, domain_counts
from tests.backend.test_management import managed
from tests.backend.test_runtime_integration import runtime, PREFIX
from tests.backend.test_workbook_preparation import open_schedule
from tests.backend.test_workbook_source_links import _choice, _source, _command


def prepared(case, rows=(3,79)):
    _, _, admin, _, _ = case
    day, source = date(2030,1,15), _source(extra=74)
    target = _choice(case, day)
    version_path = open_schedule(admin.chief, source)
    book_id = version_path.split("/")[-3]
    linked = admin.chief.post(version_path+"/preparation/row-links",
        json=dict(_command(source,day,target,rows=rows),request_id=str(uuid4())))
    assert linked.status_code == 200, linked.text
    ref = dict(source_kind="workbook",book_id=book_id,version=1,source_sha256=sha256(source).hexdigest(),
               sheet="Январь",rows=list(rows))
    created = admin.chief.post(PREFIX+"/planning-workspaces",
        json=command(period=dict(kind="month",year=2030,month=1),source_refs=[ref]))
    assert created.status_code == 201, created.text
    return PREFIX+"/planning-workspaces/"+created.json()["workspace_id"],ref,target


def test_full_scope_deduplicates_bindings_and_generates_only_the_saved_month(workspace_site):
    engine, _, admin, _, ids = workspace_site
    path, ref, target = prepared(workspace_site)
    # This other eligible binding must never be selected by an empty/default filter.
    outsider_case=(*workspace_site[:4],dict(ids,marker=uuid4().hex))
    outsider = _choice(outsider_case,date(2030,1,16),code="OTHER")
    before = domain_counts(engine,ids)
    result = admin.chief.post(path+"/composition-preview",json=dict(expected_revision=1))
    assert result.status_code == 200, result.text
    data=result.json()
    assert data["selected_rows_count"] == 2 and data["unique_binding_count"] == 1
    assert data["requirements_input"]["binding_ids"] == [target["binding_id"]]
    assert outsider["binding_id"] not in data["requirements_input"]["binding_ids"]
    assert data["requirements_input"]["starts_on"] == "2030-01-01"
    assert data["requirements_input"]["ends_on"] == "2030-01-31"
    assert data["requirements_preview"]["summary"]["total"] == 1
    assert data["requirements_preview"]["summary"]["total_person_hours"] == "2.000"
    assert data["scope_sha256"] and data["can_continue"] is True
    assert admin.chief.get(path).json()["selected_plan"] is None
    assert domain_counts(engine,ids) == before


def test_missing_last_link_and_changed_target_block_the_entire_scope(workspace_site):
    engine, _, admin, _, ids = workspace_site
    path, ref, target = prepared(workspace_site)
    before=domain_counts(engine,ids)
    with engine.begin() as conn:
        conn.execute(text("UPDATE rule_equipment SET revision=revision+1 WHERE site_id=:site AND binding_id=:binding"),
                     dict(ids,binding=target["binding_id"]))
    changed = admin.chief.post(path+"/composition-preview",json=dict(expected_revision=1))
    assert changed.status_code == 409, changed.text
    assert "requirements_input" not in changed.json()
    with engine.begin() as conn:
        conn.execute(text("UPDATE rule_equipment SET revision=revision-1 WHERE site_id=:site AND binding_id=:binding"),
                     dict(ids,binding=target["binding_id"]))
        conn.execute(text("DELETE FROM source_workbook_row_links WHERE site_id=:site AND book_id=:book AND source_row=79"),
                     dict(ids,book=ref["book_id"]))
    missing = admin.chief.post(path+"/composition-preview",json=dict(expected_revision=1))
    assert missing.status_code == 409, missing.text
    assert "79" in missing.text
    assert domain_counts(engine,ids) == before


def test_unknown_period_and_unselected_source_never_generate(workspace_site,monkeypatch):
    _, app, admin, _, _ = workspace_site
    created=admin.chief.post(PREFIX+"/planning-workspaces",json=command()).json()
    path=PREFIX+"/planning-workspaces/"+created["workspace_id"]
    result=admin.chief.post(path+"/composition-preview",json=dict(expected_revision=1))
    assert result.status_code == 422, result.text
    assert "requirements_input" not in result.json()
    assert admin.chief.post(path+"/composition-preview",json=dict(expected_revision=2)).status_code == 409
    from app.assistant.tools import available
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE","mvp")
    assert "planning_workspace_composition" in available(app,"chief_engineer")
    assert "planning_workspace_composition" not in available(app,"engineer")


def portfolio_for(actor,path):
    checked=actor.post(path+"/composition-preview",json=dict(expected_revision=1))
    assert checked.status_code == 200,checked.text
    data=checked.json()
    return dict(kind="portfolio",requirements=data["requirements_input"],
        policy=dict(format_version=2,capacity_hours_per_24h=None,capacity_confirmed=False,capacity_status="unknown"),
        workspace_scope=dict(workspace_id=path.rsplit("/",1)[1],expected_revision=1,scope_sha256=data["scope_sha256"]))


def test_workspace_plan_save_links_exact_revision_atomically_and_replays(workspace_site):
    engine, _, admin, _, ids=workspace_site
    path,_,_=prepared(workspace_site)
    body=portfolio_for(admin.chief,path)
    before=domain_counts(engine,ids)
    preview=admin.chief.post(PREFIX+"/portfolio-plans/preview",json=body)
    assert preview.status_code == 200,preview.text
    assert preview.json()["can_save"] is True
    save=dict(input=body,preview_sha256=preview.json()["input_sha256"],idempotency_key=str(uuid4()),
              title="TEST месячный черновик",reason="TEST проверенный точный состав")
    response=admin.chief.post(PREFIX+"/portfolio-plans",json=save)
    assert response.status_code == 201,response.text
    plan=response.json()
    workspace=admin.chief.get(path).json()
    assert workspace["revision"] == 2
    assert workspace["selected_plan"]["draft_id"] == plan["draft_id"]
    assert workspace["selected_plan"]["revision"] == 1
    assert workspace["selected_plan"]["stale"] is False
    assert admin.chief.post(PREFIX+"/portfolio-plans",json=save).json()["draft_id"] == plan["draft_id"]
    assert admin.chief.get(path).json()["revision"] == 2
    assert domain_counts(engine,ids) == before|dict(planning_draft_versions=before["planning_draft_versions"]+1)
    renamed=admin.chief.patch(path,json=dict(request_id=str(uuid4()),expected_revision=2,title="Переименовано"))
    assert renamed.status_code == 200,renamed.text
    assert renamed.json()["selected_plan"]["draft_id"] == plan["draft_id"]
    # The saved normative draft is independent of later preparation edits.
    validated=admin.chief.post(PREFIX+f"/draft-plans/{plan['draft_id']}/validate")
    assert validated.status_code == 200,validated.text
    assert validated.json()["issue_counts"].get("SOURCE_STALE",0)==0


def test_source_reconfirmation_after_preview_blocks_portfolio_save(workspace_site):
    engine, _, admin, _, ids=workspace_site
    path,ref,target=prepared(workspace_site)
    body=portfolio_for(admin.chief,path)
    preview=admin.chief.post(PREFIX+"/portfolio-plans/preview",json=body)
    assert preview.status_code == 200,preview.text
    renewed=dict(expected_revision=1,source_sha256=ref["source_sha256"],sheet="Январь",checked_on="2030-01-15",
        reason="TEST повторная сверка",request_id=str(uuid4()),
        manual=dict(axis="operations",header_row=1,title_column="B",columns={"norm":"E"}),
        rows=[dict(row=row,header_row=1,address=f"B{row}",target=target,supersedes_revision=1) for row in ref["rows"]])
    linked=admin.chief.post(PREFIX+f"/workbooks/{ref['book_id']}/versions/1/preparation/row-links",json=renewed)
    assert linked.status_code == 200,linked.text
    before=domain_counts(engine,ids)
    save=dict(input=body,preview_sha256=preview.json()["input_sha256"],idempotency_key=str(uuid4()),
              title="TEST stale scope",reason="TEST no silent reconfirmation")
    denied=admin.chief.post(PREFIX+"/portfolio-plans",json=save)
    assert denied.status_code == 409,denied.text
    assert admin.chief.get(path).json()["selected_plan"] is None
    assert domain_counts(engine,ids)==before


def test_equipment_without_optional_type_still_has_confirmed_monthly_obligations(workspace_site):
    _,_,admin,_,_=workspace_site
    path,_,target=prepared(workspace_site)
    original=admin.chief.post(path+"/composition-preview",json=dict(expected_revision=1)).json()
    asset_path=PREFIX+"/equipment/"+target["equipment_id"]
    asset=admin.get(asset_path).json()
    edited=admin.patch(asset_path,json=dict(expected_revision=asset["revision"],equipment_type_id=None))
    assert edited.status_code == 200,edited.text
    result=admin.chief.post(path+"/composition-preview",json=dict(expected_revision=1))
    assert result.status_code == 200,result.text
    assert result.json()["requirements_preview"]["summary"]["total"] == 1
    assert result.json()["requirements_preview"]["summary"]["total_person_hours"] == "2.000"
    assert result.json()["requirements_preview"]["items"] == original["requirements_preview"]["items"]


def test_completed_concurrent_command_is_replayed_after_negative_first_lookup(workspace_site,monkeypatch):
    from app.integration import portfolio_plans
    _,_,admin,_,_=workspace_site
    path,_,_=prepared(workspace_site)
    body=portfolio_for(admin.chief,path)
    preview=admin.chief.post(PREFIX+"/portfolio-plans/preview",json=body).json()
    save=dict(input=body,preview_sha256=preview["input_sha256"],idempotency_key=str(uuid4()),
              title="TEST replay interleaving",reason="TEST same command after negative lookup")
    original=portfolio_plans._saved_receipt
    committed=[]
    def interleaved(*args):
        receipt=original(*args)
        if not committed and receipt is None:
            committed.append(None)
            first=admin.chief.post(PREFIX+"/portfolio-plans",json=save)
            assert first.status_code == 201,first.text
            committed[0]=first.json()
        return receipt
    monkeypatch.setattr(portfolio_plans,"_saved_receipt",interleaved)
    replay=admin.chief.post(PREFIX+"/portfolio-plans",json=save)
    assert replay.status_code == 200,replay.text
    assert replay.json()["draft_id"]==committed[0]["draft_id"]
    assert admin.chief.get(path).json()["revision"]==2

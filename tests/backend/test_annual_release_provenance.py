"""A source period is immutable provenance, not inferred from its last work."""
from datetime import date
import json
from uuid import UUID,uuid4

import pytest
from sqlalchemy import text

from tests.backend.test_draft_plans import BASE,worker
from tests.backend.test_management import config,managed
from tests.backend.test_monthly_draft_check import _db_state
from tests.backend.test_monthly_optimization import _live_snapshot
from tests.backend.test_portfolio_plans import PATH,POLICY,request_for,save_portfolio
from tests.backend.test_publication import PATH as PROPOSALS,approve,publishing
from tests.backend.test_runtime_integration import PREFIX,runtime


@pytest.mark.parametrize("explicit_null",[False,True])
def test_legacy_manifest_reads_without_inferred_end_or_hash_change(explicit_null):
    from app.schemas.draft_plans import MonthlyAssemblyOrigin
    from app.scheduling.draft_validator import digest

    ref=dict(draft_id=str(uuid4()),revision=1,title="TEST ONLY legacy",starts_on="2027-01-01",
        import_id=None,snapshot_sha256="a"*64)
    old=dict(annual=dict(ref),months=[ref | dict(draft_id=str(uuid4()))])
    encoded=dict(annual=dict(old["annual"]),months=[dict(old["months"][0])])
    if explicit_null:
        encoded["annual"]["ends_on"]=encoded["months"][0]["ends_on"]=None
    parsed=MonthlyAssemblyOrigin.model_validate(encoded)
    assert parsed.annual.ends_on is None and parsed.months[0].ends_on is None
    assert parsed.model_dump(mode="json")==old
    assert digest(parsed.model_dump(mode="json"))==digest(old)


@pytest.mark.parametrize(("stage","change"),[
    ("prepare","end"),("approve","end"),("publish","end"),("prepare","missing"),("prepare","null"),
])
def test_changed_month_end_is_rejected_without_writes(managed,monkeypatch,stage,change):
    engine,app,admin,_,ids=managed
    chief=admin.chief
    year=date.today().year+1
    day=date(year,1,10)
    asset=admin.post(PREFIX+"/equipment",json=dict(system_id=str(ids["system"]),
        equipment_type_id=str(ids["type"]),asset_code="TEST-PERIOD",name="TEST ONLY period pump",
        data_origin="synthetic_demo")).raise_for_status().json()["equipment_id"]
    binding=chief.post(f"{PREFIX}/equipment/{asset}/service-configurations",
        json=config(day,crew_size=1,norm_value="1.000")).raise_for_status().json()["binding_id"]
    policy=POLICY | dict(capacity_status="confirmed",capacity_hours_per_24h="24",capacity_confirmed=True,
        capacity_ref="TEST ONLY confirmed",access_status="confirmed",access_mode="unrestricted",
        access_ref="TEST ONLY approved access")
    requirement=dict(starts_on=f"{year}-01-01",ends_on=f"{year}-12-31",binding_ids=[binding])
    annual,_,_=save_portfolio(chief,request_for(requirement,policy))
    month,_,preview=save_portfolio(chief,request_for(requirement | dict(ends_on=f"{year}-01-31"),policy))
    person=worker(managed,"TEST ONLY period technician",
        starts_at=f"{day}T08:00:00+05:00",ends_at=f"{day}T16:00:00+05:00")
    root,=preview["items"]
    segment,=chief.get(f"{BASE}/{month['draft_id']}/occurrences/{root['occurrence_id']}/segments").json()["items"]
    placed=chief.post(f"{BASE}/{month['draft_id']}/placements",json=dict(expected_revision=1,
        segment_id=segment["segment_id"],start_local=f"{day}T09:00",end_local=f"{day}T10:00",
        worker_ids=[person],reason="TEST ONLY exact placement")).raise_for_status().json()
    assembly_command=dict(annual_revision=1,months=[dict(draft_id=month["draft_id"],revision=placed["revision"])],
        idempotency_key=str(uuid4()),title="TEST ONLY exact month end",reason="TEST ONLY unchanged origin")
    assembly_url=f"{PATH}/{annual['draft_id']}/monthly-assembly"
    assembled=chief.post(assembly_url,json=assembly_command).raise_for_status().json()
    assert assembled["monthly_assembly"]["annual"]["ends_on"]==f"{year}-12-31"
    assert assembled["monthly_assembly"]["months"][0]["ends_on"]==f"{year}-01-31"
    monkeypatch.setitem(app.state._state,"synthetic_annual_release_grant",
        (ids["site"],UUID(assembled["draft_id"]),year))
    command=dict(kind="portfolio",expected_revision=1,idempotency_key=str(uuid4()),
        reason="TEST ONLY checked",scope_note="TEST ONLY exact period",
        regulations=[dict(binding_id=binding,safety_notes="TEST ONLY synthetic safety")])
    url=f"{BASE}/{assembled['draft_id']}/publication-proposals"
    if stage!="prepare":
        proposal=chief.post(url,json=command).raise_for_status().json()
        if stage=="publish":
            proposal=approve(admin,proposal)
            command=publishing(proposal)
        else:
            command=dict(expected_digest=proposal["proposal_digest"],reason="TEST ONLY confirm")
        url=f"{PROPOSALS}{proposal['proposal_id']}/{stage}"
    params=dict(site=ids["site"],month=month["draft_id"],revision=placed["revision"])
    assembly_params=dict(site=ids["site"],assembly=assembled["draft_id"])
    with engine.connect() as conn:
        original=conn.execute(text("""SELECT source_snapshot,summary FROM planning_draft_versions
            WHERE site_id=:site AND draft_id=:assembly AND revision=1"""),assembly_params).one()
    with engine.begin() as conn:
        # Test-only corruption: all work still lies inside the altered month,
        # so rejection must come from the frozen period, not root filtering.
        if change=="end":
            conn.execute(text("""UPDATE planning_draft_versions SET ends_on=:changed
                WHERE site_id=:site AND draft_id=:month AND revision=:revision"""),
                params | dict(changed=date(year,1,30)))
        else:
            snapshot,summary=json.loads(json.dumps(list(original)))
            for value in (snapshot,summary):
                refs=value["monthly_assembly"]
                for ref in [refs["annual"],*refs["months"]]:
                    if change=="missing":ref.pop("ends_on")
                    else:ref["ends_on"]=None
            conn.execute(text("""UPDATE planning_draft_versions
                SET source_snapshot=CAST(:snapshot AS jsonb),summary=CAST(:summary AS jsonb)
                WHERE site_id=:site AND draft_id=:assembly AND revision=1"""),
                assembly_params | dict(snapshot=json.dumps(snapshot),summary=json.dumps(summary)))
    try:
        def state():
            return _db_state(engine,ids["site"]) | _live_snapshot(engine,ids["site"],include_issued_context=True)
        before=state()
        rejected=chief.post(url,json=command)
        assert rejected.status_code==409 and "PLAN_STALE" in rejected.text,rejected.text
        assert state()==before
        replay=chief.post(assembly_url,json=assembly_command)
        assert replay.status_code==200 and replay.json()["draft_id"]==assembled["draft_id"]
        if change=="end":
            assert replay.json()==assembled
        else:
            assert "ends_on" not in replay.json()["monthly_assembly"]["months"][0]
        assert state()==before
    finally:
        with engine.begin() as conn:
            conn.execute(text("""UPDATE planning_draft_versions SET ends_on=:original
                WHERE site_id=:site AND draft_id=:month AND revision=:revision"""),
                params | dict(original=date(year,1,31)))
            conn.execute(text("""UPDATE planning_draft_versions
                SET source_snapshot=CAST(:snapshot AS jsonb),summary=CAST(:summary AS jsonb)
                WHERE site_id=:site AND draft_id=:assembly AND revision=1"""),
                assembly_params | dict(snapshot=json.dumps(original.source_snapshot),summary=json.dumps(original.summary)))

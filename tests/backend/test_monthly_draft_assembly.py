"""The draft inherits exact XLSX evidence, not a new interpretation of marks."""
from datetime import date
from hashlib import sha256
import json
from uuid import UUID, uuid4

from fastapi import HTTPException
import pytest
from sqlalchemy import text

from app.catalog_excel import write_workbook
from tests.backend.test_assistant import B, confirm, thread
from tests.backend.test_assistant_tool_agent import send
from tests.backend.test_draft_plans import BASE, worker
from tests.backend.test_management import equipment, config, managed
from tests.backend.test_monthly_draft_check import _db_state
from tests.backend.test_portfolio_plans import PATH, request_for, save_portfolio
from tests.backend.test_requirements import PATH as REQUIREMENTS
from tests.backend.test_runtime_integration import PREFIX, runtime
from tests.backend.test_workbook_preparation import open_schedule
from tests.backend.test_workbooks import workbook_site


def _marked_source(day):
    return write_workbook({"Январь": [
        ["Код", "Операция", "Вид ТО", "Периодичность", "Норма", "Январь"],
        [None, None, None, None, None, day.isoformat(), day.replace(day=day.day+1).isoformat()],
        ["1", "Проверка", "ТО2", "1/мес", None, " ТО2 "],
    ]})


def _saved_mark(chief, source, target, root, day):
    version = open_schedule(chief, source)
    digest = sha256(source).hexdigest()
    result = chief.post(version + "/preparation/row-links", json=dict(expected_revision=0, source_sha256=digest,
        sheet="Январь", checked_on=day.isoformat(), reason="TEST ONLY confirm mark", request_id=str(uuid4()),
        manual=dict(axis="days", header_row=1, title_column="B", columns={"norm": "E"}, period_row=2,
                    calendar_start_column="F", calendar_end_column="G"),
        rows=[dict(row=3, header_row=1, address="B3", target=target)]))
    assert result.status_code == 200, result.text
    return version, dict(book_id=version.split("/")[-3], version=1, source_sha256=digest, sheet="Январь",
                         address="F3", link_revision=1, requirement_id=root, reason="TEST ONLY exact marked cell")


def test_combined_dependency_budget_accepts_100000_but_not_one_more():
    from app.integration.draft_plans import check_segment_budget
    from app.schemas.draft_plans import WorkSegment

    root,asset = uuid4(),uuid4()

    def segment(deps=()):
        return WorkSegment(segment_id=uuid4(),occurrence_id=root,equipment_ids=[asset],person_hours=1,
                           depends_on_segment_ids=list(deps))

    base = [segment() for _ in range(100)]
    deps = [s.segment_id for s in base]
    segments = base + [segment(deps) for _ in range(1000)]
    check_segment_budget(segments)
    with pytest.raises(HTTPException) as error:
        check_segment_budget([*segments,segment(deps[:1])])
    assert error.value.status_code == 422


@pytest.mark.parametrize("readback_available",[True,False])
def test_assembly_inherits_two_exact_workbook_facts_and_uses_confirmed_assistant_write(
    workbook_site,monkeypatch,readback_available,
):
    from app.assistant import tools
    from app.config import RuntimeSettings

    engine, app, admin, _, ids = workbook_site
    chief = admin.chief
    year = date.today().year + 1
    day = date(year, 1, 10)
    asset = equipment(admin, ids)["equipment_id"]
    binding = chief.post(f"{PREFIX}/equipment/{asset}/service-configurations", json=config(
        day, crew_size=1, norm_value="1.000", duration_minutes=60)).raise_for_status().json()["binding_id"]
    with engine.connect() as conn:
        target = dict(conn.execute(text("""
            SELECT b.binding_id::text,b.revision AS binding_revision,b.equipment_id::text,b.maintenance_rule_id::text,
                   r.operation_template_id::text,r.regulation_edition_id::text
            FROM rule_equipment b JOIN maintenance_rules r USING(site_id,maintenance_rule_id)
            WHERE b.site_id=:site AND b.binding_id=:binding
        """), dict(site=ids["site"], binding=binding)).mappings().one())
    period = dict(starts_on=f"{year}-01-01", ends_on=f"{year}-01-31", binding_ids=[target["binding_id"]])
    root = chief.post(REQUIREMENTS, json=period).raise_for_status().json()["items"][0]["requirement_id"]
    first, second = _marked_source(date(year, 1, 9)), _marked_source(date(year, 1, 11))
    v1, a = _saved_mark(chief, first, target, root, day)
    v2, b = _saved_mark(chief, second, target, root, day)
    policy = dict(format_version=2, capacity_status="confirmed", capacity_hours_per_24h="24", capacity_confirmed=True,
                  capacity_ref="TEST ONLY approved capacity", access_status="confirmed", access_mode="unrestricted",
                  access_ref="TEST ONLY approved access")
    annual_input = request_for(period | dict(ends_on=f"{year}-12-31"), policy)
    annual, _, preview = save_portfolio(chief, annual_input | dict(workbook_evidence=[a, b]))
    person = worker(workbook_site, "TEST ONLY available technician",
                    starts_at=f"{day}T08:00:00+05:00", ends_at=f"{day}T16:00:00+05:00")

    def month(claims):
        record, _, _ = save_portfolio(chief, request_for(period, policy) | dict(workbook_evidence=claims))
        url = f"{BASE}/{record['draft_id']}"
        segment, = chief.get(url + f"/occurrences/{root}/segments", params={"revision": 1}).raise_for_status().json()["items"]
        placed = chief.post(url + "/placements", json=dict(expected_revision=1, segment_id=segment["segment_id"],
             start_local=f"{day}T09:00", end_local=f"{day}T10:00", worker_ids=[person], reason="TEST ONLY",
             locked=True)).raise_for_status().json()
        return {key: placed[key] for key in ("draft_id", "revision")}

    allowed = month([a])
    other = month([a | dict(reason="TEST ONLY another confirmation")])
    url = f"{PATH}/{annual['draft_id']}/monthly-assembly"
    command = dict(annual_revision=1, months=[allowed], idempotency_key=str(uuid4()),
                   title="TEST ONLY freeze both sources", reason="TEST ONLY exact January revision")
    before = _db_state(engine, ids["site"])
    denied = chief.post(url, json=dict(command, months=[other]))
    assert denied.status_code == 422 and "ссылки Excel" in denied.text, denied.text
    assert _db_state(engine, ids["site"]) == before
    assert admin.post(url, json=command).status_code == 403

    monkeypatch.setenv('FIXRATE_ASSISTANT_AGENT_VERSION','v4')
    monkeypatch.delenv('FIXRATE_ASSISTANT_V3_PIPELINE',raising=False)
    monkeypatch.setitem(app.state._state,'settings',RuntimeSettings.from_environment())

    class Provider:
        response_model = 'test:transport'

        def tool_chat(self,messages,tools,tokens):
            names={tool['function']['name'] for tool in tools}
            assert {'check_monthly_plan_versions','propose_monthly_plan_assembly'} <= names
            return dict(tool_calls=[dict(function=dict(name='propose_monthly_plan_assembly',arguments=dict(
                identity=annual["draft_id"], annual_revision=1, months=[allowed],
                title=command["title"], reason=command["reason"])))])

    monkeypatch.setattr(app.state,'assistant_provider_factory',Provider,raising=False)
    chat_id = thread(chief)
    try:
        dialog = send(chief,chat_id,'Сохрани годовой черновик из выбранной версии января. Не выпускай его.')
        card, = dialog["actions"]
        proposed = _db_state(engine, ids["site"])
        assert all(proposed[k] == rows for k,rows in before.items() if k != "audit_events")
        assert not any(json.loads(row)["action"] == "monthly_assembly" for row in proposed["audit_events"])
        if not readback_available:
            invoke = tools.invoke

            async def fail_readback(app,tool,args,headers):
                if tool.name == "draft_read":
                    raise HTTPException(503,"TEST ONLY readback unavailable")
                return await invoke(app,tool,args,headers)

            monkeypatch.setattr(tools,"invoke",fail_readback)
        decision = confirm(chief, card).raise_for_status().json()
        assert decision["status"] == ("succeeded" if readback_available else "uncertain"), decision
        repeated = confirm(chief, card).raise_for_status().json()
        assert repeated == decision
        assert decision["result"]["verification"]["status"] == ("confirmed" if readback_available else "unverified"), decision
        assert "portfolio_revision=1" in decision["result"]["data"]["navigate_to"]
    finally:
        chief.delete(f"{B}/conversations/{chat_id}").raise_for_status()
    with engine.connect() as conn:
        key = conn.scalar(text("SELECT idempotency_key FROM planning_draft_versions WHERE site_id=:site AND title=:title"),
                          dict(site=ids["site"],title=command["title"]))
    receipt = chief.post(url, json=dict(command,idempotency_key=str(key)))
    assert receipt.status_code == 200, receipt.text
    saved = receipt.json()
    assert saved["occurrence_count"] == 1
    evidence_url = f"{PATH}/{saved['draft_id']}/workbook-evidence?revision=1"
    frozen = chief.get(evidence_url).raise_for_status().json()["items"]
    assert frozen == preview["workbook_evidence"]
    assert {row["observed_on"] for row in frozen} == {f"{year}-01-09", f"{year}-01-11"}
    assert all(row["placement"] is row["deadline_on"] is None for row in frozen)
    assert chief.get(v1 + "/xlsx").content == first and chief.get(v2 + "/xlsx").content == second
    after = _db_state(engine, ids["site"])
    with monkeypatch.context() as granted:
        granted.setitem(app.state._state,"synthetic_annual_release_grant",(ids["site"],UUID(saved["draft_id"]),year))
        refused = chief.post(f"{BASE}/{saved['draft_id']}/publication-proposals",json=dict(
            kind="portfolio",expected_revision=1,idempotency_key=str(uuid4()),
            reason="TEST ONLY forbidden Excel evidence",scope_note="TEST ONLY synthetic scope",
            regulations=[dict(binding_id=binding,safety_notes="TEST ONLY synthetic fixture")]))
        assert refused.status_code == 409 and "MONTHLY_ASSEMBLY_DRAFT_ONLY" in refused.text,refused.text
    assert _db_state(engine, ids["site"]) == after
    assert all(old == after[key] for key, old in before.items()
               if key not in ("audit_events", "planning_draft_versions"))
    assert len(after["planning_draft_versions"]) == len(before["planning_draft_versions"]) + 1
    assert sum(json.loads(row)["action"] == "monthly_assembly" for row in after["audit_events"]) == 1

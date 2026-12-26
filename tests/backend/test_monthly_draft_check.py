"""Compatibility of exact saved revisions, without applying or releasing anything."""
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
import json
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text

from app.integration.demo import demo_id
from tests.backend.test_assistant import rpc
from tests.backend.test_catalog_decisions import decision, write
from tests.backend.test_draft_plans import BASE, prepare, pure_case, save, worker
from tests.backend.test_management import config, managed
from tests.backend.test_portfolio_plans import PATH, request_for, save_portfolio
from tests.backend.test_publication import PATH as PROPOSALS, approve, profile, publishing
from tests.backend.test_runtime_integration import PREFIX, login, runtime


def _member(draft, revision=1):
    return dict(draft_id=draft["draft_id"], revision=revision)


def _query(revision, *months):
    return dict(annual_revision=revision, months=[f"{item['draft_id']}:{item['revision']}" for item in months])


def _check(client, url, revision, *months):
    response = client.get(url, params=_query(revision, *months))
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    return response.json()


def _db_state(engine, site):
    scoped = (
        "planning_draft_versions", "draft_optimization_runs", "schedule_plans", "schedule_entries",
        "work_orders", "work_assignments", "draft_publication_proposals", "draft_publications", "audit_events",
    )
    with engine.connect() as conn:
        return {name: conn.scalars(text(f"SELECT to_jsonb(t)::text FROM {name} t WHERE site_id=:site ORDER BY 1"),
                                   dict(site=site)).all() for name in scoped}


def test_saved_monthly_drafts_check_exact_revisions_without_writes(managed,monkeypatch):
    engine, app, _, _, ids = managed
    year = date.today().year + 1
    jan, feb = date(year, 1, 31), date(year, 2, 1)
    year_start, year_end = f"{year}-01-01", f"{year}-12-31"
    admin, equipment, catalog, _, _, request = prepare(managed)
    chief, asset = admin.chief, equipment["equipment_id"]
    response = chief.post(f"{PREFIX}/equipment/{asset}/service-configurations", json=config(
        feb, code="TEST-MONTH-CHECK", crew_size=1, norm_value="1.000", duration_minutes=60,
    ))
    assert response.status_code == 201, response.text
    binding = response.json()["binding_id"]
    row = chief.get(f"{PREFIX}/catalog-imports/{catalog}/operations?q=0161").json()["items"][0]["row"]
    night_rule = decision([asset], interpretation="FIXED_EXECUTION", frequency_kind="daily_events",
        frequency_interval=2, mark_slots="day_night", crew_size=1, norm_value="1.50",
        qualifications_confirmed=True, qualification_note="TEST ONLY single technician",
        calendar_pattern=dict(frequency="day", anchor_date=str(jan), weekend_policy="none",
                              excluded_dates=[str(feb+timedelta(days=i)) for i in
                                              range((date(year, 12, 31)-feb).days+1)]))
    confirmed = write(chief, catalog, row, night_rule, confirm=True)
    assert confirmed.status_code == 200, confirmed.text
    policy = dict(request["policy"], day_start_minute=480, night_start_minute=1200)
    catalog_input = dict(request, starts_on=year_start, ends_on=year_end, row_numbers=[row],
                         expansion="confirmed_rule", policy=policy)
    annual, _, annual_preview = save_portfolio(chief, request_for(dict(
        starts_on=year_start, ends_on=year_end, binding_ids=[binding], catalog=catalog_input,
    ), policy))
    assert annual_preview["total_occurrences"] == 3
    january, _, jan_preview = save(chief, dict(catalog_input, ends_on=str(jan)))
    february, _, feb_preview = save_portfolio(chief, request_for(
        dict(starts_on=str(feb), ends_on=f"{year}-02-15", binding_ids=[binding]), policy))
    assert jan_preview["total_occurrences"] == 2 and feb_preview["total_occurrences"] == 1
    assert {root["occurrence_id"] for root in annual_preview["items"]} == {
        root["occurrence_id"] for root in jan_preview["items"] + feb_preview["items"]
    }

    with engine.connect() as conn:
        tz = ZoneInfo(conn.scalar(text("SELECT timezone FROM sites WHERE site_id=:site"), ids))
    left = datetime.combine(jan, time(8), tz)
    person = worker(managed, "TEST ONLY monthly check technician", starts_at=left.isoformat(),
                    ends_at=(datetime.combine(feb, time(4), tz)).isoformat())

    def place(draft, root, revision, start, end):
        url = f"{BASE}/{draft['draft_id']}"
        result = chief.get(f"{url}/occurrences/{root}/segments", params={"revision": revision})
        assert result.status_code == 200, result.text
        segment, = result.json()["items"]
        response = chief.post(url + "/placements", json=dict(expected_revision=revision,
            segment_id=segment["segment_id"], start_local=start, end_local=end, worker_ids=[person],
            reason="TEST ONLY monthly check"))
        assert response.status_code == 200, response.text
        assert response.json()["revision"] == revision + 1
        return segment["segment_id"]

    day_id, night_id = (next(root["occurrence_id"] for root in jan_preview["items"] if root["source_slot"] == slot)
                        for slot in ("day", "night"))
    feb_id = feb_preview["items"][0]["occurrence_id"]
    place(january, day_id, 1, f"{jan}T08:00", f"{jan}T09:30")
    night_segment = place(january, night_id, 2, f"{jan}T23:30", f"{feb}T01:00")
    feb_segment = place(february, feb_id, 1, f"{feb}T00:00", f"{feb}T01:00")
    place(february, feb_id, 2, f"{feb}T01:00", f"{feb}T02:00")
    url = f"{PATH}/{annual['draft_id']}/monthly-check"
    before = _db_state(engine, ids["site"])
    jan_ref, old_feb, new_feb = _member(january, 3), _member(february, 2), _member(february, 3)
    options_url = "/api/v1/assistant/workspace/drafts"
    options = chief.get(options_url, params=dict(monthly_year=year))
    assert options.status_code == 200 and options.headers["Cache-Control"] == "private, no-store", options.text
    assert options.json()["total"] == 6
    assert [item["revision"] for item in options.json()["items"] if item["draft_id"] == february["draft_id"]] == [3, 2, 1]
    assert {item["draft_id"] for item in options.json()["items"]} == {january["draft_id"], february["draft_id"]}
    assert chief.get(options_url, params=dict(monthly_year=year-1)).json()["items"] == []

    conflict = _check(chief, url, 1, jan_ref, old_feb)
    assert conflict["expected_occurrences"] == conflict["accounted_once"] == 3
    assert not conflict["consistent"] and conflict["issue_counts"] == {"WORKER_OVERLAP": 1, "EQUIPMENT_OVERLAP": 1}
    for issue in conflict["issues"]:
        assert issue["resource_id"] == (person if issue["code"] == "WORKER_OVERLAP" else asset)
        assert issue["previous_segment"] == jan_ref | dict(segment_id=night_segment, occurrence_id=night_id)
        assert issue["segment"] == old_feb | dict(segment_id=feb_segment, occurrence_id=feb_id)
        assert (datetime.fromisoformat(issue["overlap"]["start_at"]), datetime.fromisoformat(issue["overlap"]["end_at"])) == (
            datetime.combine(feb, time(), tz), datetime.combine(feb, time(1), tz),
        )
    assert _check(chief, url, 1, old_feb, jan_ref) == conflict
    clean = _check(chief, url, 1, jan_ref, new_feb)
    assert clean["consistent"] and clean["accounted_once"] == 3 and clean["issue_counts"] == {}
    assert clean["release_readiness"] == "not_checked"
    missing = _check(chief, url, 1, jan_ref)
    assert not missing["consistent"] and missing["issue_counts"] == {"MISSING_OCCURRENCE": 1}
    assert missing["issues"][0]["occurrence_id"] == feb_id
    assert _check(chief, url, 1, jan_ref, _member(february))["issue_counts"] == {"UNPLACED_OCCURRENCE": 1}

    args = dict(path=dict(identity=annual["draft_id"]), query=_query(1, jan_ref, new_feb))
    result = rpc(chief, "tools/call", dict(name="portfolio_monthly_check", arguments=args)).json()["result"]
    assert not result["isError"], result
    assert json.loads(result["content"][0]["text"]) == clean
    assert chief.get(url, params=_query(1, jan_ref, jan_ref)).status_code == 422
    assert chief.get(url, params=_query(1, _member(january, 99))).status_code == 404
    assert chief.get(url, params=_query(99, jan_ref)).status_code == 404
    assert chief.get(url, params=dict(annual_revision=1, months=["not-a-revision"])).status_code == 422
    with closing(login(app, "chief_engineer")) as other:
        denied = other.get(url, params=args["query"])
        assert denied.status_code == 404
        # A real row on another site, with a matching horizon, is not a missing-ID test.
        foreign = dict(site=demo_id("site"), draft=uuid4(), version=uuid4(), start=feb, author=ids["user"])
        with engine.begin() as conn:
            conn.execute(text("""
                INSERT INTO planning_draft_versions(version_id,draft_id,site_id,revision,created_by,title,reason,
                    starts_on,ends_on,input_sha256,source_snapshot,resource_snapshot,occurrences,segments,
                    validation_snapshot,summary,month_summary)
                VALUES (:version,:draft,:site,1,:author,'TEST ONLY other site','TEST ONLY scope check',:start,:start,
                    repeat('a',64),'{"input":{"kind":"portfolio"}}','{}','[]','[]','{}','{"source_kind":"portfolio"}','[]')
            """), foreign)
        try:
            ref = dict(draft_id=str(foreign["draft"]), revision=1)
            listed = other.get(options_url, params=dict(monthly_year=year)).json()
            assert any(item["draft_id"] == ref["draft_id"] for item in listed["items"])
            assert chief.get(url, params=_query(1, jan_ref, ref)).status_code == 404
            assert chief.get(options_url, params=dict(monthly_year=year)).json() == options.json()
        finally:
            with engine.begin() as conn:
                conn.execute(text("DELETE FROM planning_draft_versions WHERE site_id=:site AND version_id=:version"), foreign)
    with closing(login(app, "executor")) as executor:
        denied = executor.get(url, params=args["query"])
        assert denied.status_code == 403
        assert executor.get(options_url, params=dict(monthly_year=year)).status_code == 403

    def set_role(role):
        with engine.begin() as conn:
            conn.execute(text("UPDATE site_memberships SET role=:role WHERE site_id=:site AND user_id=:chief"),
                         dict(ids, role=role))

    set_role("technician")
    try:
        denied = rpc(chief, "tools/call", dict(name="portfolio_monthly_check", arguments=args))
        assert denied.status_code == 200 and denied.json()["error"]["code"] == -32602, denied.text
        assert chief.get(url, params=args["query"]).status_code == 403
    finally:
        set_role("chief_engineer")
    assert _db_state(engine, ids["site"]) == before

    assembly = f"{PATH}/{annual['draft_id']}/monthly-assembly"
    command = dict(annual_revision=1, months=[jan_ref, old_feb], idempotency_key=str(uuid4()),
                   title="TEST ONLY annual seam", reason="TEST ONLY checked placements")
    rejected = chief.post(assembly, json=command)
    assert rejected.status_code == 422, rejected.text
    assert _db_state(engine, ids["site"]) == before

    # Move a committed booking from the equipment to the technician between resource reads.
    # A mixed database view would see neither conflict, while either real snapshot sees one.
    from app.integration import draft_resources
    params = dict(ids, task=uuid4(), asset=asset, person=person,
                  start=datetime.combine(feb,time(1),tz), end=datetime.combine(feb,time(2),tz))
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO work_orders(work_order_id,site_id,system_id,origin,status,
                required_people_snapshot,norm_hours_snapshot,planned_start_at,operation_snapshot)
            VALUES (:task,:site,:system,'manual','assigned',1,1,:start,
                jsonb_build_object('planning_duration_minutes',60,'duration_basis','TEST ONLY coherent snapshot'))
        """), params)
        conn.execute(text("""
            INSERT INTO work_order_equipment(site_id,system_id,work_order_id,equipment_id)
            VALUES (:site,:system,:task,:asset)
        """), params)
    original = draft_resources.equipment_reservations
    moved = False

    def move_between_reads(*args, **kwargs):
        nonlocal moved
        if not moved:
            with engine.begin() as conn:
                conn.execute(text("DELETE FROM work_order_equipment WHERE site_id=:site AND work_order_id=:task"), params)
                conn.execute(text("""INSERT INTO work_assignments(site_id,work_order_id,user_id,assigned_by,start_at,end_at)
                    VALUES (:site,:task,:person,:user,:start,:end)"""), params)
            moved = True
        return original(*args, **kwargs)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(draft_resources, "equipment_reservations", move_between_reads)
            stale = chief.post(assembly, json=dict(command, months=[jan_ref, new_feb]))
        assert moved and stale.status_code == 409 and "Текущая проверка" in stale.text, stale.text
        assert _db_state(engine, ids["site"])["planning_draft_versions"] == before["planning_draft_versions"]
    finally:
        with engine.begin() as conn:
            for table in ("work_assignments", "work_order_equipment", "work_orders"):
                conn.execute(text(f"DELETE FROM {table} WHERE site_id=:site AND work_order_id=:task"), params)
    assert _db_state(engine, ids["site"]) == before
    assembled = chief.post(assembly, json=dict(command, months=[jan_ref, new_feb]))
    assert assembled.status_code == 201, assembled.text
    output_id = assembled.json()["draft_id"]
    assembled_before = _db_state(engine, ids["site"])
    assert all(assembled_before[k] == rows for k, rows in before.items()
               if k not in ("planning_draft_versions", "audit_events"))
    denied = chief.post(f"{BASE}/{output_id}/publication-proposals", json=dict(
        kind="portfolio", expected_revision=1, idempotency_key=str(uuid4()), reason="TEST ONLY",
        scope_note="TEST ONLY must not release an assembly", profiles=[profile(row)],
        regulations=[dict(binding_id=binding, safety_notes="TEST ONLY")],
    ))
    assert denied.status_code == 409 and "MONTHLY_ASSEMBLY_DRAFT_ONLY" in denied.text, denied.text
    assert _db_state(engine, ids["site"]) == assembled_before
    revision = chief.post(f"{BASE}/{output_id}/policy", json=dict(expected_revision=1, idempotency_key=str(uuid4()),
        reason="TEST ONLY revision after assembly", policy=policy)).raise_for_status().json()
    assert revision["revision"] == 2 and revision["monthly_assembly"] == assembled.json()["monthly_assembly"]
    retry = chief.post(assembly, json=dict(command, months=[jan_ref, new_feb]))
    assert retry.status_code == 200 and retry.json() == assembled.json()
    denied = chief.post(f"{BASE}/{output_id}/publication-proposals", json=dict(
        kind="portfolio", expected_revision=2, idempotency_key=str(uuid4()), reason="TEST ONLY",
        scope_note="TEST ONLY still cannot release v2", profiles=[profile(row)],
        regulations=[dict(binding_id=binding, safety_notes="TEST ONLY")],
    ))
    assert denied.status_code == 409 and "MONTHLY_ASSEMBLY_DRAFT_ONLY" in denied.text, denied.text

    proposal = chief.post(f"{BASE}/{january['draft_id']}/publication-proposals", json=dict(
        expected_revision=3, idempotency_key=str(uuid4()), reason="TEST ONLY January release",
        scope_note="TEST ONLY confirmed January day/night pair", profiles=[profile(row)],
    ))
    assert proposal.status_code == 201 and proposal.json()["can_approve"], proposal.text
    approved = approve(admin, proposal.json())
    receipt = chief.post(PROPOSALS + approved["proposal_id"] + "/publish", json=publishing(approved))
    assert receipt.status_code == 200 and receipt.json()["state"] == "published", receipt.text
    after_release = _db_state(engine, ids["site"])
    denied = chief.get(url, params=_query(1, jan_ref, new_feb))
    assert denied.status_code == 422 and denied.json()["detail"] == "Выберите неопубликованные месячные версии"
    assembled_after_release = chief.post(assembly, json=dict(command, months=[jan_ref, new_feb], idempotency_key=str(uuid4())))
    assert assembled_after_release.status_code == 422, assembled_after_release.text
    listed = chief.get(options_url, params=dict(monthly_year=year)).json()
    assert listed["total"] == 5
    assert [item["revision"] for item in listed["items"] if item["draft_id"] == january["draft_id"]] == [2, 1]
    assert _db_state(engine, ids["site"]) == after_release


def test_monthly_union_counts_roots_not_parts_and_reports_identity_drift():
    from app.schemas.portfolio import DraftRevisionRef
    from app.schemas.draft_plans import WorkSegment
    from app.scheduling.monthly_draft_check import MonthlyDraft, check_monthly_union

    first, _, people, _ = pure_case()
    jan = date(2027, 1, 31)
    first = first.model_copy(update=dict(source_date=jan, total_person_hours=2, crew_size=1))
    second = first.model_copy(update=dict(occurrence_id=uuid4()))
    unexpected = first.model_copy(update=dict(occurrence_id=uuid4()))
    start = datetime.combine(jan, time(22), timezone.utc)
    pieces = [WorkSegment(segment_id=uuid4(), occurrence_id=first.occurrence_id,
        equipment_ids=first.equipment_ids, start_at=start+timedelta(hours=i), end_at=start+timedelta(hours=i+1),
        worker_ids=[people[0].worker_id], person_hours=1) for i in range(2)]

    def version(roots, segments):
        return MonthlyDraft(DraftRevisionRef(draft_id=uuid4(), revision=1), jan, jan, roots, segments)

    assert check_monthly_union([first], [version([first], pieces)])["consistent"]
    assert check_monthly_union([first], [version([first], pieces[:1])])["issue_counts"] == {"INVALID_SEGMENTS": 1}
    mismatch = first.model_copy(update=dict(decision_revision=2))
    result = check_monthly_union([first, second], [version([first, unexpected], pieces), version([mismatch], [])])
    assert not result["consistent"] and result["accounted_once"] == 0
    assert result["issue_counts"] == dict(DUPLICATE_OCCURRENCE=1, OCCURRENCE_CHANGED=1, MISSING_OCCURRENCE=1,
                                          UNEXPECTED_OCCURRENCE=1, UNPLACED_OCCURRENCE=2)


@pytest.mark.parametrize("shared", ["worker", "equipment"])
def test_month_boundary_reports_each_resource_separately(shared):
    from app.schemas.portfolio import DraftRevisionRef
    from app.schemas.draft_plans import WorkSegment
    from app.scheduling.monthly_draft_check import MonthlyDraft, check_monthly_union

    template, _, people, _ = pure_case()
    jan, feb = date(2027, 1, 31), date(2027, 2, 1)
    year_roots, months = [], []
    left = datetime.fromisoformat("2027-01-31T23:30:00+05:00")
    right = datetime.fromisoformat("2027-01-31T20:00:00+00:00")
    for day, start, end in ((jan, left, right), (feb, right-timedelta(hours=1), right)):
        equipment = template.equipment_ids if day == jan or shared == "equipment" else [uuid4()]
        person = people[0].worker_id if day == jan or shared == "worker" else uuid4()
        root = template.model_copy(update=dict(occurrence_id=uuid4(), equipment_ids=equipment,
            source_date=day, total_person_hours=1, crew_size=1))
        segment = WorkSegment(segment_id=uuid4(), occurrence_id=root.occurrence_id, equipment_ids=equipment,
            start_at=start, end_at=end, worker_ids=[person], person_hours=1)
        year_roots.append(root)
        months.append(MonthlyDraft(DraftRevisionRef(draft_id=uuid4(), revision=1), day, day, [root], [segment]))
    # Many missing roots must not hide the conflict witnesses from the bounded sample.
    absent = [template.model_copy(update=dict(occurrence_id=uuid4(), source_date=jan)) for _ in range(26)]
    code = shared.upper() + "_OVERLAP"
    result = check_monthly_union(year_roots + absent, months)
    assert result["issue_counts"] == {"MISSING_OCCURRENCE": 26, code: 1}
    assert result["total_issues"] == 27 and len(result["issues"]) == 25
    witness = next(item for item in result["issues"] if item["code"] == code)
    assert witness["previous_segment"]["segment_id"] == months[0].segments[0].segment_id
    assert witness["segment"]["segment_id"] == months[1].segments[0].segment_id
    assert not result["consistent"]

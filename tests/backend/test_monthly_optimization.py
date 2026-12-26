"""Exercise real monthly CP-SAT runs and the boundary between drafts and live bookings."""
from calendar import isleap, monthrange
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing,contextmanager
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from itertools import count as query_counter
from threading import Barrier
import json
from time import monotonic, sleep
from uuid import UUID, uuid4, uuid5
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text

from app.optimization_worker import OptimizationManager
from tests.backend.test_catalog_decisions import decision, write
from tests.backend.test_draft_plans import BASE, prepare, save, worker
from tests.backend.test_management import config, managed
from tests.backend.test_optimization_api import PATH as RUNS
from tests.backend.test_portfolio_plans import PATH as PORTFOLIOS, POLICY, extra_rule, request_for, save_portfolio
from tests.backend.test_publication import PATH as PROPOSALS, approve, profile, publishing
from tests.backend.test_requirements import setup_rule
from tests.backend.test_runtime_integration import PREFIX, runtime


@pytest.fixture
def monthly_solver(managed):
    engine, app, *_ = managed
    previous = getattr(app.state, "optimizer", None)
    manager = OptimizationManager(engine)
    app.state.optimizer = manager
    manager.start()
    try:
        yield managed
    finally:
        manager.stop()
        app.state.optimizer = previous


def _snapshot(engine, site, draft, revision):
    with engine.connect() as conn:
        return conn.execute(text("""
            SELECT occurrences, segments FROM planning_draft_versions
            WHERE site_id=:site AND draft_id=:draft AND revision=:revision
        """), dict(site=site, draft=draft, revision=revision)).one()


def _live_snapshot(engine, site, *, include_issued_context=False):
    tables = ("schedule_plans", "schedule_entries", "work_orders", "work_assignments",
              "work_order_equipment", "draft_publication_proposals", "draft_publications",
              "published_catalog_obligations", "published_catalog_tasks")
    if include_issued_context:
        tables += ("maintenance_notifications", "regulation_documents", "regulation_editions",
                   "maintenance_rules", "rule_equipment", "operation_templates", "checklist_templates",
                   "work_reports", "acceptance_reviews")
    with engine.connect() as conn:
        return {table: conn.scalars(text(f"""
            SELECT to_jsonb(row_data)::text FROM {table} AS row_data WHERE site_id=:site ORDER BY 1
        """), dict(site=site)).all() for table in tables}


def _seed_seams(engine, ids, asset, person, midnights):
    worker_bookings, asset_bookings = [], []
    with engine.begin() as conn:
        for seam in midnights:
            worker_span = (seam - timedelta(hours=1), seam + timedelta(hours=2))
            asset_span = (seam - timedelta(hours=2), seam + timedelta(hours=1))
            worker_bookings.append(worker_span)
            asset_bookings.append(asset_span)
            for kind, (left, right) in (("worker", worker_span), ("asset", asset_span)):
                params = dict(ids, task=uuid4(), asset=asset, person=person, start=left, end=right)
                conn.execute(text("""
                    INSERT INTO work_orders(work_order_id,site_id,system_id,origin,status,
                        required_people_snapshot,norm_hours_snapshot,planned_start_at,operation_snapshot)
                    VALUES (:task,:site,:system,'manual','assigned',1,3,:start,
                        jsonb_build_object('planning_duration_minutes',180,'duration_basis','TEST ONLY seam booking'))
                """), params)
                if kind == "worker":
                    conn.execute(text("""
                        INSERT INTO work_assignments(site_id,work_order_id,user_id,assigned_by,start_at,end_at)
                        VALUES (:site,:task,:person,:user,:start,:end)
                    """), params)
                else:
                    conn.execute(text("""
                        INSERT INTO work_order_equipment(site_id,system_id,work_order_id,equipment_id)
                        VALUES (:site,:system,:task,:asset)
                    """), params)
    return worker_bookings, asset_bookings


def _seed_accepted_history(managed, year):
    engine,_,admin,_,ids=managed
    _,_,history_rule=setup_rule(managed,code="TEST-CLOSED-PRIOR",
        valid_from=date.today().isoformat())
    plan,entry,task,report=(uuid4() for _ in range(4))
    with engine.begin() as conn:
        params=ids | dict(plan=plan,entry=entry,task=task,report=report,day=date(year,1,1),
            deadline=datetime(year,1,2,tzinfo=timezone.utc),binding=history_rule["binding_id"],year=year)
        conn.execute(text("""INSERT INTO schedule_plans(schedule_plan_id,site_id,period_year,period_month,created_by,status,approved_by,approved_at)
            VALUES (:plan,:site,:year,1,:user,'approved',:chief,now())"""),params)
        conn.execute(text("""INSERT INTO schedule_entries(schedule_entry_id,site_id,system_id,schedule_plan_id,
            maintenance_rule_id,binding_id,planned_date,source_date,regulatory_deadline_on,regulatory_deadline_at)
            SELECT :entry,:site,:system,:plan,maintenance_rule_id,binding_id,:day,:day,:day,:deadline
            FROM rule_equipment WHERE site_id=:site AND binding_id=:binding"""),params)
        conn.execute(text("""INSERT INTO work_orders(work_order_id,site_id,system_id,maintenance_rule_id,schedule_entry_id,
            status,required_people_snapshot,norm_hours_snapshot,completed_at)
            SELECT :task,:site,:system,maintenance_rule_id,:entry,'completed',2,2,now()
            FROM rule_equipment WHERE site_id=:site AND binding_id=:binding"""),params)
        conn.execute(text("""INSERT INTO work_order_equipment(site_id,system_id,work_order_id,equipment_id)
            SELECT :site,:system,:task,equipment_id FROM rule_equipment WHERE site_id=:site AND binding_id=:binding"""),params)
        conn.execute(text("""INSERT INTO work_reports(work_report_id,site_id,work_order_id,submitted_by,status)
            VALUES (:report,:site,:task,:user,'reviewed')"""),params)
        conn.execute(text("""INSERT INTO acceptance_reviews(site_id,work_order_id,work_report_id,reviewer_user_id,decision,reviewed_at)
            VALUES (:site,:task,:report,:chief,'accepted',now())"""),params)
    return plan


def _run_month(chief, draft):
    response = chief.post(f"{BASE}/{draft}/optimization-runs", json=dict(
        expected_revision=1, idempotency_key=str(uuid4()), options=dict(time_limit_seconds=10),
    ))
    assert response.status_code == 202, response.text
    url = RUNS + response.json()["run_id"]
    deadline = monotonic() + 30
    while True:
        response = chief.get(url)
        assert response.status_code == 200, response.text
        run = response.json()
        if run["state"] not in ("queued", "running") or monotonic() >= deadline:
            break
        sleep(.1)
    assert run["state"] == "succeeded", run
    return run, url


def _apply(chief, url):
    response = chief.post(url + "/apply", json=dict(expected_revision=1, kind="optimized",
                          reason="TEST ONLY verified monthly result"))
    assert response.status_code == 200, response.text
    assert response.json()["revision"] == 2


def test_twelve_cpsat_batches_cover_730_unique_requirements_without_resource_conflicts(monthly_solver, monkeypatch):
    engine, app, admin, _, ids = monthly_solver
    year = date.today().year + 1
    if isleap(year):
        year += 1
    first, last = date(year, 1, 1), date(year, 12, 31)
    chief = admin.chief
    equipment = admin.post(PREFIX+'/equipment', json=dict(
        system_id=str(ids['system']),equipment_type_id=str(ids['type']),asset_code='TEST-YEAR-'+ids['marker'],
        name='TEST ONLY annual maintenance pump',data_origin='synthetic_demo',
    )).raise_for_status().json()
    rule = chief.post(PREFIX+f"/equipment/{equipment['equipment_id']}/service-configurations", json=config(first,
        valid_from=first.isoformat(),
        crew_size=1, norm_value="1.000", executions_per_day=2, pattern=dict(
            frequency="day", anchor_date=first.isoformat(), interval=1, weekend_policy="none",
        ))).raise_for_status().json()
    site, asset = ids["site"], equipment["equipment_id"]
    with engine.connect() as conn:
        tz = ZoneInfo(conn.scalar(text("SELECT timezone FROM sites WHERE site_id=:site"), ids))

    def at(day, hour=0):
        return datetime.combine(day, time(), tz) + timedelta(hours=hour)

    days = [first + timedelta(days=i) for i in range(365)]
    # Avoid an always-free resource: force work to the edges of both adjacent days.
    openings = {day: (at(day, 0), at(day, 4)) if day.day == 1 else
                     (at(day, 20), at(day, 24)) if day.day == monthrange(year, day.month)[1] else
                     (at(day, 8), at(day, 10)) for day in days}
    left, right = openings[first]
    person = worker(monthly_solver, "TEST ONLY sole monthly technician",
                    starts_at=left.isoformat(), ends_at=right.isoformat())
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO availability_slots(site_id,user_id,starts_at,ends_at,status)
            VALUES (:site,:person,:start,:end,'available')
        """), [dict(site=site, person=person, start=openings[day][0], end=openings[day][1])
               for day in days[1:]])
    seams = [at(date(year, month, 1)) for month in range(2, 13)]
    worker_bookings, asset_bookings = _seed_seams(engine, ids, asset, person, seams)
    prior_plan = _seed_accepted_history(monthly_solver,year)
    before = _live_snapshot(engine, site)
    assert {table: len(rows) for table, rows in before.items()} == dict(
        schedule_plans=1, schedule_entries=1, work_orders=23, work_assignments=11,
        work_order_equipment=12, draft_publication_proposals=0, draft_publications=0,
        published_catalog_obligations=0, published_catalog_tasks=0,
    )

    # This coefficient prorates the confirmed shift, it does not cap it at 8 clock hours.
    policy = POLICY | dict(capacity_hours_per_24h="24", capacity_confirmed=True, capacity_status="confirmed",
        capacity_ref="TEST ONLY entire short shift is productive", access_status="confirmed", access_mode="unrestricted",
        access_ref="TEST ONLY approved access")

    def save(start, end):
        return save_portfolio(chief, request_for(dict(starts_on=start.isoformat(), ends_on=end.isoformat(),
                                  binding_ids=[rule["binding_id"]]), policy))[0]["draft_id"]

    annual_id = save(first, last)
    annual, _ = _snapshot(engine, site, annual_id, 1)
    with engine.connect() as conn:
        rule_id = conn.scalar(text("SELECT maintenance_rule_id FROM rule_equipment WHERE binding_id=:binding"),
                              dict(binding=rule["binding_id"]))
    # Persisted identity contract: slot 1 keeps the original unqualified key.
    namespace = UUID("e12253b2-143e-5a55-a4c4-875fdb3a7a3f")
    expected_ids = {}
    for day in days:
        key = f'{rule["binding_id"]}:{rule_id}:{day}'
        expected_ids[day.isoformat(), 1] = str(uuid5(namespace, key))
        expected_ids[day.isoformat(), 2] = str(uuid5(namespace, key + ":slot:2"))
    assert len(annual) == 730
    assert {(row["source_date"], row["execution_slot"]): row["occurrence_id"] for row in annual} == expected_ids
    norm = {row["occurrence_id"]: row for row in annual}
    assert len(norm) == 730
    covered, by_resource, starts = Counter(), defaultdict(list), defaultdict(set)
    sizes, month_refs, saved_segments = [], [], {}
    for month in range(1, 13):
        start, end = date(year, month, 1), date(year, month, monthrange(year, month)[1])
        draft = save(start, end)
        run, url = _run_month(chief, draft)
        variant = run["result"]["optimized"]
        assert variant is not None, (month, run["result"]["diagnostic_counts"])
        assert variant["solver_status"] in ("OPTIMAL", "FEASIBLE"), (month, variant["solver_status"])
        assert variant["coverage_status"] == "FEASIBLE", (
            month, variant["metrics"], variant["validation"]["issue_counts"], run["result"]["diagnostic_counts"],
        )
        count = 2 * end.day
        assert variant["metrics"]["covered_occurrences"] == count
        with engine.connect() as conn:
            captured, optimized = conn.execute(text("""
                SELECT input_snapshot, optimized_segments FROM draft_optimization_runs
                WHERE site_id=:site AND run_id=:run AND draft_id=:draft AND base_revision=1
            """), dict(site=site, run=run["run_id"], draft=draft)).one()
        expected = {key: row for key, row in norm.items() if start.isoformat() <= row["source_date"] <= end.isoformat()}
        assert Counter(s["occurrence_id"] for s in captured["segments"]) == Counter(expected.keys())
        assert all(s["start_at"] is None for s in captured["segments"])
        resources = captured["resources"]
        booked = next(row["bookings"] for row in resources["workers"] if row["worker_id"] == person)
        adjacent = slice(max(0, month - 2), month)
        assert {(datetime.fromisoformat(r["start_at"]), datetime.fromisoformat(r["end_at"]))
                for r in booked if r["blocks_time"]} == set(worker_bookings[adjacent])
        actual = {tuple(map(datetime.fromisoformat, span)) for span in resources["equipment_bookings"][asset]}
        assert actual == set(asset_bookings[adjacent])
        _apply(chief, url)
        roots, applied = _snapshot(engine, site, draft, 2)
        assert len(roots) == count and {row["occurrence_id"]: row for row in roots} == expected
        assert _snapshot(engine, site, draft, 1) == (captured["occurrences"], captured["segments"])
        assert applied == optimized
        assert Counter(s["occurrence_id"] for s in applied) == Counter(expected.keys())
        assert len({s["segment_id"] for s in applied}) == count
        sizes.append(count)
        month_refs.append(f"{draft}:2")
        for segment in applied:
            saved_segments[segment["segment_id"]] = segment
            identity = segment["occurrence_id"]
            day = date.fromisoformat(norm[identity]["source_date"])
            left, right = (datetime.fromisoformat(segment[key]) for key in ("start_at", "end_at"))
            assert right - left == timedelta(hours=1)
            assert openings[day][0] <= left < right <= openings[day][1]
            assert segment["worker_ids"] == [person] and segment["equipment_ids"] == [asset]
            by_resource["worker", person].append((left, right))
            by_resource["equipment", asset].append((left, right))
            starts[day].add(left)
            covered[identity] += 1

    assert sizes == [62, 56, 62, 60, 62, 60, 62, 62, 60, 62, 60, 62]
    assert covered == Counter(norm.keys())
    for kind, bookings in (("worker", worker_bookings), ("equipment", asset_bookings)):
        key = ("worker", person) if kind == "worker" else ("equipment", asset)
        ordered = sorted((a.astimezone(timezone.utc), b.astimezone(timezone.utc))
                         for a, b in by_resource[key] + bookings)
        assert all(previous_end <= next_start for (_, previous_end), (next_start, _) in zip(ordered, ordered[1:])), kind
    for seam in seams:
        day = seam.date()
        assert starts[day - timedelta(days=1)] == {seam - timedelta(hours=4), seam - timedelta(hours=3)}
        assert starts[day] == {seam + timedelta(hours=2), seam + timedelta(hours=3)}
    url = f"{PORTFOLIOS}/{annual_id}/monthly-check"
    response = chief.get(url, params=dict(annual_revision=1, months=month_refs))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["consistent"] and result["expected_occurrences"] == result["accounted_once"] == 730
    assert result["issue_counts"] == {} and len(result["months"]) == 12
    response = chief.get(url, params=dict(annual_revision=1, months=month_refs[:1]))
    assert response.status_code == 200, response.text
    result = response.json()
    assert not result["consistent"] and result["accounted_once"] == 62
    assert result["issue_counts"] == {"MISSING_OCCURRENCE": 668}
    assert result["total_issues"] == 668 and len(result["issues"]) == 25
    assert _live_snapshot(engine, site) == before
    print(f"{year}: {len(sizes)} CP-SAT batches {sizes}; {len(covered)} unique placed requirements; "
          f"{len(seams)} checked seams (technician + equipment), zero overlaps or publication writes")
    print("monthly-check: exact 12 saved revisions = 730/730; January only = 62/730, 668 missing, 25 examples")

    assembly = f"{PORTFOLIOS}/{annual_id}/monthly-assembly"
    refs = [dict(draft_id=ref.split(":")[0], revision=2) for ref in month_refs]
    key = str(uuid4())
    body = dict(annual_revision=1, months=refs, idempotency_key=key,
                title="TEST ONLY yearly assembly", reason="TEST ONLY confirmed monthly placements")

    def drafts():
        with engine.connect() as conn:
            return dict(conn.execute(text("""
                SELECT version_id, to_jsonb(d) FROM planning_draft_versions d WHERE site_id=:site
            """), dict(site=site)).all())

    def audit():
        with engine.connect() as conn:
            return set(conn.scalars(text("SELECT to_jsonb(a)::text FROM audit_events a WHERE site_id=:site"),
                                    dict(site=site)))

    originals, events = drafts(), audit()
    rejected = chief.post(assembly, json=dict(body, months=refs[:1]))
    assert rejected.status_code == 422, rejected.text
    assert drafts() == originals and audit() == events
    created = chief.post(assembly, json=body)
    assert created.status_code == 201, created.text
    record = created.json()
    assert record["draft_id"] != annual_id
    assert (record["revision"], record["parent_revision"], record["import_id"]) == (1, None, None)
    assert record["occurrence_count"] == record["segment_count"] == 730
    assert Decimal(record["total_person_hours"]) == Decimal(730)
    rows = drafts()
    assert {version: rows[version] for version in originals} == originals
    (version,) = rows.keys() - originals.keys()
    snapshot = rows[version]
    assert {r["occurrence_id"]: r for r in snapshot["occurrences"]} == norm
    assert {s["segment_id"]: s for s in snapshot["segments"]} == saved_segments
    assert snapshot["validation_snapshot"]["status"] == "valid"
    year_source = next(r["source_snapshot"] for r in originals.values() if r["draft_id"] == annual_id)
    saved_source = snapshot["source_snapshot"]
    assert {k: saved_source[k] for k in year_source} == year_source
    manifest = saved_source["monthly_assembly"]
    assert (manifest["annual"]["draft_id"], manifest["annual"]["revision"]) == (annual_id, 1)
    assert [(r["draft_id"], r["revision"]) for r in manifest["months"]] == [
        (r["draft_id"], r["revision"]) for r in refs]
    assert len({r["snapshot_sha256"] for r in [manifest["annual"], *manifest["months"]]}) == 13
    assert {json.loads(row)["action"] for row in audit() - events} == {"monthly_assembly"}
    assert len(audit() - events) == 1
    after = audit()
    replay = chief.post(assembly, json=dict(body, months=list(reversed(refs))))
    assert replay.status_code == 200 and replay.json() == record, replay.text
    assert chief.post(assembly, json=dict(body, title="TEST ONLY changed command")).status_code == 409
    assert drafts() == rows and audit() == after
    assert _live_snapshot(engine, site) == before
    print("monthly-assembly: 730 exact placements, one revision, one audit, SQL live rows unchanged")

    gateway = f"{BASE}/{record['draft_id']}/publication-proposals"
    command = dict(kind="portfolio", expected_revision=1, idempotency_key=str(uuid4()),
        reason="TEST ONLY approved yearly placements", scope_note="TEST ONLY one yearly release of 730 segments",
        regulations=[dict(binding_id=rule["binding_id"], safety_notes="TEST ONLY synthetic safety procedure")])
    ordinary = chief.post(f"{BASE}/{annual_id}/publication-proposals",json=command)
    assert ordinary.status_code == 422 and "500" in ordinary.text,ordinary.text
    denied = chief.post(gateway, json=command)
    assert denied.status_code == 409 and "MONTHLY_ASSEMBLY_DRAFT_ONLY" in denied.text, denied.text
    with monkeypatch.context() as malformed:
        malformed.setitem(app.state._state,"synthetic_annual_release_grant",(site,UUID(record["draft_id"]),None))
        assert "MONTHLY_ASSEMBLY_DRAFT_ONLY" in chief.post(gateway,json=command).text
    assert _live_snapshot(engine, site) == before and audit() == after
    overview=f"{BASE}/{record['draft_id']}?revision=1"
    assert not chief.get(overview).raise_for_status().json()["record"].get("synthetic_annual_release_available")

    monkeypatch.setitem(app.state._state,"synthetic_annual_release_grant",(site,UUID(record["draft_id"]),year))
    assert chief.get(overview).raise_for_status().json()["record"]["synthetic_annual_release_available"] is True
    started = monotonic()
    prepared = chief.post(gateway, json=command)
    prepared_seconds = monotonic()-started
    assert prepared.status_code == 201, prepared.text
    proposal = prepared.json()
    assert proposal["can_approve"] and proposal["blocker_count"] == 0
    assert proposal["base_revision"] == 1
    summary = proposal["summary"]
    assert summary["occurrences"] == summary["segments"] == summary["added_tasks"] == 730
    assert summary["changed_tasks"] == summary["cancelled_tasks"] == 0
    assert Decimal(summary["total_person_hours"]) == Decimal(730)
    with engine.connect() as conn:
        proof = conn.scalar(text("""SELECT input_snapshot->'annual_assembly_release'
            FROM draft_publication_proposals WHERE site_id=:site AND proposal_id=:id"""),
            dict(site=site,id=proposal["proposal_id"]))
    assert proof["format_version"] == 1 and proof["year"] == year and proof["manifest"] == manifest
    assert proof["month_ends_on"] == [date(year,month,monthrange(year,month)[1]).isoformat() for month in range(1,13)]
    checked = _live_snapshot(engine, site, include_issued_context=True)
    assert len(checked["work_reports"]) == len(checked["acceptance_reviews"]) == 1
    assert {k:checked[k] for k in before if k!="draft_publication_proposals"} == {
        k:before[k] for k in before if k!="draft_publication_proposals"}
    started = monotonic()
    proposal = approve(admin, proposal)
    approved_seconds = monotonic()-started
    unchanged_until_publish = _live_snapshot(engine, site, include_issued_context=True)
    assert {k:v for k,v in unchanged_until_publish.items() if k!="draft_publication_proposals"} == {
        k:v for k,v in checked.items() if k!="draft_publication_proposals"}

    publish = f"{PROPOSALS}{proposal['proposal_id']}/publish"
    payload = publishing(proposal)
    before_attempts = audit()
    with monkeypatch.context() as revoked:
        revoked.setitem(app.state._state,"synthetic_annual_release_grant",None)
        assert chief.post(publish,json=payload).status_code == 409
        assert not chief.get(overview).raise_for_status().json()["record"].get("synthetic_annual_release_available")
    with monkeypatch.context() as mvp:
        mvp.setenv("FIXRATE_PERMISSION_PROFILE","mvp")
        denied = chief.post(publish,json=payload)
        assert denied.status_code == 403,denied.text

    last_availability = dict(site=site,person=person,start=openings[last][0])
    with engine.begin() as conn:
        changed = conn.execute(text("""UPDATE availability_slots SET is_active=false
            WHERE site_id=:site AND user_id=:person AND starts_at=:start"""),last_availability).rowcount
        assert changed == 1
    stale = chief.post(publish,json=payload)
    assert stale.status_code == 409 and "PLAN_STALE" in stale.text,stale.text
    assert unchanged_until_publish == _live_snapshot(engine,site,include_issued_context=True)
    assert audit() == before_attempts
    with engine.begin() as conn:
        conn.execute(text("""UPDATE availability_slots SET is_active=true
            WHERE site_id=:site AND user_id=:person AND starts_at=:start"""),last_availability)

    late_segment=next(s for s in saved_segments.values() if norm[s["occurrence_id"]]["source_date"]==last.isoformat())
    assert sum(r["source_date"]<last.isoformat() for r in norm.values())>500
    for kind in ("worker","equipment"):
        start=datetime.fromisoformat(late_segment["start_at"])
        reservation=dict(site=site,system=ids["system"],actor=ids["chief"],task=uuid4(),asset=asset,
            person=person,start=start,end=start+timedelta(minutes=1))
        with engine.begin() as conn:
            conn.execute(text("""INSERT INTO work_orders(work_order_id,site_id,system_id,origin,status,
                required_people_snapshot,norm_hours_snapshot,planned_start_at,planned_end_at,operation_snapshot)
                VALUES (:task,:site,:system,'manual','assigned',1,0.017,:start,:end,
                    jsonb_build_object('planning_duration_minutes',1,'duration_basis','TEST ONLY late booking'))"""),reservation)
            if kind=="worker":
                conn.execute(text("""INSERT INTO work_assignments(site_id,work_order_id,user_id,assigned_by,start_at,end_at)
                    VALUES (:site,:task,:person,:actor,:start,:end)"""),reservation)
            else:
                conn.execute(text("""INSERT INTO work_order_equipment(site_id,system_id,work_order_id,equipment_id)
                    VALUES (:site,:system,:task,:asset)"""),reservation)
        try:
            with_booking=_live_snapshot(engine,site,include_issued_context=True)
            no_partial=chief.post(publish,json=payload)
            assert no_partial.status_code==409 and "PLAN_STALE" in no_partial.text,no_partial.text
            assert _live_snapshot(engine,site,include_issued_context=True)==with_booking
            assert audit()==before_attempts and drafts()==rows
        finally:
            with engine.begin() as conn:
                conn.execute(text("DELETE FROM work_assignments WHERE site_id=:site AND work_order_id=:task"),reservation)
                conn.execute(text("DELETE FROM work_order_equipment WHERE site_id=:site AND work_order_id=:task"),reservation)
                conn.execute(text("DELETE FROM work_orders WHERE site_id=:site AND work_order_id=:task"),reservation)
        assert _live_snapshot(engine,site,include_issued_context=True)==unchanged_until_publish
    print("annual-release: independent worker and equipment bookings on December 31 (>500th root) reject the whole release")

    from app.integration import publication
    write_audit = publication._audit
    def fail_before_commit(view, table, identity, action, changes):
        write_audit(view,table,identity,action,changes)
        if action == "publish":
            assert changes["created_tasks"] == 730
            raise RuntimeError("TEST ONLY failure immediately before the final commit")
    with monkeypatch.context() as failing:
        failing.setattr(publication,"_audit",fail_before_commit)
        with closing(TestClient(app,raise_server_exceptions=False)) as fault_client:
            fault_client.headers.update(chief.headers)
            fault_client.cookies.update(chief.cookies)
            assert fault_client.post(publish,json=payload).status_code == 500
    assert unchanged_until_publish == _live_snapshot(engine,site,include_issued_context=True)
    assert audit() == before_attempts and drafts() == rows
    assert chief.get(f"{PROPOSALS}{proposal['proposal_id']}").raise_for_status().json()["state"] == "approved"

    calls = query_counter()
    def attempted_query(*_):
        next(calls)
    lock_edit = publication._edit
    both_loaded_proposal = Barrier(2,timeout=10)
    @contextmanager
    def concurrent_edit(*args,**kwargs):
        assert kwargs["workers"]
        both_loaded_proposal.wait()
        with lock_edit(*args,**kwargs):
            yield
    event.listen(engine,"before_cursor_execute",attempted_query)
    started = monotonic()
    try:
        with monkeypatch.context() as racing, ThreadPoolExecutor(max_workers=2) as pool:
            racing.setattr(publication,"_edit",concurrent_edit)
            responses = list(pool.map(lambda _:chief.post(publish,json=payload),range(2)))
    finally:
        publish_seconds = monotonic()-started
        event.remove(engine,"before_cursor_execute",attempted_query)
    assert [r.status_code for r in responses] == [200,200],[r.text for r in responses]
    same_receipt, released = [r.json() for r in responses]
    assert same_receipt == released
    assert released["state"] == "published" and released["publication_id"]
    live = _live_snapshot(engine, site, include_issued_context=True)
    audit_once = audit()
    assert chief.post(publish, json=payload).raise_for_status().json() == released
    assert chief.post(publish, json=dict(payload,idempotency_key=str(uuid4()))).status_code == 409
    with monkeypatch.context() as wrong_year:
        wrong_year.setitem(app.state._state,"synthetic_annual_release_grant",(site,UUID(record["draft_id"]),year+1))
        assert "MONTHLY_ASSEMBLY_DRAFT_ONLY" in chief.post(publish,json=payload).text
    assert live == _live_snapshot(engine, site, include_issued_context=True) and audit_once == audit()
    assert drafts() == rows
    assembly_params=dict(site=site,draft=record["draft_id"])
    for explicit_null in (False,True):
        legacy=json.loads(json.dumps(saved_source))
        for ref in [legacy["monthly_assembly"]["annual"],*legacy["monthly_assembly"]["months"]]:
            if explicit_null:
                ref["ends_on"]=None
            else:
                ref.pop("ends_on")
        with engine.begin() as conn:
            conn.execute(text("""UPDATE planning_draft_versions SET source_snapshot=CAST(:snapshot AS jsonb)
                WHERE site_id=:site AND draft_id=:draft AND revision=1"""),
                assembly_params | dict(snapshot=json.dumps(legacy)))
        try:
            old_read=chief.get(f"{PROPOSALS}{proposal['proposal_id']}").raise_for_status().json()
            assert old_read==released
            assert chief.post(publish,json=payload).raise_for_status().json()==released
            assert live==_live_snapshot(engine,site,include_issued_context=True) and audit_once==audit()
        finally:
            with engine.begin() as conn:
                conn.execute(text("""UPDATE planning_draft_versions SET source_snapshot=CAST(:snapshot AS jsonb)
                    WHERE site_id=:site AND draft_id=:draft AND revision=1"""),
                    assembly_params | dict(snapshot=json.dumps(saved_source)))
    assert drafts()==rows
    assert all(set(entries) <= set(live[k]) for k,entries in unchanged_until_publish.items()
        if k!="draft_publication_proposals")
    deltas = {k:len(live[k])-len(unchanged_until_publish[k]) for k in live}
    assert deltas == dict.fromkeys(deltas,0) | dict(schedule_plans=11, schedule_entries=730,
        work_orders=730, work_assignments=730, work_order_equipment=730, published_catalog_tasks=730,
        published_catalog_obligations=730, draft_publications=1, maintenance_notifications=730)
    audited = [json.loads(row) for row in audit_once-after]
    assert Counter((row["entity_type"],row["action"]) for row in audited) == Counter({
        ("draft_publication_proposals","prepare"):1, ("draft_publication_proposals","approve"):1,
        ("draft_publications","publish"):1, ("schedule_plans","insert"):11, ("schedule_entries","insert"):730,
    })
    with engine.connect() as conn:
        issued = conn.execute(text("""
            SELECT s.source_occurrence_id,s.source_date,s.execution_slot,s.regulatory_deadline_on,s.regulatory_deadline_at,
                   p.schedule_plan_id,p.period_year,p.period_month,o.planned_start_at,o.planned_end_at,o.norm_hours_snapshot,
                   a.user_id,a.start_at,a.end_at,e.equipment_id,t.segment_ids
            FROM published_catalog_tasks t
            JOIN work_orders o USING(site_id,work_order_id)
            JOIN schedule_entries s USING(site_id,schedule_entry_id)
            JOIN schedule_plans p USING(site_id,schedule_plan_id)
            JOIN work_assignments a USING(site_id,work_order_id)
            JOIN work_order_equipment e USING(site_id,work_order_id)
            WHERE t.site_id=:site AND t.publication_id=:publication
        """),dict(site=site,publication=released["publication_id"])).mappings().all()
    assert len(issued) == 730
    assert {(r["source_date"].isoformat(),r["execution_slot"]):str(r["source_occurrence_id"]) for r in issued} == expected_ids
    for r in issued:
        segment_id, = r["segment_ids"]
        segment = saved_segments[segment_id]
        assert segment["occurrence_id"] == str(r["source_occurrence_id"])
        assert (r["planned_start_at"],r["planned_end_at"]) == tuple(
            datetime.fromisoformat(segment[key]) for key in ("start_at","end_at"))
        assert (r["start_at"],r["end_at"]) == (r["planned_start_at"],r["planned_end_at"])
        start = r["planned_start_at"].astimezone(tz)
        assert (r["period_year"],r["period_month"]) == (start.year,start.month)
        assert (r["schedule_plan_id"]==prior_plan)==(start.month==1)
        assert r["regulatory_deadline_on"] == r["source_date"]
        assert r["regulatory_deadline_at"] == at(r["source_date"]+timedelta(days=1))
        assert (str(r["user_id"]),str(r["equipment_id"]),r["norm_hours_snapshot"]) == (person,asset,Decimal(1))
    print(f"annual-release: 730 issued tasks in one transaction; prepare {prepared_seconds:.2f}s, "
          f"approve {approved_seconds:.2f}s, concurrent publish+replay {publish_seconds:.2f}s, {next(calls)} SQL calls")


def _stored_run(engine, site, run_id):
    with engine.connect() as conn:
        return conn.execute(text("""
            SELECT input_snapshot, optimized_segments, applied_revision FROM draft_optimization_runs
            WHERE site_id=:site AND run_id=:run
        """), dict(site=site, run=run_id)).one()


def _assert_unplaced(run, stored, occurrence):
    assert run["result"]["diagnostic_counts"]["NO_CANDIDATE"] == 1, run["result"]
    variant = run["result"]["optimized"]
    assert variant["solver_status"] == "OPTIMAL" and variant["coverage_status"] == "INFEASIBLE"
    assert variant["metrics"]["total_occurrences"] == variant["metrics"]["unplaced_segments"] == 1
    assert variant["metrics"]["covered_occurrences"] == 0 and not variant["applicable"]
    (unplaced,) = stored.optimized_segments
    assert unplaced["occurrence_id"] == occurrence
    assert (unplaced["start_at"], unplaced["end_at"], unplaced["worker_ids"]) == (None, None, [])
    assert stored.applied_revision is None
    return unplaced


@pytest.mark.parametrize("release", [False, True], ids=["draft-only", "published-night"])
def test_january_night_blocks_february_only_once_published(monthly_solver, release):
    engine, _, _, _, ids = monthly_solver
    year = date.today().year + 1
    january_end, february_start = date(year, 1, 31), date(year, 2, 1)
    admin, equipment, catalog, _, _, request = prepare(monthly_solver)
    site, asset, chief = ids["site"], equipment["equipment_id"], admin.chief
    response = chief.post(f"{PREFIX}/equipment/{asset}/service-configurations", json=config(
        february_start, code="TEST-SEAM-FEB", crew_size=1, norm_value="1.000", duration_minutes=60,
    ))
    assert response.status_code == 201, response.text
    binding = response.json()["binding_id"]
    row = chief.get(f"{PREFIX}/catalog-imports/{catalog}/operations?q=0161").json()["items"][0]["row"]
    payload = decision([asset], interpretation="FIXED_EXECUTION", frequency_kind="daily_events",
        frequency_interval=2, mark_slots="day_night", crew_size=1, norm_value="1.50",
        qualifications_confirmed=True, qualification_note="TEST ONLY single technician",
        calendar_pattern=dict(frequency="day", anchor_date=january_end.isoformat(), weekend_policy="none"))
    response = write(chief, catalog, row, payload, confirm=True)
    assert response.status_code == 200, response.text

    with engine.connect() as conn:
        tz = ZoneInfo(conn.scalar(text("SELECT timezone FROM sites WHERE site_id=:site"), ids))
    day = datetime.combine(january_end, time(8), tz)
    night = datetime.combine(january_end, time(23, 30), tz)
    seam = datetime.combine(february_start, time(), tz)
    end = seam + timedelta(hours=1)
    person = worker(monthly_solver, "TEST ONLY overnight technician", starts_at=night.isoformat(), ends_at=end.isoformat())
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO availability_slots(site_id,user_id,starts_at,ends_at,status)
            VALUES (:site,:person,:start,:end,'available')
        """), dict(site=site, person=person, start=day, end=day+timedelta(minutes=90)))

    before = _live_snapshot(engine, site)
    january, _, preview = save(chief, dict(request, starts_on=f"{year}-01-01", ends_on=str(january_end),
        row_numbers=[row], expansion="confirmed_rule",
        policy=dict(request["policy"], day_start_minute=480, night_start_minute=1200)))
    assert preview["total_occurrences"] == 2
    night_id = next(item["occurrence_id"] for item in preview["items"] if item["source_slot"] == "night")
    january_id = january["draft_id"]
    run, url = _run_month(chief, january_id)
    assert run["result"]["optimized"]["coverage_status"] == "FEASIBLE", run["result"]
    _apply(chief, url)
    _, january_segments = _snapshot(engine, site, january_id, 2)
    placement = next(item for item in january_segments if item["occurrence_id"] == night_id)
    assert (datetime.fromisoformat(placement["start_at"]), datetime.fromisoformat(placement["end_at"])) == (night, end)
    response = chief.post(f"{BASE}/{january_id}/placements", json=dict(expected_revision=2,
        segment_id=placement["segment_id"], start_local=night.replace(tzinfo=None).isoformat(),
        end_local=end.replace(tzinfo=None).isoformat(), worker_ids=[person], locked=True, reason="TEST ONLY lock night"))
    assert response.status_code == 200, response.text
    january_locked = _snapshot(engine, site, january_id, 3)
    locked = next(item for item in january_locked.segments if item["occurrence_id"] == night_id)
    # Manual placement stores the site offset, while the solver stores UTC.
    assert (datetime.fromisoformat(locked["start_at"]), datetime.fromisoformat(locked["end_at"])) == (night, end)
    assert locked == dict(placement, locked=True, start_at=locked["start_at"], end_at=locked["end_at"])

    def save_february(binding_id):
        return save_portfolio(chief, request_for(dict(starts_on=str(february_start),
            ends_on=f"{year}-02-{monthrange(year, 2)[1]:02}", binding_ids=[binding_id]), request["policy"]))

    february, _, preview = save_february(binding)
    assert preview["total_occurrences"] == 1
    feb_id = preview["items"][0]["occurrence_id"]
    assert night_id != feb_id
    february_id = february["draft_id"]
    run, url = _run_month(chief, february_id)
    assert run["result"]["optimized"]["coverage_status"] == "FEASIBLE", run["result"]
    original_run = _stored_run(engine, site, run["run_id"])
    assert original_run.applied_revision is None
    assert original_run.input_snapshot["resources"]["equipment_bookings"] == {}
    assert all(not w["bookings"] for w in original_run.input_snapshot["resources"]["workers"])
    (feb_piece,) = original_run.optimized_segments
    assert feb_piece["occurrence_id"] == feb_id
    assert feb_piece["worker_ids"] == placement["worker_ids"] == [person]
    assert feb_piece["equipment_ids"] == placement["equipment_ids"] == [asset]
    left, right = (datetime.fromisoformat(feb_piece[key]) for key in ("start_at", "end_at"))
    assert night < left == seam < right == end  # All 60 minutes overlap the locked January draft.
    assert _snapshot(engine, site, january_id, 3) == january_locked
    assert _live_snapshot(engine, site) == before
    if not release:
        _apply(chief, url)
        assert _snapshot(engine, site, february_id, 2).segments == [feb_piece]
        assert _live_snapshot(engine, site) == before
        return

    february_r1 = _snapshot(engine, site, february_id, 1)
    before_approval = _live_snapshot(engine, site, include_issued_context=True)
    response = chief.post(f"{BASE}/{january_id}/publication-proposals", json=dict(
        expected_revision=3, idempotency_key=str(uuid4()), reason="TEST ONLY approve exact January",
        scope_note="TEST ONLY January day/night pair, one approved source row", profiles=[profile(row)],
    ))
    assert response.status_code == 201, response.text
    proposal = response.json()
    assert proposal["state"] == "prepared" and proposal["can_approve"], proposal
    assert proposal["summary"]["added_tasks"] == 2, proposal
    proposal = approve(admin, proposal)
    assert proposal["state"] == "approved" and proposal["publication_id"] is None
    after_approval = _live_snapshot(engine, site, include_issued_context=True)
    assert all(after_approval[key] == items for key, items in before_approval.items()
               if key != "draft_publication_proposals")
    published_url = PROPOSALS + proposal["proposal_id"] + "/publish"
    command = publishing(proposal)
    response = chief.post(published_url, json=command)
    assert response.status_code == 200 and response.json()["state"] == "published", response.text
    publication_id = response.json()["publication_id"]
    after_release = _live_snapshot(engine, site)
    released_context = _live_snapshot(engine, site, include_issued_context=True)
    retry = chief.post(published_url, json=command)
    assert retry.status_code == 200 and retry.json()["publication_id"] == publication_id, retry.text
    assert _live_snapshot(engine, site, include_issued_context=True) == released_context
    assert {table: len(rows) for table, rows in after_release.items()} == dict(
        schedule_plans=1, schedule_entries=2, work_orders=2, work_assignments=2,
        work_order_equipment=2, draft_publication_proposals=1, draft_publications=1,
        published_catalog_obligations=2, published_catalog_tasks=2,
    )
    with engine.connect() as conn:
        issued = conn.execute(text("""
            SELECT t.occurrence_id, o.work_order_id, o.status AS order_status,
                   o.planned_start_at, o.planned_end_at, a.user_id, a.assigned_by,
                   a.status AS assignment_status, a.start_at, a.end_at,
                   e.equipment_id, s.schedule_entry_id, s.source_date, s.planned_date,
                   p.period_year, p.period_month
            FROM published_catalog_tasks t
            JOIN work_orders o USING (site_id, work_order_id)
            JOIN work_assignments a USING (site_id, work_order_id)
            JOIN work_order_equipment e USING (site_id, work_order_id)
            JOIN schedule_entries s USING (site_id, schedule_entry_id)
            JOIN schedule_plans p USING (site_id, schedule_plan_id)
            WHERE t.site_id=:site AND t.publication_id=:publication
        """), dict(site=site, publication=publication_id)).mappings().all()
        assert conn.scalar(text("""
            SELECT count(*) FROM audit_events WHERE site_id=:site AND entity_type='draft_publications'
                AND entity_id=:publication AND actor_user_id=:chief AND action='publish'
        """), dict(site=site, publication=publication_id, chief=ids["chief"])) == 1
        notified = conn.execute(text("""
            SELECT work_order_id,user_id FROM maintenance_notifications WHERE site_id=:site
        """), dict(site=site)).all()
    assert Counter(notified) == Counter((item["work_order_id"], item["user_id"]) for item in issued)
    assert Counter(str(item["occurrence_id"]) for item in issued) == Counter(
        item["occurrence_id"] for item in january_locked.occurrences
    )
    issued_night = next(item for item in issued if str(item["occurrence_id"]) == night_id)
    assert (issued_night["planned_start_at"], issued_night["planned_end_at"]) == (night, end)
    assert (issued_night["start_at"], issued_night["end_at"]) == (night, end)
    assert (str(issued_night["user_id"]), str(issued_night["equipment_id"])) == (person, asset)
    assert issued_night["assigned_by"] == ids["chief"]
    assert issued_night["order_status"] == issued_night["assignment_status"] == "assigned"
    assert issued_night["source_date"] == issued_night["planned_date"] == january_end
    assert (issued_night["period_year"], issued_night["period_month"]) == (year, 1)
    calendar = chief.get(f"{PREFIX}/ui/calendar", params=dict(year=year, month=1))
    assert calendar.status_code == 200, calendar.text
    order_id = str(issued_night["work_order_id"])
    event = next(item for item in calendar.json() if item["taskId"] == order_id)
    assert event["id"] == str(issued_night["schedule_entry_id"]) and event["sourceDate"] == str(january_end)
    for key, expected in (("scheduledStartAt", night), ("scheduledEndAt", end)):
        shown = datetime.fromisoformat(event[key])
        assert shown.utcoffset() == expected.utcoffset()
        assert shown.replace(tzinfo=None) == expected.replace(tzinfo=None)

    response = chief.post(url + "/apply", json=dict(
        expected_revision=1, kind="optimized", reason="TEST ONLY stale February variant",
    ))
    assert response.status_code == 409 and "занятость изменились" in response.json()["detail"], response.text
    assert _stored_run(engine, site, run["run_id"]) == original_run
    versions = chief.get(f"{BASE}/{february_id}/versions")
    assert versions.status_code == 200 and versions.json()["total"] == 1, versions.text
    assert _snapshot(engine, site, february_id, 1) == february_r1
    assert _live_snapshot(engine, site, include_issued_context=True) == released_context
    with engine.connect() as conn:
        assert conn.scalar(text("""
            SELECT count(*) FROM audit_events WHERE site_id=:site AND action='apply_to_draft'
              AND entity_type='draft_optimization_runs' AND entity_id=:run
        """), dict(site=site, run=run["run_id"])) == 0

    fresh, _ = _run_month(chief, february_id)
    fresh_run = _stored_run(engine, site, fresh["run_id"])
    assert fresh_run.input_snapshot["source_snapshot"] == original_run.input_snapshot["source_snapshot"]
    assert fresh_run.input_snapshot["resource_sha256"] != original_run.input_snapshot["resource_sha256"]
    facts = fresh_run.input_snapshot["resources"]
    (booked_worker,) = facts["workers"]
    assert booked_worker["worker_id"] == person
    (booking,) = booked_worker["bookings"]
    assert booking["task_id"] == order_id and booking["blocks_time"]
    assert (datetime.fromisoformat(booking["start_at"]), datetime.fromisoformat(booking["end_at"])) == (night, end)
    assert set(facts["equipment_bookings"]) == {asset}
    (asset_span,) = facts["equipment_bookings"][asset]
    assert tuple(map(datetime.fromisoformat, asset_span)) == (night, end)
    assert _assert_unplaced(fresh, fresh_run, feb_id) == feb_piece | dict(start_at=None, end_at=None, worker_ids=[])
    assert _live_snapshot(engine, site, include_issued_context=True) == released_context

    # Keep January's live bookings intact and vary one resource at a time.
    _, spare_asset, spare_rule = extra_rule(monthly_solver, code="TEST-SEAM-FREE-ASSET",
        valid_from=str(february_start), crew_size=1, norm_value="1.000", duration_minutes=60,
        pattern=dict(frequency="dates", anchor_date=str(february_start), dates=[str(february_start)]))
    control, _, preview = save_february(spare_rule["binding_id"])
    assert preview["total_occurrences"] == 1
    control_id, control_root = control["draft_id"], preview["items"][0]["occurrence_id"]
    worker_only, _ = _run_month(chief, control_id)
    stored = _stored_run(engine, site, worker_only["run_id"])
    resources = stored.input_snapshot["resources"]
    assert resources["equipment_bookings"] == {} and not resources["equipment_unknown"]
    assert resources["workers"] == [booked_worker]
    _assert_unplaced(worker_only, stored, control_root)

    spare = worker(monthly_solver, "TEST ONLY free February technician", starts_at=seam.isoformat(),
                   ends_at=end.isoformat())
    asset_only, _ = _run_month(chief, february_id)
    stored = _stored_run(engine, site, asset_only["run_id"])
    resources = stored.input_snapshot["resources"]
    assert resources["equipment_bookings"] == facts["equipment_bookings"]
    assert not next(w for w in resources["workers"] if w["worker_id"] == spare)["bookings"]
    _assert_unplaced(asset_only, stored, feb_id)

    free, _ = _run_month(chief, control_id)
    stored = _stored_run(engine, site, free["run_id"])
    assert free["result"]["optimized"]["coverage_status"] == "FEASIBLE", free["result"]
    (free_piece,) = stored.optimized_segments
    assert free_piece["occurrence_id"] == control_root and free_piece["worker_ids"] == [spare]
    assert free_piece["equipment_ids"] == [spare_asset["equipment_id"]]
    assert (datetime.fromisoformat(free_piece["start_at"]), datetime.fromisoformat(free_piece["end_at"])) == (seam, end)

    assert _snapshot(engine, site, january_id, 3) == january_locked
    assert _snapshot(engine, site, february_id, 1) == february_r1
    assert _live_snapshot(engine, site) == after_release
    print("January night 23:30–01:00 published: one receipt, both bookings; stale February apply=409; "
          "fresh February CP-SAT=OPTIMAL, 0/1 covered (NO_CANDIDATE), no live changes")
    print("Resource controls: booked technician only=0/1; booked equipment only=0/1; "
          "free technician and asset=1/1 at 00:00–01:00")

"""Independent monthly literals: child norm, two passes, and window vs executions."""
from calendar import monthrange
from datetime import date, time
from decimal import Decimal
from hashlib import sha256
import json
from uuid import uuid4

from sqlalchemy import text

from app.catalog_excel import read_workbook
from tests.backend.test_draft_plans import BASE, worker
from tests.backend.test_management import config, equipment, managed
from tests.backend.test_optimization_api import PATH as RUNS, finish, queued
from tests.backend.test_portfolio_plans import save_portfolio
from tests.backend.test_runtime_integration import PREFIX, runtime
from tests.backend.test_shift_budget_planning import BUDGET, POLICY
from tests.backend.test_workbook_preparation import open_schedule
from tests.backend.test_workbooks import workbook_site
from tests.fixtures.monthly_demo_sources import monthly_demo_source


DAY = date(2027, 1, 10)


def configured(managed, day, number, **changes):
    engine, _, admin, _, ids = managed
    asset = equipment(admin, dict(ids, marker=ids["marker"] + f"-demo-{number}"))
    response = admin.chief.post(f"{PREFIX}/equipment/{asset['equipment_id']}/service-configurations",
        json=config(day, code=f"TEST-MONTH-{number}", title=f"TEST ONLY point {number}", crew_size=1,
                    norm_value="3.000", duration_minutes=180, **changes))
    assert response.status_code == 201, response.text
    with engine.connect() as conn:
        row = conn.execute(text("""SELECT b.binding_id,b.revision AS binding_revision,b.equipment_id,
            b.maintenance_rule_id,r.operation_template_id,r.regulation_edition_id
            FROM rule_equipment b JOIN maintenance_rules r USING(site_id,maintenance_rule_id)
            WHERE b.site_id=:site AND b.binding_id=:binding"""),
            dict(site=ids["site"], binding=response.json()["binding_id"])).mappings().one()
    return {key: value if key == "binding_revision" else str(value) for key, value in row.items()}


def live_rows(engine, ids):
    with engine.connect() as conn:
        return {table: conn.scalars(text(f"SELECT to_jsonb(t) FROM {table} t WHERE site_id=:site ORDER BY 1"), ids).all()
                for table in ("schedule_plans", "schedule_entries", "work_orders", "work_assignments")}


def test_monthly_child_missing_norm_has_exact_lineage_without_parent_labor(workbook_site):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    targets = [configured(workbook_site, DAY, index, executions_per_day=2,
        pattern=dict(frequency="day", anchor_date=DAY.isoformat(), weekend_policy="none"))
        for index in (1, 2, 3)]
    content, sheet = monthly_demo_source(DAY)
    version = open_schedule(chief, content)
    path = version + "/preparation/row-links"
    command = dict(expected_revision=0, source_sha256=sha256(content).hexdigest(), sheet=sheet,
        checked_on=DAY.isoformat(), reason="TEST ONLY explicit three child points, no parent work",
        manual=dict(axis="operations", header_row=2, first_data_row=5, title_column="B", columns={"norm": "E"}),
        rows=[dict(row=index+5, header_row=2, address=f"B{index+5}", target=target)
              for index, target in enumerate(targets)])
    before = live_rows(engine, ids)
    linked = chief.post(path, json=dict(command, request_id=str(uuid4())))
    assert linked.status_code == 200, linked.text
    review_path = path + "/5/norm-review"
    params = dict(sheet=sheet, link_revision=1)
    response = chief.get(review_path, params=params)
    assert response.status_code == 200, response.text
    review = response.json()
    assert review["source"]["book_id"] == version.split("/versions/")[0].rsplit("/", 1)[1]
    assert review["source"]["version"] == 1 and review["source"]["sheet"] == sheet
    assert review["source"]["source_sha256"] == sha256(content).hexdigest()
    assert review["source"]["anchor_address"] == "B5"
    assert review["source"]["norm_source"] == {"address": "E5", "state": "blank"}
    assert Decimal(review["candidate"]["value"]) == Decimal("3.000")
    assert review["candidate"]["evidence"]["regulation_edition_id"] == targets[0]["regulation_edition_id"]
    decision = chief.post(review_path, params=params, json=dict(request_id=str(uuid4()), expected_revision=0,
        action="accept", candidate_id=review["candidate"]["id"], reason="TEST ONLY reviewed approved child edition"))
    assert decision.status_code == 200, decision.text
    assert decision.json()["affects_normative"] is False
    assert chief.get(version + "/xlsx").content == content
    cells = dict(read_workbook(content, provenance=True)[sheet])[5]
    assert cells["B"]["text"] == "Точка 1" and ("E" not in cells or cells["E"]["text"] == "")
    source_rows = dict(read_workbook(content, provenance=True)[sheet])
    assert source_rows[6]["E"]["text"] == source_rows[7]["E"]["text"] == "3"
    with engine.connect() as conn:
        links = conn.execute(text("""SELECT source_row,address,source_sha256,binding_id FROM source_workbook_row_links
            WHERE site_id=:site ORDER BY source_row"""), ids).mappings().all()
        assert [row["source_row"] for row in links] == [5, 6, 7]
        assert [row["address"] for row in links] == ["B5", "B6", "B7"]
        assert [str(row["binding_id"]) for row in links] == [target["binding_id"] for target in targets]
        assert all(row["source_sha256"] == sha256(content).hexdigest() for row in links)
        assert conn.scalar(text("SELECT count(*) FROM equipment WHERE site_id=:site"), ids) == 3
    assert live_rows(engine, ids) == before


def test_three_points_two_passes_are_six_roots_18_hours_and_only_720_fit_880(queued):
    engine, _, admin, _, ids = queued
    targets = [configured(queued, DAY, index, executions_per_day=2,
        pattern=dict(frequency="day", anchor_date=DAY.isoformat(), weekend_policy="none"))
        for index in (1, 2, 3)]
    person = worker(queued, "TEST ONLY six point passes", starts_at="2027-01-10T08:00:00+05:00",
                    ends_at="2027-01-11T08:00:00+05:00")
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO employee_shift_rules
            (shift_rule_id,site_id,user_id,label,calendar_pattern,valid_from,starts_local,ends_local)
            VALUES (:rule,:site,:person,'TEST ONLY 880-minute fund',CAST(:pattern AS jsonb),:day,:start,:end)"""),
            dict(rule=uuid4(), site=ids["site"], person=person, day=DAY, start=time(8), end=time(8),
                 pattern=json.dumps(dict(frequency="dates", anchor_date=DAY.isoformat(), dates=[DAY.isoformat()]))))
    before = live_rows(engine, ids)
    requirements = dict(starts_on=DAY.isoformat(), ends_on=DAY.isoformat(),
                        binding_ids=[target["binding_id"] for target in targets])
    record, _, preview = save_portfolio(admin, dict(kind="portfolio", requirements=requirements,
        policy=dict(POLICY, shift_budget=BUDGET)))
    assert preview["total_occurrences"] == 6 and Decimal(preview["total_person_hours"]) == 18
    roots = preview["items"]
    assert len({root["occurrence_id"] for root in roots}) == 6
    for target in targets:
        pair = [root for root in roots if root["binding_id"] == target["binding_id"]]
        assert len(pair) == 2 and {root["execution_slot"] for root in pair} == {1, 2}
        assert all(Decimal(root["total_person_hours"]) == 3 and root["equipment_ids"] == [target["equipment_id"]]
                   and root["earliest_date"] == root["latest_date"] == DAY.isoformat() for root in pair)
        assert all(root["splittable"] is False and root["minimum_duration_minutes"] == 180 and root["crew_size"] == 1
                   for root in pair)
    response = admin.post(BASE + f"/{record['draft_id']}/optimization-runs",
        json=dict(expected_revision=1, idempotency_key=str(uuid4()), options=dict(time_limit_seconds=3)))
    assert response.status_code == 202, response.text
    run = response.json()
    result = finish(engine, run["run_id"])
    placements = result["optimized_segments"]
    assert placements is not None
    placed = [row for row in placements if row.get("start_at") is not None]
    assert len(placed) == 4 and sum(Decimal(row["person_hours"]) for row in placed) == 12
    assert sum(Decimal(row["person_hours"]) for row in placements if row.get("start_at") is None) == 6
    assert all(row["worker_ids"] == [person] for row in placed)
    applied = admin.post(RUNS + run["run_id"] + "/apply", json=dict(expected_revision=1, kind="optimized",
        reason="TEST ONLY partial 720 minutes, never a completed circle"))
    assert applied.status_code == 200, applied.text
    load = admin.post(BASE + f"/{record['draft_id']}/load-preview")
    assert load.status_code == 200, load.text
    summary = load.json()["shift_budget_summary"]
    assert summary["shift_count"] == 1
    assert Decimal(summary["available_budget_seconds"]) == 52800
    assert Decimal(summary["assigned_seconds"]) == 43200
    assert Decimal(summary["remaining_budget_seconds"]) == 9600
    assert Decimal(summary["excess_seconds"]) == 0
    assert live_rows(engine, ids) == before


def test_one_confirmed_window_is_not_ten_independent_executions(managed):
    engine, _, admin, _, ids = managed
    one = configured(managed, DAY, "window", allowed_lead_days=9, valid_from="2027-01-01")
    dates = [date(DAY.year, DAY.month, day).isoformat() for day in range(1, 11)]
    ten = configured(managed, DAY, "ten", valid_from=dates[0],
        pattern=dict(frequency="dates", anchor_date=dates[0], dates=dates, weekend_policy="none"))
    before = live_rows(engine, ids)
    def preview(target):
        response = admin.post(PREFIX + "/planning-requirements/preview", json=dict(
            starts_on=date(DAY.year, DAY.month, 1).isoformat(),
            ends_on=date(DAY.year, DAY.month, monthrange(DAY.year, DAY.month)[1]).isoformat(),
            binding_ids=[target["binding_id"]]))
        assert response.status_code == 200, response.text
        return response.json()["items"]
    window, separate = preview(one), preview(ten)
    assert len(window) == 1
    assert window[0]["earliest_date"] == "2027-01-01" and window[0]["due_date"] == "2027-01-10"
    assert len(separate) == 10 and len({row["requirement_id"] for row in separate}) == 10
    assert [row["source_date"] for row in separate] == dates
    assert all(row["earliest_date"] == row["due_date"] == row["source_date"] for row in separate)
    assert live_rows(engine, ids) == before

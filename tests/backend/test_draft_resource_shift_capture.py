"""Private opt-in shift facts on disposable PostgreSQL, never a new API grant."""
from datetime import date, datetime, time
from hashlib import sha256
import json
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, text

from app.assignment.schemas import Worker
from app.integration.draft_resources import resources
from app.integration.projections import Views
from app.schemas.draft_resources import DraftWorker
from app.security.sessions import Principal
from tests.backend.test_management import managed
from tests.backend.test_runtime_integration import runtime


START = datetime.fromisoformat("2027-02-01T00:00:00Z")
END = datetime.fromisoformat("2027-02-01T01:00:00Z")
NOW = datetime.fromisoformat("2027-01-01T00:00:00Z")


def add_worker(engine, ids, label):
    identity = uuid4()
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO users(user_id,full_name,email,password_hash)
            SELECT :person,:name,:email,password_hash FROM users WHERE user_id=:actor"""),
            dict(person=identity, name=label, email=f"{identity}@example.test", actor=ids["user"]))
        conn.execute(text("INSERT INTO site_memberships(site_id,user_id,role) VALUES (:site,:person,'executor')"),
                     dict(site=ids["site"], person=identity))
    return identity


def add_order(engine, ids, person, *, start, end, status="assigned", completed=False):
    identity = uuid4()
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO work_orders
            (work_order_id,site_id,system_id,origin,status,required_people_snapshot,norm_hours_snapshot,
             planned_start_at,started_at,completed_at,created_by)
            VALUES (:order,:site,:system,'manual',:status,1,8,:start,:started,:completed,:actor)"""),
            dict(order=identity, site=ids["foreign"], system=ids["foreign_system"], status=status,
                 start=start, started=start if completed else None, completed=end if completed else None, actor=ids["chief"]))
        conn.execute(text("""INSERT INTO work_assignments(site_id,work_order_id,user_id,assigned_by,start_at,end_at,status)
            VALUES (:site,:order,:person,:actor,:start,:end,:status)"""),
            dict(site=ids["foreign"], order=identity, person=person, actor=ids["chief"], start=start, end=end,
                 status="finished" if completed else "assigned"))
    return identity


@pytest.fixture
def capture_fixture(managed):
    engine, app, admin, _, original = managed
    ids = dict(original, foreign=uuid4(), foreign_system=uuid4(), shift=uuid4(), foreign_shift=uuid4())
    person = add_worker(engine, ids, "TEST ONLY capture worker")
    ids["person"] = person
    pattern = json.dumps(dict(frequency="dates", anchor_date="2027-01-01", dates=["2027-01-31"]))
    with engine.begin() as conn:
        conn.execute(text("UPDATE sites SET timezone='UTC' WHERE site_id=:site"), ids)
        conn.execute(text("INSERT INTO sites(site_id,name,timezone) VALUES (:foreign,'TEST ONLY foreign shift site','UTC')"), ids)
        conn.execute(text("""INSERT INTO engineering_systems(system_id,site_id,code,name)
            VALUES (:foreign_system,:foreign,'SHIFT-CAPTURE','TEST ONLY foreign system')"""), ids)
        conn.execute(text("""INSERT INTO site_memberships(site_id,user_id,role) VALUES
            (:foreign,:chief,'chief_engineer'),(:foreign,:person,'executor')"""), ids)
        for site, identity in ((ids["site"], ids["shift"]), (ids["foreign"], ids["foreign_shift"])):
            conn.execute(text("""INSERT INTO employee_shift_rules
                (shift_rule_id,site_id,user_id,label,calendar_pattern,valid_from,starts_local,ends_local)
                VALUES (:rule,:site,:person,'TEST ONLY capture shift',CAST(:pattern AS jsonb),:valid,:start,:end)"""),
                dict(rule=identity, site=site, person=person, pattern=pattern, valid=date(2027, 1, 1), start=time(8), end=time(8)))
    ids["order"] = add_order(engine, ids, person,
                            start=datetime.fromisoformat("2027-01-31T08:00:00Z"),
                            end=datetime.fromisoformat("2027-01-31T16:00:00Z"))
    profile = admin.chief.get("/api/v1/auth/session").json()["profile"]
    principal = Principal(user_id=UUID(profile["userId"]), site_id=UUID(profile["siteId"]),
                          role=profile["role"], name=profile["name"], email=profile["email"],
                          site_name=profile["siteName"], timezone=profile["timezone"])
    try:
        yield engine, app, ids, principal
    finally:
        with engine.begin() as conn:
            for table in ("work_assignments", "work_orders", "employee_shift_rules", "site_memberships", "engineering_systems"):
                conn.execute(text(f"DELETE FROM {table} WHERE site_id=:foreign"), ids)
            conn.execute(text("DELETE FROM sites WHERE site_id=:foreign"), ids)


def read(fixture, capture=None, **options):
    _, app, _, principal = fixture
    if capture is not None:
        options["capture_actual_shifts"] = capture
    with app.state.factory() as session:
        return resources(Views(session, app.state.models, principal), START, END, NOW, **options)


def snapshot(fixture):
    engine, _, ids, _ = fixture
    tables = ("employee_shift_rules", "availability_slots", "site_memberships", "work_orders",
              "work_assignments", "planning_draft_versions", "schedule_plans", "schedule_entries", "audit_events")
    with engine.connect() as conn:
        return {table: conn.scalar(text(f"""SELECT coalesce(jsonb_agg(to_jsonb(t) ORDER BY to_jsonb(t)::text),'[]'::jsonb)
            FROM {table} t WHERE site_id=ANY(CAST(:sites AS uuid[]))"""), dict(sites=[ids["site"], ids["foreign"]]))
                for table in tables}


def test_default_off_preserves_independent_legacy_worker_json_and_digest(capture_fixture):
    _, _, ids, _ = capture_fixture
    expected = dict(worker_id=str(ids["person"]), site_id=str(ids["site"]), name="TEST ONLY capture worker",
                    active=True, membership_active=True, can_execute=True, booking_data_complete=True,
                    workload_data_complete=True, availability_data_complete=True, qualifications=[],
                    availability=[dict(start_at="2027-01-31T08:00:00Z", end_at="2027-02-01T08:00:00Z", status="available")],
                    bookings=[])
    implicit, equipment, unknown = read(capture_fixture)
    explicit, _, _ = read(capture_fixture, False)
    assert equipment == {} and unknown == set()
    assert type(implicit[0]) is Worker and type(explicit[0]) is Worker
    assert implicit[0].model_dump(mode="json") == expected
    assert explicit[0].model_dump(mode="json") == expected
    expected_digest = sha256(json.dumps(expected, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert sha256(json.dumps(implicit[0].model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode()).hexdigest() == expected_digest


def test_opt_in_reads_full_previous_month_booking_and_scoped_shift_sources(capture_fixture):
    _, _, ids, _ = capture_fixture
    people, _, _ = read(capture_fixture, True)
    person = people[0]
    assert type(person) is DraftWorker
    assert person.actual_shift_data_complete is True
    assert len(person.actual_shifts) == 1
    fact = person.actual_shifts[0]
    assert fact.start_at.isoformat() == "2027-01-31T08:00:00+00:00"
    assert fact.end_at.isoformat() == "2027-02-01T08:00:00+00:00"
    assert fact.source_rule_ids == [ids["shift"]]
    assert [booking.task_id for booking in person.bookings] == [ids["order"]]
    assert person.bookings[0].start_at == datetime.fromisoformat("2027-01-31T08:00:00Z")
    assert person.bookings[0].end_at == datetime.fromisoformat("2027-01-31T16:00:00Z")
    assert read(capture_fixture, True, exclude_order_ids=[ids["order"]])[0][0].bookings == []


def test_completed_bookings_and_unknown_work_do_not_redefine_shift_completeness(capture_fixture):
    engine, _, ids, _ = capture_fixture
    completed = add_order(engine, ids, ids["person"], status="completed", completed=True,
                          start=datetime.fromisoformat("2027-01-31T17:00:00Z"),
                          end=datetime.fromisoformat("2027-01-31T18:00:00Z"))
    add_order(engine, ids, ids["person"], start=None, end=None)
    person = read(capture_fixture, True)[0][0]
    assert person.actual_shift_data_complete is True
    assert person.booking_data_complete is False
    assert person.workload_data_complete is True
    actual = next(booking for booking in person.bookings if booking.task_id == completed)
    assert actual.blocks_time is False
    assert actual.end_at == datetime.fromisoformat("2027-01-31T18:00:00Z")


def test_batch_envelope_does_not_charge_another_workers_out_of_scope_unknown_order(capture_fixture):
    engine, _, ids, _ = capture_fixture
    other = add_worker(engine, ids, "TEST ONLY second capture worker")
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO site_memberships(site_id,user_id,role) VALUES (:foreign,:person,'executor')"),
                     dict(ids, person=other))
    add_order(engine, ids, other, start=None, end=None)
    with engine.begin() as conn:
        conn.execute(text("""UPDATE work_orders SET planned_start_at='2027-02-01T05:00:00Z'
            WHERE site_id=:foreign AND work_order_id<>:order AND created_by=:chief"""), ids)
    people = {person.worker_id: person for person in read(capture_fixture, True)[0]}
    assert people[ids["person"]].booking_data_complete is True
    assert people[other].booking_data_complete is True
    assert people[other].actual_shifts == []
    assert people[other].actual_shift_data_complete is False


def test_reads_preserve_full_sql_rows_and_select_count_does_not_grow_per_worker(capture_fixture):
    engine, _, ids, _ = capture_fixture
    def counted():
        statements = []
        def observe(conn, cursor, statement, params, context, many):
            if statement.lstrip().upper().startswith("SELECT"):
                statements.append(statement)
        event.listen(engine, "before_cursor_execute", observe)
        try:
            read(capture_fixture, True)
        finally:
            event.remove(engine, "before_cursor_execute", observe)
        return len(statements)
    before = snapshot(capture_fixture)
    read(capture_fixture)
    first = counted()
    assert snapshot(capture_fixture) == before
    add_worker(engine, ids, "TEST ONLY additional capture worker")
    add_worker(engine, ids, "TEST ONLY third capture worker")
    before_many = snapshot(capture_fixture)
    larger = counted()
    assert first == larger and larger <= 8
    assert snapshot(capture_fixture) == before_many


def test_availability_slots_do_not_invent_shifts_and_known_zero_stays_distinct(capture_fixture):
    engine, _, ids, _ = capture_fixture
    with engine.begin() as conn:
        conn.execute(text("UPDATE employee_shift_rules SET is_active=false WHERE shift_rule_id=:shift"), ids)
        conn.execute(text("""INSERT INTO availability_slots(site_id,user_id,starts_at,ends_at,status)
            VALUES (:site,:person,:start,:end,'available')"""), dict(ids, start=START, end=END))
    missing = read(capture_fixture, True)[0][0]
    assert missing.availability_data_complete is True
    assert missing.actual_shifts == [] and missing.actual_shift_data_complete is False
    with engine.begin() as conn:
        conn.execute(text("""UPDATE employee_shift_rules SET is_active=true,calendar_pattern=CAST(:pattern AS jsonb)
            WHERE shift_rule_id=:shift"""), dict(ids, pattern=json.dumps(dict(
                frequency="dates", anchor_date="2027-01-01", dates=["2027-01-15"]))))
    zero = read(capture_fixture, True)[0][0]
    assert zero.actual_shifts == [] and zero.actual_shift_data_complete is True


def test_invalid_persisted_calendar_is_incomplete_not_a_known_zero(capture_fixture):
    engine, _, ids, _ = capture_fixture
    with engine.begin() as conn:
        conn.execute(text("""UPDATE employee_shift_rules SET calendar_pattern='{\"frequency\":\"invalid\"}'::jsonb
            WHERE shift_rule_id=:shift"""), ids)
    person = read(capture_fixture, True)[0][0]
    assert person.actual_shift_data_complete is False
    assert person.actual_shifts == []
    assert person.availability_data_complete is False

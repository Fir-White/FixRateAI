"""Full-workbook regressions against isolated PostgreSQL and an independent oracle."""

from collections import Counter
from contextlib import closing
from datetime import date, datetime, timezone
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
from uuid import uuid4

from openpyxl import load_workbook
import pytest
from sqlalchemy import text

from app.catalog_excel import write_workbook
from app.integration import workbook_preparation, workbook_schedule
from tests.backend.test_management import config, managed
from tests.backend.test_runtime_integration import login, runtime
from tests.backend.test_workbook_preparation import open_schedule, save
from tests.backend.test_workbooks import BASE, MIME, PREFIX, workbook_site
from tests.fixtures.workbook_full_schedule import PROFILES, generate


@pytest.fixture(autouse=True)
def preparation_clock(monkeypatch):
    # Keep the fixed 2027/2028 fixtures publishable when replaying the acceptance in a later year.
    class PreparationClock(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = datetime(2026, 12, 7, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    for module in (workbook_preparation, workbook_schedule):
        monkeypatch.setattr(module, "datetime", PreparationClock)


def add_bindings(admin, ids, manifest):
    assets = {}
    for operation in manifest["operations"].values():
        code = operation["asset_code"]
        if code not in assets:
            response = admin.post(PREFIX + "/equipment", json={
                "system_id": str(ids["system"]), "equipment_type_id": str(ids["type"]),
                "asset_code": code, "name": code, "commissioned_on": "2026-01-01",
            })
            assert response.status_code == 201, response.text
            assets[code] = response.json()["equipment_id"]
        start = date(manifest["year"], 1, 1)
        response = admin.chief.post(
            f"{PREFIX}/equipment/{assets[code]}/service-configurations",
            json=config(start, code=operation["operation_code"], title=operation["title"],
                        maintenance_type=operation["kind"], norm_value=operation["hours"],
                        duration_minutes=operation["duration_minutes"]),
        )
        assert response.status_code == 201, response.text


def read_orders(engine, site, book):
    with engine.connect() as connection:
        return connection.execute(text("""
            SELECT e.planned_date::text AS day, e.source_date::text AS source_day,
                   o.planned_start_at AT TIME ZONE 'Asia/Yekaterinburg' AS start,
                   o.planned_end_at AT TIME ZONE 'Asia/Yekaterinburg' AS "end",
                   e.regulatory_deadline_on::text AS deadline,
                   asset.asset_code AS asset, o.operation_snapshot->>'code' AS operation,
                   o.norm_hours_snapshot AS person_hours,
                   e.rule_snapshot->'workbook_schedule'->>'sheet' AS sheet,
                   (e.rule_snapshot->'workbook_schedule'->>'column')||
                    (e.rule_snapshot->'workbook_schedule'->>'row') AS address,
                   r.row_key, o.work_order_id, e.schedule_entry_id, o.status, o.revision
            FROM source_workbook_schedule_rows r
                JOIN work_orders o USING(site_id,work_order_id)
                JOIN schedule_entries e USING(site_id,schedule_entry_id)
                JOIN work_order_equipment oe USING(site_id,work_order_id)
                JOIN equipment asset USING(site_id,equipment_id)
            WHERE r.site_id=:site AND r.book_id=:book
            ORDER BY o.planned_start_at, asset.asset_code, o.operation_snapshot->>'code'
        """), {"site": site, "book": book}).mappings().all()


def assert_matches_oracle(rows, expected):
    values = []
    for row in rows:
        values.append({field: (
            row[field].isoformat() if isinstance(row[field], datetime) else
            format(row[field], ".2f") if isinstance(row[field], Decimal) else row[field]
        ) for field in expected[0]})
    assert values == expected
    for field in ("row_key", "work_order_id", "schedule_entry_id"):
        assert len({row[field] for row in rows}) == len(expected), field


def full_preview(chief, preparation, options):
    result = chief.post(preparation + "/preview", json=options)
    assert result.status_code == 200, result.text
    return result.json()


def assert_calendar(chief, year, expected):
    months = sorted({(day.year, day.month) for work in expected
                     for day in (date.fromisoformat(work["day"]), date.fromisoformat(work["source_day"]))})
    operations = {item["operation"] for item in expected}
    assert months[0][0] == year
    for calendar_year, month in months:
        response = chief.get(PREFIX + "/ui/calendar", params={"year": calendar_year, "month": month})
        assert response.status_code == 200, response.text
        actual = [item for item in response.json() if item["operationCode"] in operations]
        month_name = f"{calendar_year:04}-{month:02}"
        visible = [item for item in expected if month_name in (item["day"][:7], item["source_day"][:7])]
        assert Counter((item["occurrenceDate"], item["sourceDate"], item["operationCode"]) for item in actual) == Counter(
            (item["day"], item["source_day"], item["operation"]) for item in visible)
        assert len({item["id"] for item in actual}) == len(actual)


@pytest.mark.parametrize("profile", PROFILES)
def test_full_workbooks_publish_exactly_the_independent_oracle(workbook_site, profile):
    engine, _, admin, _, ids = workbook_site
    fixture = generate(profile)
    manifest = fixture.manifest
    chief = admin.chief
    assert sha256(fixture.xlsx).hexdigest() == manifest["sha256"]
    add_bindings(admin, ids, manifest)
    source_path = open_schedule(chief, fixture.xlsx)
    book = source_path.split("/")[-3]
    preparation = source_path + "/preparation"
    revision = 0
    all_expected = []
    for run in manifest["runs"]:
        options = run["options"]
        revision_before = revision
        preview = full_preview(chief, preparation, options)
        assert preview["pending"] == run["count"], {
            key: preview.get(key) for key in ("pending", "added", "issue_count", "issues")
        }
        issue_cells = {f'{item["column"]}{item["row"]}' for item in preview["issues"] if item["column"]}
        assert issue_cells == set(run["issue_cells"])
        assert len(read_orders(engine, ids["site"], book)) == len(all_expected)
        client_id = uuid4()
        publication = save(chief, preparation, options, revision_before, preview["confirmation_token"], client_id)
        assert publication.status_code == 200, publication.text[:2000]
        receipt = publication.json()
        assert receipt["applied"] is True and receipt["preview"]["added"] == run["count"]
        revision = receipt["revision"]
        before_retry = read_orders(engine, ids["site"], book)
        repeated = save(chief, preparation, options, revision_before, preview["confirmation_token"], client_id)
        assert repeated.status_code == 200 and repeated.json() == receipt
        assert read_orders(engine, ids["site"], book) == before_retry
        next_preview = full_preview(chief, preparation, options)
        assert next_preview["pending"] == 0 and next_preview["confirmation_token"] is None, next_preview["issues"]
        all_expected.extend(run["expected"])

    rows = read_orders(engine, ids["site"], book)
    all_expected.sort(key=lambda item: (item["start"], item["asset"], item["operation"]))
    assert_matches_oracle(rows, all_expected)
    assert len(rows) == manifest["count"]
    assert sum(row["person_hours"] for row in rows) == sum(Decimal(run["person_hours"]) for run in manifest["runs"])
    assert chief.get(source_path + "/xlsx").content == fixture.xlsx
    assert_calendar(chief, manifest["year"], all_expected)
    with engine.connect() as connection:
        assert connection.scalar(text("""
            SELECT count(*) FROM audit_events
            WHERE site_id=:site AND entity_id=:book AND action='apply_preparation'
        """), {"site": ids["site"], "book": book}) == len(manifest["runs"])
    if profile.startswith("six"):
        for month in sorted({date.fromisoformat(work["day"]).month for work in all_expected}):
            workload = chief.get(PREFIX + "/planning/workload", params={"year": manifest["year"], "month": month})
            assert workload.status_code == 200, workload.text
            expected_by_day = Counter(work["day"] for work in all_expected if date.fromisoformat(work["day"]).month == month)
            actual = {}
            for day in workload.json()["days"]:
                occurrences = [item for item in day["occurrences"] if item["equipment_name"] == "QA-EQUIPMENT"]
                if occurrences:
                    actual[day["date"]] = len(occurrences)
                    assert sum(Decimal(str(item["person_hours"])) for item in occurrences) == Decimal("3.00")
            assert actual == expected_by_day


def test_same_workbook_dedup_is_site_scoped(workbook_site):
    engine, app, admin, _, ids = workbook_site
    blob = generate("six-january").xlsx
    chief = admin.chief
    version = open_schedule(chief, blob)
    book = version.split("/")[-3]
    repeat = chief.post(BASE, data={"document_type": "maintenance_schedule"}, files={
        "file": ("Другой заголовок того же файла.xlsx", blob, MIME),
    })
    assert repeat.status_code == 200 and repeat.json()["book_id"] == book
    with closing(login(app, "chief_engineer")) as other:
        assert other.get(version + "/preparation").status_code == 404
        other_version = open_schedule(other, blob)
        other_book = other_version.split("/")[-3]
        try:
            assert other_book != book
            assert chief.get(other_version + "/preparation").status_code == 404
            assert other.get(other_version + "/xlsx").content == blob
        finally:
            with engine.begin() as connection:
                connection.execute(text("DELETE FROM source_workbooks WHERE book_id=:book"), {"book": other_book})
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM source_workbooks WHERE site_id=:site"), ids) == 1


def test_completed_shift_is_retained_when_other_shifts_are_retimed(workbook_site):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    fixture = generate("six-january")
    add_bindings(admin, ids, fixture.manifest)
    source = open_schedule(chief, fixture.xlsx)
    path = source + "/preparation"
    book = source.split("/")[-3]
    options = fixture.manifest["runs"][0]["options"]
    preview = full_preview(chief, path, options)
    assert preview["added"] == 62
    published = save(chief, path, options, 0, preview["confirmation_token"])
    assert published.status_code == 200, published.text[:1800]
    before = read_orders(engine, ids["site"], book)
    retained = before[0]["work_order_id"]
    # Set up completed history on the isolated test site without modifying its source snapshot.
    with engine.begin() as connection:
        connection.execute(text("""
            UPDATE work_orders SET status='completed', completed_at=planned_end_at
            WHERE site_id=:site AND work_order_id=:order
        """), {"site": ids["site"], "order": retained})
    change = chief.post(source + "/cells", json={
        "sheet": options["sheet"], "request_id": str(uuid4()),
        "edits": [{"row": options["bindings"][0]["row"], "values": {"B": "Уточнённое описание"}}],
    })
    assert change.status_code == 200 and change.json()["workbook"]["version"] == 2
    new_path = path.replace("/versions/1/", "/versions/2/")
    adjusted = options | {"day_times": ["09:00"]}
    review = full_preview(chief, new_path, adjusted)
    assert review["added"] == 0 and review["changed"] == 30, review["issues"]
    assert "завершён" in " ".join(item["message"] for item in review["issues"]).casefold()
    result = save(chief, new_path, adjusted, 0, review["confirmation_token"])
    assert result.status_code == 200 and result.json()["applied"]
    after = read_orders(engine, ids["site"], book)
    assert {item["work_order_id"] for item in before} == {item["work_order_id"] for item in after}
    completed, = (item for item in after if item["work_order_id"] == retained)
    assert completed["status"] == "completed"
    assert completed["start"] == before[0]["start"] and completed["revision"] == before[0]["revision"]
    assert chief.get(source + "/xlsx").content == fixture.xlsx


def test_cached_formula_and_commercial_norm_require_separate_confirmation(workbook_site):
    _, _, admin, _, ids = workbook_site
    chief = admin.chief
    fixture = generate("four-months")
    add_bindings(admin, ids, fixture.manifest)
    source = open_schedule(chief, fixture.xlsx)
    run = fixture.manifest["runs"][0]
    options = run["options"]
    assert load_workbook(BytesIO(fixture.xlsx), data_only=False).active["I3"].value == "=2+1"
    assert load_workbook(BytesIO(fixture.xlsx), data_only=True).active["I3"].value == 3
    unconfirmed = full_preview(chief, source + "/preparation", options | {"quantity_rules": []})
    assert unconfirmed["pending"] == 0 and unconfirmed["confirmation_token"] is None
    without_cache = [rule | {"use_cached_formula": False} for rule in options["quantity_rules"]]
    review = full_preview(chief, source + "/preparation", options | {"quantity_rules": without_cache})
    assert review["pending"] == run["count"] - 3
    assert {f'{item["column"]}{item["row"]}' for item in review["issues"]} == {"I3"}
    assert chief.get(source + "/xlsx").content == fixture.xlsx


def test_separate_monthly_book_does_not_duplicate_the_daily_book(workbook_site):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    fixture = generate("five-hybrid")
    add_bindings(admin, ids, fixture.manifest)
    daily, monthly = fixture.manifest["runs"]
    original = open_schedule(chief, fixture.xlsx)
    first = original + "/preparation"
    preview = full_preview(chief, first, daily["options"])
    reply = save(chief, first, daily["options"], 0, preview["confirmation_token"])
    assert reply.status_code == 200 and reply.json()["preview"]["added"] == daily["count"]

    # A separately supplied monthly file has no byte identity with the daily-plus-monthly
    # book, but has the same January equipment/operation coverage.
    monthly_file = load_workbook(BytesIO(fixture.xlsx))
    del monthly_file[daily["options"]["sheet"]]
    archive = BytesIO()
    monthly_file.save(archive)
    standalone = open_schedule(chief, archive.getvalue())
    second = standalone + "/preparation"
    preview = full_preview(chief, second, monthly["options"])
    assert preview["pending"] == monthly["count"]
    assert any("другого вида графика" in item["message"] and item["column"] == "H"
               for item in preview["issues"]), preview["issues"]
    reply = save(chief, second, monthly["options"], 0, preview["confirmation_token"])
    assert reply.status_code == 200 and reply.json()["preview"]["added"] == monthly["count"]
    assert_matches_oracle(read_orders(engine, ids["site"], original.split("/")[-3]), daily["expected"])
    assert_matches_oracle(read_orders(engine, ids["site"], standalone.split("/")[-3]), monthly["expected"])


def test_monthly_and_annual_books_are_not_added_for_the_same_coverage(workbook_site):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    annual, monthly = (generate(profile) for profile in ("four-annual", "four-months"))
    add_bindings(admin, ids, annual.manifest)
    annual_run, = annual.manifest["runs"]
    monthly_run, = monthly.manifest["runs"]
    annual_source = open_schedule(chief, annual.xlsx)
    annual_path = annual_source + "/preparation"
    annual_preview = full_preview(chief, annual_path, annual_run["options"])
    first = save(chief, annual_path, annual_run["options"], 0, annual_preview["confirmation_token"])
    assert first.status_code == 200 and first.json()["preview"]["added"] == annual_run["count"]
    annual_dates = {(work["start"], work["operation"]) for work in annual_run["expected"]}
    assert any((work["start"], work["operation"]) not in annual_dates for work in monthly_run["expected"])

    monthly_source = open_schedule(chief, monthly.xlsx)
    adjusted = full_preview(chief, monthly_source + "/preparation", monthly_run["options"])
    assert adjusted["pending"] == 0 and adjusted["confirmation_token"] is None, adjusted["issues"]
    assert any("другого вида графика" in item["message"] for item in adjusted["issues"])
    assert not read_orders(engine, ids["site"], monthly_source.split("/")[-3])
    assert_matches_oracle(read_orders(engine, ids["site"], annual_source.split("/")[-3]), annual_run["expected"])


def test_four_annual_blocks_only_overlapping_operation_in_five_monthly_sheet(workbook_site):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    annual, hybrid = (generate(profile) for profile in ("four-annual", "five-hybrid"))
    add_bindings(admin, ids, annual.manifest)
    independent = "QA-FIVE-B"
    add_bindings(admin, ids, hybrid.manifest | {"operations": {independent: hybrid.manifest["operations"][independent]}})
    annual_run, = annual.manifest["runs"]
    annual_source = open_schedule(chief, annual.xlsx)
    annual_path = annual_source + "/preparation"
    plan = full_preview(chief, annual_path, annual_run["options"])
    assert save(chief, annual_path, annual_run["options"], 0, plan["confirmation_token"]).json()["applied"]

    _, monthly = hybrid.manifest["runs"]
    overlapping, distinct = monthly["options"]["bindings"]
    source = open_schedule(chief, hybrid.xlsx)
    path = source + "/preparation"
    options = monthly["options"] | {"bindings": [
        overlapping | {"asset_code": "QA-POWER", "operation_code": "QA-FOUR-A"}, distinct,
    ]}
    expected = [work for work in monthly["expected"] if work["operation"] == independent]
    preview = full_preview(chief, path, options)
    assert preview["added"] == len(expected)
    assert {(item["row"], item["column"]) for item in preview["issues"]} == {(3, "H"), (3, "I")}
    assert save(chief, path, options, 0, preview["confirmation_token"]).json()["applied"]
    assert_matches_oracle(read_orders(engine, ids["site"], annual_source.split("/")[-3]), annual_run["expected"])
    assert_matches_oracle(read_orders(engine, ids["site"], source.split("/")[-3]), expected)


def test_quantities_share_available_dates_and_add_without_replacing_published_work(workbook_site):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    operations = {code: dict(asset_code="QA-SHARED", operation_code=code, title=title, kind="ТО2",
                             hours="1.50", duration_minutes=90)
                  for code, title in (("QA-A", "Проверка"), ("QA-B", "Измерение"))}
    add_bindings(admin, ids, dict(year=2027, operations=operations))
    sheet = "Заявка"
    source = open_schedule(chief, write_workbook({sheet: [
        ["№", "Наименование операции", "Вид ТО", "Периодичность", "Время на опер. ч",
         "Деталь", "Наработка часов", "Январь", "Февраль"],
        ["1", "Проверка", "ТО2", "2/мес", 1.5, "D1", None, 2, 0],
        ["2", "Измерение", "ТО2", "1/мес", 1.5, "D2", None, 1, 0],
    ]}))
    book = source.split("/")[-3]
    options = dict(sheet=sheet, year=2027, confirmed_marks=True, deadline_same_day=True, regular_times=["08:00"],
                   quantity_rules=[dict(header_row=1, scope="month", weekdays=[1])],
                   bindings=[dict(row=row, asset_code="QA-SHARED", operation_code=code)
                             for row, code in enumerate(operations, 2)])

    def publish(path, count):
        preview = full_preview(chief, path, options)
        assert preview["added"] == count and not preview["issues"], preview["issues"]
        result = save(chief, path, options, 0, preview["confirmation_token"])
        assert result.status_code == 200 and result.json()["applied"], result.text[:1800]

    publish(source + "/preparation", 3)
    original = read_orders(engine, ids["site"], book)
    assert [(item["day"], item["operation"]) for item in original] == [
        ("2027-01-04", "QA-A"), ("2027-01-11", "QA-B"), ("2027-01-18", "QA-A"),
    ]
    edited = chief.post(source + "/cells", json=dict(sheet=sheet, request_id=str(uuid4()),
                                                    edits=[dict(row=2, values={"H": "3"})]))
    assert edited.status_code == 200, edited.text
    version_two = source.replace("/versions/1", "/versions/2")
    publish(version_two + "/preparation", 1)
    added = read_orders(engine, ids["site"], book)
    assert added[:3] == original
    assert (added[3]["day"], added[3]["operation"]) == ("2027-01-25", "QA-A")
    edited = chief.post(version_two + "/cells", json=dict(sheet=sheet, request_id=str(uuid4()),
                                                         edits=[dict(row=2, values={"H": "0"})]))
    assert edited.status_code == 200, edited.text
    review = full_preview(chief, source.replace("/versions/1", "/versions/3/preparation"), options)
    assert review["pending"] == 0 and any(item["column"] == "H" for item in review["issues"])
    assert read_orders(engine, ids["site"], book) == added


def test_erased_january_mark_is_reported_even_if_later_months_use_the_same_column(workbook_site):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    fixture = generate("six-2027")
    add_bindings(admin, ids, fixture.manifest)
    source = open_schedule(chief, fixture.xlsx)
    book = source.split("/")[-3]
    options = fixture.manifest["runs"][0]["options"]
    preview = full_preview(chief, source + "/preparation", options)
    response = save(chief, source + "/preparation", options, 0, preview["confirmation_token"])
    assert response.status_code == 200 and response.json()["preview"]["added"] == 730
    before = read_orders(engine, ids["site"], book)
    row = options["bindings"][0]["row"]
    edited = chief.post(source + "/cells", json=dict(sheet=options["sheet"], request_id=str(uuid4()),
                                                    edits=[dict(row=row, values={"H": ""})]))
    assert edited.status_code == 200, edited.text
    review = full_preview(chief, source.replace("/versions/1", "/versions/2/preparation"), options)
    assert review["pending"] == 0
    assert any(item["row"] == row and item["column"] == "H" and "исчезла" in item["message"]
               for item in review["issues"])
    assert read_orders(engine, ids["site"], book) == before

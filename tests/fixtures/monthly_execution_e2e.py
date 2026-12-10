"""Current-month prerequisites and read-only chain oracle for disposable browser PG."""
from base64 import b64encode, b64decode
from calendar import monthrange
from datetime import date, datetime, timedelta
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import sys
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.engine import make_url
from PIL import Image, ImageOps

from app.catalog_excel import write_workbook
from app.db.session import make_engine
from tests.backend.test_draft_plans import worker
from tests.backend.test_management import config
from tests.backend.test_runtime_integration import PREFIX
from tests.fixtures.browser_site import browser_site


def demo_photos():
    before = (Path(__file__).resolve().parents[2] / "data/demo/demo-photo.png").read_bytes()
    after = BytesIO()
    with Image.open(BytesIO(before)) as image:
        ImageOps.mirror(image).save(after, format="PNG")
    assert before != after.getvalue()
    return {"before": before, "after": after.getvalue()}


def prepare_monthly_execution(engine, base_url, password):
    parsed = make_url(str(engine.url))
    if parsed.host != "127.0.0.1" or parsed.database != "fixrate_test_browser":
        raise ValueError("Only the disposable browser database is allowed")
    with browser_site(engine, base_url, password, label="TEST ONLY current monthly execution") as (managed, chief_email):
        _, _, admin, _, ids = managed
        auth = admin.chief.get("/api/v1/auth/session")
        auth.raise_for_status()
        zone_name = auth.json()["profile"]["timezone"]
        zone = ZoneInfo(zone_name)
        now = datetime.now(zone)
        today = now.date()
        first = today.replace(day=1)
        last = today.replace(day=monthrange(today.year, today.month)[1])
        # Do not silently move execution outside the requested month at its edge.
        if datetime.combine(last + timedelta(days=1), datetime.min.time(), zone) - now < timedelta(minutes=12):
            raise RuntimeError("Not enough current-month time for a real approved execution; retry in the next month")
        shift_start = (now - timedelta(hours=4)).replace(minute=0, second=0, microsecond=0)
        shift_end = shift_start + timedelta(days=1)
        person = worker(managed, "TEST ONLY monthly executor",
                        starts_at=shift_start.isoformat(), ends_at=shift_end.isoformat())
        with engine.begin() as conn:
            conn.execute(text("""INSERT INTO employee_shift_rules
                (shift_rule_id,site_id,user_id,label,calendar_pattern,valid_from,starts_local,ends_local)
                VALUES (:rule,:site,:person,'TEST ONLY current native 24h shift',CAST(:pattern AS jsonb),:day,:clock,:clock)"""),
                dict(rule=uuid4(), site=ids["site"], person=person, day=shift_start.date(), clock=shift_start.time(),
                     pattern=json.dumps(dict(frequency="dates", anchor_date=shift_start.date().isoformat(),
                                             dates=[shift_start.date().isoformat()]))))
        created_asset = admin.post(PREFIX + "/equipment", json=dict(system_id=str(ids["system"]),
            equipment_type_id=str(ids["type"]), asset_code="WEB-" + ids["marker"],
            name="TEST ONLY monthly asset", commissioned_on=first.isoformat()))
        created_asset.raise_for_status()
        asset = created_asset.json()
        configured = admin.chief.post(f"{PREFIX}/equipment/{asset['equipment_id']}/service-configurations",
            json=config(last, code="TEST-CURRENT-MONTH", title="TEST ONLY current monthly check",
                valid_from=first.isoformat(), allowed_lead_days=last.day-1, crew_size=1,
                norm_value="0.050", duration_minutes=3,
                checklist=[dict(text="TEST ONLY inspected training asset", answer_kind="boolean", required=True,
                                photo_required=True, photo_policy=dict(before=1, after=1))]))
        configured.raise_for_status()
        binding = configured.json()
        document_bytes = b"# TEST ONLY monthly procedure\n\nTEST ONLY identify the training asset and record both views."
        uploaded = admin.chief.post(PREFIX + "/technical-instructions/upload",
            data=dict(metadata=json.dumps(dict(request_id=str(uuid4()), operation_ids=[binding["operation_id"]],
                equipment_id=asset["equipment_id"], document_type="procedure", effective_from=first.isoformat()))),
            files=dict(file=("monthly-procedure.txt", document_bytes, "text/plain")))
        uploaded.raise_for_status()
        document = uploaded.json()
        approved = admin.chief.post(PREFIX + f"/technical-instructions/{document['document_id']}/approve",
                                    json=dict(expected_revision=1))
        approved.raise_for_status()
        assert approved.json()["status"] == "approved"
        observed = today if today < last else today - timedelta(days=1)
        original = write_workbook({"Источник месяца": [
            ["TEST ONLY — источник наблюдения, не нормативный срок"],
            ["Код", "Наименование операции", "Вид ТО", "Периодичность", "Норма", "Деталь", "Наработка", "Явный месяц"],
            [None] * 7 + [observed.isoformat(), (observed + timedelta(days=1)).isoformat()],
            ["1", "Учебная группа"],
            ["1.1", "Учебная проверка", "ТО2", "1/мес", None, None, None, "ТО2"],
        ]})
        return dict(baseUrl=base_url, chiefEmail=chief_email, executorEmail=f"{person}@example.test",
            siteId=str(ids["site"]), chiefId=str(ids["chief"]), workerId=person, equipmentId=asset["equipment_id"],
            bindingId=binding["binding_id"], operationId=binding["operation_id"], year=today.year, month=today.month,
            startsOn=first.isoformat(), endsOn=last.isoformat(), today=today.isoformat(), timezone=zone_name,
            source=dict(original=b64encode(original).decode("ascii"), name="TEST ONLY current monthly source.xlsx",
                        sheet="Источник месяца", address="H5", observedOn=observed.isoformat()),
            document=dict(document_id=document["document_id"], revision=1, title=document["title"],
                          sha256=sha256(document_bytes).hexdigest()),
            photos={phase:b64encode(content).decode("ascii") for phase,content in demo_photos().items()})


def check_monthly_execution(engine, fixture, phase="accepted"):
    site = UUID(fixture["siteId"])
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        counts = {key: conn.scalar(text(f"SELECT count(*) FROM {table} WHERE site_id=:site"), dict(site=site))
                  for key, table in (("orders", "work_orders"), ("publications", "draft_publications"),
                                     ("reports", "work_reports"), ("photos", "evidence_files"), ("reviews", "acceptance_reviews"))}
        if phase in ("before", "approved-input", "approved"):
            assert all(value == 0 for value in counts.values()), counts
            if phase == "approved":
                assert conn.scalar(text("SELECT count(*) FROM draft_publication_proposals WHERE site_id=:site AND state='approved'"), dict(site=site)) == 1
            return counts
        assert counts["orders"] == counts["publications"] == 1, counts
        task = conn.execute(text("""SELECT t.work_order_id,t.occurrence_id,t.segment_ids,p.draft_id,p.revision,
                p.publication_id,q.input_snapshot,w.status,w.operation_snapshot,w.started_at,w.completed_at,
                s.source_occurrence_id,s.planned_at,w.planned_start_at,w.planned_end_at,s.regulatory_deadline_on
            FROM published_catalog_tasks t JOIN draft_publications p USING(site_id,publication_id)
            JOIN draft_publication_proposals q USING(site_id,proposal_id)
            JOIN work_orders w ON w.site_id=t.site_id AND w.work_order_id=t.work_order_id
            JOIN schedule_entries s ON s.site_id=w.site_id AND s.schedule_entry_id=w.schedule_entry_id
            WHERE t.site_id=:site AND q.state='published'"""), dict(site=site)).mappings().one()
        assert task["revision"] == 3 and task["source_occurrence_id"] == task["occurrence_id"]
        assert task["planned_at"] == task["planned_start_at"]
        assert task["planned_end_at"] - task["planned_start_at"] == timedelta(minutes=3)
        assert task["regulatory_deadline_on"] == date.fromisoformat(fixture["endsOn"])
        versions = conn.execute(text("""SELECT revision,occurrences,source_snapshot FROM planning_draft_versions
            WHERE site_id=:site AND draft_id=:draft ORDER BY revision"""),
            dict(site=site, draft=task["draft_id"])).mappings().all()
        assert [row["revision"] for row in versions] == [1, 2, 3]
        root, = versions[0]["occurrences"]
        assert all(row["occurrences"] == [root] for row in versions)
        assert root["occurrence_id"] == str(task["occurrence_id"])
        assert root["earliest_date"] == fixture["startsOn"] and root["latest_date"] == fixture["endsOn"]
        evidence, = versions[0]["source_snapshot"]["workbook_evidence"]
        assert all(row["source_snapshot"]["workbook_evidence"] == [evidence] for row in versions)
        assert evidence["requirement_id"] == str(task["occurrence_id"])
        assert (evidence["version"], evidence["sheet"], evidence["anchor_address"], evidence["address"]) == (
            1, fixture["source"]["sheet"], "B5", "H5")
        assert evidence["observed_on"] == fixture["source"]["observedOn"]
        content = conn.execute(text("""SELECT b.original_sha256,v.content,v.sha256 FROM source_workbooks b
            JOIN source_workbook_versions v USING(site_id,book_id)
            WHERE b.site_id=:site AND b.book_id=:book AND v.version=1"""),
            dict(site=site, book=UUID(evidence["book_id"]))).mappings().one()
        original = b64decode(fixture["source"]["original"])
        assert bytes(content["content"]) == original
        assert content["original_sha256"] == content["sha256"] == evidence["source_sha256"] == sha256(original).hexdigest()
        pin, = task["operation_snapshot"]["instruction_revisions"]
        assert pin["document_id"] == fixture["document"]["document_id"] and pin["revision"] == 1
        assert conn.scalar(text("""SELECT count(*) FROM technical_instruction_revisions r
            JOIN technical_instruction_operations o USING(site_id,document_id,revision)
            WHERE r.site_id=:site AND r.document_id=:document AND r.revision=1 AND r.status='approved'
            AND o.operation_id=:operation AND r.original_sha256=:sha"""), dict(site=site, document=UUID(pin["document_id"]),
                operation=UUID(fixture["operationId"]), sha=fixture["document"]["sha256"])) == 1
        assignments = conn.scalars(text("SELECT user_id FROM work_assignments WHERE site_id=:site AND work_order_id=:task"),
                                  dict(site=site, task=task["work_order_id"])).all()
        assert list(map(str, assignments)) == [fixture["workerId"]]
        facts = dict(counts, task=str(task["work_order_id"]), root=str(task["occurrence_id"]),
                     draft=str(task["draft_id"]), revision=task["revision"], status=task["status"],
                     publication=str(task["publication_id"]))
        if phase == "published":
            assert counts["reports"] == counts["photos"] == counts["reviews"] == 0
            assert task["status"] == "assigned"
            return facts
        report = conn.execute(text("""SELECT work_report_id,submitted_by,status,submitted_at,execution_context,checklist_snapshot
            FROM work_reports WHERE site_id=:site AND work_order_id=:task"""),
            dict(site=site, task=task["work_order_id"])).mappings().one()
        assert str(report["submitted_by"]) == fixture["workerId"] and report["submitted_at"] is not None
        item, = report["checklist_snapshot"]
        assert item["text"] == "TEST ONLY inspected training asset"
        photos = conn.execute(text("""SELECT work_report_id,uploaded_by,stage,sha256,file_size,checklist_item_id,equipment_id
            FROM evidence_files
            WHERE site_id=:site AND work_order_id=:task ORDER BY stage"""),
            dict(site=site, task=task["work_order_id"])).mappings().all()
        assert len(photos) == 2 and {row["stage"] for row in photos} == {"before", "after"}
        expected_photos = {phase:b64decode(content) for phase,content in fixture["photos"].items()}
        for row in photos:
            expected = expected_photos[row["stage"]]
            assert row["work_report_id"] == report["work_report_id"] and str(row["uploaded_by"]) == fixture["workerId"]
            assert str(row["checklist_item_id"]) == item["id"] and str(row["equipment_id"]) == fixture["equipmentId"]
            assert row["sha256"] == sha256(expected).hexdigest() and row["file_size"] == len(expected)
        assert all(report["execution_context"].get(key) for key in ("started_at", "performed_at", "person_hours"))
        if phase == "submitted":
            assert counts["reports"] == 1 and counts["photos"] == 2 and counts["reviews"] == 0
            return facts
        review = conn.execute(text("""SELECT work_report_id,reviewer_user_id,decision FROM acceptance_reviews
            WHERE site_id=:site AND work_order_id=:task"""),
            dict(site=site, task=task["work_order_id"])).mappings().one()
        assert counts == dict(orders=1, publications=1, reports=1, photos=2, reviews=1)
        assert review["work_report_id"] == report["work_report_id"] and review["decision"] == "accepted"
        assert str(review["reviewer_user_id"]) == fixture["chiefId"] != fixture["workerId"]
        assert task["status"] == "completed" and report["status"] == "reviewed"
        return dict(facts, decision=review["decision"])


if __name__ == "__main__":
    url = os.environ["FIXRATE_MONTHLY_EXECUTION_TEST_DB"]
    parsed = make_url(url)
    if parsed.host != "127.0.0.1" or parsed.database != "fixrate_test_browser" or parsed.port is None:
        raise ValueError("Only the disposable browser database is allowed")
    engine = make_engine(url)
    try:
        print(json.dumps(check_monthly_execution(engine, json.loads(os.environ["FIXRATE_MONTHLY_EXECUTION_FIXTURE"]),
                                                sys.argv[1]), default=str))
    finally:
        engine.dispose()

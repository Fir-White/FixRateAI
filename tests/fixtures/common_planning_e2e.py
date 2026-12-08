"""Synthetic prerequisites and PostgreSQL oracles for the planning browser tests."""
from base64 import b64decode, b64encode
from datetime import date, datetime
from hashlib import sha256
from io import BytesIO
import json
import os
from xml.etree import ElementTree
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.engine import make_url

from app.catalog_excel import write_workbook
from app.db.session import make_engine
from tests.backend.test_draft_plans import prepare, worker
from tests.backend.test_management import config, equipment
from tests.backend.test_runtime_integration import PREFIX
from tests.fixtures.browser_site import browser_site


def prepare_common_planning(engine, base_url: str, password: str, *, published: bool = False):
    year = datetime.now(ZoneInfo("Asia/Yekaterinburg")).year + 1
    rule_day = date(year, 2, 15)
    with browser_site(engine, base_url, password, label="QA common planning") as (managed, chief_email):
        admin = managed[2]
        catalog = None if published else prepare(managed, calendar_year=year)[2]
        ids = managed[4]
        asset = equipment(admin, dict(ids, marker=ids["marker"] + "-rules"))
        rule = config(rule_day, code="TEST-REG-01", title="TEST approved pump inspection",
                      valid_from=date(year, 2, 10).isoformat(), allowed_lead_days=5,
                      methodology_ref="TEST-REG-PUMP")
        response = admin.chief.post(f"{PREFIX}/equipment/{asset['equipment_id']}/service-configurations", json=rule)
        response.raise_for_status()
        worker_ids = [
            worker(managed, f"TEST ONLY common planning worker {number}",
                   starts_at=f"{year}-01-01T00:00:00+05:00", ends_at=f"{year}-01-11T00:00:00+05:00")
            for number in (1, 2)
        ]
        with engine.begin() as conn:
            source_ref = conn.execute(text("""
                SELECT r.source_ref
                FROM rule_equipment b JOIN maintenance_rules r USING (site_id,maintenance_rule_id)
                WHERE b.site_id=:site AND b.binding_id=:binding
            """), dict(site=ids["site"], binding=response.json()["binding_id"])).scalar_one()
            conn.execute(text("""
                INSERT INTO availability_slots(site_id,user_id,starts_at,ends_at,status)
                VALUES (:site,:worker,:start,:end,'available')
            """), [dict(site=ids["site"], worker=identity,
                        start=f"{rule_day}T08:00:00+05:00", end=f"{rule_day}T17:00:00+05:00")
                   for identity in worker_ids])

    return dict(baseUrl=base_url, chiefEmail=chief_email, siteId=str(ids["site"]), catalog=catalog, filename="anonymous.xlsx",
                year=year, ruleDay=rule_day.isoformat(), sourceRef=source_ref, bindingId=response.json()["binding_id"],
                chiefId=str(ids["chief"]), workerIds=sorted(map(str,worker_ids)),
                publishSources=_publish_sources(year) if published else [])


def _publish_sources(year):
    sources = []
    for day, mark, version in ((9, "?", 2), (11, "ТО2", 1)):
        observed_on = date(year, 2, day).isoformat()
        original = write_workbook({"Февраль": [
            [f"Учебный источник {observed_on}"],
            ["№", "Наименование операции", "Вид ТО", "Периодичность", "Норма чел.-ч", "Деталь", "Наработка часов", "Февраль"],
            ["", "", "", "", "", "", "", observed_on, date(year, 2, day+1).isoformat()],
            ["1", "Водоснабжение"],
            ["1.1", "Проверка насоса", "ТО2", "1/мес", None, None, None, mark],
        ]})
        sources.append(dict(name=f"Учебный февраль {day:02d}.xlsx", original=b64encode(original).decode("ascii"),
                            version=version, address="H5", observedOn=observed_on))
    return sources


def _assert_only_mark_changed(original, edited, address):
    part = "xl/worksheets/sheet1.xml"
    with ZipFile(BytesIO(original)) as base, ZipFile(BytesIO(edited)) as updated:
        assert sorted(base.namelist()) == sorted(updated.namelist())
        assert all(base.read(name) == updated.read(name) for name in base.namelist() if name != part)
        old, new = (ElementTree.fromstring(workbook.read(part)) for workbook in (base, updated))
        for sheet, expected in ((old, "?"), (new, "ТО2")):
            row=sheet.find(".//{*}row[@r='5']")
            assert row is not None
            cell=row.find(f"./{{*}}c[@r='{address}']")
            assert cell is not None and cell.get("t")=="inlineStr"
            mark=cell.find("./{*}is/{*}t")
            assert mark is not None and mark.text == expected
            row.remove(cell)
    assert ElementTree.tostring(old) == ElementTree.tostring(new)


def _read_publish_sources(conn, site, sources, binding):
    stored = conn.execute(text("""
        SELECT b.book_id, b.filename, b.original_sha256, v.version, v.sha256, v.content
        FROM source_workbooks b JOIN source_workbook_versions v USING(site_id,book_id)
        WHERE b.site_id=:site ORDER BY b.filename,v.version
    """), dict(site=site)).mappings().all()
    links = conn.execute(text("""
        SELECT book_id,version,sheet,source_row,header_row,address,revision,source_sha256,binding_id
        FROM source_workbook_row_links WHERE site_id=:site
    """), dict(site=site)).mappings().all()
    drafts = conn.execute(text("""
        SELECT revision,occurrences,segments,source_snapshot->'workbook_evidence' AS evidence
        FROM planning_draft_versions WHERE site_id=:site ORDER BY revision
    """), dict(site=site)).mappings().all()
    assert len(stored)==3 and len(links)==2 and len(drafts)==2
    expected_marks=set()
    for source in sources:
        versions=[row for row in stored if row["filename"]==source["name"]]
        assert [row["version"] for row in versions]==list(range(1,source["version"]+1))
        original=b64decode(source["original"])
        original_sha=sha256(original).hexdigest()
        assert bytes(versions[0]["content"])==original
        assert versions[0]["sha256"]==versions[0]["original_sha256"]==original_sha
        latest=versions[-1]
        content=bytes(latest["content"])
        assert latest["sha256"]==sha256(content).hexdigest()
        if source["version"]==2:
            assert latest["sha256"]!=original_sha
            _assert_only_mark_changed(original, content, source["address"])
        link,=[row for row in links if row["book_id"]==latest["book_id"]]
        assert (link["version"],link["sheet"],link["source_row"],link["header_row"],link["address"],link["revision"],
                link["source_sha256"],str(link["binding_id"]))==(
                    latest["version"],"Февраль",5,2,"B5",1,latest["sha256"],binding)
        expected_marks.add((str(latest["book_id"]),latest["version"],latest["sha256"],source["address"],source["observedOn"]))
    first,applied=drafts
    assert first["revision"]==1 and applied["revision"]==2
    assert first["evidence"]==applied["evidence"] and len(first["evidence"])==2
    anchor,=first["occurrences"]
    identity=anchor["occurrence_id"]
    assert applied["occurrences"]==first["occurrences"]
    for mark in first["evidence"]:
        assert (mark["sheet"],mark["anchor_address"],mark["link_revision"],mark["raw"],mark["requirement_id"])==(
            "Февраль","B5",1,"ТО2",identity)
    assert {(m["book_id"],m["version"],m["source_sha256"],m["address"],m["observed_on"])
            for m in first["evidence"]}==expected_marks
    before,=first["segments"]
    after,=applied["segments"]
    assert before["occurrence_id"]==after["occurrence_id"]==identity and before.get("start_at") is None
    assert after["start_at"] and len(after["worker_ids"])==2
    return identity


def read_common_planning_outcome(engine, fixture, *, published: bool = False):
    site_id = fixture["siteId"]
    with engine.connect() as conn:
        outcome = dict(conn.execute(text("""
            SELECT
              (SELECT count(DISTINCT draft_id) FROM planning_draft_versions WHERE site_id=:site) AS drafts,
              (SELECT count(*) FROM planning_draft_versions WHERE site_id=:site) AS versions,
              (SELECT count(*) FROM schedule_plans WHERE site_id=:site) AS schedules,
              (SELECT count(*) FROM schedule_entries WHERE site_id=:site) AS calendar_entries,
              (SELECT count(*) FROM work_orders WHERE site_id=:site) AS work_orders,
              (SELECT count(*) FROM work_assignments WHERE site_id=:site) AS assignments,
              (SELECT count(*) FROM draft_publication_proposals WHERE site_id=:site) AS publication_proposals,
              (SELECT count(*) FROM draft_publications WHERE site_id=:site) AS publication_receipts,
              (SELECT count(*) FROM published_catalog_obligations WHERE site_id=:site) AS published_obligations,
              (SELECT count(*) FROM published_catalog_tasks WHERE site_id=:site) AS published_tasks,
              (SELECT count(*) FROM audit_events WHERE site_id=:site AND entity_type='draft_publications' AND action='publish') AS publication_events
        """), dict(site=site_id)).mappings().one())
        if published:
            root = _read_publish_sources(conn, site_id, fixture["publishSources"], fixture["bindingId"])
            outcome.update(verified_originals=2, verified_workbook_versions=3, verified_row_links=2)
            exact = conn.scalar(text("""
                SELECT count(*) FROM draft_publications p
                JOIN draft_publication_proposals q USING(site_id,proposal_id)
                JOIN planning_draft_versions d ON d.site_id=p.site_id AND d.draft_id=p.draft_id AND d.revision=p.revision
                JOIN published_catalog_tasks t ON t.site_id=p.site_id AND t.publication_id=p.publication_id
                JOIN work_orders w ON w.site_id=t.site_id AND w.work_order_id=t.work_order_id
                JOIN schedule_entries s ON s.site_id=w.site_id AND s.schedule_entry_id=w.schedule_entry_id
                WHERE p.site_id=:site AND q.state='published' AND q.publication_id=p.publication_id
                   AND p.revision=2 AND t.occurrence_id=s.source_occurrence_id AND s.source_occurrence_id=:root
                   AND EXISTS (SELECT 1 FROM published_catalog_obligations o
                               WHERE o.site_id=p.site_id AND o.publication_id=p.publication_id AND o.occurrence_id=:root)
                   AND EXISTS (SELECT 1 FROM draft_optimization_runs r WHERE r.site_id=p.site_id AND r.draft_id=p.draft_id
                               AND r.base_revision=1 AND r.applied_revision=2 AND r.applied_kind='optimized')
                   AND (SELECT count(*) FROM work_assignments a WHERE a.site_id=w.site_id
                        AND a.work_order_id=w.work_order_id)=2
                   AND s.source_date=:day AND s.regulatory_deadline_on=:day AND s.planned_date=:day
                   AND s.planned_at=w.planned_start_at
                   AND EXISTS (SELECT 1 FROM jsonb_array_elements(d.segments) item
                               WHERE item->>'occurrence_id'=t.occurrence_id::text
                                 AND (item->>'start_at')::timestamptz=w.planned_start_at
                                 AND (item->>'end_at')::timestamptz=w.planned_end_at)
                  AND w.regulatory_deadline_at=s.regulatory_deadline_at AND w.status='assigned'
                  AND jsonb_array_length(d.source_snapshot->'workbook_evidence')=2
                  AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(d.source_snapshot->'workbook_evidence') e
                                  WHERE e->>'requirement_id' IS DISTINCT FROM t.occurrence_id::text)
            """), dict(site=site_id,root=root,day=date.fromisoformat(fixture["ruleDay"])))
            outcome["matched_publication"] = exact
    expected = dict.fromkeys(outcome, 0)
    expected.update(drafts=outcome["drafts"], versions=outcome["versions"])
    if published:
        expected = dict.fromkeys(outcome, 1)
        expected.update(versions=2, assignments=2, verified_originals=2, verified_workbook_versions=3, verified_row_links=2)
    if outcome != expected:
        raise RuntimeError(f"Unexpected common planning outcome: {outcome}; expected {expected}")
    return outcome


def _publication_checkpoint():
    """Read-only checkpoint while Playwright still owns the disposable database."""
    url = make_url(os.environ["FIXRATE_COMMON_PLANNING_TEST_DB"])
    if url.host != "127.0.0.1" or url.database != "fixrate_test_browser":
        raise RuntimeError("Publication checkpoint requires the isolated browser database")
    site = json.loads(os.environ["FIXRATE_COMMON_PLANNING_FIXTURE"])["siteId"]
    engine = make_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
            snapshot = dict(conn.execute(text("""
                SELECT
                  (SELECT count(*) FROM schedule_plans WHERE site_id=:site) AS schedules,
                  (SELECT count(*) FROM schedule_entries WHERE site_id=:site) AS entries,
                  (SELECT count(*) FROM work_orders WHERE site_id=:site) AS orders,
                  ARRAY(SELECT user_id FROM work_assignments WHERE site_id=:site ORDER BY user_id) AS workers,
                  ARRAY(SELECT occurrence_id FROM published_catalog_obligations WHERE site_id=:site ORDER BY occurrence_id) AS obligations,
                  (SELECT coalesce(jsonb_agg(jsonb_build_object('proposal_id',proposal_id,'publication_id',publication_id,
                             'key',idempotency_key,'actor',published_by) ORDER BY publication_id),'[]')
                   FROM draft_publications WHERE site_id=:site) AS receipts,
                  (SELECT coalesce(jsonb_agg(jsonb_build_object('entity_id',entity_id,'actor',actor_user_id)
                             ORDER BY audit_event_id),'[]') FROM audit_events
                   WHERE site_id=:site AND entity_type='draft_publications' AND action='publish') AS events
            """), dict(site=site)).mappings().one())
        print(json.dumps(snapshot, default=str))
    finally:
        engine.dispose()


if __name__ == "__main__":
    _publication_checkpoint()

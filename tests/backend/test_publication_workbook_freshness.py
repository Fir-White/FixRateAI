"""A saved Excel observation must still be valid before a new release."""
from datetime import date
from hashlib import sha256
import json
from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.backend.test_draft_plans import BASE, pure_case, worker
from tests.backend.test_management import config, equipment, managed
from tests.backend.test_portfolio_plans import request_for, save_portfolio
from tests.backend.test_publication import PATH, approve, publishing
from tests.backend.test_requirements import PATH as REQUIREMENTS
from tests.backend.test_runtime_integration import PREFIX, runtime
from tests.backend.test_workbook_preparation import open_schedule
from tests.backend.test_workbooks import workbook_site
from tests.fixtures.mixed_year_e2e import snapshot
from tests.fixtures.mixed_year_sources import monthly_source


def evidence_draft(workbook_site):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    day = date(2027, 2, 10)
    asset = equipment(admin, ids)["equipment_id"]
    configured = chief.post(f"{PREFIX}/equipment/{asset}/service-configurations", json=config(
        day, crew_size=1, norm_value="1.000", duration_minutes=60))
    assert configured.status_code == 201, configured.text
    binding = configured.json()["binding_id"]
    with engine.connect() as conn:
        target = dict(conn.execute(text("""SELECT b.binding_id::text,b.revision AS binding_revision,
            b.equipment_id::text,b.maintenance_rule_id::text,r.operation_template_id::text,
            r.regulation_edition_id::text FROM rule_equipment b JOIN maintenance_rules r
            USING(site_id,maintenance_rule_id) WHERE b.site_id=:site AND b.binding_id=:binding"""),
            dict(site=ids["site"], binding=binding)).mappings().one())
    period = dict(starts_on=str(day), ends_on=str(day), binding_ids=[binding])
    requirement, = chief.post(REQUIREMENTS, json=period).raise_for_status().json()["items"]
    blob, sheet, _ = monthly_source(day.year, day.month)
    version = open_schedule(chief, blob)
    link = dict(expected_revision=0, source_sha256=sha256(blob).hexdigest(),
        sheet=sheet, checked_on=str(day), reason="TEST ONLY explicit source linkage",
        request_id=str(uuid4()), manual=dict(axis="days", header_row=1, title_column="B",
            columns={"norm": "E"}, period_row=2, calendar_start_column="F", calendar_end_column="G"),
        rows=[dict(row=3, header_row=1, address="B3", target=target)])
    saved = chief.post(version + "/preparation/row-links", json=link)
    assert saved.status_code == 200, saved.text
    claim = dict(book_id=version.split("/")[-3], version=1, source_sha256=sha256(blob).hexdigest(),
        sheet=sheet, address="F3", link_revision=1, requirement_id=requirement["requirement_id"],
        reason="TEST ONLY exact informational observation")
    record, _, preview = save_portfolio(chief,
        request_for(period, pure_case()[3].model_dump(mode="json")) | dict(workbook_evidence=[claim]))
    person = worker(workbook_site, "TEST ONLY evidence publication technician",
        starts_at=f"{day}T08:00:00+05:00", ends_at=f"{day}T12:00:00+05:00")
    root, = preview["items"]
    segment, = chief.get(f"{BASE}/{record['draft_id']}/occurrences/{root['occurrence_id']}/segments").json()["items"]
    placed = chief.post(f"{BASE}/{record['draft_id']}/placements", json=dict(
        expected_revision=record["revision"], segment_id=segment["segment_id"],
        start_local=f"{day}T09:00", end_local=f"{day}T10:00", worker_ids=[person],
        reason="TEST ONLY one exact placed obligation"))
    assert placed.status_code == 200, placed.text
    record = placed.json()
    command = dict(kind="portfolio", expected_revision=record["revision"], idempotency_key=str(uuid4()),
        reason="TEST ONLY reviewed Excel source", scope_note="TEST ONLY one finite obligation",
        regulations=[dict(binding_id=binding, safety_notes="TEST ONLY isolate before work")])
    return chief, record, command, version, link


def supersede(chief, version, link):
    command = link | dict(expected_revision=1, request_id=str(uuid4()),
        rows=[link["rows"][0] | dict(supersedes_revision=1)])
    response = chief.post(version + "/preparation/row-links", json=command)
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("stage", ["prepare", "approve", "publish"])
@pytest.mark.parametrize(("change", "status"), [
    ("supersede", 409), ("type", 409), ("delete", 404), ("raw", 409), ("slot", 422), ("sha", 409),
])
def test_stale_excel_blocks_each_new_publication_stage(workbook_site, stage, change, status):
    engine, _, _, _, ids = workbook_site
    chief, record, command, version, link = evidence_draft(workbook_site)
    url = f"{BASE}/{record['draft_id']}/publication-proposals"
    if stage != "prepare":
        response = chief.post(url, json=command)
        assert response.status_code == 201 and response.json()["can_approve"], response.text
        proposal = response.json()
        if stage == "publish":
            proposal = approve(workbook_site[2], proposal)
    if change == "supersede":
        supersede(chief, version, link)
    elif change == "type":
        altered = chief.patch(version.rsplit("/versions/", 1)[0] + "/type", json=dict(
            expected_type="maintenance_schedule", document_type="other"))
        assert altered.status_code == 200, altered.text
    elif change == "delete":
        assert chief.delete(version.rsplit("/versions/", 1)[0], params={"expected_version": 1}).status_code == 204
    else:
        with engine.begin() as conn:
            scope = dict(site=ids["site"], draft=record["draft_id"], revision=record["revision"])
            frozen = conn.scalar(text("""SELECT source_snapshot FROM planning_draft_versions
                WHERE site_id=:site AND draft_id=:draft AND revision=:revision"""), scope)
            if change == "raw":
                frozen["workbook_evidence"][0]["raw"] = " ТО3 "
            elif change == "slot":
                frozen["workbook_evidence"][0]["normative_execution_slot"] = 1
            else:
                frozen["workbook_evidence"][0]["source_sha256"] = "f" * 64
                frozen["input"]["workbook_evidence"][0]["source_sha256"] = "f" * 64
            conn.execute(text("""UPDATE planning_draft_versions SET source_snapshot=CAST(:snapshot AS jsonb)
                WHERE site_id=:site AND draft_id=:draft AND revision=:revision"""),
                scope | dict(snapshot=json.dumps(frozen)))
    before = snapshot(engine, ids["site"])
    if stage == "prepare":
        response = chief.post(url, json=command)
    elif stage == "approve":
        response = chief.post(PATH + proposal["proposal_id"] + "/approve", json=dict(
            expected_digest=proposal["proposal_digest"], reason="TEST ONLY explicit approval"))
    else:
        response = chief.post(PATH + proposal["proposal_id"] + "/publish", json=publishing(proposal))
    assert response.status_code == status, response.text
    assert snapshot(engine, ids["site"]) == before


def test_exact_v1_remains_releasable_after_v2_and_completed_replays_need_no_book(workbook_site):
    engine, _, admin, _, ids = workbook_site
    chief, record, command, version, _ = evidence_draft(workbook_site)
    evidence_url = PREFIX + f"/portfolio-plans/{record['draft_id']}/workbook-evidence?revision={record['revision']}"
    frozen = chief.get(evidence_url).json()["items"]
    assert len(frozen) == 1 and frozen[0]["raw"] == " ТО2 "
    edited = chief.post(version + "/cells", json=dict(sheet="Контроль", request_id=str(uuid4()),
        edits=[dict(row=2, values={"A": "TEST ONLY later version"})]))
    assert edited.status_code == 200 and edited.json()["workbook"]["version"] == 2, edited.text
    original = chief.get(version + "/xlsx").content
    assert sha256(original).hexdigest() == frozen[0]["source_sha256"]
    before = snapshot(engine, ids["site"])
    url = f"{BASE}/{record['draft_id']}/publication-proposals"
    response = chief.post(url, json=command)
    assert response.status_code == 201 and response.json()["can_approve"], response.text
    proposal = approve(admin, response.json())
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM work_orders WHERE site_id=:site"), dict(site=ids["site"])) == 0
    publish = publishing(proposal)
    response = chief.post(PATH + proposal["proposal_id"] + "/publish", json=publish)
    assert response.status_code == 200, response.text
    receipt = response.json()
    after = snapshot(engine, ids["site"])
    for table in ("source_workbooks", "source_workbook_versions", "source_workbook_row_links",
                  "planning_draft_versions", "regulation_documents", "maintenance_rules", "rule_equipment"):
        assert after[table] == before[table]
    with engine.connect() as conn:
        for table in ("draft_publications", "published_catalog_tasks", "published_catalog_obligations",
                      "schedule_entries", "work_orders", "work_assignments", "maintenance_notifications"):
            assert conn.scalar(text(f"SELECT count(*) FROM {table} WHERE site_id=:site"), dict(site=ids["site"])) == 1
        entry = conn.execute(text("""SELECT source_date,regulatory_deadline_on,planned_at,execution_slot
            FROM schedule_entries WHERE site_id=:site"""), dict(site=ids["site"])).mappings().one()
        assert str(entry["source_date"]) == str(entry["regulatory_deadline_on"]) == "2027-02-10"
        assert entry["planned_at"].isoformat() == "2027-02-10T09:00:00+05:00"
        assert entry["execution_slot"] == 1
    assert chief.get(evidence_url).json()["items"] == frozen
    assert chief.delete(version.rsplit("/versions/", 1)[0], params={"expected_version": 2}).status_code == 204
    before_replay = snapshot(engine, ids["site"])
    assert chief.post(url, json=command).json()["proposal_id"] == receipt["proposal_id"]
    assert approve(admin, proposal) == receipt
    assert chief.post(PATH + proposal["proposal_id"] + "/publish", json=publish).json() == receipt
    assert snapshot(engine, ids["site"]) == before_replay


@pytest.mark.parametrize("stage", ["approve", "publish"])
@pytest.mark.parametrize("change", ["remove_both", "author", "legacy"])
def test_consent_pins_excel_facts_even_if_both_arrays_are_removed(workbook_site, stage, change):
    engine, _, admin, _, ids = workbook_site
    chief, record, command, _, _ = evidence_draft(workbook_site)
    response = chief.post(f"{BASE}/{record['draft_id']}/publication-proposals", json=command)
    assert response.status_code == 201 and response.json()["can_approve"], response.text
    proposal = response.json()
    if stage == "publish":
        proposal = approve(admin, proposal)
    with engine.begin() as conn:
        scope = dict(site=ids["site"], draft=record["draft_id"], revision=record["revision"])
        if change == "legacy":
            # Model a legitimate pre-fix proposal: valid old consent, no evidence proof.
            from app.integration.publication import consent_digest
            row = dict(conn.execute(text("""SELECT * FROM draft_publication_proposals
                WHERE site_id=:site AND proposal_id=:proposal"""), scope | dict(proposal=proposal["proposal_id"])).mappings().one())
            row["input_snapshot"].pop("workbook_evidence_sha256", None)
            proposal["proposal_digest"] = consent_digest(row)
            conn.execute(text("""UPDATE draft_publication_proposals SET input_snapshot=CAST(:input AS jsonb),
                proposal_digest=:digest WHERE site_id=:site AND proposal_id=:proposal"""),
                scope | dict(proposal=proposal["proposal_id"], input=json.dumps(row["input_snapshot"]),
                    digest=proposal["proposal_digest"]))
        else:
            frozen = conn.scalar(text("""SELECT source_snapshot FROM planning_draft_versions
                WHERE site_id=:site AND draft_id=:draft AND revision=:revision"""), scope)
            if change == "remove_both":
                frozen.pop("workbook_evidence")
                frozen["input"].pop("workbook_evidence")
            else:
                frozen["workbook_evidence"][0]["confirmed_by"] = str(ids["user"])
            conn.execute(text("""UPDATE planning_draft_versions SET source_snapshot=CAST(:snapshot AS jsonb)
                WHERE site_id=:site AND draft_id=:draft AND revision=:revision"""),
                scope | dict(snapshot=json.dumps(frozen)))
    before = snapshot(engine, ids["site"])
    body = (dict(expected_digest=proposal["proposal_digest"], reason="TEST ONLY explicit approval")
            if stage == "approve" else publishing(proposal))
    response = chief.post(PATH + proposal["proposal_id"] + "/" + stage, json=body)
    assert response.status_code == 409, response.text
    assert snapshot(engine, ids["site"]) == before

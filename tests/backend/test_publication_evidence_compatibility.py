"""Compatibility of signed evidence, legacy empty proposals and saved revisions."""
from contextlib import closing
import json

import pytest
from sqlalchemy import text

from tests.backend.test_draft_plans import BASE
from tests.backend.test_management import join, managed
from tests.backend.test_portfolio_publication import prepared_common
from tests.backend.test_publication import PATH, approve, publishing
from tests.backend.test_publication_workbook_freshness import evidence_draft
from tests.backend.test_runtime_integration import PREFIX, runtime
from tests.backend.test_workbooks import workbook_site
from tests.fixtures.mixed_year_e2e import snapshot


@pytest.mark.parametrize("stage", ["approve", "publish"])
def test_legitimate_legacy_empty_proposal_keeps_approval_and_publication_contract(managed, stage):
    from app.integration.publication import consent_digest

    engine, _, _, _, ids = managed
    admin, _, proposal, _, _, _ = prepared_common(managed)
    if stage == "publish":
        proposal = approve(admin, proposal)
    with engine.begin() as conn:
        scope = dict(site=ids["site"], proposal=proposal["proposal_id"])
        row = dict(conn.execute(text("""SELECT * FROM draft_publication_proposals
            WHERE site_id=:site AND proposal_id=:proposal"""), scope).mappings().one())
        assert not row["input_snapshot"]["source"].get("workbook_evidence")
        row["input_snapshot"].pop("workbook_evidence_sha256", None)
        proposal["proposal_digest"] = consent_digest(row)
        conn.execute(text("""UPDATE draft_publication_proposals SET input_snapshot=CAST(:input AS jsonb),
            proposal_digest=:digest WHERE site_id=:site AND proposal_id=:proposal"""),
            scope | dict(input=json.dumps(row["input_snapshot"]), digest=proposal["proposal_digest"]))
    if stage == "approve":
        response = approve(admin, proposal)
        assert response["state"] == "approved"
    else:
        response = admin.chief.post(PATH + proposal["proposal_id"] + "/publish", json=publishing(proposal))
        assert response.status_code == 200 and response.json()["state"] == "published", response.text


def test_other_authorized_chief_does_not_reconfirm_excel_or_leak_private_proof(workbook_site):
    engine, _, _, login, ids = workbook_site
    chief, record, command, _, _ = evidence_draft(workbook_site)
    _, email = join(workbook_site, "chief_engineer", manager=chief)
    evidence_url = PREFIX + f"/portfolio-plans/{record['draft_id']}/workbook-evidence?revision={record['revision']}"
    original = chief.get(evidence_url).json()["items"]
    assert original[0]["confirmed_by"] == str(ids["chief"])
    with closing(login(email)) as other:
        response = other.post(f"{BASE}/{record['draft_id']}/publication-proposals", json=command)
        assert response.status_code == 201 and response.json()["can_approve"], response.text
        proposal = response.json()
        assert not {"workbook_evidence_sha256", "input_snapshot", "workbook_evidence"} & proposal.keys()
        response = other.post(PATH + proposal["proposal_id"] + "/approve", json=dict(
            expected_digest=proposal["proposal_digest"], reason="TEST ONLY separate authorized chief"))
        assert response.status_code == 200, response.text
        response = other.post(PATH + proposal["proposal_id"] + "/publish", json=publishing(response.json()))
        assert response.status_code == 200 and response.json()["state"] == "published", response.text
        assert other.get(evidence_url).json()["items"] == original
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM work_orders WHERE site_id=:site"), dict(site=ids["site"])) == 1


def test_prepare_rejects_new_revision_created_before_catalog_lock_without_extra_book_locks(workbook_site, monkeypatch):
    from app.integration import publication

    engine, _, _, _, ids = workbook_site
    chief, record, command, _, _ = evidence_draft(workbook_site)
    catalog, book = publication._lock_catalog, publication.lock_book
    locked, baseline = [], {}
    with engine.connect() as conn:
        segment, = conn.scalar(text("""SELECT segments FROM planning_draft_versions
            WHERE site_id=:site AND draft_id=:draft AND revision=:rev"""),
            dict(site=ids["site"], draft=record["draft_id"], rev=record["revision"]))

    def tracked_book(v, identity):
        locked.append(identity)
        return book(v, identity)

    def intervening_revision(v):
        monkeypatch.setattr(publication, "_lock_catalog", catalog)
        changed = chief.post(f"{BASE}/{record['draft_id']}/placements", json=dict(
            expected_revision=record["revision"], segment_id=segment["segment_id"],
            start_local="2027-02-10T10:00", end_local="2027-02-10T11:00",
            worker_ids=segment["worker_ids"], reason="TEST ONLY legitimate competing revision"))
        assert changed.status_code == 200 and changed.json()["revision"] == record["revision"] + 1, changed.text
        baseline.update(snapshot(engine, ids["site"]))
        return catalog(v)

    monkeypatch.setattr(publication, "lock_book", tracked_book)
    monkeypatch.setattr(publication, "_lock_catalog", intervening_revision)
    response = chief.post(f"{BASE}/{record['draft_id']}/publication-proposals", json=command)
    assert response.status_code == 409, response.text
    assert len(locked) == 1
    assert snapshot(engine, ids["site"]) == baseline

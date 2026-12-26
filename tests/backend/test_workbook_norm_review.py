"""C2: source-backed interpretations of a missing norm stay outside the normative ledger."""
from datetime import date
from decimal import Decimal
from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile

import pytest
from sqlalchemy import text

from tests.backend.test_management import config, managed
from tests.backend.test_assistant import confirm, proposal, thread
from tests.backend.test_runtime_integration import runtime
from tests.backend.test_workbook_preparation import open_schedule
from tests.backend.test_workbook_source_links import _choice, _command, _ledger, _source
from tests.backend.test_workbooks import MIME, PREFIX, workbook_site


def _setup(workbook_site, rows=(3,)):
    engine, _, admin, _, ids = workbook_site
    chief = admin.chief
    day, source = date(2030, 1, 3), _source()
    bound = _choice(workbook_site, day)
    version = open_schedule(chief, source)
    path = version + "/preparation/row-links"
    response = chief.post(path, json=dict(_command(source, day, bound, rows=rows), request_id=str(uuid4())))
    assert response.status_code == 200, response.text
    return engine, chief, ids, version, path, source, day, bound


def test_source_backed_norm_candidate_keeps_accept_correct_reject_history(workbook_site):
    engine, chief, ids, version, path, source, day, bound = _setup(workbook_site)
    alternative = chief.post(f"{PREFIX}/equipment/{bound['equipment_id']}/service-configurations",
                             json=config(day, norm_value="3.50", operation_id=bound["operation_template_id"]))
    assert alternative.status_code == 201, alternative.text
    alternative_id = alternative.json()["binding_id"]
    before = _ledger(engine, ids)
    params = {"sheet": "Январь", "link_revision": 1}
    path += "/3/norm-review"
    initial = chief.get(path, params=params)
    assert initial.status_code == 200, initial.text
    review = initial.json()
    assert review["decision_revision"] == 0 and review["last_decision"] is None
    assert review["source"]["anchor_address"] == "B3"
    assert review["source"]["norm_source"] == {"address": "E3", "state": "missing"}
    original = review["candidate"]
    assert Decimal(original["value"]) == 2 and original["unit"] == "person_hour"
    assert original["evidence"]["regulation_edition_id"] == bound["regulation_edition_id"]
    assert chief.get(path, params={**params, "replacement_binding_id": bound["binding_id"]}).json()["candidate"] is None
    suggestion = chief.get(path, params={**params, "replacement_binding_id": alternative_id})
    assert suggestion.status_code == 200, suggestion.text
    replacement = suggestion.json()["candidate"]
    assert Decimal(replacement["value"]) == Decimal("3.50") and replacement["id"] != original["id"]

    def decide(action, rev, current, **correction):
        body = dict(request_id=str(uuid4()), expected_revision=rev, action=action,
                    candidate_id=current["id"], reason=f"TEST: {action}", **correction)
        saved = chief.post(path, params=params, json=body)
        assert saved.status_code == 200, saved.text
        receipt = saved.json()
        assert receipt["revision"] == rev+1 and receipt["affects_normative"] is False
        assert receipt["author_id"] == str(ids["chief"]) and receipt["source"]["norm_source"]["address"] == "E3"
        assert chief.post(path, params=params, json=body).json() == receipt
        return receipt

    accepted = decide("accept", 0, original)
    assert accepted["reviewed_candidate"] == original
    corrected = decide("correct", 1, original,
                       replacement_binding_id=alternative_id, replacement_candidate_id=replacement["id"])
    assert corrected["previous_candidate"] == original and corrected["reviewed_candidate"] == replacement
    rejected = decide("reject", 2, replacement)
    assert rejected["previous_candidate"] == replacement and rejected["reviewed_candidate"] is None
    result = chief.get(path, params={**params, "history": True}).json()
    assert result["status"] == "UNKNOWN" and result["candidate"] is None
    assert chief.get(path, params={**params, "replacement_binding_id": alternative_id}).json()["candidate"] is None
    assert [item["action"] for item in result["history"]] == ["accept", "correct", "reject"]
    assert chief.get(version + "/xlsx").content == source and _ledger(engine, ids) == before


@pytest.mark.parametrize("reason", ["missing_unit", "contradictory_basis", "blank_reference"])
def test_unverifiable_candidate_is_unknown_and_cannot_be_substituted(workbook_site, reason):
    engine, chief, ids, _, path, _, _, bound = _setup(workbook_site)
    with engine.begin() as conn:
        # An approved flag does not make inconsistent legacy norm metadata evidence.
        assignment = {
            "missing_unit":"schedule_parameters=schedule_parameters - 'norm_unit'",
            "contradictory_basis":"norm_hours_basis='per_person'",
            "blank_reference":"""schedule_parameters=jsonb_set(schedule_parameters,'{methodology_ref}','"   "'::jsonb)""",
        }[reason]
        conn.execute(text("UPDATE maintenance_rules SET "+assignment+" WHERE site_id=:site AND maintenance_rule_id=:rule"),
                     dict(ids, rule=bound["maintenance_rule_id"]))
    params = {"sheet": "Январь", "link_revision": 1}
    url = path + "/3/norm-review"
    response = chief.get(url, params=params)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "UNKNOWN" and response.json()["candidate"] is None
    denied = chief.post(url, params=params, json=dict(
        request_id=str(uuid4()), expected_revision=0, action="accept", candidate_id="0"*64, reason="TEST: no evidence",
    ))
    assert denied.status_code == 409, denied.text
    assert chief.get(url, params={**params, "history": True}).json()["history"] == []


def test_literal_and_historical_version_do_not_offer_an_actionable_candidate(workbook_site):
    _, chief, _, version, path, source, _, _ = _setup(workbook_site, rows=(3, 4))
    params = {"sheet": "Январь", "link_revision": 1}
    literal = chief.get(path + "/4/norm-review", params=params)
    assert literal.json()["candidate"] is None
    old = chief.get(path + "/3/norm-review", params=params).json()["candidate"]
    assert old is not None
    content = BytesIO(source)
    with ZipFile(content, "a") as package:
        package.comment = b"New version for C2 history check"
    appended = chief.post(version.rsplit("/", 1)[0]+"/from-file", data={
        "expected_version":1, "idempotency_key":str(uuid4()),
    }, files={"file":("Review.xlsx", content.getvalue(), MIME)})
    assert appended.status_code == 201
    archived = chief.get(path+"/3/norm-review", params=params)
    assert archived.status_code == 200 and archived.json()["candidate"] is None
    assert chief.post(path+"/3/norm-review", params=params, json=dict(
        request_id=str(uuid4()), expected_revision=0, action="accept", candidate_id=old["id"], reason="TEST: stale",
    )).status_code == 409


def test_changed_book_type_definitively_rejects_unsaved_command_but_keeps_receipt(workbook_site):
    _, chief, _, version, path, _, _, _ = _setup(workbook_site)
    url, params = path+"/3/norm-review", {"sheet":"Январь","link_revision":1}
    candidate = chief.get(url, params=params).json()["candidate"]
    command = dict(request_id=str(uuid4()), expected_revision=0, action="accept",
                   candidate_id=candidate["id"], reason="TEST: lost receipt")
    saved = chief.post(url, params=params, json=command)
    assert saved.status_code == 200
    type_url = version.rsplit("/versions/", 1)[0]+"/type"
    assert chief.patch(type_url, json=dict(document_type="other", expected_type="maintenance_schedule")).status_code == 200
    denied = chief.post(url, params=params, json=dict(command, request_id=str(uuid4()), expected_revision=1))
    assert denied.status_code == 409 and "не записано" in denied.json()["detail"]
    assert chief.post(url, params=params, json=command).json() == saved.json()
    assert chief.get(url, params={**params, "history":True}).json()["history"] == [saved.json()]


def test_assistant_requires_approval_and_reads_recorded_decision(workbook_site, monkeypatch):
    engine, chief, _, version, path, _, _, _ = _setup(workbook_site)
    monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", "mvp")
    query = {"sheet":"Январь", "link_revision":1}
    url = path + "/3/norm-review"
    initial = chief.get(url, params=query).json()
    chat = thread(chief)
    try:
        action = proposal(chief, chat, "workbook_norm_decide", {
            "path":{"book_id":version.split("/")[-3],"version":1,"row":3}, "query":query,
            "body":{"request_id":str(uuid4()),"expected_revision":0,"action":"accept",
                    "candidate_id":initial["candidate"]["id"],"reason":"TEST: explicit approval"},
        })
        assert action["status"] == "proposed" and chief.get(url, params=query).json()["decision_revision"] == 0
        receipt = confirm(chief, action).json()
        assert receipt["status"] == "succeeded" and receipt["result"]["verification"]["status"] == "confirmed"
        assert confirm(chief, action).json()["status"] == "succeeded"
        assert chief.get(url, params={**query,"recorded_revision":1}).json()["recorded_decision"]["revision"] == 1
        assert chief.get(url, params={**query,"recorded_revision":2}).json()["recorded_decision"] is None
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM assistant_actions WHERE conversation_id=:chat"), dict(chat=chat))
            conn.execute(text("DELETE FROM assistant_conversations WHERE conversation_id=:chat"), dict(chat=chat))

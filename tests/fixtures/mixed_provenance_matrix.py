"""Fault injection only in the isolated test database; never a workbook converter."""
from contextlib import closing,contextmanager
from copy import deepcopy
from hashlib import sha256
import json
from uuid import uuid4

from sqlalchemy import text

from tests.backend.test_monthly_draft_check import _db_state
from tests.backend.test_monthly_optimization import _live_snapshot
from tests.backend.test_portfolio_plans import PATH


def exercise_provenance_matrix(engine,chief,site,annual,refs,command,books,claims,frozen,
                               annual_input,target,norm_ids,year,sources,login):
    """Keep the full 732-root/12-solver fixture; vary one provenance dimension."""
    url=f"{PATH}/{annual['draft_id']}/monthly-assembly"
    jan_book=books[0][0].split("/")[-3]
    selector=lambda item:item["book_id"]==jan_book and item["address"]=="F3"
    jan_claim=next(claim for claim in claims if selector(claim))

    def state():
        return dict(plans=_db_state(engine,site),sources=sources(),
                    live=_live_snapshot(engine,site,include_issued_context=True))

    def refused(label,send,status,detail):
        before=state()
        response=send()
        assert response.status_code==status,(label,response.status_code,response.text)
        assert detail in response.text,(label,response.text)
        assert state()==before,label+": partial writes"
        print(f"mixed provenance {label}: {status}; exact SQL state unchanged")

    def fresh_assembly():
        return chief.post(url,json=command | dict(idempotency_key=str(uuid4())))

    def preview_with(change):
        altered=deepcopy(annual_input)
        for item in altered["workbook_evidence"]:
            if selector(item) or "version" in change and item["book_id"]==jan_book:
                item.update(change)
        return chief.post(PATH+"/preview",json=altered)

    for label,change,status,detail in (
        ("claim_sha",dict(source_sha256="0"*64),409,"Версия книги или связь строки изменилась"),
        ("claim_link_revision",dict(link_revision=2),409,"Версия книги или связь строки изменилась"),
        ("claim_missing_version",dict(version=99),404,"Исходная книга или версия не найдена"),
        ("claim_requirement",dict(requirement_id=str(uuid4())),422,"Выберите новое регламентное обязательство"),
    ):
        refused(label,lambda change=change:preview_with(change),status,detail)

    # Selecting another valid slot explicitly is legal, unlike silently
    # changing a frozen fact. Neither claim can create an additional root.
    before=state()
    from datetime import date
    slot_one=norm_ids[date(year,1,10),1]
    positive=preview_with(dict(requirement_id=slot_one))
    assert positive.status_code==200,positive.text
    assert positive.json()["total_occurrences"]==732
    explicit=next(item for item in positive.json()["workbook_evidence"] if selector(item))
    assert explicit["requirement_id"]==slot_one and explicit["normative_execution_slot"]==1
    assert state()==before

    @contextmanager
    def injected(changes):
        originals={}
        with engine.begin() as conn:
            for identity,revision,change in changes:
                original=conn.scalar(text("""SELECT source_snapshot FROM planning_draft_versions
                    WHERE site_id=:site AND draft_id=:id AND revision=:rev"""),
                    dict(site=site,id=identity,rev=revision))
                originals[identity,revision]=original
                altered=deepcopy(original)
                change(altered)
                conn.execute(text("""UPDATE planning_draft_versions SET source_snapshot=CAST(:data AS jsonb)
                    WHERE site_id=:site AND draft_id=:id AND revision=:rev"""),
                    dict(site=site,id=identity,rev=revision,data=json.dumps(altered)))
        try:
            yield
        finally:
            with engine.begin() as conn:
                for (identity,revision),original in originals.items():
                    conn.execute(text("""UPDATE planning_draft_versions SET source_snapshot=CAST(:data AS jsonb)
                        WHERE site_id=:site AND draft_id=:id AND revision=:rev"""),
                        dict(site=site,id=identity,rev=revision,data=json.dumps(original)))

    def change_fields(claim_fields=None,fact_fields=None):
        def mutate(snapshot):
            for entries,fields in ((snapshot["input"]["workbook_evidence"],claim_fields),
                                   (snapshot["workbook_evidence"],fact_fields)):
                if fields:
                    for item in entries:
                        if selector(item) or "version" in fields and item["book_id"]==jan_book:
                            item.update(fields)
        return mutate

    def stored_case(label,change,status,detail,*,month=False):
        changes=[(annual["draft_id"],1,change)]
        if month:changes.append((refs[0]["draft_id"],2,change))
        before=state()
        with injected(changes):
            refused(label,fresh_assembly,status,detail)
        assert state()==before,label+": failed to restore injected source"

    stored_case("frozen_slot",change_fields(fact_fields=dict(normative_execution_slot=1)),
                422,"Сохранённые ссылки Excel",month=True)
    stored_case("frozen_claim_slot",change_fields(claim_fields=dict(requirement_id=slot_one)),
                422,"Сохранённые ссылки Excel")
    stored_case("frozen_claim_sha",change_fields(claim_fields=dict(source_sha256="0"*64)),
                422,"Сохранённые ссылки Excel")
    # A self-consistent forgery in both saved revisions must still fail against
    # actual V1 bytes/current links, rather than passing their mutual equality.
    stored_case("joint_sha",change_fields(dict(source_sha256="0"*64),dict(source_sha256="0"*64)),
                409,"Версия книги или связь строки изменилась",month=True)
    stored_case("joint_link_revision",change_fields(dict(link_revision=2),dict(link_revision=2)),
                409,"Версия книги или связь строки изменилась",month=True)
    stored_case("joint_raw",change_fields(fact_fields=dict(raw="ТО1")),
                409,"Сохранённые отметки Excel изменились",month=True)

    before=state()
    with injected([(refs[0]["draft_id"],2,change_fields(fact_fields=dict(raw="ТО1")))]):
        refused("monthly_fact",fresh_assembly,422,"Месячные версии содержат ссылки Excel")
    assert state()==before

    # V2 is a real API save. No links or evidence are silently inherited;
    # exact archived V1 remains a valid source until its own link is superseded.
    old_plans=_db_state(engine,site)
    changed=chief.post(books[0][0]+"/cells",json=dict(sheet=jan_claim["sheet"],request_id=str(uuid4()),
        edits=[dict(row=3,values={"G":" ТО1 "})]))
    assert changed.status_code==200 and changed.json()["workbook"]["version"]==2,changed.text
    v2=books[0][0].rsplit("/",1)[0]+"/2"
    v2_bytes=chief.get(v2+"/xlsx").content
    assert v2_bytes!=books[0][1]
    assert chief.get(books[0][0]+"/xlsx").content==books[0][1]
    v2_sha=sha256(v2_bytes).hexdigest()
    after_edit=_db_state(engine,site)
    assert all(after_edit[key]==old_plans[key] for key in old_plans if key!="audit_events")
    assert set(old_plans["audit_events"])<=set(after_edit["audit_events"])
    refused("v2_old_sha",lambda:preview_with(dict(version=2)),409,"Версия книги или связь строки изменилась")
    refused("v2_no_link",lambda:preview_with(dict(version=2,source_sha256=v2_sha)),
            409,"Версия книги или связь строки изменилась")
    stored_case("joint_v2_no_link",change_fields(dict(version=2,source_sha256=v2_sha),
        dict(version=2,source_sha256=v2_sha)),409,"Версия книги или связь строки изменилась",month=True)
    with engine.connect() as conn:
        assert conn.scalar(text("""SELECT count(*) FROM source_workbook_row_links
            WHERE site_id=:site AND book_id=:book AND version=2"""),dict(site=site,book=jan_book))==0
    # Assembly is not a new confirmation. A second authorized chief must not
    # become the author of the inherited mark evidence.
    second=uuid4()
    email=f"mixed-assembly-{second.hex}@example.test"
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO users(user_id,full_name,email,password_hash)
            SELECT :id,'TEST ONLY second chief',:email,password_hash FROM users WHERE user_id=:original"""),
            dict(id=second,email=email,original=frozen[0]["confirmed_by"]))
        conn.execute(text("INSERT INTO site_memberships(site_id,user_id,role) VALUES (:site,:id,'chief_engineer')"),
            dict(site=site,id=second))
    before=state()
    with closing(login(email)) as other:
        archived=other.post(url,json=command | dict(idempotency_key=str(uuid4())))
    assert archived.status_code==201,archived.text
    assert archived.json()["created_by"]==str(second)
    assert archived.json()["occurrence_count"]==archived.json()["segment_count"]==732
    assert chief.get(f"{PATH}/{archived.json()['draft_id']}/workbook-evidence?revision=1").json()["items"]==frozen
    assert sources()==before["sources"]
    after=state()["plans"]
    assert set(before["plans"]["planning_draft_versions"])<=set(after["planning_draft_versions"])
    assert len(after["planning_draft_versions"])==len(before["plans"]["planning_draft_versions"])+1
    assert len(after["audit_events"])==len(before["plans"]["audit_events"])+1
    assert all(after[key]==before["plans"][key] for key in after if key not in ("planning_draft_versions","audit_events"))
    assert _live_snapshot(engine,site,include_issued_context=True)==before["live"]
    print("mixed provenance archived_v1_after_v2: 201; distinct chief, original confirmation author retained, calendar unchanged")

    # Supersede February's V1 link through the supported API; January is now archived.
    feb=next(item for item in claims if item["book_id"]==books[1][0].split("/")[-3])
    linked=chief.post(books[1][0]+"/preparation/row-links",json=dict(expected_revision=1,
        source_sha256=feb["source_sha256"],sheet=feb["sheet"],checked_on=f"{year}-02-10",
        reason="TEST ONLY explicit replacement of the confirmed link",request_id=str(uuid4()),
        manual=dict(axis="days",header_row=1,title_column="B",columns={"norm":"E"},
            period_row=2,calendar_start_column="F",calendar_end_column="G"),
        rows=[dict(row=3,header_row=1,address="B3",target=target,supersedes_revision=1)]))
    assert linked.status_code==200,linked.text
    refused("superseded_live_link",fresh_assembly,409,"Версия книги или связь строки изменилась")
    # Already-saved assembly replay/readback is immutable and precedes freshness.
    before=state()
    replay=chief.post(url,json=command)
    assert replay.status_code==200,replay.text
    assert chief.get(f"{PATH}/{replay.json()['draft_id']}/workbook-evidence?revision=1").json()["items"]==frozen
    assert state()==before
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM source_workbooks WHERE site_id=:site"),dict(site=site))==12
        assert conn.scalar(text("SELECT count(*) FROM source_workbook_versions WHERE site_id=:site"),dict(site=site))==13
    assert chief.get(v2+"/xlsx").content==v2_bytes
    for book_url,blob,digest in books:
        downloaded=chief.get(book_url+"/xlsx").content
        assert downloaded==blob and sha256(downloaded).hexdigest()==digest
    print("mixed provenance matrix complete: SHA/version/link/slot/monthly fact/V2; no partial writes")

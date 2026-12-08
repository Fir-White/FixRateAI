"""D3: explicit worksheet marks explain one existing normative requirement."""
from datetime import date
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import json
from uuid import uuid4

from openpyxl import Workbook
from sqlalchemy import text

from tests.backend.test_management import managed
from tests.backend.test_assistant_capabilities import rpc
from tests.backend.test_portfolio_plans import PATH, request_for
from tests.backend.test_requirements import PATH as REQUIREMENTS
from tests.backend.test_runtime_integration import login,runtime
from tests.backend.test_workbook_preparation import open_schedule
from tests.backend.test_workbook_source_links import _choice, _command, _ledger
from tests.backend.test_workbooks import workbook_site


def _marked_source(day, wording=" ТО2 "):
    book = Workbook()
    sheet = book.active
    sheet.title = "Январь"
    sheet.append(["Код","Операция","Вид ТО","Периодичность","Норма","Январь"])
    sheet.append([None,None,None,None,None,day,day.replace(day=day.day+1)])
    sheet.append(["1","Проверка","ТО2","1/мес",None,wording,"=1"])
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()


def _saved_mark(chief, source, target, requirement, checked_on):
    version = open_schedule(chief, source)
    path = version + "/preparation/row-links"
    command = _command(source, checked_on, target, rows=(3,))
    command["manual"].update(axis="days", calendar_start_column="F", calendar_end_column="G", period_row=2)
    saved = chief.post(path, json=dict(command, request_id=str(uuid4())))
    assert saved.status_code == 200, saved.text
    return version, dict(book_id=version.split("/")[-3], version=1, source_sha256=sha256(source).hexdigest(),
                         sheet="Январь", address="F3", link_revision=1, requirement_id=requirement,
                         reason="TEST: это исходное размещение выбранного обязательства")


def test_two_books_attach_as_information_to_one_unchanged_root(workbook_site,monkeypatch):
    engine, app, admin, _, ids = workbook_site
    chief = admin.chief
    target = _choice(workbook_site, date(2030, 1, 10))
    period = dict(starts_on="2030-01-01", ends_on="2030-01-31", binding_ids=[target["binding_id"]])
    norm = chief.post(REQUIREMENTS, json=period).json()["items"][0]
    request = request_for(period)
    baseline = chief.post(PATH+"/preview",json=request).json()
    first, second = _marked_source(date(2030,1,9)), _marked_source(date(2030,1,11))
    v1, a = _saved_mark(chief, first, target, norm["requirement_id"], date(2030,1,10))
    v2, b = _saved_mark(chief, second, target, norm["requirement_id"], date(2030,1,10))
    ledger_before = _ledger(engine,ids)
    attached = chief.post(PATH+"/preview",json=dict(request, workbook_evidence=[a,b]))
    assert attached.status_code == 200,attached.text
    preview = attached.json()
    assert preview["items"] == baseline["items"] and preview["requirements_sha256"] == baseline["requirements_sha256"]
    assert preview["input_sha256"] != baseline["input_sha256"] and preview["total_occurrences"] == 1
    assert {row["observed_on"] for row in preview["workbook_evidence"]} == {"2030-01-09","2030-01-11"}
    assert all(row["raw"] == " ТО2 " and row["deadline_on"] is None for row in preview["workbook_evidence"])
    invalid = chief.post(PATH+"/preview",json=dict(request,workbook_evidence=[dict(a,address="G3")]))
    assert invalid.status_code == 422 and invalid.json()["detail"]
    command = dict(input=dict(request,workbook_evidence=[a,b]),preview_sha256=preview["input_sha256"],
                   idempotency_key=str(uuid4()),title="TEST: сравнение источников",reason="TEST: сверены два XLSX")
    saved = chief.post(PATH,json=command)
    assert saved.status_code == 201,saved.text
    assert chief.post(PATH,json=command).status_code == 200
    with engine.connect() as conn:
        frozen=conn.scalar(text("""SELECT source_snapshot->'workbook_evidence' FROM planning_draft_versions
            WHERE site_id=:site AND draft_id=:draft AND revision=1"""),dict(ids,draft=saved.json()["draft_id"]))
    assert frozen == preview["workbook_evidence"]
    path=PATH+f"/{saved.json()['draft_id']}/workbook-evidence?revision=1"
    assert chief.get(path).json()["items"]==frozen
    result=rpc(chief,'tools/call',dict(name='portfolio_workbook_evidence',arguments={
        'path':{'identity':saved.json()['draft_id']},'query':{'revision':1},
    })).json()['result']
    assert not result['isError'],result
    payload=json.loads(result['content'][0]['text'])
    assert payload['evidence_count']==2 and 'portfolio_revision=1' in payload['navigate_to']
    assert not {'raw','book_name','reason','items'} & payload.keys()
    with closing(login(app,'chief_engineer')) as other:
        assert other.get(path).status_code==404
    changed=_command(first,date(2030,1,10),target,rows=(3,),expected_revision=1)
    changed["manual"].update(axis="days",calendar_start_column="F",calendar_end_column="G",period_row=2)
    changed["rows"][0]["supersedes_revision"]=1
    assert chief.post(v1+"/preparation/row-links",json=dict(changed,request_id=str(uuid4()))).status_code==200
    assert chief.post(PATH,json=dict(command,idempotency_key=str(uuid4()))).status_code==409
    assert chief.get(path).json()["items"]==frozen
    assert chief.get(v1+"/xlsx").content == first and chief.get(v2+"/xlsx").content == second
    assert _ledger(engine,ids) == ledger_before

    # Model the legal interleaving: the first save commits and a queued
    # deletion succeeds after this retry missed the initial receipt.
    from app.integration import portfolio_plans
    lock_before=portfolio_plans.lock_book
    only_second=dict(request,workbook_evidence=[b])
    ready=chief.post(PATH+'/preview',json=only_second).json()
    retry=dict(command,input=only_second,preview_sha256=ready["input_sha256"],idempotency_key=str(uuid4()))
    first_commit=None

    def save_and_delete(v,book_id):
        nonlocal first_commit
        monkeypatch.setattr(portfolio_plans,'lock_book',lock_before)
        first_commit=chief.post(PATH,json=retry)
        assert first_commit.status_code==201,first_commit.text
        deleted=chief.delete(v2.rsplit('/versions/',1)[0],params={'expected_version':1})
        assert deleted.status_code==204,deleted.text
        return lock_before(v,book_id)

    monkeypatch.setattr(portfolio_plans,'lock_book',save_and_delete)
    repeated=chief.post(PATH,json=retry)
    assert repeated.status_code==200,repeated.text
    assert repeated.json()['draft_id']==first_commit.json()['draft_id']
    assert _ledger(engine,ids)==ledger_before


def test_frozen_mark_names_exact_daily_slot(workbook_site):
    _,_,admin,_,_=workbook_site
    chief=admin.chief
    day=date(2030,1,10)
    target=_choice(workbook_site,day,executions_per_day=2,
                   pattern=dict(frequency='day',anchor_date=day.isoformat(),interval=1,weekend_policy='none'))
    period=dict(starts_on=day.isoformat(),ends_on=day.isoformat(),binding_ids=[target['binding_id']])
    roots={x['execution_slot']:x['requirement_id'] for x in chief.post(REQUIREMENTS,json=period).json()['items']}
    assert set(roots)=={1,2}
    claims=[_saved_mark(chief,_marked_source(date(2030,1,8+slot)),target,identity,day)[1]
            for slot,identity in roots.items()]
    request=dict(request_for(period),workbook_evidence=claims)
    response=chief.post(PATH+'/preview',json=request)
    assert response.status_code==200,response.text
    preview=response.json()
    saved=chief.post(PATH,json=dict(input=request,preview_sha256=preview['input_sha256'],idempotency_key=str(uuid4()),
                                    title='TEST: разные слоты одной работы',reason='TEST: явное сопоставление'))
    assert saved.status_code==201,saved.text
    facts=chief.get(PATH+f"/{saved.json()['draft_id']}/workbook-evidence?revision=1").json()['items']
    assert {x['normative_execution_slot']:x['requirement_id'] for x in facts}==roots

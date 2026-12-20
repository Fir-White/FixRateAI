import json
from hashlib import sha256
from io import BytesIO
from time import time
from uuid import uuid4

import httpx
import pytest
from openpyxl import Workbook
from sqlalchemy import text

from app.integration import document_worker as worker
from tests.backend.test_document_analysis_api import BASE, MIME
from tests.backend.test_document_registration import registration
from tests.backend.test_management import managed
from tests.backend.test_runtime_integration import runtime
from tests.backend.test_workbooks import workbook_site


def package(size=3):
    book=Workbook()
    book.active.append(["Наименование оборудования","Инв. №","Код системы","Наименование системы"])
    for i in range(size):
        book.active.append([f"Привод {i}",f"DRV-{i:04}","VENT","Вентиляция"])
    notes=book.create_sheet("Private title")
    notes.append(["Контроль вибрации каждые 30 дней","DRV-0000","не передавать"])
    notes.append(["Неясно: резервный привод","=1+2"])
    out=BytesIO()
    book.save(out)
    return out.getvalue()


def graph(size=3):
    return dict(entities=[
        dict(id="op",kind="operation",anchor="2:A1",quote="Контроль вибрации",fields=[]),
        dict(id="pump",kind="equipment",anchor="2:B1",quote="DRV-0000",fields=[])],
        relations=[dict(source="pump",target="op",kind="serviced_by")],
        rules=[dict(kind="equipment",key="1:B1",last_row=size+1,fields=[
            dict(field="name",anchor="1:A1"),dict(field="system_code",anchor="1:C1"),
            dict(field="system_name",anchor="1:D1")])],
        ambiguities=[dict(anchor="2:A2",reason="identity")])


@pytest.mark.parametrize("invalid",["quote","edge","scope","range","field"])
def test_invalid_graph(invalid):
    from app.document_analysis.engineering import EngineeringDocument,resolve
    from app.document_analysis.extract import extract
    data=package()
    doc=extract(data,expected_sha256=sha256(data).hexdigest())
    locations={f"{i}:{a}":(s,a) for i,(s,page) in enumerate(doc.sheets.items(),1)
               for a in page.cells if a!="C1" or i==1}
    proposal=graph()
    if invalid=="quote":proposal["entities"][0]["quote"]="unseen"
    if invalid=="edge":proposal["relations"][0]["kind"]="installed_in"
    if invalid=="scope":proposal["ambiguities"][0]["anchor"]="2:C1"
    if invalid=="range":proposal["rules"][0]["last_row"]=1048576
    if invalid=="field":proposal["rules"][0]["fields"][0]["anchor"]="2:A1"
    with pytest.raises((KeyError,ValueError)):
        resolve(doc,locations,EngineeringDocument.model_validate(proposal))


def test_price_rule_produces_material_evidence():
    from app.document_analysis.engineering import EngineeringDocument,resolve
    from app.document_analysis.extract import extract
    from app.document_analysis.ir import bind_material_rows
    book=Workbook()
    book.active.append(["Артикул","Модификация","Единица","Цена","Валюта"])
    book.active.append(["A-02","XL","шт","10,50","RUB"])
    stream=BytesIO()
    book.save(stream)
    data=stream.getvalue()
    doc=extract(data,expected_sha256=sha256(data).hexdigest())
    locations={"1:"+a:("Sheet",a) for a in doc.sheets["Sheet"].cells}
    proposal=EngineeringDocument(entities=[],relations=[],ambiguities=[],rules=[
        dict(kind="item_code",key="1:A1",last_row=2,fields=[dict(field=f,anchor="1:"+c+"1")
             for c,f in zip("BCDE",["modification","unit","price","currency"])])])
    nodes,_,_=resolve(doc,locations,proposal)
    bind_material_rows(doc,nodes.values())
    item,=[n for n in nodes.values() if n["kind"]=="item_code"]
    assert item["material"]["price"]=="10.50"


def test_direct_equipment_and_rule_are_one_record():
    from app.document_analysis.engineering import EngineeringDocument,resolve
    from app.document_analysis.extract import extract
    data=package()
    doc=extract(data,expected_sha256=sha256(data).hexdigest())
    locations={f"{i}:{a}":(s,a) for i,(s,page) in enumerate(doc.sheets.items(),1) for a in page.cells}
    mixed=graph()
    fields=[dict(field=f,anchor=f"1:{c}2") for f,c in zip(["name","system_code","system_name"],"ACD")]
    mixed["entities"].append(dict(id="drive",kind="equipment",anchor="1:B2",quote="DRV-0000",fields=fields))
    nodes,_,rows=resolve(doc,locations,EngineeringDocument.model_validate(mixed))
    assert rows==3 and len(nodes)==6
    fields[0]["anchor"]="1:A3"
    with pytest.raises(ValueError):
        resolve(doc,locations,EngineeringDocument.model_validate(mixed))


def test_large_table_reuses_only_released_headers():
    from app.document_analysis.engineering import context_chunks
    anchors={f"1:{c}{i}":f"{c}-{i}" for i in range(1,18) for c in "AB"}
    chunks=context_chunks(anchors,130)
    assert len(chunks)>1
    assert all(c["1:A1"]=="A-1" and c["1:B1"]=="B-1" for c in chunks)
    assert sum(len(c)-2 for c in chunks)==32
    assert all(len(json.dumps(c,ensure_ascii=False).encode())<=130 for c in chunks)
    assert all(("1:A8" in c)==("1:B8" in c) for c in chunks)
    assert all("1:A1" not in c for c in context_chunks({**anchors,"2:A1":"other"},130) if "2:A1" in c)
    section={"1:B4":"Щиты",**{f"1:B{i}":f"Контроль {i}" for i in range(5,50)}}
    parents={("1",i):"1:B4" for i in range(5,50)}
    parts=context_chunks(section,135,parents)
    assert len(parts)>3 and all(c["1:B4"]=="Щиты" for c in parts)
    assert all("1:B4" not in c for c in context_chunks(dict(list(section.items())[1:]),135,parents))


def test_invalid_rule_keeps_verified_review_facts_and_edges():
    from app.document_analysis.engineering import EngineeringDocument,recover
    from app.document_analysis.extract import extract
    data=package()
    doc=extract(data,expected_sha256=sha256(data).hexdigest())
    locations={f"{i}:{a}":(s,a) for i,(s,page) in enumerate(doc.sheets.items(),1) for a in page.cells}
    mixed=graph()
    mixed["rules"][0]["last_row"]=300
    mixed["entities"].append(dict(id="unknown",kind="system",anchor="1:C2",quote="fiction",fields=[]))
    good,rejected=recover(doc,locations,EngineeringDocument.model_validate(mixed),None)
    assert rejected==2 and not good.rules
    assert len(good.entities)==2 and len(good.relations)==1 and len(good.ambiguities)==1


def test_cross_chunk_service_reference_needs_unique_code():
    from app.document_analysis.engineering import service_links
    equipment=dict(id="e",kind="equipment",value="DRV-01",evidence={"text":"DRV-01"})
    operation=dict(id="o",kind="operation",attributes={"asset_code":{"text":"DRV-01"}})
    links=service_links([equipment,operation])
    assert len(links)==1 and next(iter(links.values()))["status"]=="review"
    assert not service_links([equipment,operation,dict(equipment,id="e2")])


def test_split_table_keeps_absolute_addresses():
    from threading import Event
    from types import SimpleNamespace
    from app.document_analysis.engineering import EngineeringDocument,interpret_document
    from app.document_analysis.extract import extract
    data=package(80)
    doc=extract(data,expected_sha256=sha256(data).hexdigest())
    class Model:
        settings=SimpleNamespace(model="fixture",max_tokens=13000)
        reused_blocks=0
        checkpoint=None
        def interpret(self,chunk,**kwargs):
            assert chunk["1:B1"]=="Инв. №"
            last=max(int(k[3:]) for k in chunk)
            return EngineeringDocument(entities=[],relations=[],ambiguities=[],rules=graph(last-1)["rules"]),None
    result=interpret_document(doc,Model(),release={"1:"+a for a in doc.sheets["Sheet"].cells},
                              budget=None,cancel=Event(),deadline=float("inf"),progress=lambda _:None)
    assert result["blocks_finished"]==result["blocks_total"]>1
    assert [n["evidence"]["address"] for n in result["nodes"]]==[f"B{i}" for i in range(2,82)]


def test_partial_reply_preserves_literal_schedule_and_rejects_bad_rule():
    from threading import Event
    from types import SimpleNamespace
    from app.document_analysis.engineering import EngineeringDocument,interpret_document
    from app.document_analysis.extract import extract
    book=Workbook()
    book.active.append(["Наименование операции","Периодичность","Вид ТО"])
    for i in range(25):
        book.active.append([f"Проверка узла {i}","1/мес","ТО1"])
    out=BytesIO()
    book.save(out)
    data=out.getvalue()
    doc=extract(data,expected_sha256=sha256(data).hexdigest())
    class Model:
        settings=SimpleNamespace(model="fixture",max_tokens=200000)
        reused_blocks=0
        checkpoint=None
        def template(self,*args):return None
        def interpret(self,chunk,**kwargs):
            return EngineeringDocument(entities=[dict(id="op",kind="operation",anchor="1:A2",
                quote="Проверка узла 0",fields=[])],relations=[],ambiguities=[],rules=[
                dict(kind="equipment",key="1:J1",last_row=26,fields=[dict(field="name",anchor="1:A1")])]),None
    result=interpret_document(doc,Model(),release={"1:"+a for a in doc.sheets["Sheet"].cells},
                              budget=None,cancel=Event(),deadline=float("inf"),progress=lambda _:None)
    assert result["engineering"]["rejected"]==1 and result["issues"]==["UNVERIFIED_EVIDENCE"]
    assert len([n for n in result["nodes"] if n["kind"]=="operation"])==25
    assert all(n["kind"]!="equipment" for n in result["nodes"])


def test_engineering_package_to_registry(registration,workbook_site,monkeypatch):
    check_package(registration,workbook_site,monkeypatch,lambda anchors:graph())


def test_schedule_interpretation_attaches_only_verified_points():
    from tests.backend.test_document_real_schedule import single_sheet_customer_schedule
    from app.document_analysis.extract import extract
    from app.document_analysis.source_calendar import from_document
    from app.document_analysis.engineering import ScheduleMeaning,schedule_graph
    data=single_sheet_customer_schedule()
    doc=extract(data,expected_sha256=sha256(data).hexdigest())
    plan=from_document(doc,training_site=True,timezone="UTC")
    anchors={"1:"+a:c.text for a,c in doc.sheets[plan["source"]].cells.items() if c.text}
    meaning=ScheduleMeaning(groups=[dict(category="round",rows=[5]),dict(category="inspection",rows=[9,999])],
                            point_starts=[7,10],system="1:A2")
    result=schedule_graph(doc,anchors,plan,meaning)
    assert result["categories"]=={"5":"round","9":"inspection"}
    assert result["points"]=={"5":[7,8],"9":[10]}
    assert 999 not in result["unclassified"] and 11 in result["unclassified"]
    del anchors["1:B8"]
    assert "5" not in schedule_graph(doc,anchors,plan,meaning)["points"]


def test_calendar_checks_model_against_action_and_timed_children():
    from app.document_analysis.engineering import reconcile_schedule
    plan=dict(tasks=[dict(row=3,title="Измерение температуры",source="E4:E5",parts=[
        dict(row=3,title="Измерение температуры",hours=""),dict(row=4,title="Щит А",hours="1"),
        dict(row=5,title="Щит Б",hours="2")])],excluded=[dict(row=6,title="Чистка светильников")])
    reconcile_schedule(plan,dict(categories={"3":"service"},points={}))
    assert plan["tasks"][0]["category"]=="measurement"
    assert plan["tasks"][0]["point_rows"]==[4,5]
    assert plan["excluded"][0]["category"]=="service"
    plan["tasks"][0]["parts"][1]["title"]="Проверка крепления"
    plan["tasks"][0].pop("point_rows")
    reconcile_schedule(plan,dict(categories={},points={}))
    assert not plan["tasks"][0].get("point_rows")


def test_service_links_require_the_right_inventory_number(registration,workbook_site,monkeypatch):
    def observed(anchors):
        result=graph()
        result["entities"]=result["entities"][:1]
        result["relations"]=[]
        for row in range(2,5):
            key=f"1:B{row}"
            result["entities"].append(dict(id=f"drive{row}",kind="equipment",anchor=key,quote=anchors[key],
                fields=[dict(field=f,anchor=f"1:{c}{row}") for f,c in zip(["name","system_code","system_name"],"ACD")]))
            result["relations"].append(dict(source=f"drive{row}",target="op",kind="serviced_by"))
        return result
    check_package(registration,workbook_site,monkeypatch,observed)


def check_package(registration,workbook_site,monkeypatch,interpret):
    from app.document_analysis import extract
    _,engine,admin,ids=registration
    data=package()
    scope=[f"1:{c}{r}" for c in "ABCD" for r in range(1,5)]+["2:A1","2:B1","2:A2","2:B2"]
    monkeypatch.setenv("DOCUMENT_AI_RELEASES",json.dumps({str(ids["site"]):{sha256(data).hexdigest():{"technical":scope}}}))
    monkeypatch.setenv("GIGACHAT_CREDENTIALS","synthetic-only")
    monkeypatch.setenv("FIXRATE_LLM_LOCAL_ONLY","0")
    monkeypatch.setenv("DOCUMENT_AI_PROVIDER","gigachat")
    reads=[]
    original=extract.validate_xlsx
    def count(*args,**kwargs):
        reads.append(1)
        return original(*args,**kwargs)
    monkeypatch.setattr(extract,"validate_xlsx",count)
    calls=[]
    def respond(request):
        if request.url.path.endswith("/oauth"):
            return httpx.Response(200,json=dict(access_token="synthetic",expires_at=int(time()+3600)*1000))
        if request.url.path.endswith("/models"):
            return httpx.Response(200,json={"data":[{"id":"GigaChat-2-Max"}]})
        payload=json.loads(request.content)
        calls.append(payload)
        anchors=json.loads(payload["messages"][1]["content"])
        assert set(anchors)<=set(scope) and "2:B2" not in anchors
        result=interpret(anchors)
        return httpx.Response(200,json=dict(usage=dict(total_tokens=200),choices=[
            dict(finish_reason="stop",message=dict(content=json.dumps(result)))]))
    client=worker.GigaChat
    monkeypatch.setattr(worker,"GigaChat",lambda s:client(s,transport=httpx.MockTransport(respond)))
    for _ in range(2):
        response=admin.chief.post(BASE,data=dict(request_id=str(uuid4()),external_consent="true"),
                                  files={"file":("drives.xlsx",data,MIME)})
        assert response.status_code==202
        path=BASE+"/"+response.json()["items"][0]["analysis_id"]
        assert worker.process(engine,worker.claim(engine,site_id=ids["site"]),workbook_site[1].state.models)
        manifest=admin.chief.get(path).json()["manifest"]
        assert manifest["relation_count"]==1 and manifest["engineering"]["rows"]==3
        nodes=admin.chief.get(path+"/candidates?view=all").json()["items"]
        source,=[n for n in nodes if n.get("relations")]
        assert source["value"]=="DRV-0000"
        assert admin.chief.get(path+"/candidates?view=applied").json()["total"]==3
    assert len(calls)==len(reads)==1
    schema=calls[0]["response_format"]["schema"]
    assert set(schema["required"])=={"entities","rules","relations","ambiguities"}
    assert all(d["additionalProperties"] is False for d in [schema,*schema["$defs"].values()])
    context=calls[0]["messages"][1]["content"]
    assert "2:A1" in context and "1:B1" in context
    assert not any(x in context for x in ("Private title","не передавать","2:B2"))
    with engine.connect() as db:
        assert db.execute(text("""SELECT e.asset_code,e.name,s.code FROM equipment e
            JOIN engineering_systems s USING(site_id,system_id) WHERE e.site_id=:site ORDER BY e.asset_code"""),
            ids).all()==[(f"DRV-{i:04}",f"Привод {i}","VENT") for i in range(3)]
        assert db.scalar(text("SELECT count(*) FROM source_workbook_equipment WHERE site_id=:site"),ids)==3

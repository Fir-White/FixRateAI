from io import BytesIO
from contextlib import closing
from uuid import uuid4
from datetime import date
from hashlib import sha256
from sqlalchemy import text
import pytest

from openpyxl import Workbook

from app.integration.document_worker import claim, process
from tests.backend.test_document_analysis_api import BASE
from tests.backend.test_document_registration import registration
from tests.backend.test_management import managed
from tests.backend.test_runtime_integration import runtime
from tests.backend.test_workbooks import workbook_site


def calendar_book():
    book=Workbook()
    s=book.active
    s["A2"]="Test"
    s["B3"]="Наименование операции"
    s["C3"]="Вид ТО"
    s["D3"]="Периодичность"
    s["E3"]="Время на опер. Ч"
    for day in range(1,32):
        s.cell(4,7+day,day)
    s.append(["1","Check","ТО1","2/сутки",0.33,None,None,"день\nночь"])
    s.append(["2","Inspect","ТО2","1/мес",1,None,None,"ТО2","ТО2"])
    s.append(["3","Unknown","ТО2","1/мес"])
    p=book.create_sheet()
    for line in [("Год",2027),("Месяц",1),("Учитываемый фонд",22),("Доля ТО",2/3),
                 ("Состав",1),("Единица E","десятичные часы"),("Диапазоны ТО","одно окно"),
                 ("Начало смены","08:00"),("Конец смены","08:00"),("Сменный цикл","3 условных сотрудника"),
                 ("Регламенты и допуски","Не подтверждены"),("Часовой пояс","Asia/Yekaterinburg")]:
        p.append(line)
    roster=book.create_sheet()
    roster.append(["Дата начала","Сотрудник (условный ID)","Начало","Конец","Фонд ТО, ч","Статус"])
    for day in range(1,32):
        roster.append([date(2027,1,day),f"Test {day%3}","08:00","08:00",880/60,"Учебный сценарий"])
    return book


def test_other_layout_preserves_missing_values():
    from app.document_analysis.source_calendar import source_calendar
    book=Workbook()
    sheet=book.active
    sheet.append(["Реестр"])
    sheet.append(["Время, мин","Работа","Периодичность","Вид ТО"])
    sheet.append([45,"Осмотр","Ежедневно","ТО1"])
    sheet.append(["=15+5","Проверка",None,"ТО2"])
    stream=BytesIO()
    book.save(stream)
    data=stream.getvalue()
    plan=source_calendar(data,sha256(data).hexdigest())
    assert not plan["days"] and not plan["training"]
    assert [t["title"] for t in plan["excluded"]]==["Осмотр","Проверка"]
    assert plan["excluded"][0]["minutes"]==45
    assert plan["excluded"][1]["minutes"] is None


@pytest.mark.parametrize("incomplete",[False,True])
def test_hours_list_survives_partial_grid(incomplete):
    from app.document_analysis.source_calendar import source_calendar
    book=Workbook()
    book.active.append(["Операция","Длительность, ч"])
    book.active.append(["Контроль","1,25"])
    book.active.append(["Осмотр","неизвестно"])
    book.active.append([None,"#N/A"])
    if incomplete:
        grid=book.create_sheet()
        grid["B3"]="Наименование операции"
        grid["D3"]="Периодичность"
        grid["E3"]="Время на опер. Ч"
        grid["B5"]="Дополнительная проверка"
    stream=BytesIO()
    book.save(stream)
    data=stream.getvalue()
    plan=source_calendar(data,sha256(data).hexdigest())
    assert [r["minutes"] for r in plan["excluded"]]==[75,None,None]+([None] if incomplete else [])
    assert all(r["sheet"] and r["addresses"] for r in plan["excluded"])


@pytest.mark.parametrize("managed",[True],indirect=True)
@pytest.mark.parametrize("alternate",[False,True])
def test_school_site_full_cycle(registration,workbook_site,managed,alternate):
    from tests.backend.test_draft_plans import worker
    from tests.backend.test_runtime_integration import PREFIX
    register,engine,admin,ids=registration
    workers=[worker(workbook_site,f"School {i}") for i in range(3)]
    with engine.begin() as c:
        for slot,user in enumerate(workers,1):
            c.execute(text("INSERT INTO training_site_workers(site_id,slot,user_id) VALUES (:site,:slot,:user)"),
                      dict(site=ids["site"],slot=slot,user=user))
    stream=BytesIO()
    book=calendar_book()
    if alternate:
        book.remove(book.active)
        grid=book.create_sheet("ТО вентиляции")
        grid.append(["Система","Вентиляция"])
        grid.append(["Вид ТО","Длительность, мин","Работа","Периодичность",*range(1,32)])
        grid.append(["ТО1",20,"Осмотр","2 раза в сутки","день ночь"])
        grid.append(["ТО2",45,"Замер","Ежемесячно","ТО2","ТО2"])
        grid.append(["ТО2",None,"Нет нормы","Еженедельно","ТО2"])
        for row in book.worksheets[0]:
            if row[0].value=="Единица E":
                row[0].value="Единица B"
                row[1].value="минуты"
    book.save(stream)
    item,=register(uuid4(),[("test.xlsx",stream.getvalue())])
    path=BASE+"/"+item["analysis_id"]
    with engine.connect() as c:
        before=set(c.scalars(text("SELECT operation_template_id FROM operation_templates WHERE site_id=:site"),ids))
        assert len(before)==3
        assert c.scalar(text("SELECT count(DISTINCT system_id) FROM operation_templates WHERE site_id=:site"),ids)==1
        assert not c.scalar(text("SELECT count(*) FROM work_orders WHERE site_id=:site"),ids)
    preview=admin.chief.get(path+"/source-calendar").json()["calendar"]
    assert {t["operation_id"] for t in preview["tasks"]+preview["excluded"]}==set(map(str,before))
    schedulable={t["operation_id"] for t in preview["tasks"]}
    assert len(schedulable)==2 and not preview["excluded"][0]["readiness"]["load"]
    if alternate:
        assert preview["excluded"][0]["windows"]==[[1,1]]
        assert preview["fields"]["duration"]=="B" and preview["fields"]["unit"]=="minutes"
    assert process(engine,claim(engine,site_id=ids["site"]),workbook_site[1].state.models)
    with engine.connect() as c:
        assert c.scalar(text("SELECT count(*) FROM site_source_operations WHERE site_id=:site"),ids)==3
    api=path+"/training-plan"
    if alternate:
        model=admin.chief.get(path+"/source-calendar").json()["calendar"]
        assert model["system"]=="Вентиляция" and model["minutes"]==85
        assert model["excluded"][0]["title"]=="Нет нормы"
        assert model["tasks"][0]["source"]=="B3:B3"
        items=admin.chief.get(path+"/clarifications").json()["items"]
        duration=next(c for c in items if c["kind"]=="duration")
        resolved=admin.chief.post(path+"/clarifications/"+duration["id"].replace(":","%3A"),
                                  json=dict(action="confirm",option="Указать длительность",value="10",
                                            unit="minutes",rows=duration["affected_rows"],
                                            request_id=str(uuid4())))
        assert resolved.status_code==200,resolved.text
        schedulable={t["operation_id"] for t in admin.chief.get(path+"/source-calendar").json()["calendar"]["tasks"]}
        assert len(schedulable)==3
    for rev,action in enumerate(["calculate","approve","release","assign"]):
        cmd=dict(action=action,expected_revision=rev,request_id=str(uuid4()))
        if action=="assign":
            cmd["roster_key"]=admin.chief.get(api).json()["roster_key"]
            assert admin.chief.post(api,json=dict(cmd,roster_key="0"*64)).status_code==409
        r=admin.chief.post(api,json=cmd)
        assert r.status_code==200,r.text
        jobs=admin.chief.get(api).json()["jobs"]
        assert {j["operation_id"] for j in jobs}==schedulable
    assert admin.chief.post(api,json=cmd).json()==r.json()
    assert admin.chief.post(api,json=dict(cmd,request_id=str(uuid4()))).status_code==409
    assert admin.chief.post(api,json=dict(action="revise",expected_revision=4,request_id=str(uuid4()))).status_code==409
    book.active["A1"]="Changed"
    replacement=BytesIO()
    book.save(replacement)
    content=replacement.getvalue()
    with engine.begin() as c:
        c.execute(text("""INSERT INTO source_workbook_versions(site_id,book_id,version,sha256,content,created_by)
            VALUES (:site,:book,2,:sha,:content,:chief)"""),
            dict(ids,book=item["book_id"],sha=sha256(content).hexdigest(),content=content))
    assert admin.chief.post(api,json=cmd).json()==r.json()
    with engine.connect() as c:
        assert c.scalar(text("SELECT count(*) FROM work_orders WHERE site_id=:site"),ids)==(4 if alternate else 3)
        assert set(c.scalars(text("SELECT operation_snapshot->>'operation_template_id' FROM work_orders WHERE site_id=:site"),ids))==schedulable
        assert c.scalar(text("SELECT count(*) FROM operation_templates WHERE site_id=:site"),ids)==3
        assert not c.scalar(text("SELECT count(*) FROM equipment WHERE site_id=:site"),ids)
        task=str(c.scalar(text("SELECT work_order_id FROM work_orders WHERE site_id=:site ORDER BY planned_start_at LIMIT 1"),ids))
    url=PREFIX+"/tasks/"+task
    with closing(workbook_site[3](workers[1]+"@example.test")) as other:
        assert other.post(url+"/start",json={"expected_revision":1}).status_code in (403,404)
    with closing(workbook_site[3](workers[0]+"@example.test")) as person:
        with engine.begin() as c:
            c.execute(text("DELETE FROM training_site_workers WHERE site_id=:site AND slot=1"),ids)
        assert person.post(url+"/start",json={"expected_revision":1}).status_code==409
        with engine.begin() as c:
            c.execute(text("INSERT INTO training_site_workers(site_id,slot,user_id) VALUES (:site,1,:worker)"),
                      dict(ids,worker=workers[0]))
        r=person.post(url+"/start",json={"expected_revision":1})
        assert r.status_code==200,r.text
        data=r.json()
        check=data["execution"]["checklist"][0]
        r=person.put(url+"/report",json=dict(expected_revision=data["task"]["revision"],
            narrative="Учебная проверка завершена",answers={check["id"]:"done"},readings=[]))
        assert r.status_code==200,r.text
        r=person.post(url+"/submit",json=dict(expected_revision=r.json()["task"]["revision"]))
        assert r.status_code==200,r.text
        data=r.json()
    r=admin.chief.post(url+"/review",json=dict(expected_revision=data["task"]["revision"],
        execution_id=data["execution"]["id"],verdict="accepted",reason="Учебный отчёт проверен"))
    assert r.status_code==200,r.text
    assert r.json()["task"]["state"]=="accepted"


@pytest.mark.parametrize("stop",[False,True])
@pytest.mark.parametrize("managed",[True],indirect=True)
def test_calendar_without_assets_respects_source_windows_and_undo(registration,workbook_site,stop,managed):
    register,engine,admin,ids=registration
    book=calendar_book()
    s=book.active
    stream=BytesIO()
    book.save(stream)
    item,=register(uuid4(),[("calendar.xlsx",stream.getvalue())])
    path=BASE+"/"+item["analysis_id"]
    assert admin.chief.get(path+"/source-calendar").status_code==200
    job_claim=claim(engine,site_id=ids["site"])
    result=admin.chief.get(path+"/source-calendar")
    assert result.status_code==200,result.text
    plan=result.json()["calendar"]
    assert plan["count"]==3 and plan["minutes"]==99.6 and plan["capacity"]==880
    assert [d["minutes"] for d in plan["days"][:2]]==[39.6,60]
    assert plan["days"][1]["jobs"][0]["window"]==[1,2]
    assert plan["excluded"][0]["row"]==7
    api=path+"/training-plan"
    from tests.backend.test_portfolio_plans import active_counts
    before=active_counts(engine)
    def command(action,rev,**options):
        return dict(action=action,expected_revision=rev,request_id=str(uuid4()),**options)
    if not stop:
        assert admin.chief.post(api,json=command("resync",0)).status_code==409
        assert admin.chief.get(api).json()["revision"]==0
    create=command("calculate",0)
    r=admin.chief.post(api,json=create)
    assert r.status_code==200
    assert admin.chief.get(path).json()["state"]=="running"
    if stop:
        revision=admin.chief.get(path).json()["revision"]
        assert admin.chief.post(path+"/cancel",json=dict(request_id=str(uuid4()),expected_revision=revision)).status_code==200
        assert admin.chief.get(api+"?revision=1").json()["stopped"]
        assert admin.chief.get(api+"/export.xlsx?revision=1").status_code==200
        assert admin.chief.post(api,json=command("approve",1)).status_code==409
        return
    assert process(engine,job_claim,workbook_site[1].state.models)
    assert r.status_code==200,r.text
    assert admin.chief.post(api,json=create).json()==r.json()
    result=admin.chief.get(api).json()
    assert result["revision"]==1 and len(result["jobs"])==3
    comparison=admin.chief.get(api,params={"revision":1,"capacity_minutes":60}).json()["comparison"]
    assert comparison["feasible"] and comparison["peak"]==60
    assert comparison["minutes"]==100 and comparison["excluded"]==1
    tighter=admin.chief.get(api,params={"revision":1,"capacity_minutes":59}).json()["comparison"]
    assert tighter["feasible"] is False and tighter["peak"] is None
    assert admin.chief.get(api).json()==result
    job=next(j for j in result["jobs"] if j["period"]=="день")
    assert admin.chief.post(api,json=command("move",1,job_id=job["id"],day=2,time="09:00")).status_code==409
    assert admin.chief.post(api,json=command("rebalance_move",1,job_id=job["id"],day=3,time="09:00")).status_code==409
    assert admin.chief.post(api,json=command("move",1,job_id=job["id"],day=1,time="10:45")).status_code==200
    edited=next(j for j in admin.chief.get(api).json()["jobs"] if j["id"]==job["id"])
    assert edited["locked"] and edited["start"]=="2027-01-01T10:45" and edited["end"]=="2027-01-01T11:05"
    assert admin.chief.post(api,json=command("approve",1)).status_code==409
    assert admin.chief.post(api,json=command("release",2)).status_code==409
    assert admin.chief.post(api,json=command("approve",2)).status_code==200
    release=command("release",3)
    assert admin.chief.post(api,json=release).status_code==200
    assert admin.chief.post(api,json=command("assign",4)).status_code==409
    assert admin.chief.post(api,json=release).status_code==200
    issued=admin.chief.get(api).json()
    assert issued["order_count"]==len({j["order"] for j in issued["jobs"]})==3
    summary=admin.chief.get(BASE+"?training=true").json()
    assert summary["total"]==1
    saved,=summary["items"]
    assert saved["revision"]==4 and saved["order_count"]==3 and saved["month"]=="2027-01"
    assert saved["analysis_id"]==item["analysis_id"] and "jobs" not in saved
    assert len(issued["history"])==4 and active_counts(engine)==before
    assert admin.chief.get(api+"?revision=1").json()["order_count"]==0
    assert admin.chief.get(api+"/export.xlsx?revision=4").content.startswith(b"PK")
    s["B5"]="Revised"
    updated=BytesIO()
    book.save(updated)
    content=updated.getvalue()
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO source_workbook_versions(site_id,book_id,version,sha256,content,created_by)
            VALUES (:site,:book,2,:sha,:content,:chief)"""),
            dict(ids,book=item["book_id"],sha=sha256(content).hexdigest(),content=content))
    assert admin.chief.get(api+"?revision=1").json()["replaced"]
    assert admin.chief.get(api+"/export.xlsx?revision=4").status_code==200
    assert admin.chief.post(api,json=command("revise",4)).status_code==409
    revision=admin.chief.get(path).json()["revision"]
    assert admin.chief.post(path+"/undo",json=dict(request_id=str(uuid4()),expected_revision=revision)).status_code==200
    assert admin.chief.get(path+"/source-calendar").status_code==409
    assert admin.chief.get(api).status_code==409
    assert admin.chief.get(BASE+"?training=true").json()["items"]==[]

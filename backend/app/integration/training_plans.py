"""Versioned training snapshots. No production publication or personnel endpoints."""
import json
from typing import Literal
from uuid import UUID

from fastapi import Depends,HTTPException,Query,Response
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import text

from app.catalog_excel import write_workbook
from app.scheduling.training_plan import optimize,validate
from .management import _audit,_edit
from .workbooks import require_editor
from .training_dispatch import dispatch,roster,fingerprint
from .source_operations import bind_registry


class TrainingCommand(BaseModel):
    model_config=ConfigDict(extra="forbid")
    action: Literal["calculate","move","unlock","approve","release","revise","assign"]
    roster_key: str|None=Field(None,pattern="^[a-f0-9]{64}$")
    expected_revision: int=Field(ge=0,strict=True)
    request_id: UUID
    job_id: str|None=Field(None,pattern="^[a-f0-9]{20}$")
    day: int|None=Field(None,ge=1,le=31,strict=True)
    time: str|None=Field(None,pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


def _version(v,analysis_id,revision=None):
    saved=v.session.scalar(text("""SELECT snapshot FROM training_plan_versions
        WHERE site_id=:site AND analysis_id=:id AND (CAST(:rev AS integer) IS NULL OR revision=:rev)
        ORDER BY revision DESC LIMIT 1"""),dict(site=v.principal.site_id,id=analysis_id,rev=revision))
    if not saved and revision is not None:
        raise HTTPException(404,"Версия учебного плана не найдена.")
    return saved


def receipt(plan):
    return {key:plan[key] for key in ("revision","state","order_count","analysis_id","action","request_id")}


def _change(calendar,old,cmd,analysis_id):
    action=cmd.action
    state=old["state"] if old else "empty"
    if (old["revision"] if old else 0)!=cmd.expected_revision:
        raise HTTPException(409,"План уже изменён. Откройте последнюю версию.")
    allowed={"empty":{"calculate"},"draft":{"calculate","move","unlock","approve"},
             "approved":{"release","revise"},"released":{"revise","assign"}}
    if old and old.get("action")=="assign":
        raise HTTPException(409,"Задания уже переданы исполнителям.")
    if action not in allowed[state]:
        raise HTTPException(409,"Действие недоступно на этом этапе учебного плана.")
    if (bool(cmd.job_id)!=(action in ("move","unlock")) or (cmd.day is not None)!=(action=="move")
            or (cmd.time is not None)!=(action=="move")):
        raise HTTPException(422,"Проверьте работу, смену и время переноса.")
    jobs=old["jobs"] if old else []
    change=None
    if action=="calculate":
        jobs,loads=optimize(calendar,jobs)
    else:
        if action in ("move","unlock"):
            job=next((j for j in jobs if j["id"]==cmd.job_id),None)
            if not job:
                raise HTTPException(409,"Работа не принадлежит выбранной версии.")
            change=dict(row=job["row"],previous=job["start"],id=job["id"])
            job["locked"]=action=="move"
            if action=="move":
                hour,minute=map(int,cmd.time.split(":"))
                job.update(day=cmd.day,offset=((hour-8)%24)*60+minute)
        jobs,loads=validate(calendar,jobs)
        if change:
            change["current"]=job["start"]
    revision=cmd.expected_revision+1
    for i,job in enumerate(jobs,1):
        if action!="assign":
            job.pop("order",None)
        if action=="release":
            job["order"]=f"УЧ-{str(analysis_id)[:8]}-{revision}-{i:03}"
    return dict(analysis_id=str(analysis_id),revision=revision,action=action,request_id=str(cmd.request_id),
                state={"approve":"approved","release":"released","assign":"released"}.get(action,"draft"),
                source_sha256=calendar["sha256"],month=calendar["month"],jobs=jobs,loads=loads,
                order_count=len(jobs) if action in ("release","assign") else 0,change=change)


def register_training(app,views,path,preview):
    def calendar(v,analysis_id,response):
        plan=preview(analysis_id,response,v)["calendar"]
        if not plan or not plan.get("training"):
            raise HTTPException(409,"Нужны учебные смены с условным составом и фондом.")
        return plan

    @app.get(path)
    def read_training(analysis_id:UUID,response:Response,revision:int|None=Query(None,ge=1),v=Depends(views)):
        source=calendar(v,analysis_id,response)
        plan=_version(v,analysis_id,revision)
        history=v.session.execute(text("""SELECT revision,created_at,snapshot->>'action' AS action
            FROM training_plan_versions WHERE site_id=:site AND analysis_id=:id
            ORDER BY revision DESC LIMIT 100"""),dict(site=v.principal.site_id,id=analysis_id)).mappings().all()
        return dict(plan or dict(revision=0,state="empty",jobs=[],loads=[],order_count=0),
                    history=history,replaced=source["replaced"],stopped=source["stopped"],
                    roster_key=fingerprint(roster(v)))

    @app.post(path)
    def save_training(analysis_id:UUID,command:TrainingCommand,response:Response,v=Depends(views)):
        require_editor(v)
        params=dict(site=v.principal.site_id,id=analysis_id,actor=v.principal.user_id,key=command.request_id)
        intent=dict(analysis_id=str(analysis_id),**command.model_dump(mode="json"))
        if not command.roster_key:
            intent.pop("roster_key")
        with _edit(v,roles=("chief_engineer",),exact_roles=True,permission="edit_plan"):
            v.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                              dict(key=f"training:{params['site']}:{params['actor']}:{command.request_id}"))
            # Match workbook replacement's row lock before reading the latest version.
            v.session.execute(text("""SELECT b.book_id FROM source_workbooks b
                JOIN workbook_analysis_runs r USING(site_id,book_id)
                WHERE b.site_id=:site AND r.analysis_id=:id FOR UPDATE OF b"""),params)
            v.session.execute(text("""SELECT analysis_id FROM workbook_analysis_runs
                WHERE site_id=:site AND analysis_id=:id FOR UPDATE"""),params)
            source=calendar(v,analysis_id,response)
            previous=v.session.execute(text("""SELECT intent,snapshot FROM training_plan_versions
                WHERE site_id=:site AND actor_id=:actor AND request_id=:key"""),params).mappings().first()
            if previous:
                if previous["intent"]!=intent:
                    raise HTTPException(409,"Ключ повтора уже использован.")
                return receipt(previous["snapshot"])
            if source["stopped"]:
                raise HTTPException(409,"Анализ остановлен. Сохранённый план доступен только для чтения.")
            if source["replaced"]:
                raise HTTPException(409,"Исходная книга заменена. Сохранённые версии доступны только для чтения.")
            bind_registry(v.session,params,source,lock=True)
            result=_change(source,_version(v,analysis_id),command,analysis_id)
            if command.action=="assign":
                dispatch(v,source,result,command.roster_key)
            v.session.execute(text("""INSERT INTO training_plan_versions
                (site_id,analysis_id,revision,actor_id,request_id,intent,snapshot)
                VALUES (:site,:id,:rev,:actor,:key,CAST(:intent AS jsonb),CAST(:snapshot AS jsonb))"""),
                dict(params,rev=result["revision"],intent=json.dumps(intent),snapshot=json.dumps(jsonable_encoder(result))))
            _audit(v,"training_plan_versions",analysis_id,command.action,receipt(result))
            return receipt(result)

    @app.get(path+"/export.xlsx")
    def export_training(analysis_id:UUID,response:Response,revision:int=Query(ge=1),v=Depends(views)):
        source=calendar(v,analysis_id,response)
        plan=_version(v,analysis_id,revision)
        rows=[["Учебный график — не производственное задание",source["month"],"Версия",revision,plan["state"]],
              ["Смена","Сотрудник","Начало","Окончание","Вид","Работа","Проход","Минуты Excel",
               "Занято, мин","Строка","Точки","Окно","Закреплено","Учебный наряд","ID"]]
        for j in plan["jobs"]:
            rows.append([j["day"],j["worker"],j["start"],j["end"],j["kind"],j["title"],j["period"],
                         j["minutes"],j["duration"],j["row"],", ".join(map(str,j.get("points",[]))),
                         "–".join(map(str,j["window"])),"да" if j["locked"] else "нет",j.get("order"),j["id"]])
        loads=[["Дата начала","Сотрудник","Занято, мин","Фонд ТО","Резерв"]]+[
            [d["date"],d["worker"],load,source["capacity"],source["reserve"]] for d,load in zip(source["days"],plan["loads"])]
        info=[["SHA-256",source["sha256"]],["Версия XLSX",source["book_version"]],
              ["Источник","Анализ остановлен" if source["stopped"] else "Заменён, только просмотр" if source["replaced"] else "Исходная версия"],
              ["Лист",source["source"]],["Часовой пояс",source["timezone"]],
              ["Учебное допущение","День 08–20, ночь 20–08. Физические окна не подтверждены."],
              *[[note] for note in source["review"]],["Строка","Не включено","Причина"],
              *[[t["row"],t["title"],t["reason"]] for t in source["excluded"]]]
        sheets={"График":rows,"Смены":loads,"Основание":info}
        if plan["state"]=="released":
            tasks={t["row"]:t for t in source["tasks"]}
            orders=[["Учебный наряд","Условный сотрудник","Начало","Окончание","Задание","Точки и проверки","Статус"]]
            for job in plan["jobs"]:
                parts=tasks[job["row"]]["parts"]
                detail="\n".join(f"{p['row']}. {p['title']}" for p in parts
                                 if not job.get("points") or p["row"] in job["points"])
                orders.append([job["order"],job["worker"],job["start"],job["end"],job["title"],detail,
                               "Выдан учебному исполнителю" if plan["action"]=="assign" else "Учебный · без отправки исполнителю"])
            sheets["Учебные наряды"]=orders
        return Response(write_workbook(sheets),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Cache-Control":"private, no-store","Content-Disposition":f'attachment; filename="training-{plan["month"]}-v{revision}.xlsx"'})

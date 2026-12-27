"""Versioned training snapshots. No production publication or personnel endpoints."""
import json
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import Depends, HTTPException, Query, Response
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app.scheduling.training_plan import (
    InfeasibleSchedule,
    basis_sha256,
    optimize,
    optimize_partial,
    per_worker_loads,
    validate,
    worker_slots,
)

from .management import _audit, _edit
from .source_operations import (
    backfill_school_registry,
    bind_registry,
    reconfigure_scenario,
)
from .site_schedule_load import attach_site_busy, build_site_total_load, collect_site_occupancy
from .training_dispatch import dispatch, fingerprint, roster
from .training_order_replacement import inspect_previous_orders, public_previous_orders
from .training_plan_export import build_export_workbook
from .workbooks import require_editor


class TrainingCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["calculate", "move", "rebalance_move", "unlock", "approve", "release", "revise", "assign", "configure", "resync", "resync_preview"]
    roster_key: str | None = Field(None, pattern="^[a-f0-9]{64}$")
    expected_revision: int = Field(ge=0, strict=True)
    request_id: UUID
    job_id: str | None = Field(None, pattern="^[a-f0-9]{20}$")
    day: int | None = Field(None, ge=1, le=31, strict=True)
    time: str | None = Field(None, pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    worker: int | None = Field(None, ge=1, strict=True)
    scenario_year: int | None = Field(None, ge=2000, le=2200, strict=True)
    shift_hours: float | None = Field(None, gt=0, le=24)
    to_share: float | None = Field(None, gt=0, le=1)
    replace_previous_orders: bool = False


def _version(v, analysis_id, revision=None):
    saved = v.session.scalar(text("""SELECT snapshot FROM training_plan_versions
        WHERE site_id=:site AND analysis_id=:id AND (CAST(:rev AS integer) IS NULL OR revision=:rev)
        ORDER BY revision DESC LIMIT 1"""), {"site": v.principal.site_id, "id": analysis_id, "rev": revision})
    if not saved and revision is not None:
        raise HTTPException(404, "Версия учебного плана не найдена.")
    return saved


def receipt(plan):
    out = {key: plan[key] for key in ("revision", "state", "order_count", "analysis_id", "action", "request_id")}
    if "superseded_orders" in plan:
        out["superseded_orders"] = plan["superseded_orders"]
    return out


def _append_source_issues(calendar, unplaced):
    current_sheet = calendar.get("source")
    already = {(item.get("row"), item.get("id")) for item in unplaced}
    for op in calendar.get("excluded") or []:
        if (op.get("sheet") or current_sheet) != current_sheet:
            continue
        if not op.get("reason") or not (op.get("marks") or op.get("windows")):
            continue
        row = op.get("row")
        if (row, None) in already:
            continue
        unplaced.append({
            "id": f"source-{row}", "row": row, "title": op.get("title"), "kind": op.get("kind"),
            "minutes": op.get("minutes"), "period": "окно" if op.get("windows") else "день",
            "window": op.get("windows") or None, "day": None, "reason_code": "source_issue",
            "reason": f"Строка не включена в расчёт: {op['reason']}",
        })
    return unplaced


def _change(calendar, old, cmd, analysis_id):
    action = cmd.action
    state = old["state"] if old else "empty"
    if (old["revision"] if old else 0) != cmd.expected_revision:
        raise HTTPException(409, "План уже изменён. Откройте последнюю версию.")
    allowed = {
        "empty": {"calculate", "configure"},
        "draft": {"calculate", "configure", "move", "rebalance_move", "unlock", "approve"},
        "approved": {"release", "revise", "rebalance_move"},
        "released": {"revise", "assign", "rebalance_move"},
    }
    if old and old.get("action") == "assign" and action != "rebalance_move":
        raise HTTPException(409, "Задания уже переданы исполнителям.")
    if action not in allowed[state]:
        raise HTTPException(409, "Действие недоступно на этом этапе учебного плана.")
    current_basis = basis_sha256(calendar)
    stale_basis = bool(old and old.get("basis_sha256") != current_basis)
    if action not in ("calculate", "configure", "revise") and stale_basis:
        raise HTTPException(409, "Исходный календарь или уточнения изменились. Создайте новый черновик («Исправить») и выполните расчёт заново.")
    if action in ("approve", "release", "assign") and old and old.get("unplaced"):
        rows = ", ".join(str(item.get("row")) for item in old["unplaced"][:20])
        raise HTTPException(409, "Есть неразмещённые работы (строки " + rows + "). "
                                 "Исправьте длительность, фонд или состав и повторите расчёт.")
    if (bool(cmd.job_id) != (action in ("move", "rebalance_move", "unlock")) or (cmd.day is not None) != (action in ("move", "rebalance_move"))
            or (cmd.time is not None) != (action in ("move", "rebalance_move"))):
        raise HTTPException(422, "Проверьте работу, смену и время переноса.")
    if action != "configure" and any(v is not None for v in (cmd.scenario_year, cmd.shift_hours, cmd.to_share)):
        raise HTTPException(422, "Сценарные параметры передаются только с действием configure.")
    if action == "configure" and all(v is None for v in (cmd.scenario_year, cmd.shift_hours, cmd.to_share)):
        raise HTTPException(422, "Укажите хотя бы один сценарный параметр (год, фонд смены или долю ТО).")
    if cmd.worker is not None and action not in ("move", "rebalance_move"):
        raise HTTPException(422, "Сотрудник указывается только при переносе работы.")
    if cmd.replace_previous_orders and action != "assign":
        raise HTTPException(422, "Флаг замены предыдущих нарядов (replace_previous_orders) доступен только для действия assign.")
    jobs = [dict(j) for j in old["jobs"]] if old else []
    change = None
    moved_job = None
    unplaced = list(old.get("unplaced") or []) if old else []
    if action in ("calculate", "configure"):
        jobs, loads, unplaced = optimize_partial(calendar, jobs)
        unplaced = _append_source_issues(calendar, unplaced)
    elif action == "revise" and stale_basis:
        jobs, loads, unplaced = optimize_partial(calendar, [])
        unplaced = _append_source_issues(calendar, unplaced)
    else:
        if action in ("move", "rebalance_move", "unlock"):
            job = next((j for j in jobs if j["id"] == cmd.job_id), None)
            if not job:
                raise HTTPException(409, "Работа не принадлежит выбранной версии.")
            change = {"row": job["row"], "previous": job["start"], "id": job["id"]}
            job["locked"] = action in ("move", "rebalance_move")
            if action in ("move", "rebalance_move"):
                hour, minute = map(int, cmd.time.split(":"))
                job.update(day=cmd.day, offset=((hour - 8) % 24) * 60 + minute)
                if cmd.worker is not None:
                    job["worker"] = cmd.worker
                moved_job = job
        jobs, loads = validate(calendar, jobs)
        if change:
            change["current"] = job["start"]
    revision = cmd.expected_revision + 1
    preserve_assigned = action == "rebalance_move" and bool(old and old.get("action") == "assign")
    preserve_released = action == "rebalance_move" and state == "released"
    for i, job in enumerate(jobs, 1):
        if action not in ("assign", "rebalance_move"):
            job.pop("order", None)
        if action == "release":
            job["order"] = f"НР-{calendar['month']}-{i:03}"
    effective_action = "assign" if preserve_assigned else action
    effective_state = (
        state if action == "rebalance_move"
        else {"approve": "approved", "release": "released", "assign": "released"}.get(action, "draft")
    )
    effective_order_count = (
        old.get("order_count", len(jobs)) if preserve_released
        else (len(jobs) if action in ("release", "assign") else 0)
    )
    snapshot = {
        "analysis_id": str(analysis_id),
        "revision": revision,
        "action": effective_action,
        "request_id": str(cmd.request_id),
        "state": effective_state,
        "source_sha256": calendar["sha256"],
        "month": calendar["month"],
        "jobs": jobs,
        "loads": loads,
        "workers": worker_slots(calendar),
        "worker_loads": per_worker_loads(calendar,jobs),
        "order_count": effective_order_count,
        "change": change,
        "unplaced": unplaced,
        "basis_sha256": basis_sha256(calendar),
    }
    if moved_job is not None:
        snapshot["_moved_job_id"] = moved_job["id"]
    return snapshot


def _attach_worker_availability(v, plan):
    days = plan.get("days") or []
    tz_name = plan.get("timezone")
    if not days or not tz_name:
        return plan
    workers = roster(v)
    if not workers:
        return plan
    slot_by_user = {uid: slot for slot, uid in workers.items()}
    zone = ZoneInfo(tz_name)
    first_shift = datetime.fromisoformat(days[0]["date"] + "T08:00").replace(tzinfo=zone)
    last_shift_end = datetime.fromisoformat(days[-1]["date"] + "T08:00").replace(tzinfo=zone) + timedelta(hours=24)
    rows = v.session.execute(text("""
        SELECT user_id, starts_at, ends_at
        FROM availability_slots
        WHERE site_id = :site
          AND is_active
          AND user_id = ANY(:uids)
          AND status IN ('unavailable', 'sick', 'vacation', 'day_off', 'absent')
          AND starts_at < :end_at
          AND ends_at > :start_at
    """), {"site": v.principal.site_id, "uids": list(slot_by_user.keys()), "start_at": first_shift, "end_at": last_shift_end}).all()
    if not rows:
        return plan
    by_day = {}
    for idx, day_info in enumerate(days):
        d_start = datetime.fromisoformat(day_info["date"] + "T08:00").replace(tzinfo=zone)
        d_end = d_start + timedelta(hours=24)
        unavail = set()
        for uid, s_at, e_at in rows:
            if s_at < d_end and e_at > d_start:
                slot = slot_by_user.get(uid)
                if slot is not None:
                    unavail.add(slot)
        if unavail:
            by_day[idx] = sorted(unavail)
    if not by_day:
        return plan
    updated_days = [
        (dict(d, unavailable_workers=by_day[idx]) if idx in by_day else d)
        for idx, d in enumerate(days)
    ]
    return dict(plan, days=updated_days)


def register_training(app, views, path, preview):
    def calendar(v, analysis_id, response, *, allow_undone_history=False):
        plan = preview(analysis_id, response, v, allow_undone_history=allow_undone_history)["calendar"]
        if not plan or not plan.get("training"):
            raise HTTPException(409, "Нужны учебные смены с условным составом и фондом.")
        return _attach_worker_availability(v, plan)

    @app.get(path)
    def read_training(analysis_id: UUID, response: Response, revision: int | None = Query(None, ge=1),
                      capacity_minutes: int | None = Query(None, ge=1, le=1440), v=Depends(views)):  # noqa: B008
        source = calendar(v, analysis_id, response, allow_undone_history=revision is not None)
        plan = _version(v, analysis_id, revision)
        if capacity_minutes is not None:
            if not plan or source["stopped"] or source["replaced"] or plan["revision"]!=_version(v,analysis_id)["revision"]:
                raise HTTPException(409,"Для сравнения откройте последнюю действующую версию расчёта.")
            if capacity_minutes+source["reserve"]>1440:
                raise HTTPException(422,"Фонд ТО вместе с резервом превышает длительность смены.")
            baseline_worker_loads=plan.get("worker_loads") or per_worker_loads(source,plan["jobs"])
            baseline_peak=max((max(row) for row in baseline_worker_loads if row),default=max(plan["loads"] or [0]))
            comparison={"capacity": capacity_minutes, "baseline": source["capacity"], "baseline_peak": baseline_peak,
                            "minutes": sum(plan["loads"]),"excluded": len(source["excluded"]),"peak": None,"feasible": False}
            try:
                tightened=dict(source,capacity=capacity_minutes)
                jobs, loads = optimize(tightened,plan["jobs"])
            except InfeasibleSchedule as exc:
                comparison["reason"]=exc.detail
            else:
                if {j["id"] for j in jobs}!={j["id"] for j in plan["jobs"]}:
                    raise HTTPException(409,"Изменился состав заданий. Обновите расчёт.")
                worker_loads=per_worker_loads(tightened,jobs)
                comparison.update(feasible=True,peak=max((max(row) for row in worker_loads if row),default=0),
                                  loads=loads,worker_loads=worker_loads)
            return {"revision": plan["revision"],"comparison": comparison}
        history = v.session.execute(text("""SELECT revision,created_at,snapshot->>'action' AS action
            FROM training_plan_versions WHERE site_id=:site AND analysis_id=:id
            ORDER BY revision DESC LIMIT 100"""), {"site": v.principal.site_id, "id": analysis_id}).mappings().all()
        previous_orders = public_previous_orders(
            inspect_previous_orders(v.session, v.principal.site_id, analysis_id, source.get("source"), lock=False)
        )
        occupancy = collect_site_occupancy(v, analysis_id, source)
        site_load = build_site_total_load(source, plan, occupancy)
        return dict(
            plan or {"revision": 0, "state": "empty", "jobs": [], "loads": [], "workers": worker_slots(source),
                         "worker_loads": [], "order_count": 0, "unplaced": []},
            history=history,
            replaced=source["replaced"],
            stopped=source["stopped"],
            roster_key=fingerprint(roster(v)),
            workers=worker_slots(source),
            worker_labels={str(item["slot"]):item["name"] for item in source.get("workers") or []},
            previous_orders=previous_orders,
            site_load=site_load,
        )

    @app.post(path)
    def save_training(analysis_id: UUID, command: TrainingCommand, response: Response, v=Depends(views)):  # noqa: B008
        require_editor(v)
        if command.replace_previous_orders and command.action != "assign":
            raise HTTPException(422, "Флаг замены предыдущих нарядов (replace_previous_orders) доступен только для действия assign.")
        params = {"site": v.principal.site_id, "id": analysis_id, "actor": v.principal.user_id, "key": command.request_id}
        intent = dict(analysis_id=str(analysis_id), **command.model_dump(mode="json", exclude_none=True))
        for required_key in ("action", "expected_revision", "request_id", "job_id", "day", "time"):
            if required_key not in intent:
                intent[required_key] = getattr(command, required_key)
                if isinstance(intent[required_key], UUID):
                    intent[required_key] = str(intent[required_key])
        with _edit(v, roles=("chief_engineer",), exact_roles=True, permission="edit_plan"):
            v.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                              {"key": f"training:{params['site']}:{params['actor']}:{command.request_id}"})
            # Acquire catalog:{site} BEFORE workbook/analysis row locks to match undo_import and document_worker.
            v.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                              {"key": f"catalog:{params['site']}"})
            # Match workbook replacement's row lock before reading the latest version.
            v.session.execute(text("""SELECT b.book_id FROM source_workbooks b
                JOIN workbook_analysis_runs r USING(site_id,book_id)
                WHERE b.site_id=:site AND r.analysis_id=:id FOR UPDATE OF b"""), params)
            v.session.execute(text("""SELECT analysis_id FROM workbook_analysis_runs
                WHERE site_id=:site AND analysis_id=:id FOR UPDATE"""), params)
            previous = v.session.execute(text("""SELECT intent,snapshot FROM training_plan_versions
                WHERE site_id=:site AND actor_id=:actor AND request_id=:key"""), params).mappings().first()
            if previous:
                if previous["intent"] != intent:
                    raise HTTPException(409, "Ключ повтора уже использован.")
                return receipt(previous["snapshot"])
            if command.action in {"approve", "release", "assign", "resync", "rebalance_move"}:
                training = v.session.scalar(text(
                    "SELECT is_training FROM sites WHERE site_id=:site AND is_active FOR SHARE"), params)
                if not training and (command.action != "rebalance_move" or v.session.scalar(text("""
                    SELECT EXISTS (SELECT 1 FROM training_plan_versions WHERE site_id=:site AND analysis_id=:id
                    AND snapshot->>'action'='assign')"""), params)):
                    raise HTTPException(409, "План с условными сменами доступен только для предварительного расчёта. "
                                             "Для выпуска нужны подтверждённые смены и исполнители объекта.")
            # Backfill missing 064->065 registry links on pre-065 drafts before locking and validating bindings.
            backfill_school_registry(v, analysis_id, _locked=True)
            source = calendar(v, analysis_id, response)
            if source["stopped"]:
                raise HTTPException(409, "Анализ остановлен. Сохранённый план доступен только для чтения.")
            if source["replaced"]:
                raise HTTPException(409, "Исходная книга заменена. Сохранённые версии доступны только для чтения.")
            old_version = _version(v, analysis_id)
            if command.action == "configure":
                current_cfg = dict(source.get("scenario") or {})
                if not current_cfg.get("unconfirmed"):
                    raise HTTPException(409, "Параметры смены заданы непосредственно в книге Excel.")
                if (old_version["revision"] if old_version else 0) != command.expected_revision:
                    raise HTTPException(409, "План уже изменён. Откройте последнюю версию.")
                if old_version and (old_version.get("action") == "assign" or old_version["state"] not in ("draft",)):
                    raise HTTPException(409, "Сценарные параметры можно менять только до согласования плана.")
                if command.scenario_year is not None:
                    current_cfg["year"] = command.scenario_year
                if command.shift_hours is not None:
                    current_cfg["shift_hours"] = str(command.shift_hours)
                if command.to_share is not None:
                    current_cfg["to_share"] = str(command.to_share)
                reconfigure_scenario(v, analysis_id, current_cfg)
                source = calendar(v, analysis_id, response)
            occupancy = collect_site_occupancy(v, analysis_id, source)
            source = attach_site_busy(source, occupancy)
            if command.action == "resync_preview":
                preview_jobs, _ = optimize(source, [])
                return {
                    "preview": True,
                    "analysis_id": str(analysis_id),
                    "month": source["month"],
                    "will_cancel": 0,
                    "will_create": 0,
                    "draft_jobs": len(preview_jobs),
                    "excluded": len(source["excluded"]),
                    "tasks_count": len(source.get("tasks") or []),
                }
            bind_registry(v.session, params, source, lock=True)
            result = _change(source, old_version, command, analysis_id)
            moved_job_id = result.pop("_moved_job_id", None)
            if command.action == "assign":
                result["superseded_orders"] = dispatch(
                    v,
                    source,
                    result,
                    command.roster_key,
                    replace_previous_orders=command.replace_previous_orders,
                )
            elif command.action == "rebalance_move" and old_version and old_version.get("action") == "assign" and moved_job_id:
                moved = next((j for j in result["jobs"] if j["id"] == moved_job_id), None)
                task_id = moved.get("task_id") if moved else None
                if task_id:
                    wo = v.session.execute(text("""
                        SELECT work_order_id, status, operation_snapshot
                        FROM work_orders
                        WHERE site_id=:site AND work_order_id=CAST(:wo_id AS uuid)
                        FOR UPDATE
                    """), {"site": params["site"], "wo_id": task_id}).mappings().first()
                    if wo:
                        if wo["status"] not in ("draft", "assigned"):
                            raise HTTPException(409, "Наряд уже в работе или выполнен — автоматически перенести его нельзя.")
                        workers = roster(v, True)
                        new_user = workers.get(moved["worker"]) if workers else None
                        if not new_user:
                            raise HTTPException(409, "Не найден исполнитель для целевой смены.")
                        zone = ZoneInfo(source["timezone"])
                        new_start = datetime.fromisoformat(moved["start"]).replace(tzinfo=zone)
                        new_end = datetime.fromisoformat(moved["end"]).replace(tzinfo=zone)
                        conflict = v.session.scalar(text("""
                            SELECT 1 FROM work_assignments
                            WHERE user_id=:uid AND status IN ('assigned', 'active')
                              AND work_order_id <> CAST(:wo_id AS uuid)
                              AND (start_at IS NULL OR end_at IS NULL OR (start_at < :end_at AND end_at > :start_at))
                            LIMIT 1
                        """), {"uid": new_user, "wo_id": task_id, "start_at": new_start, "end_at": new_end})
                        if conflict:
                            raise HTTPException(409, "У исполнителя целевой смены уже есть пересекающийся наряд на это время.")
                        snap = dict(wo["operation_snapshot"] or {})
                        snap["training_slot"] = moved["worker"]
                        snap["revision"] = result["revision"]
                        v.session.execute(text("""
                            UPDATE work_orders
                            SET planned_start_at=:start_at,
                                planned_end_at=:end_at,
                                regulatory_deadline_at=GREATEST(regulatory_deadline_at, :end_at),
                                operation_snapshot=CAST(:snap AS jsonb),
                                revision=revision+1
                            WHERE site_id=:site AND work_order_id=CAST(:wo_id AS uuid)
                        """), {"site": params["site"], "wo_id": task_id, "start_at": new_start, "end_at": new_end, "snap": json.dumps(snap, default=str)})
                        v.session.execute(text("""
                            UPDATE work_assignments
                            SET user_id=:uid,
                                start_at=:start_at,
                                end_at=:end_at,
                                reason='Автовыравнивание нагрузки по плану ТО'
                            WHERE site_id=:site AND work_order_id=CAST(:wo_id AS uuid)
                              AND status IN ('assigned', 'active')
                        """), {"site": params["site"], "wo_id": task_id, "uid": new_user, "start_at": new_start, "end_at": new_end})
                        _audit(v, "work_orders", task_id, "training_rebalance_move", {"analysis_id": str(analysis_id), "revision": result["revision"], "day": moved["day"]})
            v.session.execute(text("""INSERT INTO training_plan_versions
                (site_id,analysis_id,revision,actor_id,request_id,intent,snapshot)
                VALUES (:site,:id,:rev,:actor,:key,CAST(:intent AS jsonb),CAST(:snapshot AS jsonb))"""),
                dict(params, rev=result["revision"], intent=json.dumps(intent), snapshot=json.dumps(jsonable_encoder(result))))
            _audit(v, "training_plan_versions", analysis_id, command.action, receipt(result))
            return receipt(result)

    @app.get(path + "/export.xlsx")
    def export_training(analysis_id: UUID, response: Response, revision: int = Query(ge=1), v=Depends(views)):  # noqa: B008
        source = calendar(v, analysis_id, response, allow_undone_history=True)
        plan = _version(v, analysis_id, revision)
        raw_xlsx = build_export_workbook(source, plan, revision)
        return Response(
            raw_xlsx,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Cache-Control": "private, no-store", "Content-Disposition": f'attachment; filename="plan-to-{plan["month"]}-v{revision}.xlsx"'},
        )

    from .site_orders_export import register_site_orders_export
    register_site_orders_export(app, views)

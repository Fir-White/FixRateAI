"""Local-time educational shifts. No production assignments or publication."""
from datetime import datetime,timedelta
from decimal import Decimal
import json
from math import ceil
from hashlib import sha256

from fastapi import HTTPException


class InfeasibleSchedule(HTTPException):
    """The solver proved infeasibility for the supplied shifts and fixed segments."""


def segments(calendar):
    result=[]
    for day in calendar["days"]:
        for item in day["jobs"]:
            key=(calendar["sha256"],item["row"],item["period"],item["window"],item.get("points"))
            result.append(dict(item,id=sha256(str(key).encode()).hexdigest()[:20],
                               duration=ceil(Decimal(str(item["minutes"]))),locked=False))
    if not result or len(result)>500 or len({j["id"] for j in result})!=len(result):
        raise HTTPException(422,"Нужны от 1 до 500 однозначных сегментов. Состав не сокращён.")
    return result


def bounds(job):
    return {"день":(0,720),"ночь":(720,1440),"окно":(0,1440)}[job["period"]]


def worker_slots(calendar):
    """Slots of the current roster; all of them are available on every working day."""
    raw=calendar.get("workers")
    slots=[]
    if raw:
        for item in raw:
            slot=item.get("slot") if isinstance(item,dict) else item
            try:
                slot=int(slot)
            except (TypeError,ValueError):
                continue
            if slot>=1 and slot not in slots:
                slots.append(slot)
    if not slots:
        slots=sorted({int(day.get("worker")) for day in calendar.get("days") or []
                      if isinstance(day.get("worker"),(int,float)) and not isinstance(day.get("worker"),bool)
                      and int(day.get("worker"))>=1}) or [1]
    return sorted(slots)


def available_workers_for_day(calendar, day):
    """Return active worker slots available on the given 1-based shift day."""
    slots = worker_slots(calendar)
    days = calendar.get("days") or []
    if not 1 <= day <= len(days):
        return []
    slot_info = days[day - 1]
    unavailable = {int(w) for w in (slot_info.get("unavailable_workers") or [])}
    allowed = [w for w in slots if w not in unavailable]
    explicit = slot_info.get("available_workers")
    if explicit is not None:
        explicit_set = {int(w) for w in explicit}
        allowed = [w for w in allowed if w in explicit_set]
    return allowed


def _busy_intervals_for(calendar, day, worker):
    days = calendar.get("days") or []
    if not 1 <= day <= len(days):
        return []
    raw_map = days[day - 1].get("busy_intervals") or {}
    raw = raw_map.get(str(worker)) if str(worker) in raw_map else raw_map.get(worker)
    if not raw:
        return []
    cleaned = sorted(
        (max(0, int(iv[0])), min(1440, int(iv[1])))
        for iv in raw
        if len(iv) >= 2 and int(iv[1]) > int(iv[0]) and int(iv[1]) > 0 and int(iv[0]) < 1440
    )
    if not cleaned:
        return []
    merged = [cleaned[0]]
    for s, e in cleaned[1:]:
        ps, pe = merged[-1]
        if s <= pe:
            merged[-1] = (ps, max(pe, e))
        else:
            merged.append((s, e))
    return merged


def _busy_minutes_for(calendar, day, worker):
    days = calendar.get("days") or []
    if not 1 <= day <= len(days):
        return 0
    raw_map = days[day - 1].get("busy_minutes") or {}
    val = raw_map.get(str(worker)) if str(worker) in raw_map else raw_map.get(worker)
    if val is not None:
        return max(0, int(val))
    return sum(e - s for s, e in _busy_intervals_for(calendar, day, worker))


def _has_busy_in_window(calendar, job):
    for d in range(job["window"][0], job["window"][1] + 1):
        for w in available_workers_for_day(calendar, d):
            if _busy_minutes_for(calendar, d, w) > 0 or _busy_intervals_for(calendar, d, w):
                return True
    return False


def per_worker_loads(calendar,jobs):
    slots=worker_slots(calendar)
    index={slot:position for position,slot in enumerate(slots)}
    result=[[0]*len(slots) for _ in range(len(calendar.get("days") or []))]
    for j in jobs:
        try:
            day=int(j.get("day") or 0)
            slot=int(j.get("worker") if j.get("worker") is not None else slots[0])
        except (TypeError,ValueError):
            continue
        if 1<=day<=len(result) and slot in index:
            result[day-1][index[slot]]+=int(j.get("duration") or 0)
    return result


def basis_sha256(calendar):
    """Digest of everything that makes an existing plan safe to approve or release."""
    def text(value):
        return None if value is None else str(value)
    days = []
    for day in calendar.get("days") or []:
        jobs = []
        for job in day.get("jobs") or []:
            jobs.append(dict(
                row=job.get("row"), period=job.get("period"), window=job.get("window"),
                minutes=text(job.get("minutes")), points=job.get("points") or [],
            ))
        day_entry = dict(date=day.get("date"), worker=day.get("worker"),
                         jobs=sorted(jobs, key=lambda item: (item["row"] or 0, str(item["period"]),
                                                              str(item["window"]), str(item["points"]))))
        if day.get("unavailable_workers"):
            day_entry["unavailable_workers"] = sorted(int(w) for w in day["unavailable_workers"])
        if day.get("available_workers") is not None:
            day_entry["available_workers"] = sorted(int(w) for w in day["available_workers"])
        days.append(day_entry)
    tasks = []
    for task in calendar.get("tasks") or []:
        tasks.append(dict(
            row=task.get("row"), sheet=task.get("sheet") or calendar.get("source"),
            title=task.get("title"), kind=task.get("kind"), frequency=task.get("frequency"),
            minutes=text(task.get("minutes")), operation_id=task.get("operation_id"),
            crew=task.get("crew"), norm_scope=task.get("norm_scope"),
            labor_minutes=text(task.get("labor_minutes")),
        ))
    material = dict(month=calendar.get("month"), sha256=calendar.get("sha256"),
                    capacity=calendar.get("capacity"), reserve=calendar.get("reserve"),
                    workers=worker_slots(calendar), days=days,
                    tasks=sorted(tasks, key=lambda item: (item["sheet"] or "", item["row"] or 0)))
    return sha256(json.dumps(material, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def optimize(calendar,prior=()):
    from ortools.sat.python import cp_model
    jobs=segments(calendar)
    slots=worker_slots(calendar)
    day_count=len(calendar["days"])
    pinned={j["id"]:j for j in prior if j.get("locked")}
    if pinned.keys()-{j["id"] for j in jobs}:
        raise HTTPException(409,"Новый состав изменяет закреплённые работы. Сначала проверьте закрепления.")
    model=cp_model.CpModel()
    intervals={(d,w):[] for d in range(1,day_count+1) for w in slots}
    load_terms={(d,w):[] for d in range(1,day_count+1) for w in slots}
    choices=[]
    last_part={}
    peak=model.new_int_var(0,calendar["capacity"],"peak")
    for index,j in enumerate(jobs):
        lo,hi=bounds(j)
        cost=j["duration"]
        if cost>hi-lo:
            raise HTTPException(409,f"Строка {j['row']}: работа длиннее доступного интервала.")
        start=model.new_int_var(lo,hi-cost,f"start_{index}")
        flags={}
        for d in range(j["window"][0],j["window"][1]+1):
            if not 1<=d<=day_count:
                raise HTTPException(409,"Работа выходит за выбранный месяц.")
            for w in available_workers_for_day(calendar,d):
                flag=model.new_bool_var(f"p_{index}_{d}_{w}")
                flags[(d,w)]=flag
                intervals[(d,w)].append(model.new_optional_fixed_size_interval_var(
                    start,cost,flag,f"i_{index}_{d}_{w}"))
                load_terms[(d,w)].append(cost*flag)
        if not flags:
            raise InfeasibleSchedule(409,"Нет доступных сотрудников в допустимом окне работы.")
        model.add_exactly_one(flags.values())
        if j.get("points"):
            at=sum(d*1440*f for (d,_w),f in flags.items())+start
            if j["row"] in last_part:
                model.add(at>=last_part[j["row"]])
            last_part[j["row"]]=at+cost
        if j["id"] in pinned:
            pin=pinned[j["id"]]
            pin_day=int(pin.get("day") or 0)
            pin_worker=int(pin["worker"]) if pin.get("worker") is not None else slots[0]
            if (pin_day,pin_worker) not in flags:
                raise HTTPException(409,"Закреплённая работа выходит за допустимое окно или назначена недоступному сотруднику.")
            model.add(flags[(pin_day,pin_worker)]==1)
            model.add(start==int(pin["offset"]))
            j["locked"]=True
        choices.append((start,flags))
    for key,items in intervals.items():
        d,w=key
        busy_ivs=_busy_intervals_for(calendar,d,w)
        busy_min=_busy_minutes_for(calendar,d,w)
        for bi,(bs,be) in enumerate(busy_ivs):
            items.append(model.new_fixed_size_interval_var(bs,be-bs,f"busy_{d}_{w}_{bi}"))
        model.add_no_overlap(items)
        rem_cap=max(0,calendar["capacity"]-busy_min)
        model.add(sum(load_terms[key])<=rem_cap)
        model.add(sum(load_terms[key])+min(busy_min,calendar["capacity"])<=peak)
    model.minimize(peak)
    solver=cp_model.CpSolver()
    solver.parameters.num_search_workers=1
    solver.parameters.random_seed=0
    solver.parameters.max_deterministic_time=1
    solver.parameters.max_time_in_seconds=5
    status=solver.solve(model)
    if status not in (cp_model.FEASIBLE,cp_model.OPTIMAL):
        if status==cp_model.INFEASIBLE:
            raise InfeasibleSchedule(409,"Нет размещения в пределах фонда и закреплений.")
        raise HTTPException(409,"За отведённое время расчёт не нашёл вариант. Версия не изменена.")
    for j,(start,flags) in zip(jobs,choices):
        day,worker=next(key for key,flag in flags.items() if solver.value(flag))
        j.update(day=day,worker=worker,offset=solver.value(start))
    return validate(calendar,jobs)


def optimize_partial(calendar,prior=()):
    """Place as much work as the employee fund allows and explain the rest.

    When the strict model succeeds, its result is returned unchanged. Otherwise
    the solver maximizes placed minutes, keeps pinned jobs mandatory and reports
    every unplaced work with a specific reason.
    """
    from ortools.sat.python import cp_model
    raw=[]
    for day in calendar["days"]:
        for item in day["jobs"]:
            key=(calendar["sha256"],item["row"],item["period"],item["window"],item.get("points"))
            raw.append(dict(item,id=sha256(str(key).encode()).hexdigest()[:20],
                            duration=ceil(Decimal(str(item["minutes"]))),locked=False))
    if not raw or len(raw)>500 or len({j["id"] for j in raw})!=len(raw):
        raise HTTPException(422,"Нужны от 1 до 500 однозначных сегментов. Состав не сокращён.")
    pinned={j["id"]:j for j in prior if j.get("locked")}
    if pinned.keys()-{j["id"] for j in raw}:
        raise HTTPException(409,"Новый состав изменяет закреплённые работы. Сначала проверьте закрепления.")
    try:
        placed,loads=optimize(calendar,prior)
        return placed,loads,[]
    except InfeasibleSchedule:
        pass
    except HTTPException as exc:
        if exc.status_code!=409 or pinned:
            raise
    tasks={t["row"]:t for t in calendar["tasks"]}
    capacity=calendar["capacity"]
    slots=worker_slots(calendar)
    day_count=len(calendar["days"])
    model=cp_model.CpModel()
    intervals={(d,w):[] for d in range(1,day_count+1) for w in slots}
    load_terms={(d,w):[] for d in range(1,day_count+1) for w in slots}
    decisions=[]
    unplaceable={}
    point_decisions={}
    for index,j in enumerate(raw):
        lo,hi=bounds(j)
        cost=j["duration"]
        if cost>hi-lo or cost>capacity:
            if j["id"] in pinned:
                raise InfeasibleSchedule(409,"Закреплённая работа не помещается в фонд или окно.")
            code="duration_exceeds_window" if cost>hi-lo else "duration_exceeds_fund"
            unplaceable[j["id"]]=code
            continue
        start=model.new_int_var(lo,hi-cost,f"start_{index}")
        flags={}
        for d in range(j["window"][0],j["window"][1]+1):
            if not 1<=d<=day_count:
                raise HTTPException(409,"Работа выходит за выбранный месяц.")
            for w in available_workers_for_day(calendar,d):
                flag=model.new_bool_var(f"p_{index}_{d}_{w}")
                flags[(d,w)]=flag
                intervals[(d,w)].append(model.new_optional_fixed_size_interval_var(
                    start,cost,flag,f"i_{index}_{d}_{w}"))
                load_terms[(d,w)].append(cost*flag)
        if not flags:
            if j["id"] in pinned:
                raise InfeasibleSchedule(409,"Закреплённая работа назначена на дату без доступных сотрудников.")
            unplaceable[j["id"]]="no_available_workers"
            continue
        placed_flag=model.new_bool_var(f"placed_{index}")
        model.add(sum(flags.values())==placed_flag)
        if j.get("points"):
            point_decisions.setdefault(j["row"],[]).append(
                (min(j["points"]), start, flags, placed_flag, cost))
        if j["id"] in pinned:
            pin=pinned[j["id"]]
            pin_day=int(pin.get("day") or 0)
            pin_worker=int(pin["worker"]) if pin.get("worker") is not None else slots[0]
            if (pin_day,pin_worker) not in flags:
                raise InfeasibleSchedule(409,"Закреплённая работа выходит за допустимое окно или назначена недоступному сотруднику.")
            model.add(flags[(pin_day,pin_worker)]==1)
            model.add(start==int(pin["offset"]))
            j["locked"]=True
        decisions.append((j,start,flags,placed_flag,cost))
    # Route point order is a precedence between every earlier and later placed
    # point, not only neighbours: skipping an unplaced middle point must not
    # disable the ordering of the remaining segments.
    for items in point_decisions.values():
        items.sort(key=lambda item: item[0])
        for index, (_, prev_start, prev_flags, prev_placed, prev_cost) in enumerate(items):
            prev_at=sum(d*1440*f for (d,_w),f in prev_flags.items())+prev_start
            for _, cur_start, cur_flags, cur_placed, _ in items[index+1:]:
                cur_at=sum(d*1440*f for (d,_w),f in cur_flags.items())+cur_start
                model.add(cur_at>=prev_at+prev_cost).only_enforce_if([cur_placed, prev_placed])
    peak=model.new_int_var(0,capacity,"peak_partial")
    for key,items in intervals.items():
        d,w=key
        busy_ivs=_busy_intervals_for(calendar,d,w)
        busy_min=_busy_minutes_for(calendar,d,w)
        for bi,(bs,be) in enumerate(busy_ivs):
            items.append(model.new_fixed_size_interval_var(bs,be-bs,f"busy_{d}_{w}_{bi}"))
        model.add_no_overlap(items)
        rem_cap=max(0,calendar["capacity"]-busy_min)
        model.add(sum(load_terms[key])<=rem_cap)
        model.add(sum(load_terms[key])+min(busy_min,calendar["capacity"])<=peak)
    placed_minutes=sum(cost*flag for _j,_start,_flags,flag,cost in decisions)
    model.maximize(placed_minutes*max(1,capacity+1)-peak)
    solver=cp_model.CpSolver()
    solver.parameters.num_search_workers=1
    solver.parameters.random_seed=0
    solver.parameters.max_deterministic_time=2
    solver.parameters.max_time_in_seconds=8
    status=solver.solve(model)
    if status not in (cp_model.FEASIBLE,cp_model.OPTIMAL):
        if status==cp_model.INFEASIBLE:
            raise InfeasibleSchedule(409,"Нет размещения в пределах фонда и закреплений.")
        raise HTTPException(409,"За отведённое время расчёт не нашёл вариант. Версия не изменена.")
    placed=[]; placed_ids=set()
    for j,start,flags,flag,cost in decisions:
        if solver.value(flag):
            day,worker=next(key for key,value in flags.items() if solver.value(value))
            j.update(day=day,worker=worker,offset=solver.value(start))
            placed.append(j)
            placed_ids.add(j["id"])
    reasons={
        "duration_exceeds_fund":"Длительность работы больше фонда ТО одной смены сотрудника.",
        "duration_exceeds_window":"Длительность работы больше допустимого интервала смены или окна.",
        "no_available_workers":"В допустимом окне нет доступных сотрудников (отсутствия или выходные).",
        "conflict_with_existing_assignments":"В допустимом окне исполнители уже заняты другими графиками или выданными нарядами (недостаточно свободного времени/фонда).",
        "no_capacity_in_window":"В допустимом окне недостаточно свободного фонда ТО с учётом других работ.",
    }
    unplaced=[]
    for j in raw:
        if j["id"] in placed_ids:
            continue
        code=unplaceable.get(j["id"])
        if not code:
            code="conflict_with_existing_assignments" if _has_busy_in_window(calendar,j) else "no_capacity_in_window"
        task=tasks.get(j["row"],{})
        unplaced.append(dict(
            id=j["id"],row=j["row"],title=task.get("title"),kind=task.get("kind"),
            minutes=j.get("minutes"),duration=j["duration"],period=j["period"],
            window=j.get("window"),day=None,reason_code=code,reason=reasons[code],
        ))
    jobs,loads=validate(calendar,placed)
    return jobs,loads,unplaced


def validate(calendar,jobs):
    tasks={t["row"]:t for t in calendar["tasks"]}
    day_count=len(calendar.get("days") or [])
    slots=set(worker_slots(calendar))
    loads=[0]*day_count
    ends={}
    slot_loads={}
    last_point={}
    jobs.sort(key=lambda j:(j["day"],j["offset"],j["id"]))
    for j in jobs:
        day=int(j["day"])
        if not 1<=day<=day_count:
            raise HTTPException(409,"Такой смены нет в выбранном месяце.")
        worker=j.get("worker")
        if worker is None:
            worker=sorted(slots)[0]
        try:
            worker=int(worker)
        except (TypeError,ValueError):
            raise HTTPException(409,"Не указан сотрудник для работы.") from None
        if worker not in slots:
            raise HTTPException(409,"Выбранный сотрудник недоступен в этом графике.")
        if worker not in available_workers_for_day(calendar,day):
            raise HTTPException(409,"Сотрудник недоступен в выбранную смену (отсутствие или выходной).")
        slot=calendar["days"][day-1]
        start=int(j["offset"])
        end=start+int(j["duration"])
        lo,hi=bounds(j)
        if not j["window"][0]<=day<=j["window"][1] or not lo<=start<end<=hi:
            raise HTTPException(409,"Перенос выходит за окно работы или границы прохода.")
        key=(day,worker)
        if start<ends.get(key,0):
            raise HTTPException(409,"У сотрудника уже есть работа в это время. Выберите свободный интервал.")
        if any(bs<end and be>start for bs,be in _busy_intervals_for(calendar,day,worker)):
            raise HTTPException(409,"У сотрудника уже есть назначение из другого графика или наряда на это время. Выберите свободный интервал.")
        if j.get("points"):
            if j["points"][0]<=last_point.get(j["row"],0):
                raise HTTPException(409,"Перенос нарушает порядок точек комплекса.")
            last_point[j["row"]]=j["points"][-1]
        ends[key]=end
        loads[day-1]+=j["duration"]
        slot_loads[key]=slot_loads.get(key,0)+j["duration"]
        if slot_loads[key]+_busy_minutes_for(calendar,day,worker)>calendar["capacity"]:
            raise HTTPException(409,"Превышен фонд ТО смены сотрудника с учётом других графиков и нарядов. Резерв нельзя занимать работами ТО.")
        shift=datetime.fromisoformat(slot["date"]+"T08:00")
        t=tasks[j["row"]]
        if t.get("operation_id"):
            if j.get("operation_id",t["operation_id"])!=t["operation_id"]:
                raise HTTPException(409,"Изменилась привязка операции к реестру.")
            j.update(operation_id=t["operation_id"],system_id=calendar["system_id"])
        j.update(worker=worker,title=t["title"],kind=t["kind"],
                 start=(shift+timedelta(minutes=start)).isoformat(timespec="minutes"),
                 end=(shift+timedelta(minutes=end)).isoformat(timespec="minutes"))
    return jobs,loads

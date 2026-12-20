"""Local-time educational shifts. No worker IDs, real assignments or publication."""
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
        days.append(dict(date=day.get("date"), worker=day.get("worker"),
                         jobs=sorted(jobs, key=lambda item: (item["row"] or 0, str(item["period"]),
                                                              str(item["window"]), str(item["points"])))))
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
                    days=days, tasks=sorted(tasks, key=lambda item: (item["sheet"] or "", item["row"] or 0)))
    return sha256(json.dumps(material, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def optimize(calendar,prior=()):
    from ortools.sat.python import cp_model
    jobs=segments(calendar)
    pinned={j["id"]:j for j in prior if j["locked"]}
    if pinned.keys()-{j["id"] for j in jobs}:
        raise HTTPException(409,"Новый состав изменяет закреплённые работы. Сначала проверьте закрепления.")
    model=cp_model.CpModel()
    slots=[[] for _ in calendar["days"]]
    loads=[[] for _ in slots]
    choices=[]
    last_part={}
    peak=model.new_int_var(0,calendar["capacity"],"peak")
    for j in jobs:
        lo,hi=bounds(j)
        cost=j["duration"]
        if cost>hi-lo:
            raise HTTPException(409,f"Строка {j['row']}: работа длиннее доступного интервала.")
        start=model.new_int_var(lo,hi-cost,"start")
        flags={}
        for d in range(j["window"][0],j["window"][1]+1):
            flag=model.new_bool_var("day")
            flags[d]=flag
            slots[d-1].append(model.new_optional_fixed_size_interval_var(start,cost,flag,"slot"))
            loads[d-1].append(cost*flag)
        model.add_exactly_one(flags.values())
        if j.get("points"):
            at=sum(d*1440*f for d,f in flags.items())+start
            if j["row"] in last_part:
                model.add(at>=last_part[j["row"]])
            last_part[j["row"]]=at+cost
        if j["id"] in pinned:
            pin=pinned[j["id"]]
            model.add(flags[pin["day"]]==1)
            model.add(start==pin["offset"])
            j["locked"]=True
        choices.append((start,flags))
    for intervals,load in zip(slots,loads):
        model.add_no_overlap(intervals)
        model.add(sum(load)<=peak)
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
        j.update(day=next(day for day,f in flags.items() if solver.value(f)),offset=solver.value(start))
    return validate(calendar,jobs)


def optimize_partial(calendar,prior=()):
    """Place as much work as the shift fund allows and explain the rest.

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
    model=cp_model.CpModel()
    slots=[[] for _ in calendar["days"]]
    load_terms=[[] for _ in calendar["days"]]
    decisions=[]
    unplaceable={}
    point_decisions={}
    for j in raw:
        lo,hi=bounds(j)
        cost=j["duration"]
        if cost>hi-lo or cost>capacity:
            if j["id"] in pinned:
                raise InfeasibleSchedule(409,"Закреплённая работа не помещается в фонд или окно.")
            code="duration_exceeds_window" if cost>hi-lo else "duration_exceeds_fund"
            unplaceable[j["id"]]=code
            continue
        start=model.new_int_var(lo,hi-cost,f"start_{len(decisions)}")
        flags={}
        for d in range(j["window"][0],j["window"][1]+1):
            flag=model.new_bool_var(f"p_{len(decisions)}_{d}")
            flags[d]=flag
            slots[d-1].append(model.new_optional_fixed_size_interval_var(start,cost,flag,f"i_{len(decisions)}_{d}"))
            load_terms[d-1].append(cost*flag)
        placed_flag=model.new_bool_var(f"placed_{len(decisions)}")
        model.add(sum(flags.values())==placed_flag)
        if j.get("points"):
            point_decisions.setdefault(j["row"],[]).append(
                (min(j["points"]), start, flags, placed_flag, cost))
        if j["id"] in pinned:
            pin=pinned[j["id"]]
            if pin["day"] not in flags:
                raise InfeasibleSchedule(409,"Закреплённая работа выходит за допустимое окно.")
            model.add(flags[pin["day"]]==1)
            model.add(start==pin["offset"])
            j["locked"]=True
        decisions.append((j,start,flags,placed_flag,cost))
    # Route point order is a precedence between every earlier and later placed
    # point, not only neighbours: skipping an unplaced middle point must not
    # disable the ordering of the remaining segments.
    for items in point_decisions.values():
        items.sort(key=lambda item: item[0])
        for index, (_, prev_start, prev_flags, prev_placed, prev_cost) in enumerate(items):
            prev_at=sum(d*1440*f for d,f in prev_flags.items())+prev_start
            for _, cur_start, cur_flags, cur_placed, _ in items[index+1:]:
                cur_at=sum(d*1440*f for d,f in cur_flags.items())+cur_start
                model.add(cur_at>=prev_at+prev_cost).only_enforce_if([cur_placed, prev_placed])
    peak=model.new_int_var(0,capacity,"peak_partial")
    for intervals,terms in zip(slots,load_terms):
        model.add_no_overlap(intervals)
        model.add(sum(terms)<=peak)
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
            day=next(day for day,f in flags.items() if solver.value(f))
            j.update(day=day,offset=solver.value(start))
            placed.append(j)
            placed_ids.add(j["id"])
    reasons={
        "duration_exceeds_fund":"Длительность работы больше фонда ТО одной смены.",
        "duration_exceeds_window":"Длительность работы больше допустимого интервала смены или окна.",
        "no_capacity_in_window":"В допустимом окне недостаточно свободного фонда ТО с учётом других работ.",
    }
    unplaced=[]
    for j in raw:
        if j["id"] in placed_ids:
            continue
        code=unplaceable.get(j["id"],"no_capacity_in_window")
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
    loads=[0]*len(calendar["days"])
    ends=[0]*len(loads)
    last_point={}
    jobs.sort(key=lambda j:(j["day"],j["offset"],j["id"]))
    for j in jobs:
        day=j["day"]
        if not 1<=day<=len(loads):
            raise HTTPException(409,"Такой смены нет в выбранном месяце.")
        slot=calendar["days"][day-1]
        start=j["offset"]
        end=start+j["duration"]
        lo,hi=bounds(j)
        if not j["window"][0]<=day<=j["window"][1] or not lo<=start<end<=hi:
            raise HTTPException(409,"Перенос выходит за окно работы или границы прохода.")
        if start<ends[day-1]:
            raise HTTPException(409,"У сотрудника уже есть работа в это время. Выберите свободный интервал.")
        if j.get("points"):
            if j["points"][0]<=last_point.get(j["row"],0):
                raise HTTPException(409,"Перенос нарушает порядок точек комплекса.")
            last_point[j["row"]]=j["points"][-1]
        ends[day-1]=end
        loads[day-1]+=j["duration"]
        if loads[day-1]>calendar["capacity"]:
            raise HTTPException(409,"Превышен фонд ТО смены. Резерв нельзя занимать работами ТО.")
        shift=datetime.fromisoformat(slot["date"]+"T08:00")
        t=tasks[j["row"]]
        if t.get("operation_id"):
            if j.get("operation_id",t["operation_id"])!=t["operation_id"]:
                raise HTTPException(409,"Изменилась привязка операции к реестру.")
            j.update(operation_id=t["operation_id"],system_id=calendar["system_id"])
        j.update(worker=slot["worker"],title=t["title"],kind=t["kind"],
                 start=(shift+timedelta(minutes=start)).isoformat(timespec="minutes"),
                 end=(shift+timedelta(minutes=end)).isoformat(timespec="minutes"))
    return jobs,loads

"""Local-time educational shifts. No worker IDs, real assignments or publication."""
from datetime import datetime,timedelta
from decimal import Decimal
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

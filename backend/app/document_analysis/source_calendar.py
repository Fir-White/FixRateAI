"""Read-only placement of source marks. Not approved obligations or worker assignments."""
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import re

from app.document_analysis.extract import extract, _coord


def _column(index):
    name=""
    while index:
        index,letter=divmod(index-1,26)
        name=chr(65+letter)+name
    return name


def _literal(sheet,key):
    cell=sheet.cells.get(key)
    if not cell or not cell.text or cell.formula is not None or cell.source_type=="e":
        return ""
    x,y=_coord(key)
    if sheet.rows.get(y,{}).get("hidden") or any(low<=x<=high and hidden for low,high,hidden,_ in sheet.columns):
        return ""
    if any(left<=x<=right and top<=y<=bottom for left,top,right,bottom in sheet.formula_ranges):
        return ""
    return " ".join(cell.text.split())


def _number(value):
    if not re.fullmatch(r"\d{1,4}([.,]\d{1,18})?",value):
        raise ValueError("Неоднозначное числовое значение в параметрах графика.")
    return Decimal(value.replace(",","."))


def source_calendar(content,checksum):
    doc=extract(content,expected_sha256=checksum)
    return from_document(doc)


def _work_list(visible,checksum):
    """A dated calendar cannot be inferred from frequency or an unlabelled number."""
    roles={"работа":"title","наименование операции":"title","операция":"title",
           "вид то":"kind","периодичность":"frequency","время, мин":"minutes",
           "длительность, мин":"minutes","время, ч":"hours","длительность, ч":"hours"}
    excluded=[]
    for title,sheet in visible:
        columns={}
        rows={}
        for address in sheet.cells:
            _,row=_coord(address)
            rows.setdefault(row,[]).append(address)
        for row in sorted(rows):
            header=[(roles[value],re.sub(r"\d+$","",key)) for key in rows[row]
                    if (value:=_literal(sheet,key).casefold()) in roles]
            if "title" in dict(header) and len(header)>=2:
                columns=dict(header)
                if len(columns)!=len(header) or {"hours","minutes"}<=columns.keys():
                    raise ValueError("Неоднозначная шапка списка работ.")
                continue
            if not columns:
                continue
            addresses={k:f"{col}{row}" for k,col in columns.items()}
            fields={k:_literal(sheet,key) for k,key in addresses.items()}
            if not any(fields.values()) and not any(sheet.cells.get(k) and (
                    sheet.cells[k].formula or sheet.cells[k].source_type=="e") for k in addresses.values()):
                continue
            try:
                minutes=_number(fields.get("minutes",fields.get("hours","")))*(60 if "hours" in fields else 1)
            except ValueError:
                minutes=None
            excluded.append(dict(row=row,sheet=title,addresses=addresses,title=fields["title"],
                kind=fields.get("kind"),frequency=fields.get("frequency"),minutes=minutes or None,
                reason="Нет календарных окон" if minutes and fields["title"] else "Проверьте название и длительность"))
            if len(excluded)>2000:
                raise ValueError("Больше 2000 работ. Список не сокращён.")
    if excluded:
        return dict(sha256=checksum,source=None,training=False,days=[],tasks=[],excluded=excluded,
                    month=None,capacity=None,reserve=None,minutes=None,count=0,overload=0)


def _flat_grids(visible):
    """One operation per row; the day band and time unit must be explicit."""
    aliases={"работа":"B","операция":"B","наименование операции":"B","вид то":"C",
             "периодичность":"D","длительность, мин":"E","время, мин":"E",
             "длительность, ч":"E","время, ч":"E","1":"first"}
    for name,sheet in visible:
        if _literal(sheet,"A1").casefold()!="система" or not _literal(sheet,"B1"):
            continue
        for row in range(2,16):
            keys=[(_column(i),_literal(sheet,f"{_column(i)}{row}").casefold()) for i in range(1,41)]
            matches=[(aliases[value],col) for col,value in keys if value in aliases]
            cols=dict(matches)
            if len(cols)!=5 or len(matches)!=5:
                continue
            first=_coord(cols["first"]+"1")[0]
            if any(_coord(cols[key]+"1")[0]>=first for key in "BCDE"):
                continue
            minutes=dict(keys)[cols["E"]].endswith("мин")
            yield name,sheet,(cols,row,first-1,minutes)


def from_document(doc):
    checksum=doc.sha256
    visible=[(name,s) for name,s in doc.sheets.items() if s.state=="visible"]
    schedules=[(name,s,None) for name,s in visible if _literal(s,"B3")=="Наименование операции"
               and _literal(s,"D3")=="Периодичность" and _literal(s,"E3").casefold()=="время на опер. ч"]
    schedules.extend(_flat_grids(visible))
    parameters=[(name,s) for name,s in visible if any(_literal(s,f"A{i}")=="Учитываемый фонд" for i in range(1,101))]
    if len(schedules)!=1 or len(parameters)!=1:
        return _work_list(visible,checksum)
    title,sheet,layout=schedules[0]
    cols,day_row,offset,in_minutes=layout or ({k:k for k in "ABCDE"},4,7,False)
    duration_col=cols["E"]
    parameter_title,params=parameters[0]
    values={}
    groups={}
    for row in range(1,101):
        label,value,note=(_literal(params,f"{col}{row}") for col in "ABC")
        if not label:
            continue
        if label in values:
            raise ValueError("Параметр графика указан дважды.")
        values[label]=value
        match=re.fullmatch(r"Строки (\d+)[–-](\d+)",label)
        if match:
            if layout:
                raise ValueError("Составные работы требуют подтверждения границ.")
            start,end=map(int,match.groups())
            duration=re.fullmatch(r"E(\d+)(?::E(\d+))? на (?:весь комплекс|обе проверки) за проход",note)
            if not duration or value!="2 прохода в сутки" or not 5<=start<end<=2000:
                raise ValueError("Не удалось проверить границы комплекса.")
            first,last=int(duration[1]),int(duration[2] or duration[1])
            if not start<=first<=last<=end or any(start<=other_end for other_end,_,_ in groups.values()):
                raise ValueError("Проверьте диапазоны времени комплексов.")
            groups[start]=(end,first,last)
    if (values.get(f"Единица {duration_col}")!=("минуты" if in_minutes else "десятичные часы")
            or values.get("Диапазоны ТО")!="одно окно"):
        return _work_list(visible,checksum)
    year,month=int(values["Год"]),int(values["Месяц"])
    start=date(year,month,1)
    days=monthrange(year,month)[1]
    hours,share=_number(values["Учитываемый фонд"]),_number(values["Доля ТО"])
    if not 0<hours<=24 or not 0<share<=1 or values.get("Состав")!="1":
        raise ValueError("Проверьте фонд смены, долю ТО и состав исполнителей.")
    capacity=int((hours*60*share).to_integral_value())
    if (not capacity or any(_literal(sheet,f"{_column(offset+d)}{day_row}")!=str(d) for d in range(1,days+1))
            or _literal(sheet,f"{_column(offset+1+days)}{day_row}")==str(days+1)):
        raise ValueError("Дни графика не совпадают с месяцем в параметрах.")
    shifts=[(n,s) for n,s in visible if _literal(s,"A1")=="Дата начала" and _literal(s,"E1")=="Фонд ТО, ч"]
    if len(shifts)>1:
        raise ValueError("Указано несколько вариантов смен.")
    calendar=[]
    aliases={}
    training=bool(shifts and values.get("Сменный цикл")=="3 условных сотрудника"
                  and values.get("Начало смены")==values.get("Конец смены")=="08:00"
                  and hours==22 and capacity==880 and _literal(shifts[0][1],"B1")=="Сотрудник (условный ID)")
    epoch=date(1904,1,1) if str(doc.date_system)=="1904" else date(1899,12,30)
    for i in range(days):
        day=start+timedelta(days=i)
        slot=dict(date=day.isoformat(),minutes=Decimal(0),jobs=[],shift=None)
        if shifts:
            roster=shifts[0][1]
            code,begin,finish=(_literal(roster,f"{col}{i+2}") for col in "ACD")
            if code!=str((day-epoch).days) or not begin or not finish or begin!=values.get("Начало смены") or finish!=values.get("Конец смены"):
                raise ValueError("Даты или границы смен не согласованы с параметрами.")
            fund=roster.cells.get(f"E{i+2}")
            # A stored formula result is only a cross-check; never execute Excel.
            if not fund or abs(_number((fund.cache if fund.formula is not None else _literal(roster,f"E{i+2}")) or "")*60-capacity)>Decimal("0.5"):
                raise ValueError("Фонд ТО смены не согласован с параметрами.")
            slot["shift"]=f"{begin}–{finish} (+1)"
            if training:
                token=_literal(roster,f"B{i+2}")
                assigned=aliases.setdefault(token,len(aliases)+1)
                training=bool(token and assigned==i%3+1 and _literal(roster,f"F{i+2}")=="Учебный сценарий")
                slot["worker"]=assigned
        calendar.append(slot)
    last_row=max((_coord(k)[1] for k,c in sheet.cells.items() if c.text),default=4)
    if last_row>2000:
        raise ValueError("Больше 2000 строк в исходном графике. Расчёт не сокращён.")
    tasks,excluded,windows,review=[],[],[],[]
    row=day_row+1
    section=""
    while row<=last_row:
        def read(col,index):
            return _literal(sheet,f"{cols.get(col,col)}{index}")
        name,kind,frequency=(read(col,row) for col in "BCD")
        if not kind and not layout:
            section=name or section
            row+=1
            continue
        end=row
        if row in groups:
            end,first,last=groups[row]
            if end>last_row or any(read("C",r)!=kind or read("D",r)!=frequency for r in range(row,end+1)):
                raise ValueError("В составе комплекса разные виды ТО или периодичность.")
        else:
            while not layout and end<last_row and not read("A",end+1) and read("B",end+1) and read("C",end+1)==kind:
                end+=1
            first,last=(row if read("E",row) or row==end else row+1),end
        labels=[dict(row=r,title=read("B",r),hours="" if in_minutes else read("E",r)) for r in range(row,end+1)]
        marks=[]
        for d in range(1,days+1):
            col=_column(offset+d)
            marked={_literal(sheet,f"{col}{r}") for r in range(row,end+1)}-{""}
            if len(marked)>1:
                raise ValueError(f"Противоречивые отметки в строках {row}–{end}.")
            if marked:
                marks.append((d,marked.pop()))
        reason=None
        if row in groups:
            missing=sorted(set(range(1,days+1))-{d for d,mark in marks if mark=="день ночь"})
            if missing:
                review.append(f"Строка {row}: нет двух подтверждённых проходов за числа "
                              f"{', '.join(map(str,missing))}. Учтены только отметки книги.")
        if not kind:
            reason="Не указан вид ТО"
        elif not marks:
            reason="Нет отметок на месяц"
        elif not name or not frequency or any(not x["title"] for x in labels):
            reason="Не хватает описания или периодичности"
        elif any(mark not in (kind,"день ночь","ночь","день") for _,mark in marks):
            reason="Неоднозначная отметка"
        try:
            duration=sum(_number(read("E",r))*(1 if in_minutes else 60) for r in range(first,last+1))
        except (ValueError,InvalidOperation):
            duration=None
        if not duration and not reason:
            reason="Нет однозначной длительности"
        address=f"{duration_col}{first}:{duration_col}{last}"
        if reason:
            excluded.append(dict(row=row,end=end,title=name,reason=reason,kind=kind,frequency=frequency,
                                 minutes=duration,parts=labels,source=address))
        else:
            if frequency=="1/нед" and any(b[0]-a[0]!=7 for a,b in zip(marks,marks[1:])):
                review.append(f"Строка {row}: указано раз в неделю, но интервалы отличаются от 7 дней. "
                              f"Сохранены числа из книги: {', '.join(str(d) for d,_ in marks)}.")
            task=dict(row=row,end=end,title=name,section=section,kind=kind,frequency=frequency,
                      minutes=duration,parts=labels,source=address,title_cell=f"{cols['B']}{row}",
                      marks=[dict(column=_column(offset+d),value=mark) for d,mark in marks])
            tasks.append(task)
            for d,mark in marks:
                if mark in ("день ночь","ночь","день"):
                    for period in mark.split():
                        windows.append(dict(row=row,period=period,window=[d,d],minutes=duration))
                elif windows and windows[-1]["row"]==row and windows[-1]["period"]=="окно" and windows[-1]["window"][1]==d-1:
                    windows[-1]["window"][1]=d
                else:
                    windows.append(dict(row=row,period="окно",window=[d,d],minutes=duration))
        row=end+1
    # Fixed passes first. A contiguous ТО band is one job, not one per marked cell.
    split=[]
    for job in sorted(windows,key=lambda j:(j["window"][1]-j["window"][0],-j["minutes"],j["row"])):
        left,right=job["window"]
        target=min(calendar[left-1:right],key=lambda d:d["minutes"])
        if left<right and target["minutes"]+job["minutes"]>capacity:
            task=next(t for t in tasks if t["row"]==job["row"])
            parts=[p for p in task["parts"] if p["hours"]]
            # Only propose a cut between whole, separately timed points of one complex.
            if len(parts)>1 and sum(_number(p["hours"])*60 for p in parts)==job["minutes"]:
                pending=parts[:]
                segments=[]
                for day in calendar[left-1:right]:
                    chunk=Decimal(0)
                    rows=[]
                    while pending:
                        minutes=_number(pending[0]["hours"])*60
                        if not minutes or day["minutes"]+chunk+minutes>capacity:
                            break
                        chunk+=minutes
                        rows.append(pending.pop(0)["row"])
                    if rows:
                        segments.append((day,dict(job,minutes=chunk,points=rows)))
                if not pending:
                    for day,segment in segments:
                        day["jobs"].append(segment)
                        day["minutes"]+=segment["minutes"]
                    split.append(job["row"])
                    continue
        target["jobs"].append(job)
        target["minutes"]+=job["minutes"]
    other=_work_list([(n,s) for n,s in visible if n not in (title,parameter_title) and n not in {x[0] for x in shifts}],checksum)
    if other:
        excluded.extend(other["excluded"])
    return dict(month=start.isoformat()[:7],source=title,parameters=parameter_title,sha256=checksum,
                system=_literal(sheet,"B1" if layout else "A2"),capacity=capacity,reserve=hours*60-capacity,
                roster=shifts[0][0] if shifts else None,days=calendar,tasks=tasks,excluded=excluded,
                count=len(windows),minutes=sum(d["minutes"] for d in calendar),
                training=training,timezone=values.get("Часовой пояс"),split=split,review=review,
                overload=sum(d["minutes"]>capacity for d in calendar))

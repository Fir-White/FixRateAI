"""Read-only placement of source marks. Not approved obligations or worker assignments."""
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import re

from app.document_analysis.extract import extract, _coord


_MONTH_NAMES = {
    "январь": 1, "января": 1, "январе": 1,
    "февраль": 2, "февраля": 2, "феврале": 2,
    "март": 3, "марта": 3, "марте": 3,
    "апрель": 4, "апреля": 4, "апреле": 4,
    "май": 5, "мая": 5, "мае": 5,
    "июнь": 6, "июня": 6, "июне": 6,
    "июль": 7, "июля": 7, "июле": 7,
    "август": 8, "августа": 8, "августе": 8,
    "сентябрь": 9, "сентября": 9, "сентябре": 9,
    "октябрь": 10, "октября": 10, "октябре": 10,
    "ноябрь": 11, "ноября": 11, "ноябре": 11,
    "декабрь": 12, "декабря": 12, "декабре": 12,
}
_MONTH_TITLES = {
    1: "Январь", 2: "Февраль", 3: "Март", 4: "Апрель",
    5: "Май", 6: "Июнь", 7: "Июль", 8: "Август",
    9: "Сентябрь", 10: "Октябрь", 11: "Ноябрь", 12: "Декабрь",
}
_HOMOGLYPHS = str.maketrans({"Т": "T", "О": "O", "т": "T", "о": "O"})


def normalize_maintenance_kind(value: str) -> str:
    if not value:
        return ""
    cleaned = re.sub(r"[\s\-]+", "", value.strip()).translate(_HOMOGLYPHS).upper()
    return cleaned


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


def source_calendar(content, checksum, *, training_site=False, timezone=None, scenario=None):
    doc=extract(content,expected_sha256=checksum)
    return from_document(doc, training_site=training_site, timezone=timezone, scenario=scenario)


def _work_list(visible,checksum):
    """A dated calendar cannot be inferred from frequency or an unlabelled number."""
    roles={"работа":"title","работы":"title","наименование операции":"title","наименование работ":"title","операция":"title",
           "вид то":"kind","тип то":"kind","периодичность":"frequency","время, мин":"minutes",
           "длительность, мин":"minutes","трудозатраты, мин":"minutes","время на операцию, мин":"minutes",
           "время, ч":"hours","длительность, ч":"hours","время на опер. ч":"hours",
           "время на операцию, ч":"hours","трудозатраты, ч":"hours"}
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


def _day_band_length(sheet, day_row, offset):
    count = 0
    while count < 32 and _literal(sheet, f"{_column(offset + count + 1)}{day_row}") == str(count + 1):
        count += 1
    if 28 <= count <= 31 and _literal(sheet, f"{_column(offset + count + 1)}{day_row}") != str(count + 1):
        return count
    return 0


def _flat_grids(visible):
    """One operation per row; the day band and time unit must be explicit."""
    aliases={"работа":"B","операция":"B","наименование операции":"B","наименование работ":"B","вид то":"C",
             "тип то":"C","периодичность":"D","длительность, мин":"E","время, мин":"E","трудозатраты, мин":"E",
             "длительность, ч":"E","время, ч":"E","время на опер. ч":"E","время на операцию, ч":"E",
             "трудозатраты, ч":"E","1":"first"}
    for name,sheet in visible:
        if _literal(sheet,"A1").casefold()!="система" or not _literal(sheet,"B1"):
            continue
        for row in range(2,16):
            keys=[(_column(i),_literal(sheet,f"{_column(i)}{row}").casefold()) for i in range(1,45)]
            matches=[(aliases[value],col) for col,value in keys if value in aliases]
            cols=dict(matches)
            if len(cols)!=5 or len(matches)!=5:
                continue
            first=_coord(cols["first"]+"1")[0]
            if any(_coord(cols[key]+"1")[0]>=first for key in "BCDE"):
                continue
            minutes=dict(keys)[cols["E"]].endswith("мин")
            yield name,sheet,(cols,row,first-1,minutes)


def _flexible_grids(visible, already_matched):
    """Detect single-sheet or reordered-column monthly schedules with an explicit 28..31 day band."""
    role_aliases = {
        "№": "A", "№ п/п": "A", "пункт": "A", "код": "A",
        "работа": "B", "работы": "B", "операция": "B", "наименование операции": "B",
        "наименование работ": "B", "наименование то": "B",
        "вид то": "C", "тип то": "C", "вид обслуживания": "C",
        "периодичность": "D", "частота": "D",
        "время на опер. ч": "E", "время на операцию, ч": "E", "время, ч": "E",
        "длительность, ч": "E", "трудозатраты, ч": "E", "норма времени, ч": "E",
        "время, мин": "E", "длительность, мин": "E", "трудозатраты, мин": "E",
        "норма времени, мин": "E", "время на операцию, мин": "E",
    }
    for name, sheet in visible:
        if name in already_matched:
            continue
        for h_row in range(1, 16):
            keys = [(_column(i), _literal(sheet, f"{_column(i)}{h_row}").casefold()) for i in range(1, 45)]
            matches = [(role_aliases[val], col, val) for col, val in keys if val in role_aliases]
            cols = {role: col for role, col, _ in matches}
            if len(cols) != len(matches) or not {"B", "C", "D", "E"} <= cols.keys():
                continue
            max_meta_col = max(_coord(cols[k] + "1")[0] for k in ("B", "C", "D", "E"))
            found_day = None
            for candidate_day_row in (h_row, h_row + 1):
                for start_col in range(max_meta_col + 1, 20):
                    if _day_band_length(sheet, candidate_day_row, start_col - 1):
                        found_day = (candidate_day_row, start_col - 1)
                        break
                if found_day:
                    break
            if not found_day:
                continue
            day_row, offset = found_day
            e_label = next(val for role, _, val in matches if role == "E")
            in_minutes = e_label.endswith("мин")
            hierarchical = ("A" in cols) or (day_row > h_row)
            yield name, sheet, (cols, day_row, offset, in_minutes, hierarchical, h_row)
            break


def _infer_header_period(sheet, max_row, max_col):
    found_month = None
    found_year = None
    for r in range(1, max_row + 1):
        for c in range(1, max_col + 1):
            val = _literal(sheet, f"{_column(c)}{r}")
            if not val:
                continue
            iso = re.search(r"\b(20[2-9]\d)-(0[1-9]|1[0-2])\b", val)
            if iso:
                found_year = found_year or int(iso.group(1))
                found_month = found_month or int(iso.group(2))
            ru_num = re.search(r"\b(0[1-9]|1[0-2])\.(20[2-9]\d)\b", val)
            if ru_num:
                found_month = found_month or int(ru_num.group(1))
                found_year = found_year or int(ru_num.group(2))
            for word in re.findall(r"[А-Яа-яЁё]+", val):
                m = _MONTH_NAMES.get(word.casefold())
                if m and found_month is None:
                    found_month = m
            yr = re.search(r"\b(20[2-9]\d)\b", val)
            if yr and found_year is None:
                found_year = int(yr.group(1))
    return found_month, found_year


def _infer_system_name(sheet, title, layout, header_row):
    if layout and len(layout) == 4:
        return _literal(sheet, "B1")
    if not layout:
        return _literal(sheet, "A2") or title
    if _literal(sheet, "A1").casefold() == "система" and _literal(sheet, "B1"):
        return _literal(sheet, "B1")
    for r in range(1, max(1, header_row)):
        for c in range(1, 10):
            val = _literal(sheet, f"{_column(c)}{r}")
            if not val:
                continue
            if val.casefold().startswith("система:") and val[8:].strip():
                return val[8:].strip()
            if "система" in val.casefold() and "перечень" not in val.casefold():
                return val
    return title


def from_document(doc, *, training_site=False, timezone=None, scenario=None):
    checksum=doc.sha256
    visible=[(name,s) for name,s in doc.sheets.items() if s.state=="visible"]
    parameters=[(name,s) for name,s in visible if any(_literal(s,f"A{i}")=="Учитываемый фонд" for i in range(1,101))]
    schedules=[(name,s,None) for name,s in visible if _literal(s,"B3")=="Наименование операции"
               and _literal(s,"D3")=="Периодичность" and _literal(s,"E3").casefold()=="время на опер. ч"
               and (len(parameters)==1 or _day_band_length(s,4,7)>0)]
    schedules.extend(_flat_grids(visible))
    if not parameters:
        schedules.extend(_flexible_grids(visible, {name for name, _, _ in schedules}))
    if len(schedules)!=1 or len(parameters)>1:
        return _work_list(visible,checksum)
    title,sheet,layout=schedules[0]
    if layout is None:
        cols, day_row, offset, in_minutes, hierarchical, header_row = {k:k for k in "ABCDE"}, 4, 7, False, True, 3
    elif len(layout) == 4:
        cols, day_row, offset, in_minutes = layout
        hierarchical, header_row = False, day_row
    else:
        cols, day_row, offset, in_minutes, hierarchical, header_row = layout
    duration_col=cols["E"]
    review = []
    scenario_meta = None
    groups = {}

    if len(parameters) == 1:
        parameter_title,params=parameters[0]
        values={}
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
        plan_timezone = values.get("Часовой пояс")
        roster_title = shifts[0][0] if shifts else None
    else:
        days_in_band = _day_band_length(sheet, day_row, offset)
        if not days_in_band:
            return _work_list(visible, checksum)
        header_month, header_year = _infer_header_period(sheet, day_row, offset + days_in_band)
        cfg = scenario or {}
        month = int(cfg["month"]) if cfg.get("month") else header_month
        if not month or not 1 <= month <= 12:
            return _work_list(visible, checksum)
        year = int(cfg["year"]) if cfg.get("year") else (header_year or 2027)
        if not 2000 <= year <= 2200:
            raise ValueError("Некорректный год в сценарных параметрах.")
        days = monthrange(year, month)[1]
        if days != days_in_band:
            raise ValueError(f"В шапке листа {days_in_band} дн., а в {_MONTH_TITLES[month].lower()} {year} г. — {days} дн. Уточните месяц или год.")
        start = date(year, month, 1)
        hours = _number(str(cfg.get("shift_hours", "22")))
        share = _number(str(cfg.get("to_share", "0.6666666666666666")))
        if not 0 < hours <= 24 or not 0 < share <= 1:
            raise ValueError("Проверьте фонд смены и долю ТО.")
        capacity = int((hours * 60 * share).to_integral_value())
        if not capacity:
            raise ValueError("Доступный фонд ТО смены должен быть больше нуля.")
        begin = str(cfg.get("shift_begin", "08:00"))
        finish = str(cfg.get("shift_end", "08:00"))
        shift_label = f"{begin}–{finish} (+1)" if finish <= begin else f"{begin}–{finish}"
        training = bool(training_site or cfg.get("training"))
        plan_timezone = str(cfg.get("timezone") or timezone or "Asia/Yekaterinburg")
        parameter_title = "Сценарные параметры (не из книги)"
        roster_title = "Учебная ротация (3 условных сотрудника)" if training else None
        shifts = []
        calendar = []
        for i in range(days):
            day = start + timedelta(days=i)
            slot = dict(date=day.isoformat(), minutes=Decimal(0), jobs=[], shift=shift_label)
            if training:
                slot["worker"] = i % 3 + 1
            calendar.append(slot)
        reserve_minutes = int((hours * 60).to_integral_value()) - capacity
        if not header_year and not cfg.get("year"):
            review.append(
                f"В книге найден месяц «{_MONTH_TITLES[month]}», но не указан год — применён сценарный год {year}."
            )
        review.append(
            f"Параметры смены в книге отсутствуют: применён сценарный расчёт ({hours} ч фонд смены, "
            f"{capacity} мин ТО, {reserve_minutes} мин резерв, смена {shift_label}). Не является утверждённой нормой."
        )
        scenario_meta = dict(
            unconfirmed=True,
            year=year,
            month=month,
            explicit_year=bool(header_year),
            shift_hours=str(hours),
            to_share=str(round(float(share), 4)),
            shift_begin=begin,
            shift_end=finish,
        )

    last_row=max((_coord(k)[1] for k,c in sheet.cells.items() if c.text),default=day_row)
    if last_row>2000:
        raise ValueError("Больше 2000 строк в исходном графике. Расчёт не сокращён.")
    tasks,excluded,windows=[],[],[]
    nonstandard_kinds={}
    row=day_row+1
    section=""

    def read(col, index):
        mapped = cols.get(col)
        if not mapped:
            return ""
        return _literal(sheet, f"{mapped}{index}")

    def row_marks(index):
        found = []
        for d in range(1, days + 1):
            val = _literal(sheet, f"{_column(offset + d)}{index}")
            if val:
                found.append((d, val))
        return tuple(found)

    while row<=last_row:
        name,kind,frequency=(read(col,row) for col in "BCD")
        if not kind and hierarchical:
            section=name or section
            row+=1
            continue
        end=row
        if row in groups:
            end,first,last=groups[row]
            if end>last_row or any(read("C",r)!=kind or read("D",r)!=frequency for r in range(row,end+1)):
                raise ValueError("В составе комплекса разные виды ТО или периодичность.")
        elif hierarchical:
            base_marks = row_marks(row) if (not read("E", row) and kind and frequency) else ()
            check_end = row
            if base_marks:
                while (check_end < last_row
                       and read("A", check_end + 1)
                       and read("B", check_end + 1)
                       and read("C", check_end + 1) == kind
                       and read("D", check_end + 1) == frequency
                       and not read("E", check_end + 1)
                       and row_marks(check_end + 1) == base_marks):
                    check_end += 1
            if (check_end > row
                    and check_end < last_row
                    and not read("A", check_end + 1)
                    and read("B", check_end + 1)
                    and read("C", check_end + 1) == kind
                    and read("D", check_end + 1) in ("", frequency)
                    and read("E", check_end + 1)
                    and not row_marks(check_end + 1)):
                end = check_end + 1
                while (end < last_row and not read("A", end + 1)
                       and read("B", end + 1) and read("C", end + 1) == kind):
                    end += 1
                first, last = check_end + 1, end
                review.append(
                    f"Строки {row}–{end}: подпункты {row}–{check_end} объединены с перечнем точек "
                    f"{first}–{last} в единый комплекс за проход (время не умножалось)."
                )
            else:
                while (end < last_row and not read("A", end + 1)
                       and read("B", end + 1) and read("C", end + 1) == kind):
                    end += 1
                first, last = (row if read("E", row) or row == end else row + 1), end
        else:
            first, last = row, end

        if kind and normalize_maintenance_kind(kind) not in ("TO1", "TO2", "TO3"):
            nonstandard_kinds.setdefault(kind, []).append(row)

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
        elif not marks and not frequency:
            reason="Не указаны периодичность и отметки на месяц"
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
            excluded.append(dict(row=row,end=end,title=name,section=section,reason=reason,kind=kind,frequency=frequency,
                                 minutes=duration,parts=labels,source=address,title_cell=f"{cols['B']}{row}"))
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

    for raw_kind, kind_rows in nonstandard_kinds.items():
        review.append(
            f"Строки {', '.join(map(str, kind_rows))}: нестандартный вид обслуживания «{raw_kind}» "
            f"— требует подтверждения классификации ТО."
        )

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
    excluded_sheets = {title} | ({ parameters[0][0] } if parameters else set()) | {x[0] for x in shifts}
    other=_work_list([(n,s) for n,s in visible if n not in excluded_sheets],checksum)
    if other:
        excluded.extend(other["excluded"])
    result = dict(
        month=start.isoformat()[:7],
        source=title,
        parameters=parameter_title,
        sha256=checksum,
        system=_infer_system_name(sheet, title, layout, header_row),
        capacity=capacity,
        reserve=hours*60-capacity,
        roster=roster_title,
        days=calendar,
        tasks=tasks,
        excluded=excluded,
        count=len(windows),
        minutes=sum(d["minutes"] for d in calendar),
        training=training,
        timezone=plan_timezone,
        split=split,
        review=review,
        overload=sum(d["minutes"]>capacity for d in calendar),
    )
    if scenario_meta:
        result["scenario"] = scenario_meta
    return result

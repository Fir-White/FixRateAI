"""Project explicitly dated workbook rows through the existing order and calendar model."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timezone
import json
import re
from uuid import NAMESPACE_URL, uuid4, uuid5
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.orm import joinedload

from app.catalog_excel import read_workbook
from .assignments import _lock
from .draft_resources import equipment_reservations
from .order_table import NewRow, _hours, _materialize, new_order_source, new_order_window
from .projections import Views
from .registry import lock_registry_catalog
from .calendar import legacy_slot_issue, refuse_legacy_slots
from .schedule_sources import explicit_columns, hidden_row, inspect_sources, location, purchase_header_column, value
from .workbook_grid import PORTION, grid_row_start
from .workbook_procurement import inspect_procurement

SCHEDULE_SHEET = "График ППР"
SCHEDULE_HEADERS = ("Код работы", "Инвентарный номер", "Код операции", "Начало", "Крайний срок", "План, чел.-ч", "Примечание")
ADD_MATERIALIZATION = "Сохранение графика ППР из Excel"


@dataclass
class ScheduleRow:
    number: int
    offset: int
    key: str
    asset: str
    operation: str
    start: datetime
    due: date
    hours: str | None
    note: str
    sheet: str
    columns: tuple[str, ...]
    system_id: str | None
    source_column: str | None = None
    source_axis: str | None = None
    source_operation: str | None = None
    execution_slot: int = 1
    source_day: date | None = None
    quantity_ordinal: int | None = None

    @property
    def nominal_day(self) -> date:
        return self.source_day or self.start.date()


@dataclass
class ScheduleReview:
    rows: list
    issues: list
    sources: list
    sheets: list
    procurement: list


def _issue(message, row=None, column=None, order=None):
    return dict(message=message, sheet=row.sheet if row else SCHEDULE_SHEET, row=row.number if row else None,
                offset=row.offset if row else 0,
                column=(row.source_column or row.columns[ord(column)-ord("A")] or None) if row and column else None,
                 **(dict(execution_slot=row.execution_slot) if row and row.execution_slot > 1 else {}),
                task_id=str(order.work_order_id) if order else None, task_title=order.operation_snapshot.get("title") if order else None)


def _result(state, issues=(), rows=(), *, added=0, changed=0, sources=()):
    days = [row.start.date().isoformat() for row in rows]
    return dict(state=state, recognized=len(rows), added=added, changed=changed,
                starts_on=min(days, default=None), ends_on=max(days, default=None),
                issue_count=len(issues), issues=list(issues[:100]), sources=list(sources))


def _align_grid_offsets(sheets, rows, issues):
    offsets = {}
    for sheet, cells in sheets.items():
        if start := grid_row_start(sheet, cells):
            offsets[sheet] = {number: index // PORTION * PORTION
                              for index, (number, _) in enumerate(cells[start:])}
    if not offsets:
        return
    for row in rows:
        if positions := offsets.get(row.sheet):
            row.offset = positions.get(row.number, row.offset)
    for issue in issues:
        positions, number = offsets.get(issue["sheet"]), issue["row"]
        if number is None or positions is None:
            continue
        if (offset := positions.get(number)) is not None:
            issue["offset"] = offset
        else:
            issue.update(row=None, column=None, offset=0)


def parse_schedule(content, document_type, options):
    hidden = {}
    try:
        sheets = read_workbook(content, datetime_cells=True, provenance=True, sheet_states=hidden)
    except ValueError as error:
        return ScheduleReview([], [_issue(str(error))], [], [], [])
    explicit, schedule_headers, procurement_headers = {}, {}, {}
    for sheet, cells in sheets.items():
        explicit[sheet] = []
        for index, (number, row) in enumerate(cells):
            if hidden_row(row):
                continue
            columns = explicit_columns(row)
            if columns:
                explicit[sheet].append((index, columns))
                schedule_headers.setdefault(sheet, (number, columns[0], index))
            if sheet not in procurement_headers and (column := purchase_header_column(row)):
                procurement_headers[sheet] = (number, column, index)
    summaries, source_issues, inferred_headers = inspect_sources(
        {sheet: cells for sheet, cells in sheets.items() if not hidden[sheet] and not explicit[sheet]}, options.get("year"))
    schedule_headers.update(inferred_headers)
    by_sheet = {item["sheet"]: item for item in summaries}
    choices = options.get("sheets", {})
    rows, issues, keys, manifest, selected, gaps = [], [], set(), [], set(), []
    for sheet, cells in sheets.items():
        choice = choices.get(sheet, {})
        proposed = ("maintenance_schedule" if sheet in schedule_headers else
                    "procurement_plan" if sheet in procurement_headers else None)
        purpose = choice.get("purpose") or document_type
        included = not hidden[sheet] and choice.get("included", True)
        manifest.append(dict(sheet=sheet, hidden=hidden[sheet], included=included, purpose=purpose,
                             proposed=proposed, axis=by_sheet.get(sheet, {}).get("axis"),
                             explicit=bool(explicit[sheet]), system_id=choice.get("system_id")))
        if not included:
            continue
        if purpose in ("maintenance_schedule", "procurement_plan") and proposed and proposed != purpose:
            label = "закупки" if proposed == "procurement_plan" else "работы ТО и ППР"
            number, column, index = schedule_headers.get(sheet) or procurement_headers[sheet]
            gaps.append(location(f"На листе найдены {label}. Проверьте назначение листа.", sheet, number, column, index) |
                        {"code": "purpose_mismatch"})
            continue
        if document_type != "maintenance_schedule" or purpose != document_type:
            continue
        selected.add(sheet)
        blocks = explicit[sheet]
        for (header, columns), (end, _) in zip(blocks, blocks[1:] + [(len(cells), ())]):
            _parse_explicit_sheet(cells, sheet, header, end, columns, rows, issues, keys, choice.get("system_id"))
    procurement, procurement_issues = inspect_procurement(sheets, manifest)
    if document_type != "maintenance_schedule":
        issues = gaps + procurement_issues
    else:
        issues.extend(gaps)
        if not any(explicit[sheet] for sheet in selected):
            issues.extend(issue for issue in source_issues if issue["sheet"] in selected)
            if not issues:
                issues.append(location("Выберите лист с подтверждёнными кодами работ, оборудования, операций и явными сроками.",
                                       next((sheet for sheet in sheets if sheet in selected), next(iter(sheets), SCHEDULE_SHEET))))
        if not rows and not issues:
            issues.append(location("Добавьте хотя бы одну работу в график.", next(sheet for sheet in sheets if sheet in selected)))
    _align_grid_offsets(sheets, rows, issues)
    return ScheduleReview(rows, issues, summaries, manifest, procurement)


def _parse_explicit_sheet(source, sheet, header, end, columns, rows, issues, keys, system_id):
    for index, (number, cells) in enumerate(source[header + 1:end], header + 1):
        if hidden_row(cells):
            continue
        raw = [value(cells, col) for col in columns]
        if not any(raw) and not any(cells.get(col, {}).get("formula") for col in columns):
            continue
        mark = ScheduleRow(number, index // 100 * 100, raw[0], raw[1], raw[2], datetime.min, date.min, None,
                           raw[6], sheet, columns, system_id)
        formula = next((col for col, source_col in zip("ABCDEFG", columns)
                        if cells.get(source_col, {}).get("formula")), None)
        if formula:
            issues.append(_issue("Вставьте подтверждённое значение вместо формулы.", mark, formula))
            continue
        for column, field in zip("ABCDE", raw):
            if not field:
                issues.append(_issue("Заполните поле «" + SCHEDULE_HEADERS[ord(column) - ord("A")] + "».", mark, column))
        if not all(raw[:5]):
            continue
        if len(mark.key) > 80 or mark.key in keys:
            issues.append(_issue("Укажите уникальный код работы длиной до 80 символов.", mark, "A"))
            continue
        keys.add(mark.key)
        try:
            if re.fullmatch(r"\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}", raw[3]):
                mark.start = datetime.strptime(raw[3], "%d.%m.%Y %H:%M")
            elif re.fullmatch(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::00)?", raw[3]):
                mark.start = datetime.fromisoformat(raw[3])
            else:
                raise ValueError()
            if not 2000 <= mark.start.year <= 2099:
                raise ValueError()
        except ValueError:
            issues.append(_issue("Укажите местную дату и время, например 2027-01-20 09:00.", mark, "D"))
            continue
        try:
            deadline = raw[4].removesuffix("T00:00:00")
            if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", deadline):
                mark.due = datetime.strptime(deadline, "%d.%m.%Y").date()
            elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", deadline):
                mark.due = date.fromisoformat(deadline)
            else:
                raise ValueError()
        except ValueError:
            issues.append(_issue("Укажите крайний срок в формате ГГГГ-ММ-ДД.", mark, "E"))
            continue
        if raw[5]:
            mark.hours = raw[5].replace(",", ".")
        if len(mark.note) > 500:
            issues.append(_issue("Примечание должно занимать до 500 символов.", mark, "G"))
            continue
        rows.append(mark)


def _bindings(v, rows):
    return _bindings_for(v, {row.asset for row in rows})


def _bindings_for(v, assets):
    model = v.models["rule_equipment"]
    rule = v.models["maintenance_rules"]
    asset = v.models["equipment"]
    records = v.session.scalars(select(model).join(model.equipment).where(
        model.site_id == v.principal.site_id, asset.asset_code.in_(assets),
    ).options(joinedload(model.equipment), joinedload(model.rule).joinedload(rule.operation),
              joinedload(model.rule).joinedload(rule.edition))).all()
    choices = defaultdict(list)
    for binding in records:
        current = binding.rule
        code = current.schedule_parameters.get("operation_metadata", {}).get("code") or current.operation.code
        if current.publication_status == "published" and current.edition.is_approved and current.operation.is_active:
            choices[binding.equipment.asset_code, code].append(binding)
    return choices


def _linked(v, book_id, *, write=False):
    order_type = v.models["work_orders"]
    entry_type = v.models["schedule_entries"]
    scope = dict(site=v.principal.site_id, book=book_id)
    links = v.session.execute(text("""SELECT row_key,work_order_id,order_revision,entry_revision
        FROM source_workbook_schedule_rows WHERE site_id=:site AND book_id=:book"""), scope).mappings().all()
    if not links:
        return {}
    orders_query = select(order_type).where(
        order_type.site_id == scope["site"], order_type.work_order_id.in_({row["work_order_id"] for row in links}),
    ).order_by(order_type.work_order_id)
    orders = v.session.scalars(orders_query.with_for_update() if write else orders_query).all()
    entries_query = select(entry_type).where(entry_type.site_id == scope["site"],
        entry_type.schedule_entry_id.in_({order.schedule_entry_id for order in orders})).order_by(entry_type.schedule_entry_id)
    entries = {entry.schedule_entry_id: entry for entry in v.session.scalars(entries_query.with_for_update() if write else entries_query)}
    by_id = {order.work_order_id: order for order in orders}
    return {link["row_key"]: (link, by_id.get(link["work_order_id"]),
            entries.get(by_id[link["work_order_id"]].schedule_entry_id) if link["work_order_id"] in by_id else None) for link in links}


def _plan(v, book_id, rows, *, write, check_omitted=True):
    issues, changes, matched = [], [], []
    tz = ZoneInfo(v.principal.timezone)
    now = datetime.now(timezone.utc)
    linked = _linked(v, book_id, write=write)
    order_ids = [order.work_order_id for _, order, _ in linked.values() if order is not None]
    params = dict(site=v.principal.site_id, orders=order_ids)
    protected = set(v.session.scalars(text("""
        SELECT work_order_id FROM work_reports WHERE site_id=:site AND work_order_id=ANY(CAST(:orders AS uuid[]))
        UNION
        SELECT work_order_id FROM work_assignments WHERE site_id=:site AND work_order_id=ANY(CAST(:orders AS uuid[]))
            AND status NOT IN ('cancelled','declined')
        """), params))
    if check_omitted:
        for key in sorted(set(linked) - {row.key for row in rows}):
            _, order, entry = linked[key]
            if order and entry and order.status != "cancelled" and entry.status == "planned":
                issues.append(_issue(f"Работа «{key}» уже есть в календаре. Восстановите её строку или отмените наряд отдельно.", order=order))
    choices = _bindings(v, rows)
    sources = Views(v.session, v.models, v.principal)
    sources.prefetch("engineering_systems", "system_id")
    sources.prefetch("maintenance_types", "maintenance_type_id")
    sources.prefetch("rule_required_skills", "maintenance_rule_id")
    sources.prefetch("checklist_templates", "operation_template_id")
    snapshots, slots = {}, set()
    for row in rows:
        link, order, entry = linked.get(row.key, (None, None, None))
        if link and (order is None or entry is None or order.status == "cancelled" or entry.status != "planned"):
            issues.append(_issue("Работа связана с закрытым вхождением. Сверьте код работы в календаре.", row, "A"))
            continue
        candidates = [binding for binding in choices[row.asset, row.operation] if
                      binding.valid_from <= row.start.date() and (binding.valid_to is None or row.start.date() <= binding.valid_to)
                      and binding.rule.active_from <= row.start.date()
                      and (binding.rule.active_until is None or row.start.date() <= binding.rule.active_until)]
        if len(candidates) != 1:
            issues.append(_issue("Для инвентарного номера и кода операции нужна одна действующая подтверждённая привязка.", row, "C"))
            continue
        binding = candidates[0]
        if row.system_id and str(binding.system_id) != row.system_id:
            issues.append(_issue("Оборудование относится к другой инженерной системе. Сверьте назначение листа.", row, "B"))
            continue
        if entry and (entry.binding_id != binding.binding_id or entry.regulatory_deadline_on != row.due
                      or entry.execution_slot != row.execution_slot
                      or (row.source_day is not None and entry.source_date != row.nominal_day)):
            issues.append(_issue("Для работы в календаре изменение оборудования, операции, номера выполнения или крайнего срока требует отдельного согласования.",
                                 row, "E" if entry.regulatory_deadline_on != row.due else "C"))
            continue
        slot = (binding.binding_id, row.nominal_day, row.execution_slot)
        if slot in slots:
            issues.append(_issue("На эту дату повторяется то же выполнение операции на этом оборудовании.", row, "D"))
            continue
        slots.add(slot)
        try:
            command = NewRow(kind="new", binding_id=binding.binding_id, due_date=row.due, planned_start=row.start,
                             planned_person_hours=row.hours, note=row.note)
        except ValidationError:
            issues.append(_issue("Плановые трудозатраты должны быть положительным числом с точностью до сотых.", row, "F"))
            continue
        hours = _hours(command.planned_person_hours)
        changed_column = "D"
        stale_link = link and (link["order_revision"] != order.revision or link["entry_revision"] != entry.revision)
        if order and order.planned_start_at and order.planned_start_at.astimezone(tz).replace(tzinfo=None) == row.start:
            snapshot = order.operation_snapshot
            same_hours = snapshot.get("planned_person_hours") == hours
            if same_hours and snapshot.get("worksheet_note", "") == row.note:
                if stale_link:
                    matched.append((row, order, entry))
                continue
            changed_column = "G" if same_hours else "F"
        if order and order.status == "completed":
            issues.append(_issue("Наряд завершён. Правки этой строки можно сохранить только в Excel.", row, changed_column, order))
            continue
        if order and (order.status != "draft" or order.started_at or order.work_order_id in protected):
            issues.append(_issue("Наряд назначен, начат или имеет отчёт. Подтвердите правку отдельно в нарядах.",
                                 row, changed_column, order))
            continue
        if stale_link:
            issues.append(_issue("Наряд изменился вне Excel. Сверьте строку с текущими данными наряда.",
                                 row, changed_column, order))
            continue
        if order and order.operation_snapshot.get("operation_version") != binding.rule.rule_version:
            issues.append(_issue("Регламент этой работы изменился. Сверьте наряд перед переносом.", row, "C"))
            continue
        try:
            if binding.binding_id not in snapshots:
                snapshots[binding.binding_id] = new_order_source(sources, binding)
            start, end, deadline, earliest, _ = new_order_window(binding, command.planned_start, row.due, now, tz)
        except HTTPException as error:
            issues.append(_issue(str(error.detail), row, "D"))
            continue
        changes.append(dict(row=row, binding=binding, order=order, entry=entry, hours=hours, start=start, end=end,
                            deadline=deadline, earliest=earliest, snapshot=snapshots[binding.binding_id]))
    if changes:
        _check_intervals(v, changes, issues, now, write)
    return changes, issues, matched


def _check_intervals(v, changes, issues, now, write):
    ids = {item["binding"].binding_id for item in changes}
    assets = {item["binding"].equipment_id for item in changes}
    if write:
        _lock(v, "equipment", equipment_id=assets)
    days = [day for item in changes for day in (item["row"].start.date(), item["row"].nominal_day)]
    start, end = min(item["start"] for item in changes), max(item["end"] for item in changes)
    excluded = {item["entry"].schedule_entry_id for item in changes if item["entry"] is not None}
    occupied, original_dates = set(), set()
    for record in v.session.execute(text("""
        SELECT schedule_entry_id,binding_id,planned_date,source_date,execution_slot,status
        FROM schedule_entries WHERE site_id=:site AND binding_id=ANY(:bindings)
          AND (planned_date BETWEEN :first AND :last OR source_date BETWEEN :first AND :last)
        """), dict(site=v.principal.site_id, bindings=list(ids), first=min(days), last=max(days))):
        if record.status == "planned" and record.schedule_entry_id not in excluded and record.source_date is None:
            occupied.add((record.binding_id, record.planned_date, record.execution_slot))
        if record.source_date is not None:
            original_dates.add((record.binding_id, record.source_date, record.execution_slot))
    bookings, unknown = equipment_reservations(v, start, end, now, assets)
    targets = [item["order"].work_order_id for item in changes if item["order"] is not None]
    for asset, left, right in v.session.execute(text("""
        SELECT a.equipment_id,w.planned_start_at,w.planned_end_at
        FROM work_order_equipment a JOIN work_orders w USING(site_id,work_order_id)
        WHERE a.site_id=:site AND a.equipment_id=ANY(:assets) AND w.status='draft'
          AND w.planned_start_at<:after AND w.planned_end_at>:before
          AND w.work_order_id<>ALL(CAST(:targets AS uuid[]))
        """), dict(site=v.principal.site_id, assets=list(assets), before=start, after=end, targets=targets)):
        bookings.setdefault(asset, []).append((left, right))
    proposed = {}
    for item in sorted(changes, key=lambda change: change["start"]):
        row, binding = item["row"], item["binding"]
        placement_slot = binding.binding_id, row.start.date(), row.execution_slot
        source_slot = binding.binding_id, row.nominal_day, row.execution_slot
        if placement_slot in occupied or (item["entry"] is None and source_slot in original_dates):
            issues.append(_issue("Для оборудования и операции на эту дату уже существует календарное вхождение с тем же номером выполнения.", row, "D"))
        asset = binding.equipment_id
        if asset in unknown or any(left < item["end"] and item["start"] < right for left, right in bookings.get(asset, ())):
            issues.append(_issue("Оборудование занято или его доступность нужно уточнить.", row, "D"))
        if asset in proposed and proposed[asset] > item["start"]:
            issues.append(_issue("Время работы пересекается с другой строкой этого оборудования.", row, "D"))
        proposed[asset] = max(item["end"], proposed.get(asset, item["end"]))


def _calendar_plan(v, book_id, day):
    params = dict(id=uuid4(), site=v.principal.site_id, year=day.year, month=day.month,
                  actor=v.principal.user_id, snapshot=json.dumps(dict(workbook_id=str(book_id))))
    for _ in range(3):
        approved = v.session.scalar(text("""
            SELECT schedule_plan_id FROM schedule_plans
            WHERE site_id=:site AND period_year=:year AND period_month=:month AND status='approved'
            FOR UPDATE
            """), params)
        if approved is not None:
            return approved
        result = v.session.scalar(text("""
            INSERT INTO schedule_plans(schedule_plan_id,site_id,period_year,period_month,revision,status,
                created_by,approved_by,approved_at,source_snapshot)
            SELECT :id,:site,:year,:month,coalesce(max(revision),0)+1,'approved',:actor,:actor,now(),CAST(:snapshot AS jsonb)
            FROM schedule_plans WHERE site_id=:site AND period_year=:year AND period_month=:month
            ON CONFLICT DO NOTHING RETURNING schedule_plan_id
            """), params)
        if result is not None:
            return result
    raise HTTPException(409, "Календарь изменился параллельно. Повторите обновление расписания.")


def _publish(v, book_id, version, changes, *, preparation_revision=None):
    for change in changes:
        refuse_legacy_slots(legacy_slot_issue(change["binding"].rule))
    tz = ZoneInfo(v.principal.timezone)
    plans = {}
    for change in changes:
        day = change["row"].start.date()
        key = (day.year, day.month)
        if key not in plans:
            plans[key] = _calendar_plan(v, book_id, day)
    occupied = defaultdict(int)
    if plans:
        for row in v.session.execute(text("""SELECT schedule_plan_id,maintenance_rule_id,planned_date,max(sequence_no)
            FROM schedule_entries WHERE site_id=:site AND schedule_plan_id=ANY(:ids) GROUP BY 1,2,3"""),
            dict(site=v.principal.site_id, ids=list(plans.values()))):
            occupied[(row[0], row[1], row[2])] = row[3]
    links = []
    for item in changes:
        row, order, entry, binding = item["row"], item["order"], item["entry"], item["binding"]
        rule = binding.rule
        day = row.start.date()
        plan_id = plans[(day.year, day.month)]
        if not entry or (entry.schedule_plan_id, entry.planned_date) != (plan_id, day):
            index = (plan_id, rule.maintenance_rule_id, day)
            occupied[index] += 1
            next_seq = occupied[index]
        else:
            next_seq = entry.sequence_no
        provenance = dict(book_id=str(book_id), version=version, sheet=row.sheet, row_key=row.key)
        if row.source_column:
            provenance.update(row=row.number, column=row.source_column, axis=row.source_axis,
                              asset_code=row.asset, operation_code=row.operation,
                              source_operation=row.source_operation, execution_slot=row.execution_slot,
                              source_day=row.nominal_day.isoformat(),
                              preparation_revision=preparation_revision)
            if row.quantity_ordinal is not None:
                provenance["quantity_ordinal"] = row.quantity_ordinal
        entry_data = dict(schedule_plan_id=plan_id, sequence_no=next_seq, planned_date=day, planned_at=item["start"],
                          earliest_date=item["earliest"])
        if entry:
            facts = dict(action="update", task_id=str(order.work_order_id), title=order.operation_snapshot["title"],
                         planned_person_hours=item["hours"], note=row.note,
                         before_start=order.planned_start_at.isoformat() if order.planned_start_at else None,
                         before_note=order.operation_snapshot.get("worksheet_note", ""))
            _materialize(v, dict(item, selection=None, entry=None), facts, ADD_MATERIALIZATION, tz, workbook_source=provenance)
            for field, value in entry_data.items():
                setattr(entry, field, value)
            if row.source_column:
                entry.rule_snapshot = dict(entry.rule_snapshot, workbook_schedule=provenance)
            entry.revision += 1
            identity, order_revision, entry_revision = order.work_order_id, order.revision, entry.revision
        else:
            identity = uuid5(NAMESPACE_URL, f"fixrate:workbook-order:{book_id}:{row.key}")
            entry_id = uuid5(NAMESPACE_URL, f"fixrate:workbook-occurrence:{book_id}:{row.key}")
            v.repo.add("schedule_entries", site_id=v.principal.site_id, system_id=binding.system_id,
                       schedule_entry_id=entry_id, source_occurrence_id=entry_id, source_date=row.nominal_day,
                       execution_slot=row.execution_slot,
                       maintenance_rule_id=binding.maintenance_rule_id, binding_id=binding.binding_id,
                       regulatory_deadline_on=row.due, regulatory_deadline_at=item["deadline"],
                       rule_snapshot=dict(operation=dict(title=item["snapshot"]["title"], code=item["snapshot"]["code"]),
                                          workbook_schedule=provenance), **entry_data)
            snapshot = dict(item["snapshot"], earliest_date=str(item["earliest"]), worksheet_due_date=str(row.due),
                            planned_person_hours=item["hours"], worksheet_note=row.note, workbook_schedule=provenance)
            facts = dict(action="create", task_id=str(identity), title=snapshot["title"], due_date=str(row.due))
            saved = _materialize(v, dict(item,schedule_entry_id=entry_id,snapshot=snapshot), facts,
                                 ADD_MATERIALIZATION, tz, workbook_source=provenance)
            order_revision, entry_revision = saved["revision"], 1
        links.append(dict(site=v.principal.site_id, book=book_id, key=row.key, task=identity,
                          order_rev=order_revision, entry_rev=entry_revision))
    if links:
        v.session.flush()
        v.session.execute(text("""INSERT INTO source_workbook_schedule_rows(site_id,book_id,row_key,work_order_id,order_revision,entry_revision)
            VALUES (:site,:book,:key,:task,:order_rev,:entry_rev)
            ON CONFLICT (site_id,book_id,row_key) DO UPDATE SET order_revision=excluded.order_revision,entry_revision=excluded.entry_revision"""), links)


def _review(v, options, parsed):
    systems = sorted(v.rows("engineering_systems"), key=lambda row: (row.name, str(row.system_id)))
    return dict(options=options, sheets=parsed.sheets, procurement=parsed.procurement,
                systems=[dict(id=str(row.system_id), name=row.name) for row in systems])


def check_schedule(v, book_id, content, document_type, options):
    parsed = parse_schedule(content, document_type, options)
    rows, issues, sources = parsed.rows, parsed.issues, parsed.sources
    review = _review(v, options, parsed)
    if document_type != "maintenance_schedule":
        return _result("source_only", issues, sources=sources) | review
    if issues:
        return _result("needs_data", issues, rows, sources=sources) | review
    changes, issues, matched = _plan(v, book_id, rows, write=False)
    issues.extend(_issue("Наряд изменился вне Excel. Сохраните график, чтобы подтвердить совпадение данных.",
                         row, "A", order) for row, order, _ in matched)
    return _result("requires_review" if issues else "ready", issues, rows, sources=sources) | review | {"pending": len(changes)}


def synchronize_schedule(v, book, content, document_type, options, publish=True):
    parsed = parse_schedule(content, document_type, options)
    rows, issues, sources = parsed.rows, parsed.issues, parsed.sources
    review = _review(v, options, parsed)
    if document_type not in ("maintenance_schedule", "procurement_plan"):
        return _result("source_only", issues, sources=sources) | review
    book_id, version = book["book_id"], book["version"]
    if document_type == "maintenance_schedule" and not rows:
        prepared = v.session.scalar(text("""
            SELECT schedule_result FROM source_workbooks
            WHERE site_id=:site AND book_id=:book AND schedule_checked_version=:version
              AND schedule_applied_version=:version AND schedule_result ? 'preparation'
        """), dict(site=v.principal.site_id, book=book_id, version=version))
        if prepared:
            pending = prepared["preparation"]["unselected"] or prepared["preparation"].get("issues", 0)
            return dict(prepared, state="requires_review" if pending else "current", sources=sources) | review
    if document_type == "procurement_plan":
        result = _result("source_only", issues, sources=sources) | {"procurement": parsed.procurement}
    elif issues:
        result = _result("needs_data", issues, rows, sources=sources)
    elif not publish:
        result = _result("unchecked", rows=rows, sources=sources)
    else:
        lock_registry_catalog(v.session, v.principal.site_id)
        changes, issues, matched = _plan(v, book_id, rows, write=True)
        if issues:
            result = _result("requires_review", issues, rows, sources=sources)
        elif not changes:
            result = _result("current", rows=rows, sources=sources)
        else:
            try:
                with v.session.begin_nested():
                    _publish(v, book_id, version, changes)
            except HTTPException as error:
                if error.status_code != 409:
                    raise
                result = _result("update_failed", [_issue(str(error.detail))], rows, sources=sources)
            else:
                added = sum(item["order"] is None for item in changes)
                result = _result("updated", rows=rows, added=added, changed=len(changes) - added, sources=sources)
        if matched and result["state"] in ("current", "updated"):
            v.session.execute(text("""UPDATE source_workbook_schedule_rows
                SET order_revision=:order_revision,entry_revision=:entry_revision
                WHERE site_id=:site AND book_id=:book AND row_key=:key"""), [
                dict(site=v.principal.site_id, book=book_id, key=row.key, order_revision=order.revision,
                     entry_revision=entry.revision) for row, order, entry in matched
            ])
    v.session.execute(text("""UPDATE source_workbooks
        SET schedule_checked_version=:version,schedule_result=CAST(:result AS jsonb),
            schedule_applied_version=CASE WHEN :applied THEN :version ELSE schedule_applied_version END
        WHERE site_id=:site AND book_id=:book"""),
        dict(site=v.principal.site_id, book=book_id, version=version, result=json.dumps(result, ensure_ascii=False),
             applied=result["state"] in ("current", "updated")))
    return result | review

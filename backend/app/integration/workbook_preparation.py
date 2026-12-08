"""Review and publish selected calendar marks while preserving the XLSX source."""

import hashlib
import hmac
import json
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from io import BytesIO
from typing import Annotated
from uuid import NAMESPACE_URL, UUID, uuid5
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from fastapi import Depends, HTTPException, Path, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app.schemas.workbook_preparation import PreparationManualMapping, WorkbookPreparationOptions
from app.workbook_cells import sheet_parts
from .draft_resources import equipment_reservations
from .management import _edit
from .order_table import new_order_window
from .registry import lock_registry_catalog
from .workbook_preparation_source import inspect_preparation, prepare_schedule
from .workbook_schedule import _bindings_for, _issue, _plan, _publish, _result
from .workbooks import BASE, CACHE, lock_book, read_version, require_editor


PREPARATION = BASE + "/{book_id}/versions/{version}/preparation"
Version = Annotated[int, Path(ge=1, le=2_147_483_647)]
PREVIEW_LIMIT = 100


class PreparationSave(BaseModel):
    model_config = ConfigDict(extra="forbid")

    settings: WorkbookPreparationOptions
    request_id: UUID
    expected_revision: int = Field(ge=0, le=2_147_483_646)
    confirmation_token: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class PreparationSource(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sheet: str = Field(min_length=1, max_length=255)
    manual: PreparationManualMapping


def _source(v, book_id, version, *, include_content=True):
    book = read_version(v, book_id, version, include_content=include_content)
    if book["document_type"] != "maintenance_schedule":
        raise HTTPException(422, "Подготовка ППР доступна для графиков ТО и ППР.")
    return book


def _sheets(content, *, sheet=None, manual=None):
    try:
        return inspect_preparation(content, **({"sheet": sheet, "manual": manual} if manual else {}))
    except ValueError as error:
        raise HTTPException(422, str(error)) from None


def _saved(v, scope):
    row = v.session.execute(text("""
        SELECT revision,settings FROM source_workbook_preparations
        WHERE site_id=:site AND book_id=:book AND version=:version
    """), scope).mappings().first()
    return (row["revision"], row["settings"]) if row else (0, {})


def _choices(v, q):
    return [dict(row) for row in v.session.execute(text("""
        WITH choices AS (
          SELECT DISTINCT e.asset_code,e.name AS asset_name,
                 coalesce(nullif(r.schedule_parameters->'operation_metadata'->>'code',''),o.code) AS operation_code,
                 o.title AS operation_name,s.name AS system_name
          FROM rule_equipment b
          JOIN equipment e USING(site_id,equipment_id)
          JOIN engineering_systems s ON s.site_id=e.site_id AND s.system_id=e.system_id
          JOIN maintenance_rules r ON r.site_id=b.site_id AND r.maintenance_rule_id=b.maintenance_rule_id
          JOIN operation_templates o ON o.site_id=r.site_id AND o.operation_template_id=r.operation_template_id
          JOIN regulation_editions d ON d.site_id=r.site_id AND d.regulation_edition_id=r.regulation_edition_id
          WHERE b.site_id=:site AND e.status='active' AND s.is_active AND o.is_active
            AND r.publication_status='published' AND d.is_approved
        )
        SELECT * FROM choices
        WHERE :q='' OR strpos(lower(concat_ws(' ',asset_code,asset_name,operation_code,operation_name,system_name)),lower(:q))>0
        ORDER BY asset_code,operation_code,operation_name LIMIT 300
    """), dict(site=v.principal.site_id, q=q.strip())).mappings()]


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _signature(sheet):
    return _digest([
        (section.header_row, section.axis, section.month, section.title,
         [(row.row, row.column, row.code, row.title, row.group, row.kind, row.frequency) for row in section.rows])
        for section in sheet.sections
    ])


def _suggestions(v, scope, sheets, saved):
    signatures = {sheet.name: _signature(sheet) for sheet in sheets}
    previous = v.session.scalars(text("""
        SELECT settings FROM source_workbook_preparations
        WHERE site_id=:site AND (book_id<>:book OR version<>:version)
          AND settings ? 'by_sheet'
        ORDER BY updated_at DESC LIMIT 25
    """), scope)
    suggestions = {}
    for historical in previous:
        for name, signature in signatures.items():
            if name in suggestions or name in saved.get("by_sheet", {}):
                continue
            item = historical.get("by_sheet", {}).get(name)
            if item and item["signature"] == signature and not item["settings"].get("manual"):
                reusable = dict(item["settings"])
                # A compatible layout is not confirmation of the dates, marks, or live references.
                reusable.update(year=None, bindings=[], confirmed_marks=False, deadline_same_day=False)
                reusable.pop("deadline_days", None)
                suggestions[name] = reusable
    return suggestions


def _overlap_issues(v, book_id, proposed):
    if not proposed:
        return []
    rows = [item["row"] for item in proposed]
    first = date(min(row.nominal_day.year for row in rows), 1, 1)
    upper = date(max(row.nominal_day.year for row in rows) + 1, 1, 1)
    prior = v.session.execute(text("""
        SELECT coalesce(e.source_date,e.planned_date) AS source_date, e.rule_snapshot->'workbook_schedule' AS source
        FROM schedule_entries e
        JOIN work_orders o USING(site_id,schedule_entry_id)
        WHERE e.site_id=:site AND e.status='planned' AND o.status<>'cancelled'
          AND (e.source_date BETWEEN :first AND :upper OR e.planned_date BETWEEN :first AND :upper)
          AND e.rule_snapshot->'workbook_schedule'->>'asset_code'=ANY(CAST(:assets AS text[]))
          AND e.rule_snapshot->'workbook_schedule'->>'operation_code'=ANY(CAST(:operations AS text[]))
    """), dict(site=v.principal.site_id, first=first, upper=upper,
               assets=list({row.asset for row in rows}), operations=list({row.operation for row in rows}))).mappings()
    by_year = defaultdict(set)
    by_month = defaultdict(set)

    def record(asset, operation, day, source):
        key = asset, operation, day.year
        by_year[key].add(source)
        by_month[(*key, day.month)].add(source)

    for item in prior:
        source = item["source"]
        record(source["asset_code"], source["operation_code"], item["source_date"],
               (source["book_id"], source["sheet"], source.get("axis")))
    for row in rows:
        record(row.asset, row.operation, row.nominal_day, (str(book_id), row.sheet, row.source_axis))
    issues = []
    for row in rows:
        key = row.asset, row.operation, row.nominal_day.year
        scope = str(book_id), row.sheet, row.source_axis
        years = by_year[key] - {scope}
        months = by_month[(*key, row.nominal_day.month)] - {scope}
        overlaps = {other for other in years if "years" in (other[2], row.source_axis)}
        overlaps.update(other for other in months if "months" in (other[2], row.source_axis))
        if overlaps:
            origin = "другого вида графика" if any(other[2] != row.source_axis for other in overlaps) else "другого источника"
            issues.append(_issue(f"По этому оборудованию и операции есть работа из {origin} за этот период. Сверьте источники.", row, "D"))
    return issues


def _safe_plan(v, book_id, rows, *, write):
    remaining, issues = rows, []
    for _ in range(8):
        if not remaining:
            return [], issues, [], set()
        changes, problems, matched = _plan(v, book_id, remaining, write=write, check_omitted=False)
        problems.extend(_overlap_issues(v, book_id, changes))
        if not problems:
            return changes, issues, matched, {row.key for row in remaining}
        issues.extend(problems)
        blocked = {(item["sheet"], item.get("row"), item.get("column")) for item in problems}
        reduced = [row for row in remaining if (row.sheet, row.number, row.source_column) not in blocked]
        if len(reduced) == len(remaining):
            return [], issues, [], set()
        # A rejected move keeps its old reservation. Recheck the reduced plan against it.
        remaining = reduced
    return [], issues + [_issue("Пересечения образуют цепочку. Проверьте меньшую группу работ.")], [], set()


def _changed_source(v, book, settings, sheets, rows):
    """Keep published works when the source removes a mark or shrinks a selected quantity."""
    sheet = settings.sheet
    selection = {binding.row: binding for binding in settings.bindings}
    quantities = {rule.header_row: rule for rule in settings.quantity_rules}
    marks = set()
    selected_cells = set()
    for item in sheets:
        if item.name == sheet:
            for section in item.sections:
                for row in section.rows:
                    operation = row.code or row.title
                    coordinates = {(mark.column, (section.month or settings.month, mark.period)
                                    if section.axis == "days" else (mark.period,)) for mark in row.marks}
                    marks.update((operation, column, period) for column, period in coordinates)
                    binding = selection.get(row.row)
                    if not binding:
                        continue
                    rule = quantities.get(section.header_row)
                    if rule and rule.scope == "year":
                        coordinates = {(rule.annual_column, ())}
                    elif binding.columns is not None:
                        coordinates = {(column, period) for column, period in coordinates if column in binding.columns}
                    axis = {"year": "years", "month": "months"}[rule.scope] if rule else section.axis
                    selected_cells.update((operation, row.row, column, axis, period) for column, period in coordinates)
    prior = v.session.execute(text("""
        SELECT e.rule_snapshot->'workbook_schedule',coalesce(e.source_date,e.planned_date)
        FROM source_workbook_schedule_rows r
        JOIN work_orders o USING(site_id,work_order_id)
        JOIN schedule_entries e USING(site_id,schedule_entry_id)
        WHERE r.site_id=:site AND r.book_id=:book AND e.status='planned' AND o.status<>'cancelled'
          AND e.rule_snapshot->'workbook_schedule'->>'sheet'=:sheet
          AND e.rule_snapshot->'workbook_schedule' ? 'source_operation'
          AND coalesce(e.source_date,e.planned_date) >= :first
          AND coalesce(e.source_date,e.planned_date) < :last
    """), dict(site=v.principal.site_id, book=book["book_id"], sheet=sheet,
               first=date(settings.year, 1, 1), last=date(settings.year + 1, 1, 1))) if settings.year else ()
    generated = {row.key for row in rows}
    retained = {}
    shrunk = {}
    for source, nominal in prior:
        operation = source["source_operation"]
        axis = source.get("axis")
        period = (nominal.month, nominal.day) if axis == "days" else (nominal.month,) if axis == "months" else ()
        cell = operation, source["row"], source["column"], axis, period
        if source["row_key"] not in generated and cell in selected_cells:
            shrunk.setdefault(cell[:4], source)
        # Annual quantities can come from a total column outside the marked calendar.
        elif (source["version"] != book["version"] and axis != "years"
              and (operation, source["column"], period) not in marks):
            retained.setdefault((operation, nominal.month), source)
    if not retained and not shrunk:
        return rows, []
    issues = [
        dict(sheet=sheet, row=source["row"], column=source["column"], offset=0,
             message="В этой версии исчезла ранее опубликованная отметка. Сверьте или перенесите существующий наряд отдельно.")
        for source in retained.values()
    ]
    issues.extend(dict(sheet=sheet, row=source["row"], column=source["column"], offset=0,
                       message="В ячейке стало меньше опубликованных выполнений. Сверьте существующие наряды в календаре.")
                  for source in shrunk.values())
    changed_numbers = {(source["row"], month) for (_, month), source in retained.items()}
    safe = [row for row in rows
            if (row.source_operation, row.nominal_day.month) not in retained
            and (row.number, row.nominal_day.month) not in changed_numbers
            and (row.source_operation, row.number, row.source_column, row.source_axis) not in shrunk]
    return safe, issues


def _quantity_slot_filter(v, book_id, settings):
    if not settings.year or not settings.quantity_rules or not settings.bindings:
        return None, None
    tz = ZoneInfo(v.principal.timezone)
    now = datetime.now(timezone.utc)
    first = datetime(settings.year, 1, 1, tzinfo=tz)
    last = datetime(settings.year + 1, 2, 1, tzinfo=tz)
    choices = _bindings_for(v, {item.asset_code for item in settings.bindings})
    asset_ids = {binding.equipment_id for options in choices.values() for binding in options}
    site = v.principal.site_id
    own = v.session.execute(text("""
        SELECT o.work_order_id,o.status,o.planned_start_at,o.planned_end_at,e.binding_id,e.execution_slot,e.source_date,
               e.rule_snapshot->'workbook_schedule' AS source,b.equipment_id
        FROM source_workbook_schedule_rows r JOIN work_orders o USING(site_id,work_order_id)
        JOIN schedule_entries e USING(site_id,schedule_entry_id)
        JOIN rule_equipment b USING(site_id,binding_id)
        WHERE r.site_id=:site AND r.book_id=:book AND e.status='planned' AND o.status<>'cancelled'
          AND o.planned_start_at<:last AND o.planned_end_at>:first
    """), dict(site=site, book=book_id, first=first, last=last)).mappings().all()
    owned_ids = [item["work_order_id"] for item in own]
    own_starts, own_drafts, own_ordinals = {}, defaultdict(list), defaultdict(dict)
    for item in own:
        source = item["source"] or {}
        cell = source.get("sheet"), source.get("row"), source.get("column")
        key = (item["binding_id"], item["execution_slot"],
               item["planned_start_at"].astimezone(tz).replace(tzinfo=None))
        own_starts[key] = cell, item["planned_start_at"], item["planned_end_at"]
        if item["source_date"] and item["source_date"].year == settings.year and "quantity_ordinal" in source:
            own_ordinals[cell][item["source_date"], item["execution_slot"]] = source["quantity_ordinal"]
        if item["status"] == "draft":
            own_drafts[item["equipment_id"]].append((cell, item["planned_start_at"], item["planned_end_at"]))
    booked, unknown = equipment_reservations(v, first, last, now, asset_ids)
    for asset_id, left, right in v.session.execute(text("""
        SELECT a.equipment_id,o.planned_start_at,o.planned_end_at
        FROM work_order_equipment a JOIN work_orders o USING(site_id,work_order_id)
        WHERE a.site_id=:site AND a.equipment_id=ANY(CAST(:assets AS uuid[]))
          AND o.status='draft' AND o.planned_start_at<:last AND o.planned_end_at>:first
          AND o.work_order_id<>ALL(CAST(:owned AS uuid[]))
    """), dict(site=site, assets=list(asset_ids), first=first, last=last, owned=owned_ids)):
        booked.setdefault(asset_id, []).append((left, right))
    occupied = set(v.session.execute(text("""
        SELECT DISTINCT e.binding_id,coalesce(e.source_date,e.planned_date),e.execution_slot
        FROM schedule_entries e LEFT JOIN work_orders o USING(site_id,schedule_entry_id)
        WHERE e.site_id=:site AND e.binding_id=ANY(CAST(:bindings AS uuid[]))
          AND coalesce(e.source_date,e.planned_date)>=:first AND coalesce(e.source_date,e.planned_date)<:last
          AND NOT coalesce(o.work_order_id=ANY(CAST(:owned AS uuid[])),false)
    """), dict(site=site, bindings=[binding.binding_id for group in choices.values() for binding in group],
               first=first.date(), last=last.date(), owned=owned_ids)).all())

    def binding_on(asset, operation, day):
        matching = [binding for binding in choices[asset, operation] if binding.valid_from <= day
                    and (binding.valid_to is None or day <= binding.valid_to)
                    and binding.rule.active_from <= day
                    and (binding.rule.active_until is None or day <= binding.rule.active_until)]
        return matching[0] if len(matching) == 1 else None

    def window(binding, start, due):
        duration = binding.rule.schedule_parameters.get("planning_duration_minutes")
        if type(duration) is not int or not 0 < duration <= 46080:
            return None
        try:
            begin, end, *_ = new_order_window(binding, start, due, now, tz)
        except HTTPException:
            return None
        return begin, end

    reserved = defaultdict(list)

    def eligible(selection, column, sources, options):
        result = []
        cell = settings.sheet, selection.row, column
        prior = own_ordinals[cell]
        retained = dict.fromkeys(prior.values())
        previous_end = None
        for day, clock, slot in sorted(sources):
            binding = binding_on(selection.asset_code, selection.operation_code, day)
            if binding is None:
                continue
            asset = binding.equipment_id
            start = datetime.combine(day, clock)
            nominal_day = sources[day, clock, slot]
            existing = own_starts.get((binding.binding_id, slot, start))
            if existing and existing[0] == cell:
                begin, end = existing[1:]
            else:
                interval = window(binding, start, day + timedelta(days=options.deadline_days or 0))
                if interval is None or asset in unknown or (binding.binding_id, nominal_day, slot) in occupied:
                    continue
                begin, end = interval
                if any(left < end and begin < right for left, right in booked.get(asset, ())):
                    continue
                if any((owner != cell or (nominal_day, slot) not in prior) and left < end and begin < right
                       for owner, left, right in own_drafts[asset]):
                    continue
            if (previous_end is not None and begin < previous_end
                    or any(left < end and begin < right for left, right in reserved[asset])):
                continue
            previous_end = end
            result.append((day, clock, slot))
            ordinal = prior.get((nominal_day, slot))
            if ordinal:
                retained[ordinal] = (day, clock, slot)
        return result, retained

    def reserve(rows):
        for row in rows:
            binding = binding_on(row.asset, row.operation, row.start.date())
            if binding is None:
                continue
            existing = own_starts.get((binding.binding_id, row.execution_slot, row.start))
            interval = existing[1:] if existing else window(binding, row.start, row.due)
            if interval:
                reserved[binding.equipment_id].append(interval)

    return eligible, reserve


def _preview(v, book, content, settings, revision, *, write=False):
    sheets = _sheets(content, sheet=settings.sheet, manual=settings.manual)
    try:
        filter_slots, reserve_rows = _quantity_slot_filter(v, book["book_id"], settings)
        rows, issues = prepare_schedule(content, settings, sheets=sheets, quantity_slots=filter_slots,
                                        reserve_rows=reserve_rows)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    issues = list(issues)
    available, source_issues = _changed_source(v, book, settings, sheets, rows)
    issues.extend(source_issues)
    selection = {item.row: item for item in settings.bindings}
    annual_headers = {rule.header_row for rule in settings.quantity_rules if rule.scope == "year"}
    unselected = 0
    for sheet in sheets:
        for section in sheet.sections:
            for row in section.rows:
                if not row.marks and (sheet.name != settings.sheet or section.header_row not in annual_headers):
                    continue
                item = selection.get(row.row) if sheet.name == settings.sheet else None
                if item is None or (item.columns is not None and
                                    not {mark.column for mark in row.marks}.issubset(item.columns)):
                    unselected += 1
    def row_slot(row):
        return row.asset, row.operation, row.nominal_day, row.execution_slot

    slots = Counter(map(row_slot, available))
    unique = []
    for row in available:
        if slots[row_slot(row)] > 1:
            issues.append(_issue("В выбранных строках совпадают оборудование, операция, дата и номер выполнения.", row, "D"))
        else:
            unique.append(row)
    changes, problems, matched, verified = _safe_plan(v, book["book_id"], unique, write=write)
    issues.extend(problems)
    if not rows and not issues and not settings.quantity_rules:
        issues.append(_issue("Выберите работы с подтверждёнными календарными отметками."))
    added = sum(item["order"] is None for item in changes)
    pending = len(changes)
    changes_by_key = {item["row"].key: item for item in changes}
    tz = ZoneInfo(v.principal.timezone)
    displayed = []
    for row in sorted(rows, key=lambda row: (row.start, row.sheet, row.number, row.key)):
        change = changes_by_key.get(row.key)
        status = ("update" if change["order"] else "create") if change else (
            "existing" if row.key in verified else "blocked")
        item = dict(key=row.key, sheet=row.sheet, row=row.number, column=row.source_column,
                    asset_code=row.asset, operation_code=row.operation, start=row.start.isoformat(),
                    deadline=row.due.isoformat(), planned_hours=row.hours, status=status,
                    execution_slot=row.execution_slot, source_day=row.nominal_day.isoformat())
        if change:
            binding = change["binding"]
            item.update(asset_name=binding.equipment.name, operation_name=change["snapshot"]["title"],
                        normative_hours=str(binding.rule.norm_hours), normative_unit=change["snapshot"]["norm_unit"],
                        end=change["end"].astimezone(tz).replace(tzinfo=None).isoformat())
        displayed.append(item)
    result = dict(rows=displayed, total=len(rows), pending=pending,
                  added=added, changed=pending-added,
                  issues=issues[:PREVIEW_LIMIT], issue_count=len(issues), unselected=unselected,
                  readiness=dict(confirmed_labor=len(verified), total_occurrences=len(rows)),
                  confirmation_token=None)
    if pending:
        result["confirmation_token"] = _digest(dict(
            actor=v.principal.user_id, site=v.principal.site_id, book=book["book_id"],
            version=book["version"], source=book["sha256"], revision=revision,
            settings=settings.model_dump(mode="json"), blocked=issues,
            changes=[(item["row"].key, item["row"].execution_slot, item["binding"].binding_id, item["binding"].maintenance_rule_id,
                      item["binding"].rule.rule_version, item["start"], item["end"], item["deadline"],
                      item["hours"], item["snapshot"],
                      item["order"].revision if item["order"] else None,
                      item["entry"].revision if item["entry"] else None) for item in changes],
        ))
    return result, [item["row"] for item in changes], changes, matched, sheets


def register_routes(app, views):
    def scope_for(v, book_id, version):
        return dict(site=v.principal.site_id, book=book_id, version=version)

    @app.get(PREPARATION)
    def load(book_id: UUID, version: Version, response: Response,
             q: str = Query("", max_length=120), v=Depends(views)):
        require_editor(v)
        response.headers.update(CACHE)
        if q.strip():
            _source(v, book_id, version, include_content=False)
            return dict(choices=_choices(v, q))
        book = _source(v, book_id, version)
        content = bytes(book["content"])
        scope = scope_for(v, book_id, version)
        revision, saved = _saved(v, scope)
        settings_by_sheet = {name: item["settings"] for name, item in saved.get("by_sheet", {}).items()}
        settings = settings_by_sheet.get(saved.get("active_sheet"))
        manual = PreparationManualMapping.model_validate(settings["manual"]) if settings and settings.get("manual") else None
        sheets = _sheets(content, sheet=settings["sheet"] if settings else None, manual=manual)
        with ZipFile(BytesIO(content)) as package:
            source_sheets = list(sheet_parts(package))
        return dict(book_id=book_id, version=version, source_sha256=book["sha256"],
                    sheets=sheets, source_sheets=source_sheets, choices=_choices(v, q), settings=settings,
                    settings_by_sheet=settings_by_sheet, revision=revision,
                    suggestions=_suggestions(v, scope, sheets, saved))

    @app.post(PREPARATION + "/source")
    def source(book_id: UUID, version: Version, command: PreparationSource, response: Response, v=Depends(views)):
        require_editor(v)
        response.headers.update(CACHE)
        book = _source(v, book_id, version)
        return dict(sheets=_sheets(bytes(book["content"]), sheet=command.sheet, manual=command.manual))

    @app.post(PREPARATION + "/preview")
    def preview(book_id: UUID, version: Version, settings: WorkbookPreparationOptions,
                response: Response, v=Depends(views)):
        require_editor(v)
        response.headers.update(CACHE)
        book = _source(v, book_id, version)
        revision, _ = _saved(v, scope_for(v, book_id, version))
        result, _, _, _, _ = _preview(v, book, bytes(book["content"]), settings, revision)
        return result

    @app.post(PREPARATION)
    def save(book_id: UUID, version: Version, command: PreparationSave, response: Response, v=Depends(views)):
        require_editor(v)
        response.headers.update(CACHE)
        actor = v.principal.user_id
        scope = scope_for(v, book_id, version)
        identity = uuid5(NAMESPACE_URL,
                         f"fixrate:workbook-preparation:{scope['site']}:{actor}:{book_id}:{command.request_id}")
        digest = _digest(dict(version=version, command=command.model_dump(mode="json")))
        with _edit(v, roles=("chief_engineer",), exact_roles=True, permission="edit_source_workbook"):
            latest = lock_book(v, book_id)
            previous = v.rows("audit_events", audit_event_id=identity)
            if previous:
                receipt = previous[0].after_snapshot
                if receipt["digest"] != digest:
                    raise HTTPException(409, "Этот запрос уже использован для других настроек подготовки.")
                return receipt["response"]
            if latest != version:
                raise HTTPException(409, "Версия книги изменилась. Откройте последнюю версию.")
            book = _source(v, book_id, version)
            revision, stored = _saved(v, scope)
            if revision != command.expected_revision:
                raise HTTPException(409, "Подготовка изменилась в другом окне. Откройте актуальные настройки.")
            apply = command.confirmation_token is not None
            if apply:
                lock_registry_catalog(v.session, scope["site"])
            result, rows, changes, matched, sheets = _preview(
                v, book, bytes(book["content"]), command.settings, revision, write=apply)
            if apply:
                expected = result["confirmation_token"]
                if not expected or not hmac.compare_digest(command.confirmation_token, expected):
                    raise HTTPException(409, "Предпросмотр устарел или содержит замечания. Проверьте график ещё раз.")
                _publish(v, book_id, version, changes, preparation_revision=revision+1)
                if matched:
                    v.session.execute(text("""
                        UPDATE source_workbook_schedule_rows
                        SET order_revision=:order_revision,entry_revision=:entry_revision
                        WHERE site_id=:site AND book_id=:book AND row_key=:key
                    """), [dict(site=scope["site"], book=book_id, key=row.key,
                                order_revision=order.revision, entry_revision=entry.revision)
                          for row, order, entry in matched])
                calendar = _result("requires_review" if result["unselected"] or result["issue_count"] else "updated",
                                   issues=result["issues"], rows=rows, added=result["added"], changed=result["changed"])
                calendar["issue_count"] = result["issue_count"]
                calendar["preparation"] = dict(unselected=result["unselected"], issues=result["issue_count"])
                v.session.execute(text("""
                    UPDATE source_workbooks
                    SET schedule_checked_version=:version,schedule_applied_version=:version,
                        schedule_result=CAST(:result AS jsonb)
                    WHERE site_id=:site AND book_id=:book
                """), dict(scope, result=json.dumps(calendar, ensure_ascii=False)))
            current_sheet = next((item for item in sheets if item.name == command.settings.sheet), None)
            if current_sheet is None:
                raise HTTPException(422, "Выберите исходный лист для сохранения настроек.")
            settings = command.settings.model_dump(mode="json")
            stored = dict(active_sheet=current_sheet.name, by_sheet=stored.get("by_sheet", {}) | {
                current_sheet.name: dict(settings=settings, signature=_signature(current_sheet)),
            })
            v.session.execute(text("""
                INSERT INTO source_workbook_preparations(site_id,book_id,version,revision,settings,updated_by)
                VALUES (:site,:book,:version,:revision,CAST(:settings AS jsonb),:actor)
                ON CONFLICT (site_id,book_id,version) DO UPDATE
                SET revision=EXCLUDED.revision,settings=EXCLUDED.settings,
                    updated_by=EXCLUDED.updated_by,updated_at=now()
            """), dict(scope, revision=revision+1, actor=actor, settings=json.dumps(stored, ensure_ascii=False)))
            result["confirmation_token"] = None
            receipt = dict(preview=result, applied=apply, revision=revision+1, settings=settings)
            v.repo.add("audit_events", audit_event_id=identity, site_id=scope["site"], actor_type="user",
                       actor_user_id=actor, entity_type="source_workbooks", entity_id=book_id,
                       action="apply_preparation" if apply else "save_preparation",
                       after_snapshot=dict(digest=digest, version=version, source_sha256=book["sha256"],
                                           settings=settings, response=receipt))
            return receipt

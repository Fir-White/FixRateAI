"""Lightweight source workbook editing and transactional equipment synchronization."""

from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
import json
from uuid import NAMESPACE_URL, UUID, uuid5
from zipfile import ZipFile

from fastapi import Depends, HTTPException, Path, Query, Response
from pydantic import ValidationError
from sqlalchemy import text

from app.catalog_excel import column, read_workbook, xml
from app.schemas.management import EquipmentCreate, EquipmentEdit
from app.schemas.workbooks import WorkbookCellsResult, WorkbookCellsSave
from app.workbook_appearance import workbook_appearance
from app.workbook_cells import add_sheet, cell_is_protected, change_sheet_structure, column_index, patch_sheet, sheet_parts, sheet_protection
from .workbook_inserts import copy_workbook_links, plan_row_inserts
from .management import _edit, save_equipment
from .registry import lock_registry_catalog
from .registry_excel import EQ, GROUP_LABELS, PART, WORK
from .workbook_registry_rows import PARTS, PART_ID, WORKS, BINDING, apply_related, columns_for, read_related, row_locks, writable
from .workbooks import BASE, CACHE, _checked, _read_guard, append_version, change_type, lock_book, read_version, require_editor


FIELDS = {
    "Код системы": "system_code", "Система": "system_name", "Группа": "system_group",
    "Инвентарный номер": "asset_code", "Название": "name", "Расположение": "location",
    "Дата ввода": "commissioned_on", "Серийный номер": "serial_number", "Состояние": "status",
    "Ревизия": "revision", "ID здания": "site_id", "Происхождение": "data_origin",
}
WRITABLE = set(FIELDS.values()) - {"revision", "site_id", "data_origin", "system_name", "system_group"}
REQUIRED = {"Код системы", "Инвентарный номер", "Название"}
PORTION = 100
MANAGED_HEADERS = {"Оборудование": EQ, WORKS: WORK, PARTS: PART}
MANAGED_SHEETS = {name.casefold() for name in (*MANAGED_HEADERS, "Изменения нарядов")}


def _sheet(content, title=None, document_type=None):
    try:
        sheets = read_workbook(content, provenance=True)
        preferred = {"parts": PARTS, "maintenance_schedule": "График ППР" if "График ППР" in sheets else WORKS,
                     "registry": "Оборудование"}.get(document_type)
        title = title if title is not None else preferred if preferred in sheets else next(iter(sheets))
        if title not in sheets:
            raise HTTPException(404, "Лист Excel не найден.")
        return list(sheets), title, sheets[title]
    except (ValueError, OverflowError, AttributeError) as error:
        raise HTTPException(422, str(error) if isinstance(error, ValueError) else "Не удалось прочитать лист Excel.") from None


@contextmanager
def _worksheet(content, title):
    try:
        with ZipFile(BytesIO(content)) as package:
            parts = sheet_parts(package)
            sheet = xml(package.read(parts[title]))
            yield package, parts, sheet, sheet_protection(sheet)
    except (AttributeError, OverflowError, ValueError) as error:
        raise HTTPException(422, "Не удалось прочитать разметку листа Excel.") from error


def _headers(title, rows):
    if title != "Оборудование" or not rows:
        return {}
    labels = {key: cell["value"] for key, cell in rows[0][1].items() if cell["value"]}
    if not REQUIRED.issubset(labels.values()) or len(set(labels.values())) != len(labels):
        return {}
    return {key: FIELDS[label] for key, label in labels.items() if label in FIELDS}


def grid_row_start(title, rows):
    """Exclude the first row when it supplies the editor's column headings."""
    return int(bool(_headers(title, rows) or columns_for(title, rows)))


def _values(cells):
    return {key: item["value"] for key, item in cells.items()}


def _records(v, book, version, title, rows, fields):
    site = v.principal.site_id
    refs = {}
    asset_col = next(key for key, field in fields.items() if field == "asset_code")
    site_col = next((key for key, field in fields.items() if field == "site_id"), None)
    for number, values in rows:
        if site_col is not None and values.get(site_col) not in (None, "", str(site)):
            continue
        refs[number] = values.get(asset_col, "")
    if not refs:
        return {}
    params = dict(site=site, book=book, version=version, sheet=title, numbers=list(refs), codes=list(set(refs.values())))
    rows = v.session.execute(text("""
        SELECT e.equipment_id,e.asset_code,e.name,e.location,e.commissioned_on,e.serial_number,e.status,e.revision,
               e.site_id,e.properties->>'data_origin' AS data_origin,s.code AS system_code,
               s.name AS system_name,s.system_group
        FROM equipment e JOIN engineering_systems s USING (site_id,system_id)
        WHERE e.site_id=:site AND (e.asset_code=ANY(:codes) OR e.equipment_id IN (
            SELECT l.equipment_id FROM source_workbook_equipment l
            WHERE l.site_id=:site AND l.book_id=:book AND l.version=:version
              AND l.sheet_name=:sheet AND l.row_number=ANY(:numbers)
        ))
    """), params).mappings().all()
    links = dict(v.session.execute(text("""
        SELECT row_number,equipment_id FROM source_workbook_equipment
        WHERE site_id=:site AND book_id=:book AND version=:version AND sheet_name=:sheet AND row_number=ANY(:numbers)
    """), params).all())
    by_id = {record["equipment_id"]: record for record in rows}
    by_code = {record["asset_code"]: record for record in rows}
    return {number: by_id.get(links[number]) if number in links else by_code.get(code) for number, code in refs.items()}


def _values_for_registry(record, fields):
    result = {}
    for column, field in fields.items():
        value = record[field]
        if field == "system_group":
            value = GROUP_LABELS.get(value, "")
        result[column] = "" if value is None else str(value)
    return result


def _revision(record):
    return f'{record["equipment_id"]}:{record["revision"]}' if record else None


def _save_links(v, book, version, title, links):
    if links:
        v.session.execute(text("""
            INSERT INTO source_workbook_equipment(site_id,book_id,version,sheet_name,row_number,equipment_id)
            VALUES (:site,:book,:version,:sheet,:row,:equipment)
            ON CONFLICT (site_id,book_id,version,sheet_name,row_number) DO UPDATE SET equipment_id=EXCLUDED.equipment_id
        """), [dict(site=v.principal.site_id, book=book, version=version, sheet=title, row=row, equipment=identity)
               for row, identity in links.items()])


def link_registry_rows(v, book, version, sheets):
    title = "Оборудование"
    rows = sheets.get(title, [])
    fields = _headers(title, rows)
    if fields:
        records = _records(v, book, version, title, [(number, _values(cells)) for number, cells in rows[1:]], fields)
        _save_links(v, book, version, title, {row: record["equipment_id"] for row, record in records.items() if record})


def _sync(v, book, version, title, sheet_rows, fields, command, inserted=None):
    lock_registry_catalog(v.session, v.principal.site_id)
    originals = {number: _values(cells) for number, cells in sheet_rows[1:]}
    records = _records(v, book, version, title,
                       [(item.row, originals[item.row]) for item in command.edits if item.row in originals], fields)
    all_columns = {field: column for column, field in fields.items()}
    systems = {row.code: row for row in v.rows("engineering_systems")}
    updates, added, links = {}, [], {}
    ordered = [(item.row, item.registry_revision, item.values, False, False) for item in command.edits]
    ordered += [(number, None, values, True, True) for number, values in (inserted or {}).items()]
    last_row = max((number for number, _ in sheet_rows), default=0)
    ordered += [(last_row + i + 1, None, values, True, False) for i, values in enumerate(command.added)]
    dirty = set()
    for number, revision, values, is_new, explicit in ordered:
        if not is_new and number not in originals:
            raise HTTPException(422, f"Строка {number}: заголовок или отсутствующая строка.")
        if any(fields.get(column) not in WRITABLE for column in values):
            raise HTTPException(422, f"Строка {number}: изменять можно только поля оборудования.")
        record = records.get(number)
        original = originals.get(number, {})
        if original.get(all_columns.get("site_id"), "") not in ("", str(v.principal.site_id)):
            raise HTTPException(422, f"Строка {number} относится к другому объекту.")
        if record and record["equipment_id"] in dirty:
            raise HTTPException(422, f"Строка {number}: оборудование уже изменяется в этом пакете.")
        if revision != _revision(record):
            raise HTTPException(409, f"Строка {number}: оборудование изменилось. Откройте данные ещё раз.")
        current = _values_for_registry(record, fields) if record else original
        merged = {**current, **values}
        payload = {field: merged.get(column, "").strip() for column, field in fields.items() if field in WRITABLE}
        system = systems.get(payload.pop("system_code"))
        if system is None:
            raise HTTPException(422, f"Строка {number}: укажите код существующей системы объекта.")
        for field in ("location", "serial_number", "commissioned_on"):
            if field in payload and not payload[field]:
                payload[field] = None
        payload["status"] = payload.get("status") or "active"
        try:
            data = EquipmentEdit(**payload, system_id=system.system_id, expected_revision=record["revision"]) if record else EquipmentCreate(
                **payload, system_id=system.system_id, data_origin="customer")
        except ValidationError as error:
            field = error.errors()[0]["loc"]
            label = next((label for label, key in FIELDS.items() if field and key == field[0]), "данные оборудования")
            raise HTTPException(422, f"Строка {number}: проверьте поле «{label}».") from None
        try:
            saved = save_equipment(v, data, record["equipment_id"] if record else None, _locked=True)
        except HTTPException as error:
            raise HTTPException(error.status_code, f"Строка {number}: {error.detail}") from None
        dirty.add(saved["equipment_id"])
        links[number] = saved["equipment_id"]
        merged = original | {column: str(getattr(data, field) if getattr(data, field) is not None else "")
                             for column, field in fields.items() if field in WRITABLE and field != "system_code"}
        merged[all_columns["system_code"]] = system.code
        for field, value in (("system_name", system.name), ("system_group", GROUP_LABELS.get(system.system_group, "")),
                             ("revision", saved["revision"]), ("site_id", v.principal.site_id),
                             ("data_origin", saved["properties"].get("data_origin", "customer"))):
            if field in all_columns:
                merged[all_columns[field]] = str(value)
        diff = {column: value for column, value in merged.items() if value != original.get(column, "")}
        if is_new:
            if explicit:
                updates[number] = diff
            else:
                added.append(diff)
        else:
            updates[number] = diff
    return updates, added, links


def register_routes(app, views):
    path = BASE + "/{book_id}/versions/{version}/cells"

    @app.get(BASE + "/{book_id}/versions/{version}/search")
    def search_workbook(book_id: UUID, response: Response, q: str = Query(min_length=1, max_length=160),
                        version: int = Path(ge=1, le=2_147_483_647),
                        include_analysis: bool = Query(False), v=Depends(views)):
        _read_guard(v)
        info = read_version(v, book_id, version, include_content=True, include_analysis=include_analysis)
        response.headers.update(CACHE)
        needle = q.strip().casefold()
        if not needle:
            return dict(matches=[], truncated=False)
        sheets = read_workbook(bytes(info["content"]), include_formula_text=True)
        matches = []
        for title, rows in sheets.items():
            display = rows[1:] if grid_row_start(title, rows) else rows
            for index, (number, cells) in enumerate(display):
                for key, cell in cells.items():
                    if needle not in cell["value"].casefold() and needle not in (cell["formula_text"] or "").casefold():
                        continue
                    if len(matches) == 500:
                        return dict(matches=matches, truncated=True)
                    matches.append(dict(sheet=title, number=number, key=key, offset=0))
        return dict(matches=matches, truncated=False)

    @app.get(path)
    def cells(book_id: UUID, response: Response, version: int = Path(ge=1, le=2_147_483_647),
              sheet: str | None = Query(None, max_length=255), offset: int = Query(0, ge=0, le=5000),
              find: str = Query("", max_length=160), row: int | None = Query(None, ge=1, le=1048576),
              include_analysis: bool = Query(False), v=Depends(views)):
        _read_guard(v)
        info = read_version(v, book_id, version, include_content=True, include_analysis=include_analysis)
        content = bytes(info["content"])
        names, title, rows = _sheet(content, sheet, info["document_type"])
        latest = v.session.scalar(text("SELECT max(version) FROM source_workbook_versions WHERE site_id=:site AND book_id=:book"),
                                  dict(site=v.principal.site_id, book=book_id))
        fields = _headers(title, rows)
        related = columns_for(title, rows)
        registered = bool(fields or related)
        headers = _values(rows[0][1]) if registered else {}
        display = rows[1:] if registered else rows
        # The browser editor loads the full sheet in one response: no page offset.
        page = display
        records = (_records(v, book_id, version, title, [(n, _values(cells)) for n, cells in page], fields)
                   if fields and latest == version else {})
        related_rows = (read_related(v,title,[(n,_values(cells)) for n,cells in page],related,reading=True)
                        if related and latest==version else {})
        related_identity = next((col for col,label in related.items() if label in (PART_ID,BINDING)), None)
        allowed = writable(title) if related else set()
        columns = sorted({key for _, row in rows for key in row}, key=column_index)
        if not registered:
            columns = sorted(set(columns) | {column(n) for n in range(1, 9)}, key=column_index)
        with _worksheet(content, title) as (package, parts, worksheet, spans):
            appearance = workbook_appearance(package, worksheet, parts, title, page,
                                             structure=title.casefold() not in MANAGED_SHEETS and latest == version)
        displayed = {number for number, _ in page}
        appearance["merges"] = [coords for coords, merged in spans if merged
                                and any(coords[1] <= number <= coords[3] for number in displayed)]
        matches = []
        needle = find.strip().casefold()
        truncated = False
        if needle:
            for index, (number, cells) in enumerate(display):
                for key, cell in cells.items():
                    if needle not in cell["value"].casefold() and needle not in (cell["formula_text"] or "").casefold():
                        continue
                    if len(matches) == 500:
                        truncated = True
                        break
                    matches.append(dict(number=number, key=key, offset=0))
                if truncated:
                    break
        response.headers.update(CACHE)
        return dict(sheets=names, sheet=title, total=len(display), limit=len(display), offset=0, latest_version=latest, registry=registered,
                    registry_kind="equipment" if fields else "maintenance" if related and title==WORKS else "part" if related else None,
                    appearance=appearance, matches=matches, matches_truncated=truncated,
                    can_add=max((n for n, _ in rows), default=0)<1048576 and not cell_is_protected("A", max((n for n, _ in rows), default=0)+1, spans),
                    columns=[dict(key=key,title=headers.get(key,key),editable=(fields.get(key) in WRITABLE if fields else
                                  related.get(key) in allowed if related else True))
                             for key in columns], rows=[
                        dict(number=number, values=_values(cells) | (
                            _values_for_registry(records[number], fields) if records.get(number) else related_rows.get(number,{}).get("values",{})),
                             styles={key: cell["style"] for key, cell in cells.items() if cell["style"] in appearance["styles"]},
                             formulas={key: "=" + cell["formula_text"] if cell["formula_text"] else "Формула Excel"
                                       for key, cell in cells.items() if cell["formula"]},
                             locked=list(set(key for key in columns if cells.get(key,{}).get("formula") or cell_is_protected(key,number,spans))
                                         |set(row_locks(title,related,related_rows.get(number),
                                             bool(cells.get(related_identity,{}).get("value") and not related_rows.get(number))))),
                             removable=not fields and not related_rows.get(number,{}).get("read_only") and not (
                                 cells.get(related_identity,{}).get("value") and not related_rows.get(number)) and not (
                                 any(cell["formula"] for cell in cells.values()) or any(top<=number<=bottom for (_,top,_,bottom),_ in spans)),
                             registry_revision=_revision(records.get(number)) if fields else related_rows.get(number,{}).get("token"))
                        for number,cells in page])

    @app.post(path, response_model=WorkbookCellsResult)
    def save_cells(book_id: UUID, command: WorkbookCellsSave, response: Response,
                   version: int = Path(ge=1, le=2_147_483_647),
                   include_analysis: bool = Query(False), v=Depends(views)):
        require_editor(v)
        response.headers.update(CACHE)
        actor, site = v.principal.user_id, v.principal.site_id
        identity = uuid5(NAMESPACE_URL, f"fixrate:workbook-cells:{site}:{actor}:{book_id}:{command.request_id}")
        identity_fields = command.model_dump(mode="json")
        if not command.inserts:
            identity_fields.pop("inserts")
        if command.schedule_options is None:
            identity_fields.pop("schedule_options")
        if command.publish_schedule:
            identity_fields.pop("publish_schedule")
        if command.rename_sheet is None:
            identity_fields.pop("rename_sheet")
        if not command.delete_sheet:
            identity_fields.pop("delete_sheet")
        if not command.sync_schedule:
            for field in ("sync_schedule", "document_type", "expected_type"):
                identity_fields.pop(field)
        digest = sha256(json.dumps(identity_fields, sort_keys=True).encode()).hexdigest()
        with _edit(v, roles=("chief_engineer",), exact_roles=True, permission="edit_source_workbook"):
            current = lock_book(v, book_id, include_analysis=include_analysis)
            previous = v.rows("audit_events", audit_event_id=identity)
            if previous:
                result = previous[0].after_snapshot
                if result["digest"] != digest or result["base"] != version:
                    raise HTTPException(409, "Ключ повторного сохранения относится к другим правкам.")
                return dict(workbook=read_version(v, book_id, result["version"], include_analysis=include_analysis),
                            registry_saved=result["registry_saved"], last_row=result["last_row"], schedule=result.get("schedule"))
            if current != version:
                raise HTTPException(409, "Книга уже изменилась. Откройте последнюю версию.")
            original = read_version(v, book_id, version, include_content=True, include_analysis=include_analysis)
            if command.expected_type is not None and command.expected_type != original["document_type"]:
                raise HTTPException(409, "Тип графика уже изменился. Откройте документ заново.")
            if command.document_type is not None and command.document_type != original["document_type"]:
                change_type(v, original, command.document_type)
            content = bytes(original["content"])
            if command.new_sheet:
                try:
                    content = add_sheet(content, command.sheet)
                    template = MANAGED_HEADERS.get(command.sheet)
                    if command.sheet == "График ППР":
                        from .workbook_schedule import SCHEDULE_HEADERS

                        template = SCHEDULE_HEADERS
                    if template:
                        content = patch_sheet(content,command.sheet,[],[],{},
                                              [{column(i+1):label for i,label in enumerate(template)}])
                except ValueError as error:
                    raise HTTPException(422, str(error)) from None
            title = command.sheet
            if command.rename_sheet is not None or command.delete_sheet:
                if title.casefold() in MANAGED_SHEETS or (command.rename_sheet or "").casefold() in MANAGED_SHEETS:
                    raise HTTPException(422, "Служебные листы FixRate нельзя переименовать или удалить.")
                try:
                    content = change_sheet_structure(content, title, command.rename_sheet)
                except ValueError as error:
                    raise HTTPException(422, str(error)) from None
                title = command.rename_sheet
            _, title, rows = _sheet(content, title, original["document_type"])
            with _worksheet(content, title) as (_, _, _, spans):
                fields = _headers(title, rows)
                related = columns_for(title, rows)
            updates, added, links = ({event.row: event.values for event in command.edits}, command.added, {})
            affected = 0
            removed = command.removed
            plan = plan_row_inserts(command, content, title, rows, spans, registered=bool(fields or related))
            if plan is not None:
                outcome, command = plan
                content, rows, spans = outcome.content, outcome.rows, outcome.spans
                removed = command.removed
            inserted = outcome.inserted if plan is not None else None
            if fields:
                if removed:
                    raise HTTPException(422,"Оборудование выводят из эксплуатации через поле «Состояние».")
                updates, added, links = _sync(v, book_id, version, title, rows, fields, command, inserted=inserted)
                affected = len(links)
            elif related:
                lock_registry_catalog(v.session,v.principal.site_id)
                updates, added, affected = apply_related(v,title,rows,related,command,inserted=inserted)
            elif plan is not None:
                updates, added = {**outcome.edits, **outcome.inserted}, command.added
            try:
                updated = content
                if updates or added or removed:
                    updated = patch_sheet(content,title,rows,spans,updates,added,removed,validate_result=False)
                _, final_sheets = _checked(original["filename"], updated)
            except ValueError as error:
                raise HTTPException(422, str(error)) from None
            options = original["schedule_options"]
            if command.schedule_options is not None:
                options = command.schedule_options.model_dump(mode="json", exclude_none=True, exclude_defaults=True)
                if set(options.get("sheets", {})) - set(final_sheets):
                    raise HTTPException(422, "Настройки указывают на отсутствующий лист.")
                system_ids = {str(row.system_id) for row in v.rows("engineering_systems")}
                if any(choice.get("system_id") not in system_ids for choice in options.get("sheets", {}).values()
                       if choice.get("system_id")):
                    raise HTTPException(422, "Выберите инженерную систему текущего объекта.")
                selected = {sheet: choice for sheet, choice in options.pop("sheets", {}).items() if choice}
                if selected:
                    options["sheets"] = selected
            if command.rename_sheet is not None or command.delete_sheet:
                choices = dict(options.get("sheets", {}))
                previous_choice = choices.pop(command.sheet, None)
                if previous_choice is not None and command.rename_sheet:
                    choices[command.rename_sheet] = previous_choice
                options = {**options, "sheets": choices}
            saved = append_version(v, book_id, current, updated, sha256(updated).hexdigest(), options,
                                   sheet_count=len(final_sheets), include_analysis=include_analysis)
            if saved["version"] != current:
                copy_workbook_links(v, book_id, current, saved["version"], title,
                                    outcome.blocks if plan is not None else [])
            _save_links(v, book_id, saved["version"], title, links)
            last_row = max((number for number, _ in rows), default=0) + len(added)
            schedule = None
            if command.sync_schedule:
                from .workbook_schedule import synchronize_schedule

                schedule = synchronize_schedule(v, saved, updated, saved["document_type"], options, command.publish_schedule)
            v.repo.add("audit_events", audit_event_id=identity, site_id=site, actor_type="user", actor_user_id=actor,
                       entity_type="source_workbooks", entity_id=book_id, action="save_cells",
                       after_snapshot=dict(digest=digest, base=version, version=saved["version"],
                                           registry_saved=affected, last_row=last_row, removed=len(removed), reason=command.reason,
                                           inserted=sum(len(item.values) for item in command.inserts),
                                           renamed_sheet=command.rename_sheet, deleted_sheet=command.sheet if command.delete_sheet else None,
                                           schedule=schedule, document_type=saved["document_type"]))
            return dict(workbook=saved, registry_saved=affected, last_row=last_row, schedule=schedule)

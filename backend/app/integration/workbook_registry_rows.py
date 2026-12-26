"""Bridge the workbook's work and part rows to existing registry commands."""

from datetime import datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.orm import joinedload

from app.catalog_excel import write_workbook
from app.schemas.registry import ComponentCreate, ComponentMetadata, ComponentReplacement
from .management import _audit, _equipment, _revision, save_service, service_configurations
from .registry import add_component, component, replace_component
from .registry_excel import EQ, PART, WORK, preview, service_values
from .source_import import enqueue_revision, next_revision


WORKS, PARTS = "Работы", "Детали"
ASSET, BINDING, PART_ID, REVISION = "Инвентарный номер", "ID привязки", "ID детали", "Ревизия"
PART_FIELDS = dict(zip(PART, ("asset_code", "position_code", "name", "part_number", "serial_number",
                             "installed_on", "usage_unit", "initial_usage", "resource_limit", "resource_basis",
                             "component_id", "current_usage", "removed_on")))
PART_METADATA = {"Деталь", "Артикул", "Серийный номер", "Норматив ресурса", "Источник ресурса"}


def columns_for(title, rows):
    if title not in (WORKS, PARTS) or not rows:
        return {}
    standard = WORK if title == WORKS else PART
    labels = {key: cell["value"] for key, cell in rows[0][1].items() if cell["value"]}
    if not set(standard).issubset(labels.values()) or len(set(labels.values())) != len(labels):
        return {}
    return {key: label for key, label in labels.items() if label in standard}


def writable(title):
    if title == WORKS:
        return set(WORK) - {BINDING, REVISION, "Календарь (JSON)", "Настройка (JSON)"}
    return set(PART) - {PART_ID, "Текущая наработка", "Дата снятия"}


def _id(value):
    try:
        return UUID(value or "")
    except ValueError:
        return None


def _extract(values, fields):
    return {label: values.get(col, "") for col, label in fields.items()}


def _encode(values, fields):
    return {col: "" if values[label] is None else str(values[label]) for col, label in fields.items() if label in values}


def read_related(v, title, rows, fields, *, reading=False):
    """Return recorded identities and live values for linked rows of this site."""
    key = BINDING if title == WORKS else PART_ID
    row_ids = {number: _id(_extract(values, fields).get(key)) for number, values in rows}
    ids = list({identity for identity in row_ids.values() if identity is not None})
    if not ids:
        return {}
    binding, rule = (v.models[name] for name in ("rule_equipment", "maintenance_rules"))
    if reading and title == WORKS:
        # This snapshot is scoped to the current site's read transaction only.
        v.prefetch("rule_equipment", "equipment_id", options=(joinedload(binding.rule).joinedload(rule.operation),))
        for table, name in (("equipment", "equipment_id"), ("maintenance_types", "maintenance_type_id"),
                            ("rule_required_skills", "maintenance_rule_id"), ("checklist_templates", "operation_template_id")):
            v.prefetch(table, name)
    if title == WORKS:
        found = v.session.execute(text("""
            SELECT b.binding_id,b.equipment_id,b.revision,e.asset_code
            FROM rule_equipment b JOIN equipment e USING(site_id,equipment_id)
            WHERE b.site_id=:site AND b.binding_id=ANY(:ids)
        """), dict(site=v.principal.site_id, ids=ids)).mappings().all()
        equipment = {}
        records = {}
        for row in found:
            equipment_id = row["equipment_id"]
            if equipment_id not in equipment:
                equipment[equipment_id] = {item["binding_id"]: item for item in service_configurations(v, equipment_id)}
            service = equipment[equipment_id].get(row["binding_id"])
            if service:
                records[row["binding_id"]] = (row, dict(zip(WORK, service_values(row["asset_code"], service))), service["enabled"])
    else:
        found = v.session.execute(text("""
            SELECT p.*,e.asset_code,COALESCE(reading.usage_value,p.initial_usage) AS current_usage
            FROM equipment_components p JOIN equipment e USING(site_id,equipment_id)
            LEFT JOIN LATERAL (
                SELECT usage_value FROM component_usage_readings r
                WHERE r.site_id=p.site_id AND r.component_id=p.component_id
                ORDER BY r.measured_at DESC LIMIT 1
            ) reading ON true
            WHERE p.site_id=:site AND p.component_id=ANY(:ids)
        """), dict(site=v.principal.site_id, ids=ids)).mappings().all()
        records = {row["component_id"]: (row, {label: row.get(field) for label, field in PART_FIELDS.items()},
                                        bool(row["removed_on"])) for row in found}
    result = {}
    for number, identity in row_ids.items():
        if identity in records:
            row, values, read_only = records[identity]
            result[number] = dict(row=row, values=_encode(values, fields), token=f'{identity}:{row["revision"]}',
                                  read_only=read_only, identity=identity)
    return result


def row_locks(title, fields, record, missing):
    if missing or record and record["read_only"]:
        return list(fields)
    if record:
        allowed = PART_METADATA if title == PARTS else writable(title) - {ASSET, "Код работы"}
        return [col for col, label in fields.items() if label not in allowed]
    return []


def _draft_archive(v, record, reason):
    row = record["row"]
    equipment = _equipment(v, row["equipment_id"], True)
    binding = v.one("rule_equipment", binding_id=record["identity"], equipment_id=row["equipment_id"])
    _revision(binding, row["revision"])
    rule = binding.rule
    if rule.publication_status != "draft" or rule.schedule_parameters.get("catalog_publication_id"):
        raise HTTPException(409, "Утверждённый регламент изменяется только отдельным согласованием.")
    if v.rows("schedule_entries", binding_id=binding.binding_id):
        raise HTTPException(409, "У работы есть записи в графике. Сначала обновите график.")
    rule.publication_status = "archived"
    rule.schedule_parameters = {**rule.schedule_parameters, "archived_from_workbook": True}
    binding.revision += 1
    equipment.revision += 1
    _audit(v, "rule_equipment", binding.binding_id, "archive_workbook_draft", {"reason": reason, "revision": binding.revision})
    enqueue_revision(v.session, site_id=v.principal.site_id, actor_id=v.principal.user_id,
                     scope="maintenance_catalog", source_revision=next_revision(v.session, site_id=v.principal.site_id),
                     source_sha256=None, entity_type="rule_equipment", entity_id=binding.binding_id,
                     change_type="revoked", payload={"reason": reason})


def apply_related(v, title, rows, fields, command, inserted=None):
    originals = {number: {key: cell["value"] for key, cell in cells.items()} for number, cells in rows[1:]}
    touched = set(command.removed) | {item.row for item in command.edits}
    records = read_related(v,title,[(n,values) for n,values in originals.items() if n in touched],fields)
    id_label = BINDING if title == WORKS else PART_ID
    assets = {row.asset_code: row for row in v.rows("equipment")}
    seen = set()

    def related(number, token):
        if number not in originals:
            raise HTTPException(422, f"Строка {number} отсутствует или служит заголовком.")
        record = records.get(number)
        old = _extract(originals[number], fields)
        current_token = record["token"] if record else None
        if (old.get(id_label) and not record) or current_token != token:
            raise HTTPException(409, f"Строка {number}: запись изменилась или недоступна. Откройте свежую книгу.")
        if record:
            if record["read_only"] or record["identity"] in seen:
                raise HTTPException(409, f"Строка {number}: запись уже снята, утверждена или повторяется в правках.")
            seen.add(record["identity"])
        return record

    affected = 0
    for number, token in command.removed.items():
        record = related(number, token)
        if record and title == WORKS:
            _draft_archive(v, record, command.reason.strip())
        if record and title == PARTS:
            removed_on = datetime.now(ZoneInfo(v.principal.timezone)).date()
            replace_component(v, record["identity"], ComponentReplacement(expected_revision=record["row"]["revision"],
                              removed_on=removed_on, reason=command.reason.strip()))
        affected += int(record is not None)
    changes = []
    for item in command.edits:
        record = related(item.row, item.registry_revision)
        changes.append((item.row, record, item.values))
    for number, values in (inserted or {}).items():
        changes.append((number, None, values))
    changes.extend((None, None, values) for values in command.added)
    candidates = []
    for number, record, values in changes:
        labels = {fields.get(col) for col in values}
        possible = writable(title) if not record else PART_METADATA if title == PARTS else writable(title) - {ASSET, "Код работы"}
        if not labels.issubset(possible):
            raise HTTPException(422, f"Строка {number or 'новая'} содержит служебные поля или изменение привязки.")
        original = originals.get(number, {})
        merged = (({**original, **record["values"]} if record else original) | values)
        payload = _extract(merged, fields)
        asset = assets.get(payload[ASSET].strip())
        if asset is None:
            raise HTTPException(422, f"Строка {number or 'новая'}: оборудование с таким номером не найдено.")
        candidates.append((number, record, asset, payload))

    updates, additions = {}, []
    if title == WORKS and candidates:
        data = write_workbook({"Оборудование": [EQ], WORKS: [WORK] + [[row[3][label] for label in WORK] for row in candidates]})
        result, (_, actions) = preview(v, data)
        if not result["can_import"]:
            issue = result["errors"][0] if result["errors"] else {"row": 2, "message": "проверьте данные ТО"}
            number = candidates[issue["row"]-2][0] or "новая"
            raise HTTPException(422, f"Строка {number}: {issue['message']}.")
        for candidate, (_, action, command_data) in zip(candidates, actions, strict=True):
            number, record, asset, payload = candidate
            if action != "unchanged":
                configuration = command_data["data"]
                if not command_data["binding"]:
                    operation = next((op for op in v.rows("operation_templates", system_id=asset.system_id)
                                      if op.code==configuration.code), None)
                    if operation:
                        configuration.operation_id=operation.operation_template_id
                saved = save_service(v, asset.equipment_id, configuration, command_data["binding"], _locked=True)
                payload = dict(zip(WORK, service_values(asset.asset_code, saved)))
                affected += 1
            if number is None:
                additions.append(_encode(payload, fields))
            else:
                updates[number] = _encode(payload, fields)
    if title == PARTS:
        for number, record, asset, payload in candidates:
            declared = {field: payload[label] or None for label, field in PART_FIELDS.items()
                        if label in PART_METADATA or field in {"position_code", "installed_on", "usage_unit", "initial_usage"}}
            try:
                if record:
                    _equipment(v,asset.equipment_id,True)
                    part = component(v, record["identity"], True)
                    _revision(part, record["row"]["revision"])
                    data = ComponentMetadata(**{field: declared[field] for label, field in PART_FIELDS.items() if label in PART_METADATA},
                                             expected_revision=part.revision)
                    for field, value in data.model_dump(exclude={"expected_revision"}).items():
                        setattr(part, field, value)
                    part.revision += 1
                    _audit(v, "equipment_components", part.component_id, "workbook_update_resource", data.model_dump(mode="json"))
                else:
                    part = add_component(v, asset.equipment_id, ComponentCreate(**declared))
            except ValidationError:
                raise HTTPException(422, f"Строка {number or 'новая'}: проверьте обязательные поля детали, дату и ресурс.") from None
            payload[PART_ID] = str(part.component_id)
            if number is None:
                additions.append(_encode(payload, fields))
            else:
                updates[number] = _encode(payload, fields)
            affected += 1
    differences = {number: {key:value for key,value in data.items() if value != originals[number].get(key, "")}
                   for number,data in updates.items()}
    return differences, additions, affected

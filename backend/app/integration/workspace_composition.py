"""Exact source selection into the existing normative generator, never allbindings."""
from datetime import date, timedelta
from uuid import UUID
from time import monotonic

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.schemas.requirements import RequirementsRequest, RequirementsPreview
from app.scheduling.draft_validator import digest
from .planning_workspaces import _json, _public, _row
from .projections import Views
from .requirements import preview
from .workbook_source_links import _ELIGIBLE, _TARGET_FIELDS
from .workbook_source_scope import read_confirmed_source_scope
from .workbooks import require_editor


def resolve_workspace_scope(v, identity, expected_revision):
    require_editor(v)
    row=_row(v,identity)
    if row["revision"] != expected_revision:
        raise HTTPException(409, "Подготовка изменилась. Перечитайте сохранённую версию.")
    if row["intent"] != "calculate":
        raise HTTPException(422, "Этот шаг рассчитывает нормативный состав, а не переносит готовое расписание.")
    if row["period_kind"] != "month":
        raise HTTPException(422, "Укажите и сохраните подтверждённые год и месяц.")
    refs=row["source_refs"]
    count=sum(len(ref["rows"] or []) for ref in refs)
    if not refs or any(not ref["sheet"] or not ref["rows"] for ref in refs) or not 1<=count<=300:
        raise HTTPException(422, "Выберите точный лист и подтверждённые строки каждого источника: всего от 1 до 300.")
    public=_public(v,row,inspect_sources=False)
    start=public["date_from"]
    end=(date.fromisoformat(public["date_to_exclusive"])-timedelta(days=1)).isoformat()
    deadline=monotonic()+10
    links=[link for ref in refs for link in read_confirmed_source_scope(v,ref,deadline=deadline)]
    ids=sorted({link["target"]["binding_id"] for link in links},key=str)
    # Reuse the same eligibility predicates, over an intersection rather than one check date.
    eligible=_ELIGIBLE.replace("SELECT b.binding_id,","SELECT b.system_id,b.binding_id,").replace(
        "<=:checked_on","<=:ends_on").replace(":checked_on<=",":starts_on<=")
    live=v.session.execute(text(eligible+""" AND b.binding_id=ANY(CAST(:bindings AS uuid[]))
        AND (least(b.valid_to,r.active_until,d.effective_to) IS NULL
          OR greatest(b.valid_from,r.active_from,d.effective_from)<=least(b.valid_to,r.active_until,d.effective_to))
        ORDER BY b.binding_id"""),dict(site=v.principal.site_id,starts_on=start,ends_on=end,bindings=ids)).mappings().all()
    by_id={row["binding_id"]:row for row in live}
    systems=set(row["system_ids"])
    for link in links:
        target=by_id.get(link["target"]["binding_id"])
        if (target is None or any(target[key]!=link["target"][key] for key in _TARGET_FIELDS)
            or target["rule_version"]!=link["rule_version"] or target["edition_code"]!=link["edition_code"]
            or systems and target["system_id"] not in systems):
            raise HTTPException(409, f"Строка {link['row']}: регламент, привязка или редакция изменились либо не действуют в выбранном месяце. Повторите сверку.")
    if not ids:
        raise HTTPException(422,"В выбранном составе нет подтверждённых привязок.")
    request=RequirementsRequest(starts_on=start,ends_on=end,include_regulations=True,binding_ids=ids,catalog=None)
    provenance=_json(dict(workspace_id=identity,workspace_revision=expected_revision,period=public["period"],
        system_ids=row["system_ids"],source_refs=refs,links=links,targets=[dict(target) for target in live]))
    return request,provenance,count,len(ids)


def composition(v, identity, command, *, capture=False):
    request,provenance,count,bindings=resolve_workspace_scope(v,identity,command.expected_revision)
    page=request.model_copy(update=dict(offset=command.offset,issue_offset=command.issue_offset))
    result=RequirementsPreview.model_validate(preview(v,page))
    scope_sha=digest(dict(scope=provenance,requirements_source_sha256=result.source_sha256))
    if command.expected_scope_sha256 is not None and command.expected_scope_sha256!=scope_sha:
        raise HTTPException(409,"Выбранный состав или исходные данные изменились. Повторите проверку целиком.")
    response=dict(workspace_id=str(identity),workspace_revision=command.expected_revision,scope_sha256=scope_sha,
        selected_rows_count=count,unique_binding_count=bindings,requirements_input=request.model_dump(mode="json"),
        requirements_preview=result.model_dump(mode="json"),can_continue=result.summary.complete and result.total_issues==0)
    return (response,provenance) if capture else response


def verify_creation_scope(v, request):
    from app.schemas.planning_workspaces import WorkspaceCompositionRequest
    context=request.workspace_scope
    result,provenance=composition(v,context.workspace_id,WorkspaceCompositionRequest(
        expected_revision=context.expected_revision,expected_scope_sha256=context.scope_sha256),capture=True)
    supplied=request.requirements.model_dump(mode="json")
    supplied["binding_ids"].sort()
    if supplied!=result["requirements_input"]:
        raise HTTPException(409,"Период или весь выбранный состав не совпадают с проверенной подготовкой.")
    return provenance


def snapshot_composition(v, identity, command):
    require_editor(v)
    engine=v.session.get_bind().execution_options(isolation_level="REPEATABLE READ",postgresql_readonly=True)
    try:
        with Session(engine) as session:
            return composition(Views(session,v.models,v.principal),identity,command)
    except TimeoutError:
        raise HTTPException(503,"Не удалось получить согласованный снимок. Повторите проверку состава.") from None

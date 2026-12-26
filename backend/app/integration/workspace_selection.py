"""Select an immutable result, without recalculating or blessing its freshness."""
from hashlib import sha256
import json
import re

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import text

from app.schemas.portfolio import PortfolioInput
from app.scheduling.draft_validator import digest
from .draft_plans import EDIT_ROLES, clean, get_version
from .management import _audit, _edit
from .planning_workspaces import _json, _period, _public, _row


def _origin(plan, workspace):
    try:
        snapshot=plan["source_snapshot"]
        request=PortfolioInput.model_validate(snapshot["input"])
        context=request.workspace_scope
        origin=snapshot["workspace_creation"]
        if (context is None or not isinstance(origin,dict) or snapshot.get("monthly_assembly")
            or str(context.workspace_id)!=str(workspace["workspace_id"])
            or origin.get("workspace_id")!=str(context.workspace_id)
            or origin.get("workspace_revision")!=context.expected_revision
            or context.scope_sha256!=workspace["selected_scope_sha256"]
            or origin.get("period")!=_period(workspace)
            or origin.get("system_ids")!=_json(workspace["system_ids"])
            or origin.get("source_refs")!=workspace["source_refs"]
            or not isinstance(origin.get("links"),list) or not origin["links"]
            or not isinstance(origin.get("targets"),list) or not origin["targets"]
            or not request.requirements.include_regulations or not request.requirements.binding_ids
            or request.requirements.catalog is not None
            or request.starts_on!=plan["starts_on"] or request.ends_on!=plan["ends_on"]
            or not isinstance(snapshot.get("generator_version"),str) or not snapshot["generator_version"]
            or not isinstance(snapshot.get("source_digest"),str)
            or not re.fullmatch(r"[a-f0-9]{64}",snapshot["source_digest"])
            or not isinstance(snapshot.get("source"),dict)
            or digest(clean(snapshot["source"]))!=snapshot["source_digest"]
            or not isinstance(plan["occurrences"],list) or not plan["occurrences"]):
            raise ValueError("inconsistent origin")
        return dict(origin=origin,context=context.model_dump(mode="json"),
                    requirements=request.requirements.model_dump(mode="json"),
                    generator=snapshot["generator_version"],source_digest=snapshot["source_digest"],
                    occurrences=plan["occurrences"])
    except (ValidationError,KeyError,TypeError,ValueError):
        raise HTTPException(409,"Происхождение или состав версии плана не совпадают с этой подготовкой.") from None


def select_plan(v, identity, command, response):
    operation="select_plan"
    values=command.model_dump(mode="json")
    fingerprint=sha256(json.dumps(dict(operation=operation,workspace_id=str(identity),command=values),
        sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()
    args=dict(site=v.principal.site_id,actor=v.principal.user_id,operation=operation,request_id=command.request_id)
    with _edit(v,roles=EDIT_ROLES,exact_roles=True,permission="edit_plan"):
        v.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
            dict(key=f"planning-workspace:{args['site']}:{args['actor']}:{operation}:{command.request_id}"))
        receipt=v.session.execute(text("""SELECT * FROM planning_workspace_commands
            WHERE site_id=:site AND actor_user_id=:actor AND operation=:operation AND request_id=:request_id"""),args).mappings().first()
        if receipt:
            if receipt["request_sha256"]!=fingerprint:
                raise HTTPException(409,"Этот ключ повтора уже использован для другого выбора версии.")
            return _public(v,receipt["response_snapshot"])
        workspace=_row(v,identity,lock=True)
        if workspace["revision"]!=command.expected_revision:
            raise HTTPException(409,"Подготовка изменилась. Перечитайте её перед выбором версии.")
        if workspace.get("selected_for_revision")!=workspace["revision"]:
            raise HTTPException(409,"Подготовка изменена после формирования плана. Выбор версии не подтверждает новый состав; сохраните новый месячный черновик.")
        if workspace.get("selected_draft_id")!=command.draft_id:
            raise HTTPException(409,"Выберите версию уже связанного с этой подготовкой плана.")
        baseline=get_version(v,command.draft_id,workspace["selected_revision"])
        candidate=get_version(v,command.draft_id,command.plan_revision)
        if _origin(baseline,workspace)!=_origin(candidate,workspace):
            raise HTTPException(409,"Версия относится к другому составу или происхождению плана.")
        if workspace["selected_revision"]!=command.plan_revision:
            v.session.execute(text("""UPDATE planning_workspaces SET selected_revision=:plan_revision,
                revision=revision+1,selected_for_revision=revision+1,
                updated_by=:actor,updated_at=clock_timestamp()
                WHERE site_id=:site AND workspace_id=:workspace"""),
                args|dict(workspace=identity,plan_revision=command.plan_revision))
            _audit(v,"planning_workspaces",identity,"select_plan",dict(
                previous_plan_revision=workspace["selected_revision"],draft_id=str(command.draft_id),
                plan_revision=command.plan_revision,revision=workspace["revision"]+1))
        saved=_row(v,identity)
        v.session.execute(text("""INSERT INTO planning_workspace_commands
            (site_id,actor_user_id,operation,workspace_id,request_id,request_sha256,response_snapshot,response_status)
            VALUES (:site,:actor,:operation,:workspace,:request_id,:digest,CAST(:snapshot AS jsonb),200)"""),
            args|dict(workspace=identity,digest=fingerprint,snapshot=json.dumps(_json(saved))))
        return _public(v,saved)

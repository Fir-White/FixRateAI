"""Clarification decisions, reusable profiles and automatic data recovery."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
import statistics
from typing import Literal
from uuid import UUID, uuid5

from fastapi import Depends, HTTPException, Response
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app.document_analysis.clarifications import (
    apply_overlay,
    duration_minutes,
    group_children,
    norm_text,
    row_signature,
)
from app.document_analysis.periodicity import parse_periodicity
from app.document_analysis.source_calendar import normalize_maintenance_kind, source_calendar
from app.integration.management import _audit, _edit
from app.integration.workbooks import require_editor


class ClarificationCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["confirm", "defer", "reset"]
    option: str | None = Field(None, max_length=256)
    value: str | float | None = None
    unit: Literal["minutes", "hours"] | None = None
    frequency: str | None = Field(None, max_length=128)
    window: list[int] | None = Field(None, min_length=2, max_length=2)
    rows: list[int] | None = Field(None, max_length=2000)
    request_id: UUID
    remember: bool = True
    expected_revision: int | None = Field(None, ge=0, strict=True)


def _duration_text(minutes: Decimal) -> str:
    value = format(minutes.normalize(), "f")
    return value.rstrip("0").rstrip(".") if "." in value else value


def _median(values: list[Decimal]) -> Decimal:
    return Decimal(str(statistics.median([float(v) for v in values])))


def _quantile(values: list[Decimal], fraction: float) -> Decimal:
    ordered = sorted(values)
    if not ordered:
        return Decimal(0)
    position = max(0, min(len(ordered) - 1, int(-(-len(ordered) * fraction // 1)) - 1))
    return ordered[position]


def _duration_year(value) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def compute_recovery(session, site_id: UUID, analysis_id: UUID, plan: dict) -> list[dict]:
    """Find missing durations in approved rules, other documents and accepted history.

    Every proposal keeps its source, method, count and explanation. Historical
    estimates never become approved norms and never overwrite a source value.
    """
    sheet = plan.get("source")
    days = plan.get("days") or []
    first = days[0]["date"] if days else f"{plan.get('month') or '2027-01'}-01"
    last = days[-1]["date"] if days else first
    month = plan.get("month") or first[:7]
    missing = []
    for op in plan.get("tasks", []) + plan.get("excluded", []):
        if op.get("minutes") is not None:
            continue
        if not op.get("title"):
            continue
        missing.append(op)
    if not missing:
        return []
    by_key = {}
    for op in missing:
        key = (norm_text(op.get("title")), normalize_maintenance_kind(op.get("kind") or ""),
               str(op.get("operation_id") or op.get("operation_template_id") or ""))
        by_key.setdefault(key, []).append(op)

    approved_by_template: dict[str, dict] = {}
    approved_by_title: dict[str, list[tuple[dict, set[str]]]] = {}
    rows = session.execute(text("""
        SELECT r.maintenance_rule_id, r.operation_template_id, r.system_id, r.norm_hours,
               r.norm_hours_basis, r.required_people, r.schedule_parameters,
               r.rule_version, o.title, mt.code AS type_code, mt.name AS type_name,
               s.name AS system_name
        FROM maintenance_rules r
        JOIN operation_templates o USING(site_id, system_id, operation_template_id)
        LEFT JOIN maintenance_types mt USING(maintenance_type_id)
        LEFT JOIN engineering_systems s USING(site_id, system_id)
        WHERE r.site_id=:site AND r.publication_status='published'
          AND r.active_from<=CAST(:last AS date)
          AND (r.active_until IS NULL OR r.active_until>=CAST(:first AS date))
        ORDER BY r.rule_version DESC, r.created_at DESC
    """), dict(site=site_id, first=first, last=last)).mappings().all()
    for row in rows:
        params = row["schedule_parameters"] or {}
        crew = max(1, int(row["required_people"] or 1))
        minutes = None
        if params.get("planning_duration_minutes") is not None:
            value = _duration_year(params.get("planning_duration_minutes"))
            minutes = value if value and value > 0 else None
        elif row["norm_hours"] is not None:
            value = _duration_year(row["norm_hours"])
            if value and value > 0:
                basis = row["norm_hours_basis"] or ""
                if basis == "total_person_hours":
                    minutes = value * 60 / Decimal(crew)
                elif basis == "per_person":
                    minutes = value * 60
        if minutes is None or minutes <= 0:
            continue
        kinds = {normalize_maintenance_kind(row["type_code"] or ""),
                 normalize_maintenance_kind(row["type_name"] or "")} - {""}
        entry = dict(
            minutes=minutes, source="approved_rule", status="approved_norm",
            confidence="confirmed", rule_id=str(row["maintenance_rule_id"]),
            template_id=str(row["operation_template_id"]),
            system_id=str(row["system_id"]) if row["system_id"] else None,
            unit="minutes", norm_hours=str(row["norm_hours"]) if row["norm_hours"] is not None else None,
            norm_basis=row["norm_hours_basis"], crew=crew,
            labor_minutes=minutes * Decimal(crew),
            system=row["system_name"], rule_version=row["rule_version"],
            explanation=f"Действующий утверждённый норматив из регламента «{row['title']}»"
                        + (f" ({row['system_name']})" if row["system_name"] else "") + ".",
        )
        title_key = norm_text(row["title"])
        approved_by_template.setdefault(str(row["operation_template_id"]), entry)
        approved_by_title.setdefault(title_key, []).append((entry, kinds))

    prior_by_template: dict[str, list[tuple[Decimal, str, str, str | None, str | None]]] = {}
    prior_by_key: dict[tuple[str, str], list[tuple[Decimal, str, str, str | None, str | None]]] = {}
    prior = session.execute(text("""
        SELECT o.analysis_id, o.operation, o.operation_template_id, o.system_id, r.created_at
        FROM site_source_operations o
        JOIN workbook_analysis_runs r USING(site_id, analysis_id)
        WHERE o.site_id=:site AND o.analysis_id<>:analysis
          AND NOT (r.manifest ? 'undone')
          AND r.state IN ('partial','completed')
          AND (o.operation->>'minutes') IS NOT NULL
          AND NOT (o.operation ? 'reason')
          AND length(coalesce(o.operation->>'title',''))>0
        ORDER BY r.created_at DESC
        LIMIT 20000
    """), dict(site=site_id, analysis=analysis_id)).mappings().all()
    for row in prior:
        op = row["operation"] or {}
        value = _duration_year(op.get("minutes"))
        if value is None or value <= 0:
            continue
        key = (norm_text(op.get("title")), normalize_maintenance_kind(op.get("kind") or ""))
        tid = str(row["operation_template_id"]) if row["operation_template_id"] else None
        system_id = str(row["system_id"]) if row["system_id"] else None
        entry = (value, str(row["analysis_id"]), str(row["created_at"]), tid, system_id)
        prior_by_key.setdefault(key, []).append(entry)
        if tid:
            prior_by_template.setdefault(tid, []).append(entry)

    history_by_template: dict[str, list[tuple[Decimal, str, str | None, str | None]]] = {}
    history_by_key: dict[tuple[str, str], list[tuple[Decimal, str, str | None, str | None]]] = {}
    analog_history: dict[str, list[tuple[Decimal, str]]] = {}
    accepted = session.execute(text("""
        SELECT DISTINCT ON (w.work_order_id)
               w.work_order_id, w.system_id, w.operation_snapshot, w.planned_start_at, w.planned_end_at,
               w.started_at, w.completed_at, w.norm_hours_snapshot,
               wr.execution_context, ar.reviewed_at
        FROM work_orders w
        JOIN acceptance_reviews ar ON ar.site_id=w.site_id AND ar.work_order_id=w.work_order_id
             AND ar.decision='accepted'
        LEFT JOIN work_reports wr ON wr.site_id=ar.site_id AND wr.work_order_id=ar.work_order_id
             AND wr.work_report_id=ar.work_report_id
        WHERE w.site_id=:site
        ORDER BY w.work_order_id, ar.reviewed_at DESC
    """), dict(site=site_id)).mappings().all()
    for row in accepted:
        snapshot = row["operation_snapshot"] or {}
        title = snapshot.get("title") or snapshot.get("operation_title")
        kind = snapshot.get("maintenance_type") or snapshot.get("kind") or ""
        if not title:
            continue
        duration = None
        ctx = row["execution_context"] or {}
        started = ctx.get("started_at") or ctx.get("start")
        performed = ctx.get("performed_at") or ctx.get("finish") or ctx.get("completed_at")
        try:
            if isinstance(started, str) and isinstance(performed, str):
                begin = datetime.fromisoformat(started.replace("Z", "+00:00"))
                end = datetime.fromisoformat(performed.replace("Z", "+00:00"))
                if begin.tzinfo and end.tzinfo:
                    delta = (end - begin).total_seconds() / 60
                    if 0 < delta <= 10080:
                        duration = Decimal(str(delta))
        except (ValueError, TypeError):
            duration = None
        if duration is None and row["started_at"] and row["completed_at"]:
            delta = (row["completed_at"] - row["started_at"]).total_seconds() / 60
            if 0 < delta <= 10080:
                duration = Decimal(str(delta))
        # Planned intervals are not observed duration; they are never used as history.
        if duration is None or duration <= 0:
            continue
        observed = str(row["reviewed_at"] or row["completed_at"] or "")
        title_key = norm_text(title)
        kind_norm = normalize_maintenance_kind(kind)
        entry_template = snapshot.get("operation_template_id")
        tid = str(entry_template) if entry_template else None
        system_id = str(row["system_id"]) if row["system_id"] else None
        entry = (duration, observed, tid, system_id)
        history_by_key.setdefault((title_key, kind_norm), []).append(entry)
        if tid:
            history_by_template.setdefault(tid, []).append(entry)
        if kind_norm:
            analog_history.setdefault(kind_norm, []).append((duration, observed))

    def approved_for(op, title_key, kind_norm):
        tid = op.get("operation_id") or op.get("operation_template_id")
        if tid and str(tid) in approved_by_template:
            return approved_by_template[str(tid)]
        if tid:
            return None
        candidates = [(entry, kinds) for entry, kinds in approved_by_title.get(title_key, [])
                      if not kind_norm or kind_norm in kinds]
        unique = {entry["rule_id"]: entry for entry, _ in candidates}
        if len(unique) != 1:
            return None
        entry = next(iter(unique.values()))
        plan_system = plan.get("system_id")
        if plan_system and entry.get("system_id") and str(entry["system_id"]) != str(plan_system):
            return None
        return entry

    def prior_for(op, key):
        tid = op.get("operation_id") or op.get("operation_template_id")
        plan_system = plan.get("system_id")
        values = prior_by_key.get(key, [])

        def compatible(item):
            return not plan_system or not item[4] or str(item[4]) == str(plan_system)

        if tid:
            direct = prior_by_template.get(str(tid))
            if direct:
                return direct
            values = [item for item in values if compatible(item)]
            templates = {item[3] for item in values if item[3]}
            if plan_system and values:
                return values
            return [item for item in values if item[3] is None]
        values = [item for item in values if compatible(item)]
        templates = {item[3] for item in values if item[3]}
        return values if len(templates) <= 1 else []

    def history_for(op, key):
        tid = op.get("operation_id") or op.get("operation_template_id")
        plan_system = plan.get("system_id")
        values = history_by_key.get(key, [])

        def compatible(item):
            return not plan_system or not item[3] or str(item[3]) == str(plan_system)

        if tid:
            direct = history_by_template.get(str(tid))
            if direct:
                return direct
            values = [item for item in values if compatible(item)]
            if plan_system and values:
                return values
            return [item for item in values if item[2] is None]
        values = [item for item in values if compatible(item)]
        templates = {item[2] for item in values if item[2]}
        return values if len(templates) <= 1 else []

    exact_threshold = int(os.environ.get("FIXRATE_HISTORY_MIN_OBSERVATIONS", "3"))
    analog_threshold = int(os.environ.get("FIXRATE_ANALOG_MIN_OBSERVATIONS", "5"))
    output = []
    seen = set()
    for key, ops in sorted(by_key.items(), key=lambda item: (item[1][0].get("row") or 0)):
        title_key, kind_norm, _template_key = key
        base_key = (title_key, kind_norm)
        sample = ops[0]
        priors = prior_for(sample, base_key)
        histories = history_for(sample, base_key)
        estimate = None
        conflicts = []
        rule_entry = approved_for(sample, title_key, kind_norm)
        if rule_entry is not None:
            estimate = dict(rule_entry, auto_applied=True)
            for prior_value, _, _, _, _ in priors:
                if abs(prior_value - rule_entry["minutes"]) > Decimal("0.5"):
                    conflicts.append(dict(source="previous_document", minutes=float(prior_value)))
            for hist_value, _, _, _ in histories:
                if abs(hist_value - rule_entry["minutes"]) > Decimal("0.5"):
                    conflicts.append(dict(source="accepted_history", minutes=float(hist_value)))
        elif priors:
            values = [value for value, _, _, _, _ in priors]
            minutes = _quantile(values, 0.75)
            estimate = dict(
                minutes=minutes, source="previous_document", status="document_analog",
                confidence="medium", count=len(values), unit="minutes",
                median=str(_median(values)), min=str(min(values)), max=str(max(values)),
                last_observation=max(observed for _, _, observed, _, _ in priors)[:10],
                auto_applied=True,
                explanation=f"Предварительно {_duration_text(minutes)} мин. "
                            f"Найдено в ранее загруженных документах: {len(values)} значений "
                            f"({_duration_text(min(values))}–{_duration_text(max(values))} мин).",
            )
            for hist_value, _, _, _ in histories[:20]:
                if abs(hist_value - minutes) > Decimal("0.5"):
                    conflicts.append(dict(source="accepted_history", minutes=float(hist_value)))
        elif histories:
            values = [value for value, _, _, _ in histories]
            median = _median(values)
            p75 = _quantile(values, 0.75)
            observed = max(observed for _, observed, _, _ in histories)[:10]
            sufficient = len(values) >= exact_threshold
            estimate = dict(
                minutes=p75, source="accepted_history",
                status="historical_estimate" if sufficient else "historical_insufficient",
                confidence="medium" if sufficient else "low",
                count=len(values), unit="minutes", median=str(median),
                min=str(min(values)), max=str(max(values)), last_observation=observed,
                threshold=exact_threshold, auto_applied=sufficient,
                explanation=(f"Предварительно {_duration_text(p75)} мин. По {len(values)} принятым "
                             f"работам на этом объекте. Фактическая продолжительность составляла "
                             f"{_duration_text(min(values))}–{_duration_text(max(values))} мин."
                             if sufficient else
                             f"Недостаточно истории: {len(values)} из {exact_threshold} принятых работ. "
                             f"Диапазон {_duration_text(min(values))}–{_duration_text(max(values))} мин; "
                             "оценка не применяется автоматически."),
            )
        elif kind_norm and analog_history.get(kind_norm):
            values = [value for value, _ in analog_history[kind_norm]]
            p75 = _quantile(values, 0.75)
            sufficient = len(values) >= analog_threshold
            estimate = dict(
                minutes=p75, source="analog_history",
                status="analog_estimate" if sufficient else "analog_insufficient",
                confidence="low", count=len(values), unit="minutes",
                median=str(_median(values)), min=str(min(values)), max=str(max(values)),
                threshold=analog_threshold, auto_applied=sufficient,
                explanation=(f"Предварительная оценка по аналогам {_duration_text(p75)} мин. "
                             f"По {len(values)} принятым работам того же вида ТО. "
                             f"Диапазон {_duration_text(min(values))}–{_duration_text(max(values))} мин."
                             if sufficient else
                             f"По аналогам найдено {len(values)} принятых работ (порог {analog_threshold}); "
                             "оценка не применяется автоматически."),
            )
        if estimate is None:
            continue
        if conflicts:
            estimate["conflicts"] = conflicts[:20]
            estimate["has_conflict"] = True
        for op in ops:
            op_sheet = op.get("sheet") or sheet
            dedup = (op_sheet, op.get("row"))
            if dedup in seen:
                continue
            seen.add(dedup)
            payload = dict(minutes=_duration_text(estimate["minutes"]), unit="minutes")
            output.append(dict(
                sheet=op_sheet, row=op["row"],
                minutes=_duration_text(estimate["minutes"]) if estimate.get("auto_applied") else None,
                auto_applied=bool(estimate.get("auto_applied")),
                payload=payload, estimate=estimate,
            ))
    return output


def _rules(session, site_id, profile_signature):
    return [dict(row) for row in session.execute(text("""
        SELECT r.rule_id, r.profile_signature, r.kind, r.match, r.answer, r.active
        FROM site_clarification_rules r
        JOIN workbook_analysis_runs a USING(site_id, analysis_id)
        WHERE r.site_id=:site AND r.active AND r.profile_signature=:profile
          AND a.state IN ('partial','completed')
          AND NOT (a.manifest ? 'undone')
        ORDER BY r.updated_at DESC, r.rule_id
    """), dict(site=site_id, profile=profile_signature or "")).mappings().all()]


def _prior_book_rules(session, site_id, analysis_id, profile_signature):
    """Carry forward confirmed decisions from earlier versions of the same workbook."""
    if not profile_signature:
        return []
    rows = session.execute(text("""
        SELECT d.decision_id, d.analysis_id, d.clarification_id, d.kind, d.option,
               d.payload, d.sheet
        FROM workbook_analysis_runs cur
        JOIN workbook_analysis_runs prev
          ON prev.site_id=cur.site_id AND prev.book_id=cur.book_id AND prev.version<cur.version
        JOIN site_source_calendars cal
          ON cal.site_id=prev.site_id AND cal.analysis_id=prev.analysis_id
        JOIN document_clarifications d
          ON d.site_id=prev.site_id AND d.analysis_id=prev.analysis_id
        WHERE cur.site_id=:site AND cur.analysis_id=:analysis
          AND prev.state IN ('partial','completed')
          AND NOT (prev.manifest ? 'undone')
          AND cal.basis->>'profile_signature'=:profile
          AND d.status='confirmed'
          AND NOT EXISTS (
              SELECT 1 FROM document_clarification_events e
              JOIN workbook_analysis_runs er ON er.site_id=e.site_id AND er.analysis_id=e.analysis_id
              WHERE e.site_id=:site AND er.book_id=cur.book_id
                AND e.clarification_id=d.clarification_id AND e.action='reset'
                AND e.created_at>=d.updated_at
          )
        ORDER BY prev.version DESC, d.updated_at DESC, d.decision_id
    """), dict(site=site_id, analysis=analysis_id, profile=profile_signature)).mappings().all()
    if not rows:
        return []
    prev_ids = list({row["analysis_id"] for row in rows})
    op_rows = session.execute(text("""
        SELECT analysis_id, sheet, source_row, operation
        FROM site_source_operations
        WHERE site_id=:site AND analysis_id=ANY(CAST(:analyses AS uuid[]))
    """), dict(site=site_id, analyses=prev_ids)).mappings().all()
    ops_by_key = {(r["analysis_id"], r["sheet"], int(r["source_row"])): (r["operation"] or {}) for r in op_rows}
    carried = []
    for row in rows:
        payload = row["payload"] or {}
        kind = row["kind"] or ""
        sheet = row["sheet"]
        signatures = []
        for target_row in payload.get("rows") or []:
            if not (isinstance(target_row, int) or str(target_row).isdigit()):
                continue
            op = ops_by_key.get((row["analysis_id"], sheet, int(target_row)))
            if op:
                signatures.append(row_signature(op, sheet))
        match: dict = {"clarification_id": row["clarification_id"]}
        if kind not in ("norm_scope", "group_scope", "overload_scope") and signatures:
            match["rows"] = signatures
        answer = {k: v for k, v in payload.items() if k != "rows"}
        if row["option"] is not None and "option" not in answer:
            answer["option"] = row["option"]
        carried.append(dict(
            rule_id=f"prior-decision:{row['decision_id']}",
            profile_signature=profile_signature,
            kind=kind, match=match, answer=answer, active=True,
        ))
    return carried


def _decisions(session, site_id, analysis_id):
    return [dict(row) for row in session.execute(text("""
        SELECT decision_id, clarification_id, scope_key, kind, status, option, payload,
               sheet, actor_id, revision, updated_at
        FROM document_clarifications
        WHERE site_id=:site AND analysis_id=:analysis
        ORDER BY clarification_id, scope_key, updated_at
    """), dict(site=site_id, analysis=analysis_id)).mappings().all()]


def attach_clarification_revisions(session, site_id, analysis_id, plan):
    """Expose the latest clarification revision on every effective calendar view."""
    if not plan:
        return plan
    revisions = dict(session.execute(text("""
        SELECT clarification_id, max(revision) FROM (
            SELECT clarification_id, revision FROM document_clarifications
            WHERE site_id=:site AND analysis_id=:id
            UNION ALL
            SELECT clarification_id, revision FROM document_clarification_events
            WHERE site_id=:site AND analysis_id=:id
        ) versions GROUP BY clarification_id
    """), dict(site=site_id, id=analysis_id)).all())
    for item in plan.get("clarifications") or []:
        item["revision"] = int(revisions.get(item.get("id"), 0))
    return plan


def resolve_effective_plan(v, analysis_id, raw_plan, content, checksum, *, training_site, timezone):
    """Apply saved rules, analysis decisions and automatic recovery to a raw plan."""
    session = v.session
    site = v.principal.site_id
    signature = raw_plan.get("profile_signature") if raw_plan else None
    rules = (_rules(session, site, signature) + _prior_book_rules(session, site, analysis_id, signature)) if signature else []
    decisions = _decisions(session, site, analysis_id)
    recovery = compute_recovery(session, site, analysis_id, raw_plan) if raw_plan else []
    if not rules and not decisions and not recovery:
        return raw_plan
    scenario = dict(raw_plan.get("scenario") or {}) if raw_plan.get("scenario") else None
    def rebuild(overrides):
        return source_calendar(content, checksum, site=site, training_site=training_site,
                               timezone=timezone, scenario=scenario, overrides=overrides)
    return apply_overlay(raw_plan, rules=rules, decisions=decisions, recovery=recovery, rebuild=rebuild)


def _rule_match(plan: dict, clarification: dict, rows: list[int], payload: dict) -> dict:
    sheet = clarification.get("sheet") or plan.get("source")
    ops = {(op.get("sheet") or plan.get("source"), int(op["row"])): op
           for op in plan.get("tasks", []) + plan.get("excluded", [])}
    selected = []
    for row in sorted(set(rows)):
        op = ops.get((sheet, row))
        if op is not None:
            selected.append(row_signature(op, sheet))
    kind = clarification.get("kind") or clarification.get("id")
    match: dict = {"clarification_id": clarification.get("id"), "rows": selected}
    if kind in ("norm_scope", "group_scope", "overload_scope"):
        match.pop("rows", None)
    if clarification.get("source_column"):
        match["source_column"] = clarification["source_column"]
    return match


def _current_revision(session, site_id, analysis_id, clarification_id) -> int:
    return int(session.scalar(text("""
        SELECT coalesce(max(revision), 0) FROM (
            SELECT revision FROM document_clarifications
            WHERE site_id=:site AND analysis_id=:analysis AND clarification_id=:clarification
            UNION ALL
            SELECT revision FROM document_clarification_events
            WHERE site_id=:site AND analysis_id=:analysis AND clarification_id=:clarification
        ) revisions
    """), dict(site=site_id, analysis=analysis_id, clarification=clarification_id)) or 0)


def _scope_key(kind: str, rows: list[int]) -> str:
    if kind in ("norm_scope", "group_scope", "overload_scope"):
        return "all"
    material = ",".join(str(int(row)) for row in sorted(set(rows)))
    return hashlib.sha256(material.encode()).hexdigest()[:64] if material else "all"


def register_clarification_routes(app, views, base, load_plan):
    @app.get(base + "/{analysis_id}/clarifications")
    def list_clarifications(analysis_id: UUID, response: Response, v=Depends(views)):
        plan = load_plan(analysis_id, response, v)["calendar"]
        if not plan:
            raise HTTPException(404, "Документ не найден.")
        history = v.session.execute(text("""
            SELECT event_id, clarification_id, scope_key, revision, action, option, payload,
                   actor_id, created_at
            FROM document_clarification_events
            WHERE site_id=:site AND analysis_id=:id
            ORDER BY created_at DESC LIMIT 100
        """), dict(site=v.principal.site_id, id=analysis_id)).mappings().all()
        items = []
        for item in plan.get("clarifications") or []:
            entry = dict(item)
            entry["revision"] = int(item.get("revision") or 0)
            items.append(entry)
        response.headers["Cache-Control"] = "private, no-store"
        return dict(
            items=items,
            history=[dict(row) for row in history],
            profile_signature=plan.get("profile_signature"),
            parser_version=plan.get("parser_version"),
        )

    @app.post(base + "/{analysis_id}/clarifications/{clarification_id}")
    def resolve_clarification(analysis_id: UUID, clarification_id: str, command: ClarificationCommand,
                              response: Response, v=Depends(views)):
        require_editor(v)
        site, actor = v.principal.site_id, v.principal.user_id
        receipt = uuid5(site, f"document-clarification:{actor}:{command.request_id}")
        intent = dict(analysis_id=str(analysis_id), clarification_id=clarification_id,
                      **command.model_dump(mode="json"))
        response.headers["Cache-Control"] = "private, no-store"
        with _edit(v, roles=("chief_engineer",), exact_roles=True, permission="edit_plan"):
            if not v.session.scalar(text("SELECT is_active FROM sites WHERE site_id=:site FOR SHARE"), dict(site=site)):
                raise HTTPException(403, "Объект недоступен.")
            v.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                              dict(key=str(receipt)))
            v.session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                              dict(key=f"catalog:{site}"))
            prior = v.session.scalar(text("""
                SELECT after_snapshot FROM audit_events
                WHERE site_id=:site AND actor_user_id=:actor AND entity_type='document_clarifications'
                  AND entity_id=:receipt AND action='clarify'
            """), dict(site=site, actor=actor, receipt=receipt))
            if prior:
                if prior.get("intent") != intent:
                    raise HTTPException(409, "Ключ повтора использован с другими параметрами.")
                return prior.get("response")
            params = dict(site=site, analysis=analysis_id)
            run = v.session.execute(text("""
                SELECT analysis_id, state, manifest, source_sha256 FROM workbook_analysis_runs
                WHERE site_id=:site AND analysis_id=:analysis FOR UPDATE
            """), params).mappings().first()
            if not run:
                raise HTTPException(404, "Анализ не найден.")
            if run["state"] == "cancelled" or (run["manifest"] or {}).get("undone"):
                raise HTTPException(409, "Документ остановлен или отменён; изменения недоступны.")
            plan = load_plan(analysis_id, response, v)["calendar"]
            if not plan:
                raise HTTPException(404, "Документ не найден.")
            if plan.get("replaced") or plan.get("stopped"):
                raise HTTPException(409, "Документ заменён или отозван; уточнения доступны только для чтения.")
            clarification = next((item for item in plan.get("clarifications") or []
                                  if item.get("id") == clarification_id), None)
            existing_revision = _current_revision(v.session, site, analysis_id, clarification_id)
            if command.expected_revision is not None and command.expected_revision != existing_revision:
                raise HTTPException(409, "Вопрос уже изменён. Обновите страницу.")
            if clarification is None and command.action != "reset":
                raise HTTPException(409, "Вопрос уже закрыт или изменился. Обновите документ.")
            kind = (clarification or {}).get("kind") or clarification_id.split(":")[1:2]
            if isinstance(kind, list):
                kind = kind[0] if kind else "unknown"
            sheet = (clarification or {}).get("sheet") or plan.get("source")
            affected = [int(row) for row in ((clarification or {}).get("affected_rows") or [])]
            rows = [int(row) for row in command.rows] if command.rows is not None else affected
            if rows and affected:
                rows = [row for row in rows if row in affected]
            if command.action == "confirm" and clarification is not None and command.rows is not None and not rows:
                raise HTTPException(422, "Выберите хотя бы одну строку из вопроса.")
            payload = {"option": command.option}
            if command.action == "confirm":
                if command.value is not None:
                    payload["value"] = command.value
                if command.unit is not None:
                    payload["unit"] = command.unit
                if command.frequency is not None:
                    payload["frequency"] = command.frequency
                if command.window is not None:
                    payload["window"] = command.window
                if rows and kind not in ("norm_scope", "group_scope", "overload_scope"):
                    payload["rows"] = rows
                if kind == "duration":
                    unit = command.unit or "minutes"
                    minutes = duration_minutes({"value": command.value, "unit": unit})
                    if minutes is None:
                        raise HTTPException(422, "Укажите положительную длительность и единицу времени.")
                    payload.update(unit=unit, minutes=_duration_text(minutes))
                elif kind == "frequency":
                    value = command.frequency or command.option
                    if not value or parse_periodicity(value).get("basis") == "unknown":
                        raise HTTPException(422, "Выберите распознаваемую периодичность.")
                    payload["frequency"] = value
                elif kind == "calendar":
                    if command.window is not None:
                        left, right = command.window
                        days_in_month = len(plan.get("days") or [])
                        if not 1 <= left <= right <= (days_in_month or 31):
                            raise HTTPException(422, "Укажите корректный диапазон дней выбранного месяца.")
                        payload["window"] = [left, right]
                    elif not command.option:
                        raise HTTPException(422, "Выберите смысл календарного диапазона.")
                elif kind == "maintenance_kind":
                    options = (clarification or {}).get("options") or []
                    if not command.option or (options and command.option not in options):
                        raise HTTPException(422, "Выберите классификацию кода ТО из предложенных вариантов.")
                elif kind in ("norm_scope", "group_scope", "overload_scope"):
                    options = (clarification or {}).get("options") or []
                    if not command.option or (options and command.option not in options):
                        raise HTTPException(422, "Выберите вариант из предложенных.")
                    option_text = str(command.option).casefold()
                    if kind in ("group_scope", "overload_scope") and (
                            "отдельн" in option_text or "самостоятельн" in option_text
                            or "каждую точку" in option_text):
                        splittable = False
                        for sheet_name, op in [
                            ((op.get("sheet") or plan.get("source")), op)
                            for op in (plan.get("tasks") or []) + (plan.get("excluded") or [])
                        ]:
                            if int(op.get("row", 0)) in rows and op.get("group") and \
                                    group_children(plan, sheet_name, int(op["row"])):
                                splittable = True
                        if not splittable:
                            raise HTTPException(422, "Разделение невозможно: у всех точек комплекса должны быть указаны длительности.")
            if command.action == "reset":
                inherited_rule_id = None
                raw_rule_id = (clarification or {}).get("rule_id")
                if raw_rule_id:
                    try:
                        inherited_rule_id = str(UUID(str(raw_rule_id)))
                    except (ValueError, TypeError):
                        inherited_rule_id = None
                v.session.execute(text("""
                    DELETE FROM document_clarifications
                    WHERE site_id=:site AND analysis_id=:analysis AND clarification_id=:clarification
                """), dict(site=site, analysis=analysis_id, clarification=clarification_id))
                v.session.execute(text("""
                    UPDATE site_clarification_rules SET active=false, updated_at=now()
                    WHERE site_id=:site AND kind=:kind
                      AND (
                          (analysis_id=:analysis OR (:profile <> '' AND profile_signature=:profile))
                          AND (match->>'clarification_id'=:clarification OR match->>'clarification_id' IS NULL)
                          OR (:rule_id IS NOT NULL AND rule_id=CAST(:rule_id AS uuid))
                      )
                """), dict(site=site, analysis=analysis_id, kind=kind,
                           clarification=clarification_id, profile=plan.get("profile_signature") or "",
                           rule_id=inherited_rule_id))
                v.session.execute(text("""
                    INSERT INTO document_clarification_events
                        (site_id, analysis_id, clarification_id, scope_key, revision, action,
                         option, payload, actor_id)
                    VALUES (:site, :analysis, :clarification, 'all', :revision, 'reset', NULL,
                            CAST(:payload AS jsonb), :actor)
                """), dict(site=site, analysis=analysis_id, clarification=clarification_id,
                           revision=existing_revision + 1, payload=json.dumps({}), actor=actor))
                result = dict(clarification_id=clarification_id, state="open",
                              revision=existing_revision + 1)
                _audit(v, "document_clarifications", receipt, "clarify",
                       dict(intent=intent, response=jsonable_encoder(result)))
                return result
            status = "confirmed" if command.action == "confirm" else "deferred"
            scope_key = _scope_key(kind, rows)
            new_revision = existing_revision + 1
            decision_id = v.session.scalar(text("""
                INSERT INTO document_clarifications
                    (site_id, analysis_id, clarification_id, scope_key, kind, status, option,
                     payload, sheet, actor_id, revision)
                VALUES (:site, :analysis, :clarification, :scope, :kind, :status, :option,
                        CAST(:payload AS jsonb), :sheet, :actor, :revision)
                ON CONFLICT (site_id, analysis_id, clarification_id, scope_key) DO UPDATE
                SET kind=EXCLUDED.kind, status=EXCLUDED.status, option=EXCLUDED.option,
                    payload=EXCLUDED.payload, sheet=EXCLUDED.sheet, actor_id=EXCLUDED.actor_id,
                    revision=EXCLUDED.revision, updated_at=now()
                RETURNING decision_id
            """), dict(site=site, analysis=analysis_id, clarification=clarification_id, scope=scope_key,
                       kind=kind, status=status, option=command.option,
                       payload=json.dumps(payload, ensure_ascii=False, default=str),
                       sheet=sheet, actor=actor, revision=new_revision))
            v.session.execute(text("""
                INSERT INTO document_clarification_events
                    (site_id, analysis_id, clarification_id, scope_key, revision, action,
                     option, payload, actor_id)
                VALUES (:site, :analysis, :clarification, :scope, :revision, :action,
                        :option, CAST(:payload AS jsonb), :actor)
            """), dict(site=site, analysis=analysis_id, clarification=clarification_id,
                       scope=scope_key, revision=new_revision,
                       action="confirm" if command.action == "confirm" else "defer",
                       option=command.option,
                       payload=json.dumps(payload, ensure_ascii=False, default=str), actor=actor))
            rule_id = None
            if command.action == "confirm" and command.remember and clarification is not None:
                match = _rule_match(plan, clarification, rows, payload)
                match_hash = hashlib.sha256(json.dumps(
                    match, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
                answer = {key: value for key, value in payload.items() if key != "rows"}
                rule_id = v.session.scalar(text("""
                    INSERT INTO site_clarification_rules
                        (site_id, analysis_id, profile_signature, kind, match_hash, match, answer, created_by)
                    VALUES (:site, :analysis, :profile, :kind, :hash, CAST(:match AS jsonb),
                            CAST(:answer AS jsonb), :actor)
                    ON CONFLICT (site_id, profile_signature, kind, match_hash) DO UPDATE
                    SET answer=EXCLUDED.answer, active=true, analysis_id=EXCLUDED.analysis_id, updated_at=now()
                    RETURNING rule_id
                """), dict(site=site, analysis=analysis_id, profile=plan.get("profile_signature") or "",
                           kind=kind, hash=match_hash, match=json.dumps(match, ensure_ascii=False),
                           answer=json.dumps(answer, ensure_ascii=False, default=str), actor=actor))
            if command.action == "confirm":
                updated = load_plan(analysis_id, response, v)["calendar"]
                if updated and kind == "maintenance_kind":
                    from .source_operations import bind_clarified_school_operations
                    bind_clarified_school_operations(
                        v, analysis_id, run["source_sha256"], updated, locked=True,
                    )
                    updated = load_plan(analysis_id, response, v)["calendar"]
                if updated:
                    from .source_operations import sync_draft_rules
                    sync_draft_rules(v, analysis_id, run["source_sha256"], updated)
            result = dict(
                clarification_id=clarification_id, decision_id=str(decision_id),
                status=status, revision=new_revision, scope_key=scope_key,
                rule_id=str(rule_id) if rule_id else None,
                payload=payload,
            )
            _audit(v, "document_clarifications", receipt, "clarify",
                   dict(intent=intent, response=jsonable_encoder(result)))
            return result

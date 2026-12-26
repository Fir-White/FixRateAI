"""Apply saved clarification decisions, site rules and recovered estimates.

The source workbook stays immutable.  Decisions become row overrides that are
recomputed through the deterministic calendar parser, then a small number of
scope transformations (route split, labour scope, overload scope) are applied
to the effective plan.
"""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal, InvalidOperation
import re

from app.document_analysis.periodicity import parse_periodicity


def norm_text(value) -> str:
    return " ".join((str(value) if value is not None else "").replace("ё", "е").replace("Ё", "Е")
                    .casefold().split())


def _safe_decimal(value):
    try:
        number = Decimal(str(value).replace(",", "."))
        return number if number.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def _decimal_text(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def duration_minutes(payload: dict) -> Decimal | None:
    """Convert a clarification payload to elapsed minutes without guessing units."""
    if not isinstance(payload, dict):
        return None
    if payload.get("minutes") is not None:
        value = _safe_decimal(payload["minutes"])
        return value if value and value > 0 else None
    raw = payload.get("value")
    if raw is None or str(raw).strip() == "":
        return None
    value = _safe_decimal(raw)
    if value is None or value <= 0:
        return None
    unit = str(payload.get("unit") or "minutes").casefold()
    if unit in ("h", "hour", "hours", "hour", "час", "часа", "часов", "ч"):
        value *= 60
    elif unit not in ("m", "min", "minute", "minutes", "мин", "минута", "минуты", "минут"):
        return None
    return value


def row_signature(op: dict, sheet: str | None) -> dict:
    return dict(
        sheet=sheet,
        row=op.get("row"),
        title_norm=norm_text(op.get("title")),
        kind_norm=norm_text(op.get("normalized_kind") or op.get("kind")),
        section_norm=norm_text(op.get("section")),
        frequency_norm=norm_text(op.get("frequency")),
    )


def _signature_matches(op: dict, sheet: str | None, signature: dict) -> bool:
    if not signature:
        return False
    if norm_text(op.get("title")) != signature.get("title_norm"):
        return False
    op_kind = norm_text(op.get("normalized_kind") or op.get("kind"))
    if signature.get("kind_norm") and op_kind != signature["kind_norm"]:
        return False
    sig_section = signature.get("section_norm") or ""
    if sig_section and norm_text(op.get("section")) != sig_section:
        return False
    # Frequency is intentionally not part of identity: the next month's sheet
    # may have the same work with a changed interval; the user still confirmed it.
    return True


def _rule_applies(op: dict, kind: str) -> bool:
    """A reusable clarification only fills the gap it was created for."""
    if kind == "duration":
        return op.get("minutes") is None
    if kind == "frequency":
        if not op.get("frequency"):
            return True
        return parse_periodicity(op.get("frequency")).get("basis") == "unknown"
    if kind == "calendar":
        issues = set(op.get("issues") or [])
        return bool(issues & {"calendar", "conflict"})
    if kind == "unmarked":
        return not (op.get("marks") or op.get("month_marks"))
    if kind == "maintenance_kind":
        return norm_text(op.get("normalized_kind") or op.get("kind")) not in (
            "", "то", "то1", "то2", "то3", "to", "to1", "to2", "to3"
        )
    return True


def _resolved_summary(
    cid: str,
    resolved_kind: str,
    orig: dict,
    plan_sheet: str | None,
    payload: dict,
    option: str | None,
    status: str,
    *,
    resolved_rows: list[int] | None = None,
    extra: dict | None = None,
) -> dict:
    rows = resolved_rows if resolved_rows is not None else (payload.get("rows") or orig.get("affected_rows") or [])
    rows_suffix = ""
    if rows:
        shown = ", ".join(str(r) for r in rows[:6])
        rows_suffix = f" (стр. {shown}{'…' if len(rows) > 6 else ''})"
    base_title = orig.get("title") or {
        "duration": "Длительность работ",
        "frequency": "Периодичность работ",
        "calendar": "Окно выполнения",
        "maintenance_kind": "Классификация кода ТО",
    }.get(resolved_kind, "Уточнение по документу")
    summary_parts = []
    if payload.get("minutes"):
        summary_parts.append(f"Указано: {payload['minutes']} мин")
    elif payload.get("value"):
        unit_label = "ч" if str(payload.get("unit") or "").startswith("h") else "мин"
        summary_parts.append(f"Указано: {payload['value']} {unit_label}")
    elif payload.get("frequency"):
        summary_parts.append(f"Периодичность: {payload['frequency']}")
    elif payload.get("window") and len(payload["window"]) == 2:
        summary_parts.append(f"Окно: {payload['window'][0]}–{payload['window'][1]} число")
    elif option:
        summary_parts.append(f"Выбрано: {option}")
    detail_text = ". ".join(summary_parts) + "." if summary_parts else "Решение применено к расчёту (исходный Excel не изменён)."
    entry = dict(
        id=cid, kind=resolved_kind, title=f"{base_title}{rows_suffix}", detail=detail_text,
        affected_rows=rows, options=[], blocking=False,
        sheet=orig.get("sheet") or plan_sheet, status=status, option=option,
    )
    if extra:
        entry.update(extra)
    return entry


def group_children(plan: dict, sheet: str | None, row: int) -> list[tuple[dict, Decimal]]:
    task = next((t for t in plan.get("tasks") or []
                 if (t.get("sheet") or plan.get("source")) == sheet and t.get("row") == row), None)
    if not task or not task.get("group"):
        return []
    group = task["group"]
    child_rows = [int(r) for r in (group.get("child_rows") or [])]
    parts = {int(p.get("row")): p for p in (task.get("parts") or []) if p.get("row") is not None}
    unit_minutes = plan.get("fields", {}).get("unit") == "minutes"
    child_data: list[tuple[dict, Decimal]] = []
    for child_row in child_rows:
        part = parts.get(child_row)
        if not part or part.get("hours") in (None, ""):
            return []
        hours = _safe_decimal(part.get("hours"))
        if hours is None or hours <= 0:
            return []
        minutes = hours if unit_minutes else hours * 60
        child = deepcopy(task)
        child.update(
            row=child_row, end=child_row, sheet=sheet,
            title=part.get("title") or task.get("title"),
            minutes=minutes,
            parts=[part],
            group=None,
            split_from=row,
            scope_confirmed=True,
            operation_id=task.get("operation_id"),
            system_id=task.get("system_id"),
        )
        child.pop("overload", None)
        child_data.append((child, minutes))
    if len(child_data) < 2:
        return []
    parent_labor = _safe_decimal(task.get("labor_minutes")) if task.get("labor_minutes") is not None else None
    if parent_labor is not None:
        total_minutes = sum((minutes for _, minutes in child_data), Decimal(0))
        if total_minutes > 0:
            for child, minutes in child_data:
                child["labor_minutes"] = _decimal_text(parent_labor * minutes / total_minutes)
    return child_data


def _all_ops(plan: dict) -> list[tuple[str, dict]]:
    sheet = plan.get("source")
    return [((op.get("sheet") or sheet), op) for op in
            list(plan.get("tasks") or []) + list(plan.get("excluded") or [])]


def _op_map(plan: dict) -> dict[tuple[str, int], dict]:
    return {(sheet, int(op["row"])): op for sheet, op in _all_ops(plan) if op.get("row") is not None}


def _clarification(plan: dict, clarification_id: str | None, kind: str | None = None) -> dict | None:
    for item in plan.get("clarifications") or []:
        if clarification_id and item.get("id") == clarification_id:
            return item
    if kind:
        for item in plan.get("clarifications") or []:
            if item.get("kind") == kind:
                return item
    return None


def _targets_from_decision(plan: dict, decision: dict, ops=None) -> list[tuple[str, dict]]:
    ops = _all_ops(plan) if ops is None else ops
    payload = decision.get("payload") or {}
    rows = payload.get("rows")
    clar = _clarification(plan, decision.get("clarification_id"), decision.get("kind"))
    sheet = decision.get("sheet") or (clar or {}).get("sheet") or plan.get("source")
    row_set = None
    if isinstance(rows, list) and rows:
        row_set = {int(value) for value in rows if isinstance(value, int) or str(value).isdigit()}
    elif clar:
        row_set = {int(value) for value in (clar.get("affected_rows") or [])}
    return [(s, op) for s, op in ops
            if (sheet is None or s == sheet) and (row_set is None or int(op.get("row", 0)) in row_set)]


def _targets_from_rule(plan: dict, rule: dict, ops=None) -> list[tuple[str, dict]]:
    match = rule.get("match") or {}
    kind = rule.get("kind") or ""
    ops = _all_ops(plan) if ops is None else ops
    signatures = match.get("rows") or []
    if match.get("clarification_id") or match.get("clarification_kind"):
        clar = _clarification(plan, match.get("clarification_id"), match.get("clarification_kind"))
        if clar:
            sheet = clar.get("sheet") or plan.get("source")
            rows = {int(v) for v in (clar.get("affected_rows") or [])}
            targets = [(s, op) for s, op in ops
                       if s == sheet and int(op.get("row", 0)) in rows and _rule_applies(op, kind)]
            if signatures:
                targets = [(s, op) for s, op in targets
                           if any(_signature_matches(op, s, signature) for signature in signatures)]
            return targets
        if match.get("clarification_id") and not signatures:
            return []
    if not signatures:
        return []
    return [(s, op) for s, op in ops
            if _rule_applies(op, kind)
            and any(_signature_matches(op, s, signature) for signature in signatures)]


def _one_window_from_op(op: dict) -> list[int] | None:
    windows = op.get("windows") or []
    pairs = []
    for window in windows:
        if isinstance(window, (list, tuple)) and len(window) >= 2:
            pairs.append((int(window[0]), int(window[1])))
    if not pairs:
        return None
    return [min(a for a, _ in pairs), max(b for _, b in pairs)]


def _passes_per_day(plan: dict, row: int) -> int:
    counts: dict[str, int] = {}
    for day in plan.get("days") or []:
        count = sum(1 for job in day.get("jobs") or [] if job.get("row") == row)
        if count:
            counts[day.get("date", "")] = max(counts.get(day.get("date", ""), 0), count)
    return max(counts.values(), default=1)


def _split_group_task(plan: dict, sheet: str | None, row: int) -> bool:
    task = next((t for t in plan.get("tasks") or []
                 if (t.get("sheet") or plan.get("source")) == sheet and t.get("row") == row), None)
    if not task or not task.get("group"):
        return False
    child_data = group_children(plan, sheet, row)
    if not child_data:
        return False
    # Replace every occurrence of the parent task in the preview calendar. When
    # the parser already cut the route into point segments, replace each segment
    # only with the children belonging to its points instead of duplicating all.
    changes = 0
    for day in plan.get("days") or []:
        old_jobs = day.get("jobs") or []
        new_jobs = []
        for job in old_jobs:
            if job.get("row") == row:
                selected = list(child_data)
                if job.get("points"):
                    points = {int(value) for value in job["points"]}
                    selected = [(child, minutes) for child, minutes in child_data
                                if int(child["row"]) in points]
                if not selected:
                    new_jobs.append(job)
                    continue
                for child, minutes in selected:
                    copied = dict(job)
                    copied.update(row=child["row"], minutes=minutes, points=None, sheet=sheet)
                    new_jobs.append(copied)
                changes += 1
            else:
                new_jobs.append(job)
        if new_jobs != old_jobs:
            day["jobs"] = new_jobs
            day["minutes"] = sum(Decimal(str(job["minutes"])) for job in new_jobs)
    if not changes:
        return False
    for child, _ in child_data:
        plan["tasks"].append(child)
        plan["tasks"] = [t for t in plan["tasks"] if t is not None]
    plan["tasks"] = [t for t in plan["tasks"]
                     if not ((t.get("sheet") or plan.get("source")) == sheet and t.get("row") == row
                             and not t.get("split_from"))]
    plan.setdefault("group_splits", []).append(row)
    plan.setdefault("review", []).append(
        f"Строка {row}: комплекс разделён на самостоятельные работы по решению пользователя."
    )
    return True


def _recompute_overload(plan: dict) -> None:
    capacity = plan.get("capacity")
    if not capacity:
        return
    own: dict[tuple[int, str], Decimal] = {}
    for day in plan.get("days") or []:
        for job in day.get("jobs") or []:
            key = (int(job["row"]), str(day.get("date")))
            own[key] = own.get(key, Decimal(0)) + Decimal(str(job.get("minutes", 0)))
    for task in plan.get("tasks") or []:
        peak = max((value for (row, _), value in own.items() if row == task.get("row")), default=Decimal(0))
        if peak > capacity:
            deficit = peak - Decimal(capacity)
            percent = (peak * 100 / Decimal(capacity)).quantize(Decimal("0.1"))
            task["overload"] = dict(minutes=float(peak), capacity=capacity,
                                    deficit=float(deficit), percent=float(percent))
        else:
            task.pop("overload", None)
    plan["overload"] = sum(1 for day in plan.get("days") or [] if day.get("minutes", 0) > capacity)
    plan["minutes"] = sum((day.get("minutes", Decimal(0)) for day in plan.get("days") or []), Decimal(0))
    plan["count"] = sum(len(day.get("jobs") or []) for day in plan.get("days") or [])


def _apply_scope_meta(plan: dict, meta: dict) -> None:
    ops = _all_ops(plan)
    by_key: dict[tuple[str, int], list[dict]] = {}
    children_by_parent: dict[tuple[str, int], list[tuple[str, dict]]] = {}
    for op_sheet, op in ops:
        by_key.setdefault((op_sheet, int(op.get("row", 0))), []).append(op)
        if op.get("split_from") is not None:
            children_by_parent.setdefault((op_sheet, op.get("split_from")), []).append((op_sheet, op))
    for (sheet, row), values in meta.items():
        for op in by_key.get((sheet, row), []):
            op.update(values)
        # Children created by splitting inherit the decision context. Parent
        # labour minutes are distributed across the actual child points.
        children = children_by_parent.get((sheet, row), [])
        total_minutes = sum((_safe_decimal(child.get("minutes")) or Decimal(0)
                             for _, child in children), Decimal(0))
        parent_labor = _safe_decimal(values.get("labor_minutes")) if "labor_minutes" in values else None
        for _, child in children:
            child_values = {k: v for k, v in values.items() if k != "split_from"}
            if parent_labor is not None and total_minutes > 0:
                child_minutes = _safe_decimal(child.get("minutes")) or Decimal(0)
                child_values["labor_minutes"] = _decimal_text(parent_labor * child_minutes / total_minutes)
            child.update(child_values)
            child["split_from"] = row


def apply_overlay(raw_plan: dict, *, rules=(), decisions=(), recovery=(), rebuild=None) -> dict:
    """Return an effective plan after applying decisions/rules/recovery.

    rebuild(row_overrides) must call the deterministic parser with overrides.
    """
    if not any((rules, decisions, recovery)):
        return deepcopy(raw_plan)
    plan_sheet = raw_plan.get("source")
    profile_signature = raw_plan.get("profile_signature")
    ops = _all_ops(raw_plan)
    op_index: dict[tuple[str, int], dict] = {}
    for op_sheet, op in ops:
        op_index.setdefault((op_sheet, int(op.get("row", 0))), op)
    pass_cache: dict[int, int] = {}
    overrides: dict[tuple[str, int], dict] = {}
    meta: dict[tuple[str, int], dict] = {}
    post_split: list[tuple[str, int]] = []
    clar_status: dict[str, dict] = {}
    inherited_rules: list[dict] = []
    inherited_meta: list[dict] = []
    handled_rows: set[tuple[str, str | None, int]] = set()

    def put(sheet, row, changes):
        key = (sheet, int(row))
        overrides.setdefault(key, {}).update(changes)

    def base_minutes(sheet, row):
        key = (sheet, int(row))
        if key in overrides and overrides[key].get("minutes") is not None:
            return _safe_decimal(overrides[key]["minutes"])
        op = op_index.get(key)
        return _safe_decimal(op.get("minutes")) if op else None

    # 1. Automatic recovery proposals; insufficient history is shown as a suggestion only.
    recovery_rows = set()
    for item in recovery or []:
        sheet = item.get("sheet") or plan_sheet
        row = item.get("row")
        if row is None:
            continue
        estimate = {key: value for key, value in item.items() if key not in ("payload", "estimate")}
        if item.get("estimate") and isinstance(item["estimate"], dict):
            estimate.update(item["estimate"])
        auto = item.get("auto_applied", True)
        payload = item.get("payload") or item
        minutes = duration_minutes(payload)
        if minutes is None:
            minutes = _safe_decimal(payload.get("minutes"))
        if minutes is not None and minutes > 0 and auto:
            put(sheet, row, {"minutes": _decimal_text(minutes)})
            recovery_rows.add((sheet, int(row)))
        meta.setdefault((sheet, int(row)), {})["duration_estimate"] = estimate

    def apply_answer(kind: str, option: str | None, payload: dict, targets: list[tuple[str, dict]],
                     origin: dict):
        payload = payload or {}
        option_text = norm_text(option or payload.get("option") or "")
        if kind in ("norm_scope",):
            for sheet, op in targets:
                row = int(op["row"])
                raw_minutes = base_minutes(sheet, row) or _safe_decimal(op.get("minutes"))
                if raw_minutes is None or raw_minutes <= 0:
                    continue
                crew = _safe_decimal(op.get("crew")) or Decimal(1)
                if crew <= 0:
                    crew = Decimal(1)
                if "исполнител" in option_text or "per_executor" in option_text:
                    scope, elapsed, labor = "per_executor", raw_minutes, raw_minutes * crew
                elif "бригад" in option_text or "per_crew" in option_text or "человеко" in option_text:
                    scope, elapsed, labor = "per_crew", raw_minutes / crew, raw_minutes
                elif "выполнен" in option_text or "execution" in option_text:
                    scope, elapsed, labor = "per_execution", raw_minutes, raw_minutes
                else:
                    continue
                if payload.get("unit"):
                    unit = duration_minutes({"value": "1", "unit": payload["unit"]})
                    if unit is None:
                        continue
                put(sheet, row, {"minutes": _decimal_text(elapsed)})
                meta.setdefault((sheet, row), {}).update(
                    norm_scope=scope, labor_minutes=_decimal_text(labor),
                    norm_scope_source=origin.get("kind"),
                )
            return True
        if kind == "duration":
            minutes = duration_minutes(payload)
            if minutes is None:
                return False
            for sheet, op in targets:
                put(sheet, op["row"], {"minutes": _decimal_text(minutes)})
                meta.setdefault((sheet, int(op["row"])), {})["duration_decision"] = {
                    "minutes": float(minutes), "source": origin.get("kind"),
                }
            return True
        if kind == "frequency":
            frequency = payload.get("frequency") or payload.get("value")
            if not frequency or not str(frequency).strip():
                return False
            parsed = parse_periodicity(str(frequency))
            if parsed.get("basis") == "unknown":
                return False
            for sheet, op in targets:
                put(sheet, op["row"], {"frequency": str(frequency).strip()})
                meta.setdefault((sheet, int(op["row"])), {})["frequency_decision"] = str(frequency).strip()
            return True
        if kind == "calendar":
            separate = "самостоят" in option_text or "separate" in option_text
            for sheet, op in targets:
                row = int(op["row"])
                window = payload.get("window")
                if isinstance(window, list) and len(window) == 2:
                    try:
                        pair = [int(window[0]), int(window[1])]
                    except (TypeError, ValueError):
                        continue
                    put(sheet, row, {"window": pair})
                elif "одно окно" in option_text or "one_window" in option_text or payload.get("one_window"):
                    pair = _one_window_from_op(op)
                    if not pair:
                        continue
                    put(sheet, row, {"window": pair})
                elif separate:
                    put(sheet, row, {"separate_marks": True})
                else:
                    continue
                meta.setdefault((sheet, row), {})["calendar_decision"] = option or payload
            return True
        if kind == "group_scope":
            if "последовательн" in option_text or "sequential" in option_text:
                for sheet, op in targets:
                    meta.setdefault((sheet, int(op["row"])), {}).update(
                        group_execution="sequential", scope_confirmed=True)
                return True
            if "отдельн" in option_text or "separate" in option_text or "самостоятельн" in option_text:
                changed = False
                for sheet, op in targets:
                    row = int(op["row"])
                    if op.get("group") and group_children(raw_plan, sheet, row):
                        if (sheet, row) not in post_split:
                            post_split.append((sheet, row))
                        meta.setdefault((sheet, row), {}).update(
                            group_execution="separate", scope_confirmed=True)
                        changed = True
                return changed
            return False
        if kind == "overload_scope":
            changed = False
            for sheet, op in targets:
                row = int(op["row"])
                if "один проход" in option_text or "per_pass" in option_text:
                    meta.setdefault((sheet, row), {}).update(scope="per_pass", scope_confirmed=True)
                    changed = True
                    continue
                if "весь маршрут" in option_text or "whole" in option_text:
                    passes = pass_cache.get(row)
                    if passes is None:
                        passes = _passes_per_day(raw_plan, row)
                        pass_cache[row] = passes
                    raw_minutes = base_minutes(sheet, row) or _safe_decimal(op.get("minutes"))
                    if raw_minutes and passes > 1:
                        put(sheet, row, {"minutes": _decimal_text(raw_minutes / passes)})
                    meta.setdefault((sheet, row), {}).update(
                        scope="whole_route", scope_confirmed=True, route_passes=passes)
                    changed = True
                    continue
                if "каждую точку" in option_text or "per_point" in option_text:
                    if op.get("group") and group_children(raw_plan, sheet, row):
                        if (sheet, row) not in post_split:
                            post_split.append((sheet, row))
                        meta.setdefault((sheet, row), {}).update(scope="per_point", scope_confirmed=True)
                        changed = True
                    continue
            return changed
        if kind == "unmarked":
            return True
        if kind == "recognition":
            return True
        if kind == "maintenance_kind":
            if not targets:
                return False
            if "вне графика" in option_text or "ремонт" in option_text or "exclude" in option_text:
                for sheet, op in targets:
                    put(sheet, op["row"], {"exclude_nonstandard": True})
                    meta.setdefault((sheet, int(op["row"])), {})["kind_decision"] = "excluded_repair"
                return True
            mapped_kind = None
            if "то1" in option_text or "to1" in option_text:
                mapped_kind = "ТО1"
            elif "то2" in option_text or "to2" in option_text:
                mapped_kind = "ТО2"
            elif "то3" in option_text or "to3" in option_text:
                mapped_kind = "ТО3"
            elif payload.get("kind"):
                mapped_kind = str(payload["kind"]).strip()
            if not mapped_kind:
                return False
            for sheet, op in targets:
                put(sheet, op["row"], {"kind": mapped_kind})
                meta.setdefault((sheet, int(op["row"])), {})["kind_decision"] = mapped_kind
            return True
        return False

    # 2. Analysis-specific decisions (several partial decisions may target one clarification).
    for decision in sorted(decisions or [], key=lambda d: (str(d.get("clarification_id")), str(d.get("updated_at") or ""))):
        clarification_id = decision.get("clarification_id")
        kind = decision.get("kind") or (clarification_id or "").split(":")[1:2] or [""]
        if isinstance(kind, list):
            kind = kind[0] if kind else ""
        status = decision.get("status") or "confirmed"
        option = decision.get("option")
        payload = decision.get("payload") or {}
        entry = clar_status.setdefault(clarification_id, dict(
            status="open", option=option, payload=payload, actor=decision.get("actor_id"),
            decisions=[], confirmed=0, deferred=0,
        ))
        entry["decisions"].append(dict(option=option, payload=payload, status=status,
                                       scope_key=decision.get("scope_key")))
        entry["actor"] = decision.get("actor_id")
        if status == "deferred":
            entry["deferred"] += 1
            entry["status"] = "deferred"
            continue
        if status not in ("confirmed",):
            continue
        targets = _targets_from_decision(raw_plan, decision, ops)
        changed = apply_answer(kind, option, payload, targets, {"kind": "decision", "id": clarification_id})
        if changed:
            entry["confirmed"] += 1
            entry["status"] = "confirmed"
            entry["option"] = option if option is not None else entry.get("option")
            for sheet_name, op in targets:
                handled_rows.add((kind, sheet_name, int(op["row"])))

    # 3. Reusable site rules. Only rules for the same profile signature apply.
    for rule in rules or []:
        if rule.get("active") is False:
            continue
        if profile_signature and rule.get("profile_signature") not in (None, profile_signature):
            continue
        kind = rule.get("kind") or ""
        answer = rule.get("answer") or {}
        targets = [(sheet_name, op) for sheet_name, op in _targets_from_rule(raw_plan, rule, ops)
                   if (kind, sheet_name, int(op["row"])) not in handled_rows]
        if not targets:
            continue
        changed = apply_answer(kind, answer.get("option"), answer, targets,
                               {"kind": "rule", "id": rule.get("rule_id")})
        if changed:
            for sheet_name, op in targets:
                handled_rows.add((kind, sheet_name, int(op["row"])))
            inherited_rules.append(dict(rule_id=str(rule.get("rule_id")), kind=kind,
                                        option=answer.get("option"), targets=len(targets)))
            inherited_meta.append(dict(
                rule_id=str(rule.get("rule_id")), kind=kind,
                clarification_id=(rule.get("match") or {}).get("clarification_id"),
                option=answer.get("option"), answer=answer,
                covered={(s, int(op["row"])) for s, op in targets},
            ))

    # 4. Rebuild the deterministic plan with row overrides.
    rebuilt = rebuild(overrides) if overrides and rebuild else deepcopy(raw_plan)
    if overrides and not rebuild:
        # Without a parser callback, at least keep metadata visible.
        rebuilt = deepcopy(raw_plan)

    # 5. Apply scope metadata and split groups.
    for sheet, row in post_split:
        _split_group_task(rebuilt, sheet, row)
    _apply_scope_meta(rebuilt, meta)
    if post_split:
        _recompute_overload(rebuilt)

    # 6. Reflect clarification state in the effective plan.
    clarifications = rebuilt.get("clarifications") or []
    for item in clarifications:
        cid = item.get("id")
        kind = item.get("kind") or cid
        decision = clar_status.get(cid)
        if decision:
            plan_level = kind in ("norm_scope", "group_scope", "overload_scope", "unmarked", "recognition")
            remaining = item.get("affected_rows") or []
            if decision.get("confirmed", 0) and remaining and not plan_level:
                # Part of the group was resolved; keep the remaining rows open.
                item["status"] = "open"
                item["decisions"] = decision.get("decisions")
            elif decision.get("status") == "deferred":
                item["status"] = "deferred"
                item["decision"] = decision
            else:
                item["status"] = decision["status"]
                if decision.get("option") is not None:
                    item["option"] = decision["option"]
                item["decision"] = decision
        item_sheet = item.get("sheet") or plan_sheet
        item_rows = [int(r) for r in (item.get("affected_rows") or [])]
        if not decision:
            plan_level = kind in ("norm_scope", "group_scope", "overload_scope", "recognition")
            matched_inherited = [m for m in inherited_meta if m["kind"] in (kind, cid)]
            if matched_inherited:
                covered_pairs = set().union(*(m["covered"] for m in matched_inherited))
                all_covered = bool(item_rows) and all((item_sheet, r) in covered_pairs for r in item_rows)
                if plan_level or not item_rows or (kind == "unmarked" and all_covered):
                    first_inherited = matched_inherited[0]
                    item["status"] = "inherited"
                    item["option"] = first_inherited.get("option")
                    item["rule_id"] = first_inherited["rule_id"]
    raw_clars = {item.get("id"): item for item in (raw_plan.get("clarifications") or []) if item.get("id")}
    for cid, decision in clar_status.items():
        if cid and not any(item.get("id") == cid for item in clarifications):
            # The clarification disappeared because all affected rows were resolved by value overrides.
            if decision.get("status") == "confirmed":
                orig = raw_clars.get(cid) or {}
                resolved_kind = (
                    orig.get("kind")
                    or next((d.get("kind") for d in decisions or [] if d.get("clarification_id") == cid), cid)
                    or cid
                )
                clarifications.append(_resolved_summary(
                    cid, resolved_kind, orig, plan_sheet, decision.get("payload") or {},
                    decision.get("option"), "confirmed", extra=dict(decision=decision),
                ))
    for cid, orig in raw_clars.items():
        if any(item.get("id") == cid for item in clarifications):
            continue
        orig_kind = orig.get("kind") or cid
        orig_sheet = orig.get("sheet") or plan_sheet
        orig_rows = [int(r) for r in (orig.get("affected_rows") or [])]
        matched_inherited = [
            m for m in inherited_meta
            if m["kind"] == orig_kind and (
                m.get("clarification_id") == cid
                or any((orig_sheet, r) in m["covered"] for r in orig_rows)
            )
        ]
        if not matched_inherited:
            continue
        first_inherited = matched_inherited[0]
        covered_rows = sorted({r for _, r in set().union(*(m["covered"] for m in matched_inherited))})
        clarifications.append(_resolved_summary(
            cid, orig_kind, orig, plan_sheet, first_inherited.get("answer") or {},
            first_inherited.get("option"), "inherited",
            resolved_rows=covered_rows or orig_rows,
            extra=dict(rule_id=first_inherited["rule_id"]),
        ))
    rebuilt["clarifications"] = clarifications
    if recovery_rows:
        rebuilt["recovered_rows"] = sorted(
            [dict(sheet=sheet, row=row) for sheet, row in recovery_rows],
            key=lambda item: (item["sheet"] or "", item["row"]),
        )
    if inherited_rules:
        rebuilt["inherited_rules"] = inherited_rules
    return rebuilt

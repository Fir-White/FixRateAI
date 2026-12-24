"""Source facts, not approved rules. The parent analysis owns access and revocation."""
import json
import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy import text

from app.document_analysis.maintenance_kinds import is_tor_kind
from app.document_analysis.periodicity import parse_periodicity
from app.document_analysis.source_calendar import normalize_maintenance_kind, source_calendar
from app.schemas.registry import SystemCreate
from .management import _audit, save_system

_DIRECT_ASSET_RE = re.compile(
    r"(грщ|вру|ибп|щит|дгу|гпу|авр|насос|вентил|кондиц|кот[её]л|шкаф|трансформ|чиллер|двигат|теплообмен)",
    re.IGNORECASE,
)


def _infer_system_group(system_name: str | None) -> str | None:
    low = (system_name or "").lower()
    if any(tok in low for tok in ("электр", "освещ", "силов", "авр", "ибп", "дгу")):
        return "electricity"
    if any(tok in low for tok in ("вентил", "воздух", "кондиц", "свик", "дымоудал")):
        return "air"
    if any(tok in low for tok in ("вод", "канал", "сантех", "гвс", "хвс", "отопл", "тепло")):
        return "water"
    return None


def _clean_space(value: str | None) -> str:
    return re.sub(r"\s+", " ", (value or "").replace("(", " (").replace("( ", "(")).strip()


def _short_section_prefix(section: str) -> str:
    clean = re.sub(r"\s*\([^)]*\)", "", _clean_space(section)).strip(" .,-")
    low = clean.lower()
    if "электро-обогрев" in low or "электрообогрев" in low:
        return "Системы электрообогрева"
    if "внутреннее освещ" in low:
        return "Внутреннее освещение"
    if "наружное освещ" in low:
        return "Наружное освещение"
    if "электродвигат" in low:
        return "Электродвигатели"
    return clean[:60]


def _expand_node_title(title: str) -> str:
    m = re.match(r"^ГРЩ\s+(.+)$", title, re.IGNORECASE)
    if m:
        return f"Главный распределительный щит {m.group(1)} (ГРЩ {m.group(1)})"
    m = re.match(r"^ВРУ[-\s]*(\d+.*)$", title, re.IGNORECASE)
    if m:
        return f"Вводно-распределительное устройство № {m.group(1)} (ВРУ-{m.group(1)})"
    m = re.match(r"^Эл\.?\s*щит\.?\s*тех\.?\s*этаж\s*(.*)$", title, re.IGNORECASE)
    if m:
        suffix = m.group(1).strip()
        return f"Электрощит технического этажа ({suffix})" if suffix else "Электрощит технического этажа"
    m = re.match(r"^Эл\.?\s*щит\.?\s*(.+)$", title, re.IGNORECASE)
    if m:
        return f"Этажные электрощиты {m.group(1).strip()}"
    if title.upper() == "ИБП":
        return "Источник бесперебойного питания (ИБП)"
    if title.upper() == "ИТП":
        return "Индивидуальный тепловой пункт (ИТП)"
    return title


def _format_schedule_node(raw_title: str, section: str) -> tuple[str, str]:
    title = _clean_space(raw_title)
    sec_clean = _clean_space(section)
    expanded = _expand_node_title(title)
    if _DIRECT_ASSET_RE.search(title):
        location = _short_section_prefix(sec_clean) if sec_clean else "Электрощитовая"
        return expanded, location
    prefix = _short_section_prefix(sec_clean)
    if prefix:
        return f"{prefix} — {expanded}", title
    return expanded, "Основной объект"


_EQUIP_RE = re.compile(r"(щит|грщ|вру|ибп|насос|вентилятор|чиллер|пву|автомат|кот[её]л|компрессор|трансформатор|генератор|шкаф|клапан|теплообмен|фильтр)", re.I)
_ZONE_RE = re.compile(r"(паркинг|крыш|двор|фасад|подвал|этаж|коридор|лестниц|освещение|территор|помещен|холл|вестибюл)", re.I)

def _classify_asset_kind(name: str) -> str:
    text_val = name or ""
    if _EQUIP_RE.search(text_val):
        return "equipment"
    return "zone" if _ZONE_RE.search(text_val) else "equipment"


def _sync_schedule_equipment(v, analysis, checksum, plan, system_id, system_group: str | None) -> int:
    """Create or update equipment cards from explicit child nodes in a hierarchical schedule."""
    db, site = v.session, v.principal.site_id
    sheet_name = plan.get("source") or ""
    nodes: list[tuple[str, str, str, int]] = []
    seen_keys: set[str] = set()
    for task in plan.get("tasks") or []:
        section = task.get("section") or ""
        trow = task.get("row")
        for part in task.get("parts") or []:
            prow = part.get("row")
            if prow == trow or not part.get("hours"):
                continue
            raw_title = (part.get("title") or "").strip()
            if not raw_title:
                continue
            name, location = _format_schedule_node(raw_title, section)
            norm_key = re.sub(r"\s+", " ", name.lower().replace("ё", "е")).strip()
            if norm_key not in seen_keys:
                seen_keys.add(norm_key)
                nodes.append((norm_key, name, location, int(prow or 0)))
    if not nodes:
        # Fallback for flat schedules without nested point rows: use distinct section headers
        for task in plan.get("tasks") or []:
            raw_sec = (task.get("section") or "").strip()
            if not raw_sec:
                continue
            norm_key = re.sub(r"\s+", " ", raw_sec.lower().replace("ё", "е")).strip()
            if norm_key not in seen_keys:
                seen_keys.add(norm_key)
                nodes.append((norm_key, raw_sec[:256], "", int(task.get("row") or 0)))
    if not nodes:
        return 0

    existing_rows = db.execute(
        text("""SELECT equipment_id, name, location, properties
            FROM equipment WHERE site_id=:site AND system_id=:system AND status<>'retired'"""),
        dict(site=site, system=system_id),
    ).mappings().all()

    by_name: dict[str, dict] = {}
    by_source_row: dict[tuple[str, int], dict] = {}
    for row in existing_rows:
        norm = re.sub(r"\s+", " ", row["name"].lower().replace("ё", "е")).strip()
        by_name[norm] = dict(row)
        props = row["properties"] if isinstance(row["properties"], dict) else {}
        srow = props.get("source_row")
        ssheet = props.get("source_sheet") or ""
        if srow is not None:
            try:
                by_source_row[(ssheet, int(srow))] = dict(row)
            except (TypeError, ValueError):
                pass

    to_create: list[tuple[str, str, int]] = []
    updated = 0
    for norm_key, name, location, srow in nodes:
        matched = by_name.get(norm_key)
        if matched is None and srow:
            matched = by_source_row.get((sheet_name, srow))
        if matched is not None:
            new_name = name[:256]
            new_loc = location[:256]
            if matched["name"] != new_name or (matched["location"] or "") != new_loc:
                props = dict(matched["properties"] if isinstance(matched["properties"], dict) else {})
                props.update(
                    source_sheet=sheet_name,
                    source_row=srow,
                    analysis_id=str(analysis),
                    imported_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                )
                db.execute(
                    text("""UPDATE equipment
                        SET name=:name, location=:location, properties=CAST(:props AS jsonb), revision=revision+1
                        WHERE site_id=:site AND equipment_id=:eq_id"""),
                    dict(
                        name=new_name,
                        location=new_loc,
                        props=json.dumps(props, ensure_ascii=False),
                        site=site,
                        eq_id=matched["equipment_id"],
                    ),
                )
                _audit(v, "equipment", matched["equipment_id"], "update_schedule_equipment",
                       dict(analysis_id=str(analysis), source_sha256=checksum, source_row=srow,
                            before_name=matched["name"], after_name=new_name))
                updated += 1
        else:
            to_create.append((name, location, srow))

    if not to_create:
        return updated
    eq_type_id = db.scalar(text("SELECT equipment_type_id FROM equipment_types WHERE code='EXCEL-NODE'"))
    if not eq_type_id:
        eq_type_id = db.scalar(
            text("""INSERT INTO equipment_types(code,name)
                VALUES ('EXCEL-NODE','Оборудование из графика ТО')
                ON CONFLICT(code) DO UPDATE SET name=EXCLUDED.name
                RETURNING equipment_type_id""")
        )
    prefix = {"electricity": "ЭЛ", "air": "ВЗ", "water": "ВД"}.get(system_group or "", "ТО")
    used_codes = {
        row[0]
        for row in db.execute(text("SELECT asset_code FROM equipment WHERE site_id=:site"), dict(site=site)).all()
    }
    seq = 1
    created = 0
    for name, location, srow in to_create:
        while f"{prefix}-{seq:03d}" in used_codes:
            seq += 1
        asset_code = f"{prefix}-{seq:03d}"
        used_codes.add(asset_code)
        seq += 1
        eq_id = uuid4()
        props = dict(
            data_origin="customer",
            source_sheet=plan.get("source"),
            source_row=srow,
            analysis_id=str(analysis),
            imported_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            asset_kind=_classify_asset_kind(name),
            inventory_status="provisional_from_schedule",
        )
        db.execute(
            text("""INSERT INTO equipment(
                equipment_id, site_id, system_id, equipment_type_id, asset_code, name, location, properties, status
            ) VALUES (:id, :site, :system, :type_id, :code, :name, :location, CAST(:props AS jsonb), 'active')"""),
            dict(
                id=eq_id,
                site=site,
                system=system_id,
                type_id=eq_type_id,
                code=asset_code,
                name=name[:256],
                location=location[:256],
                props=json.dumps(props, ensure_ascii=False),
            ),
        )
        _audit(v, "equipment", eq_id, "import_schedule_equipment",
               dict(analysis_id=str(analysis), source_sha256=checksum, source_row=srow, asset_code=asset_code))
        created += 1
    return created


def _site_info(db, site):
    return db.execute(
        text("SELECT is_training, timezone FROM sites WHERE site_id=:site"),
        dict(site=site),
    ).mappings().first()


def _bind_school_operations(v, analysis, checksum, plan, *, _locked=False):
    db, site = v.session, v.principal.site_id
    params = dict(site=site, id=analysis)
    if not plan or not plan.get("system") or len(plan["system"]) > 256 or not plan.get("source"):
        return
    recognized=[o for o in plan["tasks"]+plan["excluded"] if o.get("title") and o.get("kind")
                and not is_tor_kind(o.get("kind") or "")
                and o.get("sheet",plan["source"])==plan["source"] and o.get("parts")]
    unlinked = db.scalar(text("""SELECT EXISTS(
        SELECT 1 FROM site_source_operations
        WHERE site_id=:site AND analysis_id=:id AND sheet=:sheet
          AND operation_template_id IS NULL
    )"""), dict(params, sheet=plan["source"]))
    if not unlinked:
        return
    if not _locked:
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"), dict(key=f"catalog:{site}"))
    systems = db.execute(text("""SELECT system_id,revision,is_active FROM engineering_systems
        WHERE site_id=:site AND lower(name)=lower(:name) FOR SHARE"""), dict(params, name=plan["system"])).all()
    if len(systems) > 1 or (systems and not systems[0].is_active):
        return
    # A fresh object created without demo seeds has no maintenance kinds yet.
    # The source workbook carries the kind; create the referenced dictionary row
    # instead of silently dropping every operation of the uploaded schedule.
    for task in recognized:
        raw_kind = (task.get("kind") or "").strip()
        code = normalize_maintenance_kind(raw_kind)[:32]
        if not code:
            continue
        db.execute(
            text("""INSERT INTO maintenance_types(code,name)
                VALUES (:code,:name) ON CONFLICT(code) DO NOTHING"""),
            dict(code=code, name=raw_kind[:128] or code),
        )
    types = {
        str(code).upper(): type_id
        for code, type_id in db.execute(text("SELECT code,maintenance_type_id FROM maintenance_types")).all()
    }
    pending = {}
    rows = []
    # Retain the identity of templates imported before section inheritance was recorded.
    aliases={r.identity:r.code for r in db.execute(text("""SELECT DISTINCT f.operation->>'template_identity' AS identity,o.code
        FROM workbook_analysis_runs current_run JOIN workbook_analysis_runs prior USING(site_id,book_id)
        JOIN site_source_operations f ON f.site_id=prior.site_id AND f.analysis_id=prior.analysis_id
        JOIN operation_templates o ON o.site_id=f.site_id AND o.operation_template_id=f.operation_template_id
        WHERE current_run.site_id=:site AND current_run.analysis_id=:id AND prior.version<=current_run.version
        AND f.operation ? 'template_identity' AND NOT (prior.manifest ? 'undone')"""),params)}
    for task in recognized:
        raw_kind = (task.get("kind") or "").strip()
        kind = normalize_maintenance_kind(raw_kind)
        type_id = types.get(kind) or types.get("DEMO-" + kind)
        if not kind or not type_id:
            continue
        # A reusable template describes the work, not a particular month or its marks.
        identity = _template_identity(task)
        code = aliases.get(identity,identity)
        pending[code] = dict(code=code, title=task["title"], kind=type_id)
        rows.append((task["row"], code))
    if not pending:
        return
    created_system = 0
    inferred_group = _infer_system_group(plan["system"])
    if systems:
        system, revision, _ = systems[0]
        if inferred_group:
            db.execute(
                text("""UPDATE engineering_systems SET system_group=:grp
                    WHERE site_id=:site AND system_id=:system AND system_group IS NULL"""),
                dict(site=site, system=system, grp=inferred_group),
            )
    else:
        system = save_system(v, SystemCreate(
            name=plan["system"],
            code="EDU-" + sha256(plan["system"].encode()).hexdigest()[:20],
            system_group=inferred_group,
        ))["id"]
        revision = 1
        created_system = 1
    params.update(system=system, sysrev=revision, sheet=plan["source"])
    existing = {r.code: r for r in db.execute(text("""SELECT code,operation_template_id,title,maintenance_type_id,
            metadata_revision,is_active FROM operation_templates
            WHERE site_id=:site AND system_id=:system AND code=ANY(:codes) FOR SHARE"""),
            dict(params, codes=list(pending)))}
    create = []
    bindings = {}
    for code, item in pending.items():
        previous = existing.get(code)
        if previous:
            if previous.is_active and previous.title == item["title"] and previous.maintenance_type_id == item["kind"]:
                bindings[code] = (previous.operation_template_id, previous.metadata_revision)
        else:
            op = uuid4()
            bindings[code] = (op, 1)
            create.append(dict(item, site=site, system=system, op=op))
    if create:
        db.execute(text("""INSERT INTO operation_templates(site_id,system_id,operation_template_id,code,title,maintenance_type_id)
            VALUES (:site,:system,:op,:code,:title,:kind)"""), create)
        for item in create:
            _audit(v, "operation_templates", item["op"], "import_school_operation",
                   dict(analysis_id=str(analysis), source_sha256=checksum, system_id=str(system)))
    links = [dict(params, row=row, op=bindings[code][0], rev=bindings[code][1]) for row, code in rows if code in bindings]
    if links:
        db.execute(text("""UPDATE site_source_operations SET system_id=:system,system_revision=:sysrev,
            operation_template_id=:op,operation_revision=:rev WHERE site_id=:site AND analysis_id=:id
            AND sheet=:sheet AND source_row=:row AND operation_template_id IS NULL"""), links)
    draft_rules = _create_draft_rules(v, analysis, checksum, plan, system, recognized, rows, bindings)
    synced_equipment = _sync_schedule_equipment(v, analysis, checksum, plan, system, inferred_group)
    linked_rule_eq = _sync_schedule_rule_equipment(v, analysis, plan, system, recognized, rows, bindings)
    created_components = _sync_schedule_components(v, analysis, checksum, plan, system, recognized)
    summary = dict(
        school_operations=len(links),
        school_created_operations=len(create),
        school_excluded=len(plan.get("excluded", [])),
        school_system_created=created_system,
        source_tasks=len(plan.get("tasks", [])),
        draft_rules_created=draft_rules,
        created_equipment=synced_equipment,
        rule_equipment_links=linked_rule_eq,
        created_components=created_components,
        school_groups=sum(1 for op in recognized if op.get("group")),
        school_points=sum(len(op.get("parts") or []) - 1 for op in recognized if op.get("parts")),
        school_components=sum(len(op.get("components") or []) for op in recognized),
    )
    db.execute(text("""UPDATE workbook_analysis_runs
        SET manifest = manifest || CAST(:summary AS jsonb)
        WHERE site_id=:site AND analysis_id=:id"""),
        dict(site=site, id=analysis, summary=json.dumps(summary)))


def bind_clarified_school_operations(v, analysis, checksum, plan, *, locked=True):
    """Bind registry operations for rows resolved by clarifications.

    ТОР/ТОр rows stay unbound until the engineer selects a concrete ТО1/ТО2/ТО3
    or excludes them as repair; only the effective (clarified) plan is bound.
    """
    _bind_school_operations(v, analysis, checksum, plan, _locked=locked)


def _template_identity(task):
    identity=[normalize_maintenance_kind(task["kind"]),task["section"],task["title"],[p["title"] for p in task["parts"]]]
    return "EDU-"+sha256(json.dumps(identity,ensure_ascii=False).encode()).hexdigest()


def _create_draft_rules(v, analysis, checksum, plan, system_id, recognized, rows, bindings):
    """Persist safe draft regulation projects; never approve them automatically."""
    db, site = v.session, v.principal.site_id
    if not recognized or not bindings:
        return 0
    first_day = date.fromisoformat(plan["days"][0]["date"]) if plan.get("days") else None
    if first_day is None:
        month = plan.get("month")
        if month:
            first_day = date.fromisoformat(month + "-01")
        else:
            year = int(plan.get("candidate_year") or 2027)
            first_day = date(year, 1, 1)
    op_by_row = {(op.get("sheet") or plan.get("source"), op.get("row")): op
                 for op in recognized}
    code_by_row = {}
    for row, code in rows:
        code_by_row.setdefault(row, code)
    templates = {}
    for row, code in rows:
        binding = bindings.get(code)
        if not binding:
            continue
        op = op_by_row.get((plan.get("source"), row))
        if not op or not op.get("minutes"):
            continue
        minutes = op["minutes"]
        try:
            minutes = Decimal(str(minutes))
        except (InvalidOperation, ValueError):
            continue
        if minutes <= 0:
            continue
        info = parse_periodicity(op.get("frequency"))
        if info.get("basis") != "fixed" or info.get("unit") not in ("day", "month", "quarter", "year"):
            continue
        if not info.get("count"):
            continue
        templates.setdefault(str(binding[0]), dict(
            operation_template_id=binding[0], row=row, minutes=minutes,
            frequency=op.get("frequency") or "", period_unit=info["unit"],
            occurrences=int(info["count"]),
            crew=int(op.get("crew") or 1) if op.get("crew") else 1,
        ))
    if not templates:
        return 0
    existing = set(db.scalars(text("""SELECT operation_template_id FROM maintenance_rules
        WHERE site_id=:site AND operation_template_id=ANY(CAST(:ids AS uuid[]))"""),
        dict(site=site, ids=list(templates))))
    candidates = [item for key, item in templates.items() if item["operation_template_id"] not in existing]
    if not candidates:
        return 0
    reference = f"document-analysis:{analysis}"
    document_id = db.scalar(text("""SELECT regulation_document_id FROM regulation_documents
        WHERE site_id=:site AND external_reference=:ref LIMIT 1"""),
        dict(site=site, ref=reference))
    if not document_id:
        document_id = db.scalar(text("""INSERT INTO regulation_documents
            (site_id,title,source_kind,external_reference)
            VALUES (:site,:title,'customer',:ref) RETURNING regulation_document_id"""),
            dict(site=site, ref=reference,
                 title=f"Проект регламента из Excel: {plan.get('source') or 'документ'}"[:256]))
    edition_id = db.scalar(text("""SELECT regulation_edition_id FROM regulation_editions
        WHERE site_id=:site AND regulation_document_id=:doc AND edition_code='document-source'"""),
        dict(site=site, doc=document_id))
    if not edition_id:
        edition_id = db.scalar(text("""INSERT INTO regulation_editions
            (site_id,regulation_document_id,edition_code,effective_from,source_sha256,is_approved)
            VALUES (:site,:doc,'document-source',:effective,:sha,false) RETURNING regulation_edition_id"""),
            dict(site=site, doc=document_id, effective=first_day, sha=checksum))
    created = 0
    for item in candidates:
        rule_id = db.scalar(text("""INSERT INTO maintenance_rules
            (site_id,system_id,operation_template_id,regulation_edition_id,rule_version,
             period_unit,period_count,occurrences_per_period,scheduling_mode,source_text,
             source_ref,schedule_parameters,required_people,norm_hours,norm_hours_basis,
             active_from,publication_status)
            VALUES (:site,:system,:op,:edition,1,:period_unit,1,:occurrences,'fixed_interval',
                    :source_text,:source_ref,CAST(:params AS jsonb),:people,:norm_hours,
                    'unknown',:active_from,'draft')
            ON CONFLICT (site_id,operation_template_id,rule_version) DO NOTHING
            RETURNING maintenance_rule_id"""),
            dict(site=site, system=system_id, op=item["operation_template_id"], edition=edition_id,
                 period_unit=item["period_unit"], occurrences=item["occurrences"],
                 source_text=f"{item['frequency']}; исходное время {item['minutes']} мин."[:2000],
                 source_ref=f"{reference}:row:{item['row']}"[:512],
                 params=json.dumps(dict(document_duration_minutes=float(item["minutes"]),
                                        requires_confirmation=True, source_row=item["row"],
                                        analysis_id=str(analysis)), ensure_ascii=False),
                 people=max(1, min(100, item["crew"])),
                 norm_hours=(item["minutes"] / Decimal(60)).quantize(Decimal("0.001")),
                 active_from=first_day))
        if rule_id:
            created += 1
            _audit(v, "maintenance_rules", rule_id, "import_draft_rule",
                   dict(analysis_id=str(analysis), source_sha256=checksum,
                        operation_template_id=str(item["operation_template_id"]),
                        source_row=item["row"], publication_status="draft"))
    return created


def _parse_positive_decimal(raw) -> Decimal | None:
    if raw is None:
        return None
    cleaned = re.sub(r"\s+", "", str(raw)).replace(",", ".")
    match = re.search(r"(\d+(?:\.\d+)?)", cleaned)
    if not match:
        return None
    try:
        val = Decimal(match.group(1))
    except (InvalidOperation, ValueError):
        return None
    return val if val > 0 else None


def _plan_first_day(plan) -> date:
    if plan.get("days"):
        return date.fromisoformat(plan["days"][0]["date"])
    month = plan.get("month")
    if month:
        return date.fromisoformat(month + "-01")
    return date(int(plan.get("candidate_year") or 2027), 1, 1)


def _sync_schedule_rule_equipment(v, analysis, plan, system_id, recognized, rows, bindings):
    """Idempotently link draft maintenance_rules to equipment rows created from the same Excel schedule."""
    db, site = v.session, v.principal.site_id
    if not recognized or not bindings:
        return 0
    eq_rows = db.execute(text("""
        SELECT equipment_id, name, properties->>'source_row' AS source_row
        FROM equipment
        WHERE site_id=:site AND system_id=:system AND status<>'retired'
    """), dict(site=site, system=system_id)).mappings().all()
    eq_by_row = {
        int(r["source_row"]): r["equipment_id"]
        for r in eq_rows
        if r["source_row"] and str(r["source_row"]).isdigit()
    }
    eq_by_name = {
        re.sub(r"\s+", " ", (r["name"] or "").lower().replace("ё", "е")).strip(): r["equipment_id"]
        for r in eq_rows
        if r["name"]
    }
    if not eq_by_row and not eq_by_name:
        return 0
    op_ids = list({str(binding[0]) for binding in bindings.values()})
    rule_rows = db.execute(text("""
        SELECT maintenance_rule_id, operation_template_id, active_from
        FROM maintenance_rules
        WHERE site_id=:site AND system_id=:system
          AND operation_template_id=ANY(CAST(:ops AS uuid[]))
    """), dict(site=site, system=system_id, ops=op_ids)).mappings().all()
    rules_by_op = {}
    for r in rule_rows:
        rules_by_op.setdefault(str(r["operation_template_id"]), []).append(r)
    if not rules_by_op:
        return 0
    op_by_row = {(op.get("sheet") or plan.get("source"), op.get("row")): op for op in recognized}
    linked = 0
    for row, code in rows:
        binding = bindings.get(code)
        if not binding:
            continue
        op = op_by_row.get((plan.get("source"), row))
        if not op:
            continue
        target_eq_ids = set()
        for part in op.get("parts") or []:
            prow = part.get("row")
            if prow is not None and int(prow) in eq_by_row:
                target_eq_ids.add(eq_by_row[int(prow)])
        if row in eq_by_row:
            target_eq_ids.add(eq_by_row[row])
        if not target_eq_ids and op.get("section"):
            sec_key = re.sub(r"\s+", " ", str(op["section"]).lower().replace("ё", "е")).strip()
            if sec_key in eq_by_name:
                target_eq_ids.add(eq_by_name[sec_key])
        for rule in rules_by_op.get(str(binding[0]), ()):
            for eq_id in target_eq_ids:
                res = db.execute(text("""
                    INSERT INTO rule_equipment(site_id, system_id, maintenance_rule_id, equipment_id, valid_from)
                    VALUES (:site, :system, :rule, :eq, :valid_from)
                    ON CONFLICT (site_id, maintenance_rule_id, equipment_id, valid_from) DO NOTHING
                """), dict(site=site, system=system_id, rule=rule["maintenance_rule_id"],
                           eq=eq_id, valid_from=rule["active_from"]))
                if res.rowcount:
                    linked += 1
    return linked


def _sync_schedule_components(v, analysis, checksum, plan, system_id, recognized):
    """Idempotently persist Excel-extracted components and resource limits into equipment_components."""
    db, site = v.session, v.principal.site_id
    if not recognized:
        return 0
    eq_rows = db.execute(text("""
        SELECT equipment_id, name, properties->>'source_row' AS source_row
        FROM equipment
        WHERE site_id=:site AND system_id=:system AND status<>'retired'
    """), dict(site=site, system=system_id)).mappings().all()
    eq_by_row = {
        int(r["source_row"]): r["equipment_id"]
        for r in eq_rows
        if r["source_row"] and str(r["source_row"]).isdigit()
    }
    eq_by_name = {
        re.sub(r"\s+", " ", (r["name"] or "").lower().replace("ё", "е")).strip(): r["equipment_id"]
        for r in eq_rows
        if r["name"]
    }
    if not eq_by_row and not eq_by_name:
        return 0
    existing_rows = db.execute(text("""
        SELECT equipment_id, lower(trim(name)) AS norm_name
        FROM equipment_components
        WHERE site_id=:site AND removed_on IS NULL
    """), dict(site=site)).all()
    existing_pairs = {(r[0], r[1]) for r in existing_rows}
    installed_on = _plan_first_day(plan)
    created = 0
    for op in recognized:
        fallback_eq = None
        for part in op.get("parts") or []:
            prow = part.get("row")
            if prow is not None and int(prow) in eq_by_row:
                fallback_eq = eq_by_row[int(prow)]
                break
        if not fallback_eq and op.get("section"):
            sec_key = re.sub(r"\s+", " ", str(op["section"]).lower().replace("ё", "е")).strip()
            fallback_eq = eq_by_name.get(sec_key)
        for comp in op.get("components") or []:
            comp_row = comp.get("row")
            eq_id = eq_by_row.get(int(comp_row)) if comp_row is not None else None
            eq_id = eq_id or fallback_eq
            if not eq_id:
                continue
            items = list(comp.get("items") or [])
            if not items and comp.get("component"):
                items = [x.strip() for x in re.split(r"[,;\n]+", str(comp["component"])) if x.strip()]
            if not items:
                continue
            limit = _parse_positive_decimal(comp.get("resource"))
            basis = "Из графика Excel (требует подтверждения)" if limit is not None else None
            for idx, item_name in enumerate(items, 1):
                clean_name = item_name.strip()[:256]
                if not clean_name:
                    continue
                key = (eq_id, clean_name.lower())
                if key in existing_pairs:
                    continue
                existing_pairs.add(key)
                comp_id = uuid4()
                pos_code = f"EXCEL-R{comp_row or op.get('row', 0)}-{idx}"[:128]
                db.execute(text("""
                    INSERT INTO equipment_components(
                        component_id, site_id, equipment_id, position_code, name,
                        installed_on, usage_unit, initial_usage, resource_limit, resource_basis, created_by
                    ) VALUES (
                        :cid, :site, :eq, :pos, :name,
                        :installed, 'hour', 0, :limit, :basis, :actor
                    )
                """), dict(
                    cid=comp_id, site=site, eq=eq_id, pos=pos_code, name=clean_name,
                    installed=installed_on, limit=limit, basis=basis, actor=v.principal.user_id,
                ))
                _audit(v, "equipment_components", comp_id, "import_schedule_component",
                       dict(analysis_id=str(analysis), source_sha256=checksum,
                            equipment_id=str(eq_id), source_row=comp_row))
                created += 1
    return created


def sync_draft_rules(v, analysis, checksum, plan):
    """Create missing draft rules after a clarification supplies duration/frequency."""
    if not plan or not plan.get("system_id"):
        return 0
    sheet = plan.get("source")
    operations = [op for op in (plan.get("tasks") or []) + (plan.get("excluded") or [])
                  if (op.get("sheet") or sheet) == sheet and op.get("operation_id")]
    rows = []
    bindings = {}
    for op in operations:
        code = f"clarification-row-{op['row']}"
        bindings[code] = (op["operation_id"], 1)
        rows.append((op["row"], code))
    created_rules = _create_draft_rules(v, analysis, checksum, plan, plan["system_id"],
                                        operations, rows, bindings)
    _sync_schedule_rule_equipment(v, analysis, plan, plan["system_id"], operations, rows, bindings)
    _sync_schedule_components(v, analysis, checksum, plan, plan["system_id"], operations)
    return created_rules


def register_school_source(v, analysis, content, checksum, *, _locked=False):
    """Part of the upload transaction (and idempotent backfill) for Excel shift schedules on any active site."""
    db, site = v.session, v.principal.site_id
    params = dict(site=site, id=analysis)
    info = _site_info(db, site)
    if not info:
        return
    plan = load(db, params, checksum)
    if plan and plan.get("days") and not plan.get("fields") and not db.scalar(text(
            "SELECT 1 FROM training_plan_versions WHERE site_id=:site AND analysis_id=:id LIMIT 1"),params):
        upgraded=source_calendar(bytes(content),checksum,site=site,training_site=True,timezone=info["timezone"])
        def indexed(p):
            return {(op.get("sheet") or p["source"],op["row"]):op for op in p["tasks"]+p["excluded"]}
        old=indexed(plan)
        new=indexed(upgraded) if upgraded else {}
        if old.keys()==new.keys() and all(old[k]["title"]==op["title"] for k,op in new.items()):
            changes=[]
            for key,op in new.items():
                if op.get("parts") and op.get("section") and not old[key].get("section"):
                    op["template_identity"]=_template_identity(op)
                changes.append(dict(params,sheet=key[0],row=key[1],data=json.dumps(op,default=str)))
            db.execute(text("""UPDATE site_source_operations SET operation=CAST(:data AS jsonb)
                WHERE site_id=:site AND analysis_id=:id AND sheet=:sheet AND source_row=:row"""),changes)
            basis={k:v for k,v in upgraded.items() if k not in ("tasks","excluded")}
            db.execute(text("""UPDATE site_source_calendars SET basis=CAST(:basis AS jsonb)
                WHERE site_id=:site AND analysis_id=:id"""),dict(params,basis=json.dumps(basis,default=str)))
            plan=upgraded
    if plan is not None and (not plan.get("source") or (plan.get("scenario") and not plan.get("training"))):
        has_versions = db.scalar(
            text("SELECT true FROM training_plan_versions WHERE site_id=:site AND analysis_id=:id LIMIT 1"),
            params,
        )
        if not has_versions:
            try:
                upgraded = source_calendar(bytes(content), checksum, site=site, training_site=True, timezone=info["timezone"])
            except (ValueError, KeyError, OverflowError):
                upgraded = None
            if upgraded and upgraded.get("source"):
                db.execute(text("DELETE FROM site_source_calendars WHERE site_id=:site AND analysis_id=:id"), params)
                store(db, site, analysis, upgraded)
                plan = upgraded
    if plan is None:
        try:
            plan = source_calendar(bytes(content), checksum, site=site, training_site=True, timezone=info["timezone"])
        except (ValueError, KeyError, OverflowError):
            return  # Keep the document; the preview exposes invalid calendar parameters.
        if not plan:
            return
        store(db, site, analysis, plan)
    _bind_school_operations(v, analysis, checksum, plan, _locked=_locked)
    if any(is_tor_kind(op.get("kind") or "") for op in plan.get("tasks", []) + plan.get("excluded", [])):
        from .document_clarifications import resolve_effective_plan
        effective = resolve_effective_plan(
            v, analysis, plan, bytes(content), checksum,
            training_site=bool(info["is_training"]), timezone=info["timezone"],
        )
        if effective is not plan:
            _bind_school_operations(v, analysis, checksum, effective, _locked=_locked)


def backfill_school_registry(v, analysis_id, *, _locked=False):
    """Ensure source calendars and operations get registry links before plan mutation or on repeat registration."""
    db, site = v.session, v.principal.site_id
    params = dict(site=site, id=analysis_id)
    info = _site_info(db, site)
    if not info:
        return
    row = db.execute(text("""SELECT r.source_sha256, r.manifest, w.content
        FROM workbook_analysis_runs r
        JOIN source_workbook_versions w USING(site_id,book_id,version)
        WHERE r.site_id=:site AND r.analysis_id=:id"""), params).mappings().first()
    if not row or row["manifest"].get("undone"):
        return
    register_school_source(v, analysis_id, bytes(row["content"]), row["source_sha256"], _locked=_locked)


def reconfigure_scenario(v, analysis_id, scenario: dict):
    """Update unconfirmed scenario assumptions (year, shift hours, TO share) while preserving registry bindings."""
    db, site = v.session, v.principal.site_id
    params = dict(site=site, id=analysis_id)
    info = _site_info(db, site)
    is_training = bool(info and info["is_training"])
    tz = (info["timezone"] if info else None) or v.principal.timezone
    row = db.execute(text("""SELECT r.source_sha256, w.content
        FROM workbook_analysis_runs r
        JOIN source_workbook_versions w USING(site_id,book_id,version)
        WHERE r.site_id=:site AND r.analysis_id=:id"""), params).mappings().first()
    if not row:
        raise HTTPException(404, "Источник не найден.")
    try:
        plan = source_calendar(
            bytes(row["content"]),
            row["source_sha256"],
            site=site, training_site=True,
            timezone=tz,
            scenario=scenario,
        )
    except (ValueError, KeyError, OverflowError) as exc:
        raise HTTPException(422, str(exc) or "Проверьте сценарные параметры месяца и смены.") from None
    if not plan or not plan.get("scenario", {}).get("unconfirmed"):
        raise HTTPException(409, "Параметры смены жёстко заданы листом книги и не переопределяются сценарием.")
    saved_links = {
        (r.sheet, r.source_row): (r.system_id, r.system_revision, r.operation_template_id, r.operation_revision)
        for r in db.execute(text("""SELECT sheet, source_row, system_id, system_revision,
            operation_template_id, operation_revision FROM site_source_operations
            WHERE site_id=:site AND analysis_id=:id AND operation_template_id IS NOT NULL"""), params)
    }
    db.execute(text("DELETE FROM site_source_calendars WHERE site_id=:site AND analysis_id=:id"), params)
    store(db, site, analysis_id, plan)
    for (sheet, s_row), (sys_id, sys_rev, op_id, op_rev) in saved_links.items():
        db.execute(text("""UPDATE site_source_operations
            SET system_id=:sys_id, system_revision=:sys_rev,
                operation_template_id=:op_id, operation_revision=:op_rev
            WHERE site_id=:site AND analysis_id=:id AND sheet=:sheet AND source_row=:row"""),
            dict(params, sheet=sheet, row=s_row, sys_id=sys_id, sys_rev=sys_rev, op_id=op_id, op_rev=op_rev))
    _bind_school_operations(v, analysis_id, row["source_sha256"], plan, _locked=True)
    return plan


def bind_registry(db,params,plan,*,lock=False):
    """Use registered identities for every action, not just dispatch."""
    if not plan.get("source"):
        return
    if not lock and not db.scalar(
        text("SELECT 1 FROM site_source_calendars WHERE site_id=:site AND analysis_id=:id"),
        dict(site=params["site"], id=params["id"]),
    ):
        return
    query="""SELECT f.source_row,f.operation_template_id,f.system_id,o.title,s.name
        FROM site_source_operations f JOIN operation_templates o USING(site_id,system_id,operation_template_id)
        JOIN engineering_systems s USING(site_id,system_id)
        WHERE f.site_id=:site AND f.analysis_id=:id AND f.sheet=:sheet
        AND s.is_active AND o.is_active AND s.revision=f.system_revision
        AND o.metadata_revision=f.operation_revision AND o.title=f.operation->>'title'
        AND lower(s.name)=lower(:name) ORDER BY f.source_row"""
    found={r.source_row:r for r in db.execute(text(query+(" FOR SHARE OF f,o,s" if lock else "")),
        dict(params,sheet=plan["source"],name=plan.get("system")))}
    bindings={}
    if not lock and found and plan.get("days"):
        for op_id,binding in db.execute(text("""SELECT r.operation_template_id,b.binding_id
            FROM maintenance_rules r JOIN rule_equipment b USING(site_id,maintenance_rule_id)
            WHERE r.site_id=:site AND r.operation_template_id=ANY(CAST(:ids AS uuid[]))
            AND r.publication_status='published' AND r.active_from<=:last AND (r.active_until IS NULL OR r.active_until>=:first)
            AND b.valid_from<=:last AND (b.valid_to IS NULL OR b.valid_to>=:first)
            AND r.schedule_parameters->>'catalog_publication_id' IS NULL ORDER BY b.binding_id"""),
            dict(site=params["site"],ids=[r.operation_template_id for r in found.values()],
                 first=date.fromisoformat(plan["days"][0]["date"]),last=date.fromisoformat(plan["days"][-1]["date"]))):
            bindings.setdefault(op_id,[]).append(str(binding))
    missing=[]
    for task in plan["tasks"]+plan["excluded"]:
        if task.get("sheet",plan["source"])!=plan["source"]:
            continue
        record=found.get(task["row"])
        if not record and task.get("split_from"):
            record=found.get(task["split_from"])
        if not record:
            if "reason" not in task:
                missing.append(str(task["row"]))
            continue
        plan["system"]=record.name
        plan["system_id"]=str(record.system_id)
        task.update(operation_id=str(record.operation_template_id))
        if not task.get("split_from"):
            task["title"]=record.title
        if "reason" in task:
            task["binding_ids"]=bindings.get(record.operation_template_id,[])
    if missing:
        plan["registry_issue"]="Проверьте систему, вид ТО или изменения в реестре. Строки: "+", ".join(missing)
        if lock:
            raise HTTPException(409,plan["registry_issue"])
    plan["registered_count"]=len(found)


def store(db,site,analysis,plan):
    if not plan:
        return
    basis={k:v for k,v in plan.items() if k not in ("tasks","excluded")}
    params=dict(site=site,id=analysis,basis=json.dumps(basis,default=str))
    if not db.scalar(text("""INSERT INTO site_source_calendars(site_id,analysis_id,basis)
        VALUES (:site,:id,CAST(:basis AS jsonb)) ON CONFLICT DO NOTHING RETURNING true"""),params):
        return
    rows=[dict(site=site,id=analysis,sheet=op.get("sheet") or plan.get("source") or "Sheet1",row=op["row"],
               data=json.dumps(op,default=str)) for op in plan["tasks"]+plan["excluded"]]
    if rows:
        db.execute(text("""INSERT INTO site_source_operations(site_id,analysis_id,sheet,source_row,operation)
            VALUES (:site,:id,:sheet,:row,CAST(:data AS jsonb))"""),rows)


def load(db,params,checksum):
    plan=db.scalar(text("""SELECT basis FROM site_source_calendars
        WHERE site_id=:site AND analysis_id=:id"""),params)
    if not plan or plan["sha256"]!=checksum:
        return None
    plan.update(tasks=[],excluded=[])
    for op in db.execute(text("""SELECT operation FROM site_source_operations
            WHERE site_id=:site AND analysis_id=:id ORDER BY sheet,source_row"""),params).scalars():
        plan["excluded" if "reason" in op else "tasks"].append(op)
    for item in [plan,*plan["tasks"],*plan["excluded"],*plan["days"],
                 *(job for day in plan["days"] for job in day["jobs"])]:
        for key in ("minutes","reserve"):
            if item.get(key) is not None:
                item[key]=Decimal(item[key])
    return plan

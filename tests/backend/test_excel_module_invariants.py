"""Unit tests for Excel-module invariants (Этап 3).

Covers:
1. Original .xlsx bytes and SHA-256 remain immutable across parsing and overlays.
2. Empty duration is NEVER converted to 0; row stays excluded until confirmed by engineer.
3. Contiguous window marks (e.g. TO2 across days 1-10) become ONE job with window [1, 10], not 10 jobs.
4. Nonstandard and ТОР/ТОр maintenance codes emit an explicit clarification card, never auto-classified.
5. Day/night rounds & complexes with child points sum without double-counting parent and request scope confirmation.
6. Synthetic fixtures mirroring EXCEL_SOURCE_REGISTER (Ж, Э, С, Г, М) + real customer workbooks in data/customer/.
"""
from __future__ import annotations

from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pytest
from app.document_analysis.clarifications import apply_overlay
from app.document_analysis.extract import extract
from app.document_analysis.source_calendar import from_document
from openpyxl import Workbook


def _build_monthly_workbook(rows: list[dict], *, sheet_name: str = "Эл Гор", days: int = 31) -> bytes:
    """Build a minimal deterministic monthly Excel schedule matching the customer layout."""
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name

    ws["A1"] = "Система электроснабжения"
    ws.cell(row=2, column=6, value="Март")
    headers = ["№", "Наименование операции", "Вид ТО", "Периодичность", "Время на опер. Ч"]
    for i, label in enumerate(headers, 1):
        ws.cell(row=3, column=i, value=label)
    for d in range(1, days + 1):
        ws.cell(row=3, column=5 + d, value=d)

    r = 4
    for spec in rows:
        ws.cell(row=r, column=1, value=spec.get("num", ""))
        ws.cell(row=r, column=2, value=spec.get("title", ""))
        ws.cell(row=r, column=3, value=spec.get("kind", ""))
        ws.cell(row=r, column=4, value=spec.get("frequency", ""))
        if spec.get("hours") is not None:
            ws.cell(row=r, column=5, value=spec["hours"])
        for day_num, mark in (spec.get("marks") or {}).items():
            ws.cell(row=r, column=5 + int(day_num), value=mark)
        r += 1

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _parse_bytes(content: bytes, *, overrides=None) -> dict:
    digest = sha256(content).hexdigest()
    doc = extract(content, expected_sha256=digest)
    plan = from_document(doc, overrides=overrides)
    assert plan is not None
    return plan


def test_invariant_original_immutable_and_sha256_preserved():
    raw = _build_monthly_workbook([
        {"num": 1, "title": "Осмотр щитовой", "kind": "ТО1", "frequency": "1/мес", "hours": None, "marks": {10: "ТО1"}},
    ])
    before_bytes = bytes(raw)
    before_sha = sha256(raw).hexdigest()

    doc = extract(raw, expected_sha256=before_sha)
    plan = from_document(doc)
    assert plan["sha256"] == before_sha

    effective = apply_overlay(
        plan,
        decisions=[{
            "clarification_id": f"issue:duration:{plan['source']}",
            "kind": "duration",
            "status": "confirmed",
            "option": "Указать длительность",
            "payload": {"value": "30", "unit": "minutes", "rows": [4]},
        }],
        rebuild=lambda ov: from_document(doc, overrides=ov),
    )

    assert raw == before_bytes
    assert sha256(raw).hexdigest() == before_sha
    assert effective["sha256"] == before_sha


def test_invariant_empty_duration_never_zero_and_requires_manual_input():
    raw = _build_monthly_workbook([
        {"num": 1, "title": "Проверка заземления", "kind": "ТО1", "frequency": "1/мес", "hours": None, "marks": {12: "ТО1"}},
    ])
    doc = extract(raw, expected_sha256=sha256(raw).hexdigest())
    plan = from_document(doc)

    # Must NEVER be put into tasks with 0 minutes
    assert plan["tasks"] == []
    assert len(plan["excluded"]) == 1
    assert plan["excluded"][0]["minutes"] is None
    assert plan["excluded"][0]["reason"] == "Нет однозначной длительности"

    dur_clar = next((c for c in plan["clarifications"] if c.get("kind") == "duration"), None)
    assert dur_clar is not None
    assert dur_clar["blocking"] is True
    assert dur_clar["affected_rows"] == [4]

    # Applying engineer's manual duration moves it into tasks and creates descriptive resolved card
    effective = apply_overlay(
        plan,
        decisions=[{
            "clarification_id": dur_clar["id"],
            "kind": "duration",
            "status": "confirmed",
            "option": "Указать длительность",
            "payload": {"value": "45", "unit": "minutes", "minutes": "45", "rows": [4]},
        }],
        rebuild=lambda ov: from_document(doc, overrides=ov),
    )

    assert len(effective["tasks"]) == 1
    assert float(effective["tasks"][0]["minutes"]) == 45.0
    resolved = next(c for c in effective["clarifications"] if c["id"] == dur_clar["id"])
    assert resolved["status"] == "confirmed"
    assert resolved["title"] != "Решение сохранено"
    assert "4" in resolved["title"]
    assert "45" in resolved["detail"]


def test_invariant_contiguous_window_is_single_job_not_ten_jobs():
    marks_1_to_10 = {d: "ТО2" for d in range(1, 11)}
    raw = _build_monthly_workbook([
        {"num": 1, "title": "Ревизия контакторов", "kind": "ТО2", "frequency": "1/кв", "hours": 1.5, "marks": marks_1_to_10},
    ])
    plan = _parse_bytes(raw)

    assert len(plan["tasks"]) == 1
    all_jobs = [job for day in plan["days"] for job in day["jobs"] if job["row"] == 4]
    # Contiguous TO2 across days 1..10 MUST be ONE job with window [1, 10], NOT 10 separate jobs
    assert len(all_jobs) == 1
    assert all_jobs[0]["window"] == [1, 10]
    assert float(all_jobs[0]["minutes"]) == 90.0


def test_invariant_nonstandard_codes_require_confirmation_not_autoclassified():
    raw = _build_monthly_workbook([
        {"num": 1, "title": "Подтяжка клемм", "kind": "ТО9", "frequency": "1/мес", "hours": 0.5, "marks": {7: "ТО9"}},
        {"num": 2, "title": "Тепловизионный контроль", "kind": "ТО2*", "frequency": "1/кв", "hours": 1.0, "marks": {14: "ТО2*"}},
    ])
    doc = extract(raw, expected_sha256=sha256(raw).hexdigest())
    plan = from_document(doc)

    kind_clars = [c for c in plan["clarifications"] if c.get("kind") == "maintenance_kind"]
    assert len(kind_clars) == 2
    titles = {c["title"] for c in kind_clars}
    assert "Нестандартный код «ТО9»" in titles
    assert "Нестандартный код «ТО2*»" in titles

    to9_clar = next(c for c in kind_clars if "ТО9" in c["title"])
    to2star_clar = next(c for c in kind_clars if "ТО2*" in c["title"])

    # Engineer confirms ТО9 -> Плановое ТО1, and marks ТО2* -> Оставить вне графика (ремонт)
    effective = apply_overlay(
        plan,
        decisions=[
            {
                "clarification_id": to9_clar["id"],
                "kind": "maintenance_kind",
                "status": "confirmed",
                "option": "Плановое ТО1",
                "payload": {"rows": to9_clar["affected_rows"]},
            },
            {
                "clarification_id": to2star_clar["id"],
                "kind": "maintenance_kind",
                "status": "confirmed",
                "option": "Оставить вне графика (ремонт)",
                "payload": {"rows": to2star_clar["affected_rows"]},
            },
        ],
        rebuild=lambda ov: from_document(doc, overrides=ov),
    )

    assert len(effective["tasks"]) == 1
    assert effective["tasks"][0]["kind"] == "ТО1"
    assert len(effective["excluded"]) == 1
    assert "ремонт" in effective["excluded"][0]["reason"].lower()


def test_invariant_day_night_rounds_sum_and_confirm_scope():
    day_marks = {1: "день\nночь", 2: "день\nночь"}
    raw = _build_monthly_workbook([
        {"num": "1", "title": "Обход электрощитовых", "kind": "ТО1", "frequency": "2/сутки", "hours": 1.5,
         "marks": day_marks},
        {"num": "1.1", "title": "Щитовая ВРУ-1", "kind": "ТО1", "frequency": "2/сутки", "hours": 0.5, "marks": day_marks},
        {"num": "1.2", "title": "Щитовая ВРУ-2", "kind": "ТО1", "frequency": "2/сутки", "hours": 1.0, "marks": day_marks},
    ])
    plan = _parse_bytes(raw)

    # Parent sum (1.5h = 90 min) matches child sum (0.5 + 1.0 = 1.5h) -> counted ONCE, not doubled!
    assert len(plan["tasks"]) == 1
    assert float(plan["tasks"][0]["minutes"]) == 90.0
    assert plan["tasks"][0]["aggregated_norm"] is True

    # Must emit group_scope clarification asking engineer to confirm sequential pass
    group_clar = next((c for c in plan["clarifications"] if c["id"] == "group_scope"), None)
    assert group_clar is not None
    assert 4 in group_clar["affected_rows"]


def test_synthetic_customer_register_anomalies_zh_e_s_g_m():
    """Combines anomalies from customer workbooks Ж, Э, С, Г, М in one schedule."""
    raw = _build_monthly_workbook([
        # Missing duration (like Эл Гор rows 117/118/128)
        {"num": 1, "title": "Проверка корпусов", "kind": "ТО1", "frequency": "1/мес", "hours": None, "marks": {10: "ТО1"}},
        # Contiguous window (ТО2 1-10)
        {"num": 2, "title": "Протяжка шин", "kind": "ТО2", "frequency": "1/кв", "hours": 2.0,
         "marks": {d: "ТО2" for d in range(1, 11)}},
        # Nonstandard code (ТО2*)
        {"num": 3, "title": "Осмотр контактов", "kind": "ТО2*", "frequency": "1/мес", "hours": 0.5, "marks": {15: "ТО2*"}},
        # Unmarked row for current month
        {"num": 4, "title": "Испытания изоляции", "kind": "ТО3", "frequency": "1/год", "hours": 3.0, "marks": {}},
    ])
    plan = _parse_bytes(raw)

    # 880 min TO fund (22h * 2/3) + 440 min reserve
    assert plan["capacity"] == 880
    assert plan["reserve"] == 440

    # No task may ever have 0 or missing duration
    for task in plan["tasks"]:
        assert task["minutes"] is not None and float(task["minutes"]) > 0

    clar_kinds = {c.get("kind") or c["id"] for c in plan["clarifications"]}
    assert "duration" in clar_kinds
    assert "maintenance_kind" in clar_kinds
    assert "unmarked" in clar_kinds


@pytest.mark.parametrize("rel_path", [
    "data/customer/techical_service_schedule.xlsx",
    "data/customer/intelligent_planning_2027.xlsx",
])
def test_real_customer_workbooks_parse_safely(rel_path: str):
    path = Path(__file__).resolve().parents[2] / rel_path
    if not path.exists():
        pytest.skip(f"Fixture {rel_path} not present in repo")
    content = path.read_bytes()
    digest = sha256(content).hexdigest()
    doc = extract(content, expected_sha256=digest)
    plan = from_document(doc)
    assert plan is not None
    assert plan["sha256"] == digest
    # Invariant: no task in active schedule has 0 or None minutes
    for task in plan.get("tasks") or []:
        assert task.get("minutes") is not None and float(task["minutes"]) > 0


def test_export_xlsx_roundtrip_preserves_semantics():
    """Этап 6: export.xlsx re-parsed must yield the exact same work model (codes, durations, windows)."""
    from app.integration.training_plans import build_export_workbook

    marks_window = {d: "ТО2" for d in range(5, 16)}
    raw = _build_monthly_workbook([
        {"num": 1, "title": "Осмотр ВРУ", "kind": "ТО1", "frequency": "1/мес", "hours": 0.5, "marks": {10: "ТО1"}},
        {"num": 2, "title": "Ревизия контакторов", "kind": "ТО2", "frequency": "1/кв", "hours": 1.5, "marks": marks_window},
    ])
    source = _parse_bytes(raw)
    plan_jobs = []
    for day_idx, d in enumerate(source["days"], 1):
        for j in d["jobs"]:
            task = next(t for t in source["tasks"] if t["row"] == j["row"])
            plan_jobs.append({
                "day": day_idx, "worker": 1, "start": f"{d['date']} 08:00", "end": f"{d['date']} 09:00",
                "kind": task["kind"], "title": task["title"], "period": j["period"],
                "minutes": float(j["minutes"]), "duration": float(j["minutes"]),
                "row": j["row"], "window": j["window"], "locked": False,
            })
    plan_snapshot = {
        "state": "draft", "month": source["month"], "jobs": plan_jobs,
        "worker_loads": [[float(d["minutes"])] for d in source["days"]],
        "unplaced": [],
    }

    exported_bytes = build_export_workbook(source, plan_snapshot, revision=1)
    reparsed = _parse_bytes(exported_bytes)

    orig_model = [
        (t["title"], t["kind"], float(t["minutes"]))
        for t in source["tasks"]
    ]
    reparsed_model = [
        (t["title"], t["kind"], float(t["minutes"]))
        for t in reparsed["tasks"]
    ]
    assert reparsed_model == orig_model

    # Verify window [5, 15] survived export -> re-parse as a SINGLE job
    reparsed_to2_jobs = [
        j for d in reparsed["days"] for j in d["jobs"]
        if any(t["row"] == j["row"] and t["kind"] == "ТО2" for t in reparsed["tasks"])
    ]
    assert len(reparsed_to2_jobs) == 1
    assert reparsed_to2_jobs[0]["window"] == [5, 15]


def test_rbac_chief_engineer_and_director_readonly_invariants(monkeypatch):
    """Verify chief_engineer has full Excel/plan/review rights in both profiles and director is read-only."""
    from app.security.permissions import permits

    for profile in ("legacy", "mvp"):
        monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE", profile)
        for gate in ("edit_source_workbook", "edit_plan", "review_report", "edit_equipment", "site_access"):
            assert permits("chief_engineer", gate) is True, f"chief_engineer missing {gate} in {profile}"
        for mutation_gate in ("edit_source_workbook", "edit_plan", "review_report", "edit_equipment", "site_access", "approve_service"):
            assert permits("director", mutation_gate) is False, f"director must NOT have {mutation_gate} in {profile}"
        assert permits("executor", "edit_source_workbook") is False
        assert permits("executor", "review_report") is False


def test_planner_respects_worker_unavailability_slots():
    """Verify CP-SAT and validate() respect per-day unavailable_workers from availability_slots."""
    from app.scheduling.training_plan import optimize, optimize_partial, validate
    from fastapi import HTTPException

    raw = _build_monthly_workbook([
        {"num": 1, "title": "Ревизия щита", "kind": "ТО1", "frequency": "1/мес", "hours": 1.0, "marks": {10: "ТО1"}},
    ])
    cal = _parse_bytes(raw)
    cal["workers"] = [{"slot": 1, "name": "Сотрудник 1"}, {"slot": 2, "name": "Сотрудник 2"}]

    # Worker 1 absent on day 10 -> solver must place on worker 2
    cal_one_absent = dict(
        cal,
        days=[
            (dict(d, unavailable_workers=[1]) if idx == 9 else d)
            for idx, d in enumerate(cal["days"])
        ],
    )
    jobs, _loads = optimize(cal_one_absent)
    assert len(jobs) == 1
    assert jobs[0]["day"] == 10
    assert jobs[0]["worker"] == 2

    # Manual override onto absent worker 1 must fail with 409
    bad_job = dict(jobs[0], worker=1)
    with pytest.raises(HTTPException) as exc:
        validate(cal_one_absent, [bad_job])
    assert exc.value.status_code == 409

    # Both workers absent on day 10 -> optimize_partial reports no_available_workers
    cal_all_absent = dict(
        cal,
        days=[
            (dict(d, unavailable_workers=[1, 2]) if idx == 9 else d)
            for idx, d in enumerate(cal["days"])
        ],
    )
    placed, _loads2, unplaced = optimize_partial(cal_all_absent)
    assert placed == []
    assert len(unplaced) == 1
    assert unplaced[0]["reason_code"] == "no_available_workers"


def test_workbook_cells_numeric_without_type_attribute():
    """Regression: editing a numeric OOXML cell without a `t` attribute must not raise NotFoundErr."""
    from xml.dom.minidom import parseString

    from app.workbook_cells import NS, _set_cell

    doc = parseString(f'<c xmlns="{NS}" r="E79"><v>1</v></c>')
    _set_cell(doc, doc.documentElement, "0.64", True)
    xml_out = doc.documentElement.toxml()
    assert "<v>0.64</v>" in xml_out
    assert "<v>1</v>" not in xml_out


def test_parse_positive_decimal_and_component_extraction():
    """Verify component resource parser never invents numbers and handles comma/units safely."""
    from decimal import Decimal

    from app.integration.source_operations import _parse_positive_decimal

    assert _parse_positive_decimal("4000 ч") == Decimal(4000)
    assert _parse_positive_decimal("12,5") == Decimal("12.5")
    assert _parse_positive_decimal("") is None
    assert _parse_positive_decimal("0") is None
    assert _parse_positive_decimal("не указано") is None
    assert _parse_positive_decimal(None) is None


def test_repro29_clarification_rules_survive_unrelated_edit_and_reopen_changed_rows():
    """Regression #29: editing an unrelated cell keeps all 5 confirmed clarifications resolved;
    changing a row title, adding an explicit value, or adding a new unmarked row reopens only what changed."""
    from app.document_analysis.clarifications import apply_overlay
    from app.document_analysis.source_calendar import source_calendar
    from app.integration.document_clarifications import _rule_match

    def make_repro_bytes(*, header="Система электроснабжения", row4_title="Осмотр щита",
                         row9_kind="ТО2*", drop_row8_marks=False):
        rows = [
            {"num": "1.1", "title": row4_title, "kind": "ТО1", "frequency": "1/мес", "hours": None, "marks": {3: "ТО1"}},
            {"num": "1.2", "title": "Чистка фильтра", "kind": "ТО2", "frequency": "1/мес", "hours": None,
             "marks": {d: "ТО2" for d in range(1, 11)}},
            {"num": "1.3", "title": "Проверка связи", "kind": "ТО1", "frequency": None, "hours": 0.5,
             "marks": {5: "ТО1", 12: "ТО1", 19: "ТО1", 26: "ТО1"}},
            {"num": "1.4", "title": "Годовая проверка", "kind": "ТО3", "frequency": "1/год", "hours": None, "marks": {}},
            {"num": "1.5", "title": "Работа по событию", "kind": "ТО2", "frequency": "по необходимости", "hours": 1,
             "marks": {} if drop_row8_marks else {d: "ТО1" for d in range(5, 11)}},
            {"num": "1.6", "title": "Ревизия клемм", "kind": row9_kind, "frequency": "1/мес", "hours": 1,
             "marks": {15: row9_kind}},
        ]
        wb = Workbook()
        ws = wb.active
        ws.title = "ГрафикТО_Репро29"
        ws["A1"] = header
        for i, h in enumerate(["№", "Наименование операции", "Вид ТО", "Периодичность", "Время на опер. Ч"], 1):
            ws.cell(3, i, h)
        ws.cell(2, 6, "Январь 2027")
        for d in range(1, 32):
            ws.cell(3, 5 + d, d)
        for idx, r in enumerate(rows, start=4):
            ws.cell(idx, 1, r["num"])
            ws.cell(idx, 2, r["title"])
            ws.cell(idx, 3, r["kind"])
            ws.cell(idx, 4, r["frequency"])
            ws.cell(idx, 5, r["hours"])
            for day, mark in r["marks"].items():
                ws.cell(idx, 5 + day, mark)
        buf = BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def build_rules_from_v1(plan_v1):
        clars = {c["kind"]: c for c in plan_v1["clarifications"]}
        assert set(clars) >= {"duration", "frequency", "unmarked", "calendar", "maintenance_kind"}
        specs = [
            ("duration", [4, 5], {"option": "Указать длительность", "minutes": "30", "unit": "minutes"}),
            ("frequency", [6], {"option": None, "frequency": "1/нед"}),
            ("unmarked", [7], {"option": clars["unmarked"]["options"][0]}),
            ("calendar", [8], {"option": "Одно окно в диапазоне"}),
            ("maintenance_kind", [9], {"option": "Плановое ТО1"}),
        ]
        rules = []
        for idx, (kind, rows, answer) in enumerate(specs, 1):
            match = _rule_match(plan_v1, clars[kind], rows, answer)
            rules.append({
                "rule_id": f"rule-{idx}", "profile_signature": plan_v1["profile_signature"],
                "kind": kind, "match": match, "answer": answer, "active": True,
            })
        return rules

    v1_bytes = make_repro_bytes()
    v1_sha = sha256(v1_bytes).hexdigest()
    plan_v1 = source_calendar(v1_bytes, v1_sha)
    rules = build_rules_from_v1(plan_v1)

    # v2: unrelated header edit in A1 -> 0 open clarifications, all 5 inherited.
    v2_bytes = make_repro_bytes(header="Система электроснабжения (ред. 2)")
    v2_sha = sha256(v2_bytes).hexdigest()
    raw_v2 = source_calendar(v2_bytes, v2_sha)
    assert raw_v2["profile_signature"] == plan_v1["profile_signature"]
    eff_v2 = apply_overlay(
        raw_v2, rules=rules,
        rebuild=lambda ov: source_calendar(v2_bytes, v2_sha, overrides=ov),
    )
    open_v2 = [c for c in eff_v2["clarifications"] if c.get("status") in (None, "open", "partially_resolved")]
    assert open_v2 == []
    assert all(c["status"] == "inherited" for c in eff_v2["clarifications"])
    assert len(eff_v2["clarifications"]) == 5
    tasks_v2 = {t["row"]: t for t in eff_v2["tasks"]}
    assert float(tasks_v2[4]["minutes"]) == 30.0 and float(tasks_v2[5]["minutes"]) == 30.0
    assert tasks_v2[6]["frequency"] == "1/нед"
    assert tasks_v2[8]["windows"] == [[5, 10]]
    assert tasks_v2[9]["kind"] == "ТО1"

    # v3: row 4 title changed (no duration), row 9 fixed to explicit ТО2, row 8 lost marks (new unmarked).
    v3_bytes = make_repro_bytes(row4_title="Новая операция без нормы", row9_kind="ТО2", drop_row8_marks=True)
    v3_sha = sha256(v3_bytes).hexdigest()
    raw_v3 = source_calendar(v3_bytes, v3_sha)
    eff_v3 = apply_overlay(
        raw_v3, rules=rules,
        rebuild=lambda ov: source_calendar(v3_bytes, v3_sha, overrides=ov),
    )
    open_v3 = {c["kind"]: c for c in eff_v3["clarifications"] if c.get("status") in (None, "open", "partially_resolved")}
    assert "duration" in open_v3 and open_v3["duration"]["affected_rows"] == [4]
    assert "unmarked" in open_v3 and 8 in open_v3["unmarked"]["affected_rows"]
    assert "maintenance_kind" not in open_v3
    tasks_v3 = {t["row"]: t for t in eff_v3["tasks"]}
    assert float(tasks_v3[5]["minutes"]) == 30.0
    assert tasks_v3[9]["kind"] == "ТО2"


def test_rules_query_does_not_invalidate_rules_on_newer_workbook_version():
    """Regression #29: _rules() must not drop site_clarification_rules when a newer workbook version is saved."""
    import inspect

    from app.integration.document_clarifications import _rules

    source = inspect.getsource(_rules)
    assert "source_workbook_versions" not in source
    assert "a.state IN ('partial','completed')" in source
    assert "NOT (a.manifest ? 'undone')" in source


def test_issue48_tor_requires_explicit_to_code_then_schedules():
    """Issue #48: ТОР/ТОр must ask for the exact ТО subtype (or repair exclusion).

    The parser must not silently map ТОР to an abstract TO: a blocking clarification
    offers ТО1/ТО2/ТО3 or repair exclusion, and the selected option drives scheduling.
    """
    from app.document_analysis.source_calendar import is_tor_kind, normalize_maintenance_kind
    from app.scheduling.training_plan import optimize

    assert normalize_maintenance_kind("ТОР") != "TO"
    assert normalize_maintenance_kind("ТОр") != "TO"
    assert is_tor_kind("ТОР") is True
    assert is_tor_kind("ТОр") is True
    assert is_tor_kind("ТО1") is False

    raw = _build_monthly_workbook([
        {"num": 1, "title": "Текущий ремонт насоса", "kind": "ТОР", "frequency": "1/мес", "hours": 1.0, "marks": {7: "ТОР"}},
        {"num": 2, "title": "Ревизия клеммника", "kind": "ТОр", "frequency": "1/мес", "hours": 0.5, "marks": {12: "ТОр"}},
    ])
    doc = extract(raw, expected_sha256=sha256(raw).hexdigest())
    plan = from_document(doc)

    kind_clars = [c for c in plan["clarifications"] if c.get("kind") == "maintenance_kind"]
    assert len(kind_clars) == 1
    clarification = kind_clars[0]
    assert clarification["affected_rows"] == [4, 5]
    assert clarification["blocking"] is True
    assert clarification["options"] == [
        "Плановое ТО1",
        "Плановое ТО2",
        "Плановое ТО3",
        "Оставить как ТОР (ремонт, вне графика ТО)",
    ]
    assert "ТОР" in clarification["title"] and "ТОр" in clarification["title"]
    detail = clarification["detail"].lower()
    assert "то1" in detail and "то2" in detail and "то3" in detail
    assert "автоматически" in detail
    # Before the engineer picks ТО1/ТО2/ТО3 or repair, rows stay out of tasks
    # and therefore out of scheduling and registry codes.
    assert plan["tasks"] == []
    excluded = {row["row"]: row for row in plan["excluded"]}
    assert set(excluded) == {4, 5}
    assert all("уточн" in row["reason"].lower() and "то" in row["reason"].lower()
               for row in excluded.values())
    assert all(row["readiness"]["planning"] is False for row in excluded.values())
    assert plan["count"] == 0
    assert not any("приравнен к плановому ТО" in note for note in plan.get("review") or [])
    assert any("ремонт" in note.lower() and "вне объёма пилота" in note for note in plan.get("review") or [])

    mapped = apply_overlay(
        plan,
        decisions=[{
            "clarification_id": clarification["id"],
            "kind": "maintenance_kind",
            "status": "confirmed",
            "option": "Плановое ТО2",
            "payload": {"rows": clarification["affected_rows"]},
        }],
        rebuild=lambda ov: from_document(doc, overrides=ov),
    )
    assert {t["row"]: t["kind"] for t in mapped["tasks"]} == {4: "ТО2", 5: "ТО2"}
    assert all(t["normalized_kind"] == "TO2" for t in mapped["tasks"])
    assert not [c for c in mapped["clarifications"]
                if c.get("kind") == "maintenance_kind" and c.get("status") in (None, "open", "partially_resolved")]
    mapped["workers"] = [{"slot": 1, "name": "Сотрудник 1"}]
    jobs, loads = optimize(mapped)
    assert {j["row"] for j in jobs} == {4, 5}
    assert float(loads[6]) == 60.0   # day 7: 1.0 h = 60 min
    assert float(loads[11]) == 30.0  # day 12: 0.5 h = 30 min

    excluded = apply_overlay(
        plan,
        decisions=[{
            "clarification_id": clarification["id"],
            "kind": "maintenance_kind",
            "status": "confirmed",
            "option": "Оставить как ТОР (ремонт, вне графика ТО)",
            "payload": {"rows": clarification["affected_rows"]},
        }],
        rebuild=lambda ov: from_document(doc, overrides=ov),
    )
    assert excluded["tasks"] == []
    assert {row["row"] for row in excluded["excluded"]} == {4, 5}
    assert all("ремонт" in row["reason"].lower() for row in excluded["excluded"])


def test_issue47_norm_hours_60_48_30_parsed_as_minutes_on_customer_book():
    """Issue #47: confirmed customer rule (23.12.2026) — 60, 48, 30 in 'Нормо-часы' are minutes, not hours."""
    from app.document_analysis.duration_units import is_minutes_header
    from app.document_analysis.source_calendar import source_calendar

    assert is_minutes_header("Время, мин") is True
    assert is_minutes_header("Длительность (мин.)") is True
    assert is_minutes_header("Время (минуты)") is True
    assert is_minutes_header("Время в минутах") is True
    assert is_minutes_header("Время, min") is True
    assert is_minutes_header("Время на опер. Ч") is False
    assert is_minutes_header("Нормо-часы") is False
    assert is_minutes_header("Минимальная длительность") is False

    path = Path("data/customer/techical_service_schedule.xlsx")
    assert path.exists()
    content = path.read_bytes()
    plan = source_calendar(content, sha256(content).hexdigest())
    assert plan["parser_version"] == 6
    by_row = {op["row"]: op for op in (plan.get("tasks") or []) + (plan.get("excluded") or [])}
    assert float(by_row[6]["minutes"]) == 60.0   # 1 hour -> 60 min
    assert float(by_row[9]["minutes"]) == 60.0   # 60 in Нормо-часы -> 60 min (not 3600)
    assert float(by_row[10]["minutes"]) == 48.0  # 48 in Нормо-часы -> 48 min (not 2880)
    assert float(by_row[11]["minutes"]) == 30.0  # 30 in Нормо-часы -> 30 min (not 1800)
    notes = plan.get("review") or []
    assert not any("принят как исходный норматив в часах" in note for note in notes)
    assert any("Строки 9, 10, 11" in note and "в минутах" in note and "23.12.2026" in note for note in notes)


def _issue47_two_per_day_workbook() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Тепло"
    ws["A1"] = "Система теплоснабжения"
    headers = ["№", "Наименование операции", "Вид ТО", "Периодичность", "кол-во человек", "Нормо-часы"]
    for i, h in enumerate(headers, 1):
        ws.cell(3, i, h)
    ws.cell(2, 7, "Январь 2027")
    for d in range(1, 32):
        ws.cell(3, 6 + d, d)
    # Row 4: 2/сутки, 30 min per pass, marked with single "ТО1" on days 1..3 -> 2 passes/day = 60 min/day
    ws.append(["1.1", "Обход теплового пункта", "ТО1", "2/сутки", 1, 30,
               *(["ТО1" if d <= 3 else None for d in range(1, 32)])])
    # Row 5: 2/сутки, 48 min per pass, marked with "день\nночь" on day 1 -> 2 passes/day = 96 min/day
    ws.append(["1.2", "Контроль узлов учёта", "ТО1", "2/сутки", 1, 48,
               *(["день\nночь" if d == 1 else None for d in range(1, 32)])])
    # Row 6: 1/мес, 60 min, marked on day 5 -> 1 job = 60 min
    ws.append(["1.3", "Ревизия задвижек", "ТО2", "1/мес", 1, 60,
               *(["ТО2" if d == 5 else None for d in range(1, 32)])])
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_issue47_two_per_day_rounds_double_daily_load_and_schedule_two_passes():
    """Issue #47: 2/сутки duration is per single pass -> daily load is 2x duration even for single-mark cells."""
    from app.document_analysis.periodicity import parse_periodicity
    from app.document_analysis.source_calendar import source_calendar
    from app.scheduling.training_plan import optimize

    p = parse_periodicity("2/сутки")
    assert p["basis"] == "fixed" and p["unit"] == "day" and p["count"] == 2

    raw = _issue47_two_per_day_workbook()
    cal = source_calendar(raw, sha256(raw).hexdigest())
    tasks = {t["row"]: t for t in cal["tasks"]}
    assert float(tasks[4]["minutes"]) == 30.0
    assert float(tasks[5]["minutes"]) == 48.0
    assert float(tasks[6]["minutes"]) == 60.0

    # Day 1 has 2 passes of row 4 (60 min) + 2 passes of row 5 (96 min) = 156 min
    day1 = cal["days"][0]
    row4_day1 = [j for j in day1["jobs"] if j["row"] == 4]
    row5_day1 = [j for j in day1["jobs"] if j["row"] == 5]
    assert len(row4_day1) == 2 and {j["period"] for j in row4_day1} == {"день", "ночь"}
    assert len(row5_day1) == 2 and {j["period"] for j in row5_day1} == {"день", "ночь"}
    assert float(day1["minutes"]) == 156.0
    # Day 2 has 2 passes of row 4 = 60 min
    assert float(cal["days"][1]["minutes"]) == 60.0
    # Day 5 has row 6 = 60 min
    assert float(cal["days"][4]["minutes"]) == 60.0

    # Scheduler places all 9 jobs (6 passes of row 4 + 2 passes of row 5 + 1 job of row 6)
    cal["workers"] = [{"slot": 1, "name": "Сотрудник 1"}]
    jobs, loads = optimize(cal)
    assert len(jobs) == 9
    assert float(loads[0]) == 156.0


def test_issue47_complex_norm_hours_and_forced_window_keep_two_passes_and_hour_labels():
    """Issue #47: nested points in Нормо-часы convert >=24 to hours; forced window still keeps 2 passes."""
    from app.document_analysis.source_calendar import source_calendar

    wb = Workbook()
    ws = wb.active
    ws.title = "Щиты"
    ws["A1"] = "Система электроснабжения"
    ws["F2"] = "Январь 2027"
    for i, h in enumerate(["№", "Наименование операции", "Вид ТО", "Периодичность", "Нормо-часы"], 1):
        ws.cell(3, i, h)
    for d in range(1, 32):
        ws.cell(3, 5 + d, d)
    day1 = ["ТО1" if d == 1 else None for d in range(1, 32)]
    ws.append(["1", "Обход щитовой", "ТО1", "2/сутки", 108, *day1])
    ws.append(["1.1", "Щит 1", "ТО1", "2/сутки", 60, *day1])
    ws.append(["1.2", "Щит 2", "ТО1", "2/сутки", 48, *day1])
    buf = BytesIO()
    wb.save(buf)
    raw = buf.getvalue()
    digest = sha256(raw).hexdigest()
    cal = source_calendar(raw, digest)
    task = next(t for t in cal["tasks"] if t["row"] == 4)
    assert float(task["minutes"]) == 108.0
    assert [(p["row"], p["hours"]) for p in task["parts"]] == [(4, "1.8"), (5, "1"), (6, "0.8")]
    first_day = [j for j in cal["days"][0]["jobs"] if j["row"] == 4]
    assert len(first_day) == 2 and {j["period"] for j in first_day} == {"день", "ночь"}
    assert float(cal["days"][0]["minutes"]) == 216.0

    doc = extract(raw, expected_sha256=digest)
    forced = from_document(doc, overrides={("Щиты", 4): {"window": [1, 2]}})
    forced_jobs = [j for day in forced["days"] for j in day["jobs"] if j["row"] == 4]
    assert len(forced_jobs) == 2 and {j["period"] for j in forced_jobs} == {"день", "ночь"}
    assert all(j["window"] == [1, 2] for j in forced_jobs)
    assert sum(float(j["minutes"]) for j in forced_jobs) == 216.0


def test_issue47_export_declares_units_and_preserves_computed_values():
    """Issue #47: export.xlsx labels units explicitly and uses computed minutes/hours."""
    from app.document_analysis.source_calendar import source_calendar
    from app.integration.training_plans import build_export_workbook
    from app.scheduling.training_plan import optimize
    from openpyxl import load_workbook

    raw = _issue47_two_per_day_workbook()
    cal = source_calendar(raw, sha256(raw).hexdigest())
    cal["workers"] = [{"slot": 1, "name": "Сотрудник 1"}]
    jobs, _loads = optimize(cal)
    exported = build_export_workbook(
        cal,
        {"state": "draft", "month": cal["month"], "jobs": jobs, "unplaced": []},
        revision=1,
    )
    workbook = load_workbook(BytesIO(exported))
    calendar = workbook["Календарь ТО"]
    assert [calendar.cell(3, col).value for col in range(1, 7)] == [
        "№", "Наименование операции", "Оборудование / раздел", "Вид ТО", "Периодичность", "Время на опер. Ч",
    ]
    assert [calendar.cell(row, 6).value for row in (4, 5, 6)] == [0.5, 0.8, 1]
    day_headers = [cell.value for cell in workbook["По дням"][1]]
    assert "Минуты по Excel" in day_headers and "Проход" in day_headers
    load_headers = [cell.value for cell in workbook["Смены"][1]]
    assert load_headers[:5] == ["Дата начала", "Сотрудник", "Занято, ч", "Занято, мин", "Фонд ТО, мин"]
    first_load = [workbook["Смены"].cell(2, col).value for col in range(1, 6)]
    assert first_load[:5] == ["2027-01-01", "Сотрудник 1", 2.6, 156, 880]
    notes = [row[0] for row in workbook["Основание"].iter_rows(values_only=True) if row and row[0]]
    assert not any("принят как исходный норматив в часах" in str(note) for note in notes)
    assert any("значения ≥24" in str(note) and "в минутах" in str(note) for note in notes)





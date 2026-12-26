"""API/PostgreSQL flow on the real customer workbooks without external AI."""
import os
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.integration.document_worker import claim, process
from tests.backend.test_document_analysis_api import BASE
from tests.backend.test_document_registration import registration
from tests.backend.test_management import managed
from tests.backend.test_runtime_integration import runtime
from tests.backend.test_workbooks import workbook_site


def customer_dir():
    value = os.environ.get("FIXRATE_CUSTOMER_XLSX_DIR")
    if not value:
        pytest.skip("FIXRATE_CUSTOMER_XLSX_DIR is not configured")
    directory = Path(value)
    if not directory.is_dir():
        pytest.skip("Customer workbook directory is missing")
    return directory


def workbook(directory, prefix):
    key = "".join(prefix.split()).lower()
    matches = [path for path in directory.iterdir()
               if "".join(path.name.split()).lower().startswith(key) and path.name.lower().endswith(".xlsx")]
    if not matches:
        pytest.skip(f"Customer workbook {prefix}* not found")
    return matches[0].read_bytes()


@pytest.mark.parametrize("managed", [True], indirect=True)
def test_real_books_flow_without_external_ai(registration, workbook_site, managed):
    register, engine, admin, ids = registration
    directory = customer_dir()
    files = [
        ("для гигачата     6 от 04.12.26.xlsx", workbook(directory, "для гигачата     6")),
        ("для гигачата    5.xlsx", workbook(directory, "для гигачата    5")),
        ("электрика-v3.xlsx", workbook(directory, "График обслуживания — электрика и телеметрия-v3")),
        ("Эл Гор.xlsx", workbook(directory, "График для проверки 12.12.26")),
    ]
    items = register(uuid4(), files)
    assert len(items) == 4
    for _ in items:
        assert process(engine, claim(engine, site_id=ids["site"]), workbook_site[1].state.models)

    # No external provider is configured in verification; nothing was sent.
    assert admin.chief.get(BASE).json()["external_available"] is False

    paths = [BASE + "/" + item["analysis_id"] for item in items]
    g6 = admin.chief.get(paths[0] + "/source-calendar").json()["calendar"]
    assert g6["source"] == "Лист1" and g6["month"] == "2027-01"
    assert [(t["row"], t["end"]) for t in g6["tasks"]] == [(5, 8), (9, 12), (13, 16), (17, 20), (21, 24)]
    assert g6["tasks"][0]["overload"]["deficit"] == 200.0
    assert g6["capacity"] == 880
    # Overloaded book produces an honest partial draft with unplaced reasons, not a fake full plan.
    calculate = admin.chief.post(paths[0] + "/training-plan",
                                 json=dict(action="calculate", expected_revision=0, request_id=str(uuid4())))
    assert calculate.status_code == 200, calculate.text
    partial = admin.chief.get(paths[0] + "/training-plan").json()
    assert partial["state"] == "draft" and partial["unplaced"]
    assert any("длительн" in item["reason"].lower() or "фонд" in item["reason"].lower()
               for item in partial["unplaced"])
    approve = admin.chief.post(paths[0] + "/training-plan",
                               json=dict(action="approve", expected_revision=1, request_id=str(uuid4())))
    assert approve.status_code == 409 and "неразмещ" in approve.json()["detail"].lower()

    g5 = admin.chief.get(paths[1] + "/source-calendar").json()["calendar"]
    assert g5["source"] == "Лист1" and g5["month"] == "2027-01"
    monthly_ops = [op for op in g5["tasks"] + g5["excluded"] if not op.get("sheet")]
    annual_ops = [op for op in g5["excluded"] if op.get("sheet") == "Лист2"]
    assert len(monthly_ops) == 217 and len(annual_ops) == 14
    # Operations from the batch that arrived earlier provide a preliminary duration
    # for identical missing operations, with an explicit source and estimate status.
    recovered = [task for task in g5["tasks"] if task.get("duration_estimate")]
    assert len(recovered) >= 5
    assert all(task["duration_estimate"]["source"] in ("previous_document", "approved_rule",
                                                       "accepted_history", "analog_history")
               for task in recovered)
    assert sum(1 for e in monthly_ops if e.get("marks")) == 51
    assert sum(1 for e in monthly_ops if not e.get("marks")) == 166
    assert sum(len(op.get("marks") or []) for op in monthly_ops) == 1275
    assert g5["scenario"]["explicit_year"] is False  # 2027 only on the unrelated annual sheet
    assert g5["other_tables"][0]["sheet"] == "Лист2"
    with engine.connect() as conn:
        assert conn.scalar(text("""SELECT count(*) FROM site_source_operations
            WHERE site_id=:site AND analysis_id=:id AND sheet='Лист1'"""), dict(ids, id=items[1]["analysis_id"])) == 217
        assert conn.scalar(text("""SELECT count(*) FROM site_source_operations
            WHERE site_id=:site AND analysis_id=:id AND sheet='Лист2'"""), dict(ids, id=items[1]["analysis_id"])) == 14

    v3 = admin.chief.get(paths[2] + "/source-calendar").json()["calendar"]
    assert len(v3["tasks"]) == 4 and float(v3["minutes"]) == 270.0
    assert [t["frequency_check"]["matches"] for t in v3["tasks"]] == [False, True, False, True]

    el = admin.chief.get(paths[3] + "/source-calendar").json()["calendar"]
    assert len(el["tasks"]) == 12 and len(el["excluded"]) == 30
    assert float(el["minutes"]) == 17020.20

    # No physical assets are invented from schedule rows or detail codes.
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM equipment WHERE site_id=:site"), ids) == 0
        assert conn.scalar(text("SELECT count(*) FROM engineering_systems WHERE site_id=:site"), ids) >= 1
        assert conn.scalar(text("SELECT count(*) FROM operation_templates WHERE site_id=:site"), ids) >= 4
        # Operations, groups, points, components and draft regulation projects belong to the site.
        assert conn.scalar(text("""SELECT count(*) FROM maintenance_rules
            WHERE site_id=:site AND publication_status='draft'"""), ids) >= 5
        assert conn.scalar(text("""SELECT count(*) FROM regulation_documents
            WHERE site_id=:site AND source_kind='customer'"""), ids) >= 1
        g6_id = items[0]["analysis_id"]
        assert conn.scalar(text("""SELECT count(*) FROM site_source_operations
            WHERE site_id=:site AND analysis_id=:id AND operation ? 'group'"""),
            dict(ids, id=g6_id)) == 5
        assert conn.scalar(text("""SELECT count(*) FROM site_source_operations
            WHERE site_id=:site AND analysis_id=:id
              AND jsonb_array_length(coalesce(operation->'parts','[]'::jsonb)) > 1"""),
            dict(ids, id=g6_id)) == 5
        assert conn.scalar(text("""SELECT count(*) FROM site_source_operations
            WHERE site_id=:site AND analysis_id=:id AND operation ? 'components'"""),
            dict(ids, id=g6_id)) >= 3
        assert conn.scalar(text("""SELECT count(*) FROM site_source_operations
            WHERE site_id=:site AND analysis_id=:id AND operation_template_id IS NOT NULL"""),
            dict(ids, id=g6_id)) == 5

    # Repeated upload of the same bytes does not duplicate the analysis or database facts.
    (repeat,) = register(uuid4(), [files[2]])
    repeated = admin.chief.get(BASE + "/" + repeat["analysis_id"] + "/source-calendar").json()["calendar"]
    assert len(repeated["tasks"]) == 4 and float(repeated["minutes"]) == 270.0
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM equipment WHERE site_id=:site"), ids) == 0

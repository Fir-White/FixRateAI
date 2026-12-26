"""A workbook changes a configured operation by making a new rule, not rewriting one."""
from contextlib import closing
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.catalog_excel import read_workbook, write_workbook
from tests.backend.test_management import config, join
from tests.backend.test_workbook_instruction_changes import PREFIX, instruction_site, managed, runtime, workbook_instruction_case


@pytest.mark.parametrize("mode", ["http", "handed_out", "v4", "v4_lost", "mvp_http", "mvp_v4", "mvp_v4_lost"],
                         ids=["new_version", "undated_order_conflict", "confirmed_v4", "lost_v4_receipt",
                              "mvp_http", "mvp_confirmed_v4", "mvp_lost_v4_receipt"])
def test_reviewed_xlsx_creates_new_rule_version_with_an_outbox_event(workbook_instruction_case, instruction_site, mode, monkeypatch):
    managed_case, _, _ = instruction_site
    engine, app, _, login, ids = managed_case
    admin, operation, asset = workbook_instruction_case
    chief = admin.chief
    configs = f"{PREFIX}/equipment/{asset}/service-configurations"
    prior, = chief.get(configs).json()
    mvp=mode.startswith("mvp_")
    if mvp:
        mode=mode.removeprefix("mvp_")
    if mode == "http":
        configured = chief.put(f"{configs}/{prior['binding_id']}", json=config(
            date.fromisoformat(prior['valid_from']), operation_id=operation, expected_revision=prior['revision'],
            checklist=[dict(text="Inspect pump", photo_required=True, photo_policy=dict(before=2, after=1))],
        ))
        assert configured.status_code == 200, configured.text
        prior = configured.json()
        assert prior["checklist"][0]["photo_policy"] == {"before": 2, "after": 1}
    if mvp:
        monkeypatch.setenv("FIXRATE_PERMISSION_PROFILE","mvp")
    exported = chief.get(f"{configs}/{prior['binding_id']}/xlsx")
    assert exported.status_code == 200, exported.text
    rows = read_workbook(exported.content)["Правка операции"]
    table = [[cells[column]["value"] for column in "ABCDEF"] for _, cells in rows]
    assert table[1][:4] == [asset, operation, prior["binding_id"], str(prior["revision"])]
    table[1][5] = "Дополнено в Excel: записать результат осмотра в журнал."
    edited = write_workbook({"Правка операции": table})
    book = chief.post(f"{PREFIX}/workbooks", files={"file": (
        "service.xlsx", edited, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )})
    assert book.status_code == 201, book.text
    path = f"{PREFIX}/workbooks/{book.json()['book_id']}/versions/1/operation-changes"
    command = {"reason": "Уточнить место записи результата", "effective_from": prior["valid_from"]}
    assert admin.post(path + "/preview", json=command).status_code == 403
    preview = chief.post(path + "/preview", json=command)
    assert preview.status_code == 200, preview.text
    plan = preview.json()
    assert plan["instructions"] == {"before": prior["instructions"], "after": table[1][5]}
    assert chief.get(configs).json() == [prior]

    apply = dict(command, preview_digest=plan["preview_digest"], request_id=str(uuid4()))
    if mode == "handed_out":
        with engine.begin() as conn:
            conn.execute(text("""
                INSERT INTO work_orders(site_id,system_id,maintenance_rule_id,origin,status,
                    required_people_snapshot,norm_hours_snapshot,operation_snapshot)
                SELECT site_id,system_id,maintenance_rule_id,'manual','assigned',1,1,
                    '{"title":"Выданный наряд"}'::jsonb
                FROM rule_equipment WHERE site_id=:site AND binding_id=:binding
            """), {"site": ids["site"], "binding": prior["binding_id"]})
        blocked = chief.post(path + "/apply", json=apply)
        assert blocked.status_code == 409, blocked.text
        assert chief.get(configs).json() == [prior]
        return
    if mode in ("v4", "v4_lost"):
        from dataclasses import replace
        from fastapi import HTTPException
        from app.assistant import service
        from tests.backend.test_assistant import confirm, thread
        from tests.backend.test_assistant_tool_agent import send

        class Agent:
            def tool_chat(self, messages, tools, tokens):
                return {"tool_calls": [{"function": {"name": "propose_workbook_operation", "arguments": {
                    "book_id": book.json()["book_id"], "version": 1, **command,
                }}}]}

        monkeypatch.setitem(app.state._state, "settings", replace(app.state.settings, assistant_agent_version="v4"))
        monkeypatch.setattr(app.state, "assistant_provider_factory", Agent, raising=False)
        card, = send(chief, thread(chief), "Сохрани описание операции из этой книги после подтверждения.")["actions"]
        assert card["tool_name"] == "workbook_operation_apply"
        assert card["before_snapshot"]["preview"]["instructions"]["after"] == table[1][5]
        assert chief.get(configs).json() == [prior]
        assert confirm(admin, card).status_code == 404
        writes = []
        invoke = service.invoke

        async def drop_receipt(app, tool, args, headers):
            result = await invoke(app, tool, args, headers)
            if tool.name == "workbook_operation_apply":
                writes.append(result["binding_id"])
                raise HTTPException(502, "Ответ после записи потерян")
            return result

        if mode == "v4_lost":
            monkeypatch.setattr(service, "invoke", drop_receipt)
        first = confirm(chief, card)
        assert first.status_code == 200, first.text
        if mode == "v4_lost":
            assert first.json()["status"] == "uncertain"
            assert confirm(admin, card).status_code == 404
        else:
            assert first.json()["result"]["verification"]["status"] == "confirmed"
        repeated = confirm(chief, card)
        assert repeated.status_code == 200, repeated.text
        assert repeated.json()["status"] == "succeeded"
        assert repeated.json()["result"]["verification"]["status"] == "confirmed"
        if mode == "v4_lost":
            assert writes == [repeated.json()["result"]["data"]["binding_id"]]
        else:
            assert repeated.json()["result"]["data"] == first.json()["result"]["data"]
    else:
        first = chief.post(path + "/apply", json=apply)
        assert first.status_code == 200, first.text
    current, = chief.get(configs).json()
    assert current["operation_id"] == operation
    assert current["binding_id"] != prior["binding_id"]
    assert current["rule_version"] == prior["rule_version"] + 1
    assert current["instructions"] == table[1][5]
    assert current["enabled"] == prior["enabled"]
    assert current["norm_value"] == prior["norm_value"] and current["checklist"] == prior["checklist"]
    if mode == "http":
        repeated = chief.post(path + "/apply", json=apply)
        assert repeated.status_code == 200 and repeated.json()["binding_id"] == current["binding_id"]
    with engine.connect() as conn:
        history = conn.execute(text("""
            SELECT rule_version, schedule_parameters->'operation_metadata'->>'instructions'
            FROM maintenance_rules WHERE site_id=:site AND operation_template_id=:operation
                AND rule_version>=:version ORDER BY rule_version
        """), {"site": ids["site"], "operation": operation, "version": prior["rule_version"]}).all()
        assert history == [(prior["rule_version"], prior["instructions"]), (current["rule_version"], table[1][5])]
        assert conn.scalar(text("""
            SELECT count(*) FROM source_revision_events WHERE site_id=:site
                AND entity_type='rule_equipment' AND entity_id=:binding
        """), {"site": ids["site"], "binding": current["binding_id"]}) == 1

    if mode == "http" and not mvp:
        _, dispatcher = join(managed_case, "dispatcher")
        day = date.fromisoformat(command["effective_from"])
        month = dict(year=day.year, month=day.month)
        with closing(login(dispatcher)) as dispatch:
            calendar = dispatch.get(PREFIX + "/ui/calendar/preview", params=month)
            assert calendar.status_code == 200, calendar.text
            generated = dispatch.post(PREFIX + "/calendar/generate", json={
                **month, "preview_token": calendar.json()["generationToken"], "idempotency_key": str(uuid4()),
            })
            assert generated.status_code == 200, generated.text
            order, = generated.json()["items"]
        order_id = order["taskId"]
        read_path = f"{PREFIX}/ui/tasks/{order_id}"
        saved_task = chief.get(read_path).json()
        assert saved_task["task"]["instructions"] == current["instructions"]
        assert saved_task["plannedChecklist"][0]["photoPolicy"] == {"before": 2, "after": 1}
        search_path = f"{PREFIX}/rag/search"
        query = {"task_id": order_id, "q": "журнал"}
        result = chief.get(search_path, params=query).json()
        assert result["status"] == "DOCUMENT_NOT_FOUND" and result["citations"] == []
        assert result["operation_context"] == {
            "title": current["title"], "rule_version": current["rule_version"], "text": current["instructions"],
            "source_ref": read_path,
        }
        _, other_executor = join(managed_case)
        with closing(login(other_executor)) as outsider:
            assert outsider.get(search_path, params=query).status_code == 404

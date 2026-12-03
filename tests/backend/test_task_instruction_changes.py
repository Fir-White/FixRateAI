"""Issued requirements are pinned until the designated approver confirms a new set."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from threading import Event
from time import monotonic, sleep
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, text

from tests.backend.test_management import config, equipment, join, managed
from tests.backend.test_runtime_integration import PREFIX, runtime


@pytest.fixture
def instruction_change_site(managed):
    engine, _, _, _, ids = managed
    try:
        yield managed
    finally:
        with engine.begin() as conn:
            for table in ("assistant_actions", "assistant_turns"):
                conn.execute(text(f"""DELETE FROM {table} WHERE conversation_id IN (
                    SELECT conversation_id FROM assistant_conversations WHERE site_id=:site
                )"""), {"site": ids["site"]})
            conn.execute(text("DELETE FROM assistant_conversations WHERE site_id=:site"), {"site": ids["site"]})
            for table in ("technical_instruction_operations", "technical_instruction_revisions",
                          "technical_instruction_documents"):
                conn.execute(text(f"DELETE FROM {table} WHERE site_id=:site"), {"site": ids["site"]})


def confirm_during_worker_lock(engine, worker, equipment_id, client, endpoint, command):
    """Hold the first lock of a competing assignment, then request its equipment."""
    reached = Event()

    def before_query(conn, cursor, statement, parameters, context, many):
        if "FROM users" in statement and "FOR UPDATE" in statement and any(
                str(value) == str(worker) for value in parameters.values()):
            reached.set()

    def after_query(conn, cursor, statement, parameters, context, many):
        if "FROM equipment" in statement and "FOR SHARE" in statement:
            reached.set()

    event.listen(engine, "before_cursor_execute", before_query)
    event.listen(engine, "after_cursor_execute", after_query)
    try:
        with ThreadPoolExecutor(1) as pool:
            with engine.begin() as competing:
                competing.execute(text("SELECT user_id FROM users WHERE user_id=:worker FOR UPDATE"), {"worker": worker})
                reached.clear()
                pending = pool.submit(client.post, endpoint, json=command)
                assert reached.wait(timeout=10), "The competing confirmation did not reach the database locks"
                competing.execute(text(
                    "SELECT equipment_id FROM equipment WHERE equipment_id=:asset FOR UPDATE NOWAIT"
                ), {"asset": equipment_id})
            return pending.result(timeout=10)
    finally:
        event.remove(engine, "before_cursor_execute", before_query)
        event.remove(engine, "after_cursor_execute", after_query)


def start_and_fill_report(executor, task, revision):
    started = executor.post(task + "/start", json={"expected_revision": revision})
    assert started.status_code == 200, started.text
    bundle = started.json()
    item, = bundle["execution"]["checklist"]
    now = datetime.now(timezone.utc)
    ready = executor.put(task + "/report", json={
        "expected_revision": bundle["task"]["revision"],
        "answers": {item["id"]: "done"},
        "narrative": "Отчёт выполнен по закреплённой инструкции.",
        "actual": {"started_at": (now - timedelta(minutes=2)).isoformat(),
                   "performed_at": (now - timedelta(minutes=1)).isoformat(), "person_hours": "0.100"},
        "readings": [],
    })
    assert ready.status_code == 200, ready.text
    return ready.json()


def assert_submission_wins(engine, task_id, task, bundle, executor, approver, endpoint, command, attached):
    """Wait for PostgreSQL to report actual lock contention before allowing the submit to commit."""
    updated = Event()
    release = Event()
    submit_pid = []

    def hold_submit(conn, cursor, statement, parameters, context, many):
        if (not updated.is_set() and statement.startswith("UPDATE work_orders ")
                and str(task_id) in {str(value) for value in parameters.values()}):
            submit_pid.append(cursor.connection.info.backend_pid)
            updated.set()
            assert release.wait(timeout=20), "Test did not release the submission transaction"

    revision = bundle["task"]["revision"]
    execution = bundle["execution"]
    event.listen(engine, "after_cursor_execute", hold_submit)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            submitting = pool.submit(executor.post, task + "/submit", json={"expected_revision": revision})
            try:
                assert updated.wait(timeout=10), submitting.result(timeout=1).text
                confirming = pool.submit(approver.post, endpoint, json=command)
                with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as observer:
                    deadline = monotonic() + 8
                    while monotonic() < deadline and not confirming.done():
                        if observer.scalar(text("""SELECT EXISTS (
                                SELECT 1 FROM pg_stat_activity WHERE :pid=ANY(pg_blocking_pids(pid))
                            )"""), {"pid": submit_pid[0]}):
                            break
                        sleep(0.02)
                    else:
                        pytest.fail("Confirmation did not wait on the real report submission transaction")
            finally:
                release.set()
            submitted = submitting.result(timeout=10)
            blocked = confirming.result(timeout=10)
    finally:
        event.remove(engine, "after_cursor_execute", hold_submit)

    assert submitted.status_code == 200, submitted.text
    assert blocked.status_code == 409, blocked.text
    reread = executor.get(f"{PREFIX}/ui/tasks/{task_id}")
    assert reread.status_code == 200, reread.text
    frozen = reread.json()
    assert frozen["task"]["revision"] == revision + 1
    assert frozen["execution"]["id"] == execution["id"]
    assert frozen["execution"]["state"] == "submitted"
    assert frozen["execution"]["narrative"] == execution["narrative"]
    assert frozen["execution"]["checklist"] == execution["checklist"]
    attached = executor.get(attached)
    assert attached.status_code == 200 and attached.json()["revision"] == 1, attached.text
    with engine.connect() as conn:
        assert conn.execute(text("""
            SELECT status,revision,operation_snapshot->'instruction_revisions'->0->>'revision'
            FROM work_orders WHERE work_order_id=:task
        """), {"task": task_id}).one() == ("in_review", revision + 1, "1")
        assert conn.execute(text("""
            SELECT work_report_id,status,comment FROM work_reports WHERE work_order_id=:task
        """), {"task": task_id}).one() == (UUID(execution["id"]), "submitted", execution["narrative"])


@pytest.mark.parametrize("mode", [
    "confirm", "stale", "started", "v4", "upgrade", "lock_order", "oversized", "submission_race",
    "executor_submission_race", "executor_consent", "executor_stale_documents", "executor_v4",
])
def test_issued_instruction_replacement_requires_confirmation_and_notifies_once(instruction_change_site, mode, monkeypatch):
    managed = instruction_change_site
    engine, app, admin, login, ids = managed
    chief = admin.chief
    asset = equipment(admin, ids)
    day = date.today() + timedelta(days=1)
    crew_size = 2 if mode == "executor_consent" else 1
    saved = chief.post(f"{PREFIX}/equipment/{asset['equipment_id']}/service-configurations",
                       json=config(day, crew_size=crew_size, norm_value=f"{crew_size}.000"))
    assert saved.status_code == 201, saved.text
    worker, address = join(managed)
    outsider, other_address = join(managed)
    _, dispatcher_address = join(managed, "dispatcher")
    crew = [worker, outsider] if crew_size == 2 else [worker]
    for member in crew:
        shift = admin.post(f"{PREFIX}/management/staff/{member}/shifts", json={
            "label": "Тестовая смена", "pattern": {"frequency": "day", "anchor_date": day.isoformat()},
            "valid_from": day.isoformat(), "starts_local": "09:00", "ends_local": "17:00",
        })
        assert shift.status_code == 201, shift.text
    base = f"{PREFIX}/technical-instructions"
    draft = {"title": "Порядок осмотра", "operation_ids": [saved.json()["operation_id"]],
             "equipment_id": asset["equipment_id"], "content": "Запись А-47.", "request_id": str(uuid4()),
             "document_type": "procedure"}
    first = chief.post(base, json=draft)
    assert first.status_code == 201, first.text
    document = first.json()["document_id"]
    source = f"{base}/{document}"
    assert chief.post(source + "/approve", json={"expected_revision": 1}).status_code == 200

    with closing(login(dispatcher_address)) as dispatch:
        month = dict(year=day.year, month=day.month)
        month_preview = dispatch.get(f"{PREFIX}/ui/calendar/preview", params=month)
        assert month_preview.status_code == 200, month_preview.text
        calendar = dispatch.post(f"{PREFIX}/calendar/generate", json={
            **month, "preview_token": month_preview.json()["generationToken"], "idempotency_key": str(uuid4()),
        })
        assert calendar.status_code == 200, calendar.text
        order, = calendar.json()["items"]
        task = f"{PREFIX}/tasks/{order['taskId']}"
        selected = dispatch.post(task + "/assignment-preview", json={
            "expected_revision": 1, "start_local": f"{day}T09:00", "end_local": f"{day}T17:00",
            "executor_ids": [str(member) for member in crew], "individual_only": True,
        })
        assert selected.status_code == 200 and selected.json()["status"] == "ok", selected.text
        assigned = dispatch.post(task + "/assign", json=selected.json()["command"])
        assert assigned.status_code == 200, assigned.text
    revision = assigned.json()["task"]["revision"]
    started_consent = mode in ("executor_submission_race", "executor_consent", "executor_stale_documents", "executor_v4")
    if mode in ("started", "oversized", "submission_race") or started_consent:
        with engine.begin() as conn:
            conn.execute(text("""UPDATE schedule_entries SET earliest_date=CURRENT_DATE
                WHERE schedule_entry_id=(SELECT schedule_entry_id FROM work_orders WHERE work_order_id=:task)"""),
                         {"task": order["taskId"]})
            conn.execute(text("""UPDATE schedule_plans SET status='approved',approved_by=:chief,approved_at=now()
                WHERE site_id=:site"""), ids)
    if mode == "oversized":
        with engine.begin() as conn:
            args = {"site": ids["site"], "task": order["taskId"], "actor": ids["chief"], "op": saved.json()["operation_id"]}
            conn.execute(text("""
                WITH docs AS (
                    INSERT INTO technical_instruction_documents(site_id,document_id)
                    SELECT :site,gen_random_uuid() FROM generate_series(1,100) RETURNING site_id,document_id
                ), revisions AS (
                    INSERT INTO technical_instruction_revisions(site_id,document_id,revision,request_id,request_hash,
                        title,document_type,effective_from,status,parts,warnings,created_by,approved_at,approved_by)
                    SELECT site_id,document_id,1,gen_random_uuid(),repeat('a',64),
                        'Тестовая инструкция','procedure',CURRENT_DATE,'approved','[{"text":"Осмотр"}]'::jsonb,
                        '[]'::jsonb,:actor,now(),:actor FROM docs RETURNING site_id,document_id,revision
                )
                INSERT INTO technical_instruction_operations(site_id,document_id,revision,operation_id)
                SELECT site_id,document_id,revision,:op FROM revisions
            """), args)
            conn.execute(text("""UPDATE work_orders SET operation_snapshot=operation_snapshot-'instruction_revisions'
                WHERE site_id=:site AND work_order_id=:task"""), args)
            conn.execute(text("SELECT pin_issued_instruction_snapshots(:site, ARRAY[CAST(:task AS uuid)])"), args)
            count = conn.scalar(text("""SELECT jsonb_array_length(operation_snapshot->'instruction_revisions')
                FROM work_orders WHERE site_id=:site AND work_order_id=:task"""), args)
            assert count == 101
        with closing(login(address)) as executor:
            blocked = executor.post(task + "/start", json={"expected_revision": revision})
            assert blocked.status_code == 409 and "слишком много" in blocked.json()["detail"], blocked.text
        return
    if mode == "upgrade":
        with engine.begin() as conn:
            conn.execute(text("""UPDATE work_orders SET operation_snapshot=operation_snapshot-'instruction_revisions'
                WHERE site_id=:site AND work_order_id=:task"""), {"site": ids["site"], "task": order["taskId"]})
            conn.execute(text("SELECT pin_issued_instruction_snapshots(:site, ARRAY[CAST(:task AS uuid)])"),
                         {"site": ids["site"], "task": order["taskId"]})

    def approve_next(expected, content):
        new = chief.post(source + "/revisions", json={
            **draft, "content": content, "expected_revision": expected, "request_id": str(uuid4()),
        })
        assert new.status_code == 201, new.text
        assert chief.post(source + "/approve", json={"expected_revision": expected + 1}).status_code == 200

    with closing(login(address)) as executor, closing(login(other_address)) as other:
        attached = f"{task}/instructions/{document}"
        assert executor.get(attached).json()["revision"] == 1
        if started_consent:
            bundle = start_and_fill_report(executor, task, revision)
        approve_next(1, "Запись Б-13.")
        assert executor.get(attached).json()["revision"] == 1  # No change just because the source is approved.
        endpoint = task + "/instruction-change"
        if started_consent:
            if mode == "executor_v4":
                from dataclasses import replace
                from tests.backend.test_assistant import confirm, thread
                from tests.backend.test_assistant_tool_agent import send

                calls = []

                class Agent:
                    def tool_chat(self, messages, tools, tokens):
                        name, arguments = calls.pop(0)
                        assert name in {tool["function"]["name"] for tool in tools}
                        return {"tool_calls": [{"function": {"name": name, "arguments": arguments}}]}

                monkeypatch.setitem(app.state._state, "settings", replace(app.state.settings, assistant_agent_version="v4"))
                monkeypatch.setattr(app.state, "assistant_provider_factory", Agent, raising=False)

            before_notifications = executor.get(PREFIX + "/notifications").json()
            payload = {
                "expected_revision": bundle["task"]["revision"], "execution_id": bundle["execution"]["id"],
                "request_id": str(uuid4()), "reason": "Согласовать новую инструкцию при выполнении",
            }
            if mode == "executor_v4":
                calls.append(("propose_started_instruction_change", {"task_id": order["taskId"], "reason": payload["reason"]}))
                card, = send(chief, thread(chief), "Подготовь предложение о новых инструкциях начатого наряда.")["actions"]
                assert executor.get(endpoint + "/proposals").json()["items"] == []
                outcome = confirm(chief, card).json()
                assert outcome["status"] == "succeeded", outcome
                assert outcome["result"]["verification"]["status"] == "confirmed", outcome
                proposal = outcome["result"]["data"]
            else:
                proposed = chief.post(endpoint + "/proposals", json=payload)
                assert proposed.status_code == 201, proposed.text
                proposal = proposed.json()
            assert proposal["status"] == "pending"
            assert [(row["document_id"], row["revision"]) for row in proposal["before"]] == [(document, 1)]
            assert [(row["document_id"], row["revision"]) for row in proposal["after"]] == [(document, 2)]
            assert executor.get(attached).json()["revision"] == 1
            accept = f"{endpoint}/proposals/{proposal['proposal_id']}/confirm"
            body = {"expected_revision": payload["expected_revision"], "execution_id": payload["execution_id"]}
            if mode == "executor_submission_race":
                with closing(login(address)) as approver:
                    assert_submission_wins(engine, order["taskId"], task, bundle, executor, approver, accept, body, attached)
                assert executor.get(endpoint + "/proposals", params={"proposal_id": proposal["proposal_id"]}).json()["items"][0]["status"] == "stale"
                return
            assert executor.get(endpoint + "/proposals").json()["items"] == [proposal]
            other_proposals = other.get(endpoint + "/proposals")
            if crew_size == 2:
                assert other.get(attached).status_code == 200  # Same role and assignment, not the draft author.
                assert other_proposals.status_code == 200 and other_proposals.json()["items"] == []
                query = {"proposal_id": proposal["proposal_id"], "side": "after"}
                assert other.get(attached, params=query).status_code == 404
                assert executor.get(f"{task}/instructions/{uuid4()}", params=query).status_code == 404
                assert executor.get(attached, params={"side": "before"}).status_code == 422
                for side, rev, exact in (("before", 1, "Запись А-47."), ("after", 2, "Запись Б-13.")):
                    detail = executor.get(attached, params={**query, "side": side})
                    assert detail.status_code == 200, detail.text
                    assert detail.json()["revision"] == rev and detail.json()["parts"][0]["text"] == exact
            else:
                assert other_proposals.status_code == 404
            assert chief.post(accept, json=body).status_code == 403
            assert other.post(accept, json=body).status_code == 404
            assert executor.post(accept, json={**body, "execution_id": str(uuid4())}).status_code == 409
            if mode == "executor_stale_documents":
                approve_next(2, "Запись В-99.")
                assert executor.post(accept, json=body).status_code == 409
                assert executor.get(attached).json()["revision"] == 1
                return
            if mode == "executor_v4":
                calls.append(("propose_started_instruction_consent", {"task_id": order["taskId"], "proposal_id": proposal["proposal_id"]}))
                card, = send(executor, thread(executor), "Подготовь подтверждение предложения по моему текущему наряду.")["actions"]
                assert executor.get(attached).json()["revision"] == 1
                outcome = confirm(executor, card).json()
                assert outcome["status"] == "succeeded", outcome
                assert outcome["result"]["verification"]["status"] == "confirmed", outcome
                accepted = outcome["result"]["data"]
            else:
                assert chief.post(endpoint + "/proposals", json=payload).json() == proposal
                assert chief.post(endpoint + "/proposals", json={**payload, "reason": "Другая причина"}).status_code == 409
                response = executor.post(accept, json=body)
                assert response.status_code == 200, response.text
                accepted = response.json()
            assert accepted["status"] == "confirmed" and accepted["revision"] == payload["expected_revision"] + 1
            assert executor.post(accept, json=body).json() == accepted
            assert executor.get(attached).json()["revision"] == 2
            reread = executor.get(f"{PREFIX}/ui/tasks/{order['taskId']}").json()
            assert reread["execution"] == bundle["execution"]
            assert reread["task"]["revision"] == accepted["revision"]
            assert [row["taskId"] for row in executor.get(PREFIX + "/notifications").json()
                    if row["id"] not in {n["id"] for n in before_notifications}] == [order["taskId"]]
            assert not any(row["taskId"] == order["taskId"] and
                           row["message"] == "Предложено изменение инструкций начатого ТО"
                           for row in other.get(PREFIX + "/notifications").json())
            with engine.connect() as conn:
                applied, = conn.execute(text("""
                    SELECT actor_user_id,before_snapshot,after_snapshot FROM audit_events
                    WHERE site_id=:site AND entity_id=:task AND action='accept_started_instruction_change'
                """), {"site": ids["site"], "task": order["taskId"]}).all()
                assert str(applied.actor_user_id) == worker
                assert applied.before_snapshot["instructions"][0]["revision"] == 1
                assert applied.after_snapshot["after"][0]["revision"] == 2
            return
        assert executor.get(endpoint).status_code == 403
        assert other.get(attached).status_code == 404
        preview = chief.get(endpoint)
        assert preview.status_code == 200, preview.text
        plan = preview.json()
        assert plan["expected_revision"] == revision
        assert [(item["document_id"], item["revision"]) for item in plan["before"]] == [(document, 1)]
        assert [(item["document_id"], item["revision"]) for item in plan["after"]] == [(document, 2)]
        assert executor.get(attached).json()["revision"] == 1
        before_notifications = executor.get(PREFIX + "/notifications").json()
        command = {"expected_revision": revision, "preview_digest": plan["preview_digest"],
                   "request_id": str(uuid4()), "reason": "Согласована актуальная запись для этого наряда"}
        assert executor.post(endpoint + "/confirm", json=command).status_code == 403
        if mode == "submission_race":
            bundle = start_and_fill_report(executor, task, revision)
            assert executor.get(attached).json()["revision"] == 1
            assert_submission_wins(engine, order["taskId"], task, bundle, executor, chief,
                                   endpoint + "/confirm", command, attached)
            assert executor.get(PREFIX + "/notifications").json() == before_notifications
            return
        if mode == "stale":
            approve_next(2, "Запись В-99.")
        if mode == "started":
            started = executor.post(task + "/start", json={"expected_revision": revision})
            assert started.status_code == 200, started.text
        if mode in ("stale", "started"):
            rejected = chief.post(endpoint + "/confirm", json=command)
            assert rejected.status_code == 409, rejected.text
            assert executor.get(attached).json()["revision"] == 1
            assert executor.get(PREFIX + "/notifications").json() == before_notifications
            return
        if mode == "v4":
            from dataclasses import replace
            from tests.backend.test_assistant import confirm, thread
            from tests.backend.test_assistant_tool_agent import send

            class Agent:
                def tool_chat(self, messages, tools, tokens):
                    return {"tool_calls": [{"function": {"name": "propose_task_instruction_change", "arguments": {
                        "task_id": order["taskId"], "reason": command["reason"],
                    }}}]}

            monkeypatch.setitem(app.state._state, "settings", replace(app.state.settings, assistant_agent_version="v4"))
            monkeypatch.setattr(app.state, "assistant_provider_factory", Agent, raising=False)
            card, = send(chief, thread(chief), "Подготовь замену инструкций этого наряда на утверждённые.")["actions"]
            assert card["tool_name"] == "task_instruction_change_confirm"
            assert card["before_snapshot"]["preview"]["after"][0]["revision"] == 2
            assert executor.get(attached).json()["revision"] == 1
            assert confirm(executor, card).status_code == 404
            applied = confirm(chief, card).json()
            assert applied["status"] == "succeeded"
            assert applied["result"]["verification"]["status"] == "confirmed"
            assert confirm(chief, card).json()["result"] == applied["result"]
        else:
            confirmed = (confirm_during_worker_lock(engine, worker, asset["equipment_id"], chief, endpoint + "/confirm", command)
                         if mode == "lock_order" else chief.post(endpoint + "/confirm", json=command))
            assert confirmed.status_code == 200, confirmed.text
            assert confirmed.json()["revision"] == revision + 1
            assert chief.post(endpoint + "/confirm", json=command).json() == confirmed.json()
            assert chief.post(endpoint + "/confirm", json={**command, "reason": "Другая команда"}).status_code == 409
        assert executor.get(attached).json()["revision"] == 2
        notifications = executor.get(PREFIX + "/notifications").json()
        added = [row for row in notifications if row["id"] not in {item["id"] for item in before_notifications}]
        assert [(row["taskId"], row["message"]) for row in added] == [
            (order["taskId"], "Изменены инструкции назначенного ТО"),
        ]
        assert not any(row["taskId"] == order["taskId"] for row in other.get(PREFIX + "/notifications").json())
    with engine.connect() as conn:
        event, = conn.execute(text("""
            SELECT actor_user_id,before_snapshot,after_snapshot FROM audit_events
            WHERE site_id=:site AND entity_type='work_orders' AND entity_id=:task AND action='confirm_instruction_change'
        """), {"site": ids["site"], "task": order["taskId"]}).mappings().all()
        assert event["actor_user_id"] == ids["chief"]
        assert event["before_snapshot"]["instructions"][0]["revision"] == 1
        assert event["after_snapshot"]["instructions"][0]["revision"] == 2
        assert event["after_snapshot"]["reason"] == command["reason"]
        assert conn.scalar(text("SELECT count(*) FROM work_reports WHERE work_order_id=:task"),
                           {"task": order["taskId"]}) == 0

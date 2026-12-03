"""Isolated PostgreSQL/private files; only the local model boundary is substituted."""
import asyncio
from contextlib import closing
from datetime import date
from uuid import uuid4

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from starlette.datastructures import Headers
from sqlalchemy import text

from app.integration.demo import demo_id
from app.security.sessions import COOKIE, authenticate, digest
from app.storage import safe_storage_path
from tests.backend.test_evidence_readiness import job, state, upload
from tests.backend.test_runtime_integration import PREFIX, image_bytes, login, runtime


@pytest.mark.parametrize("mode", ["ok", "access", "edited", "revoked", "unassigned", "v4", "unavailable"])
def test_draft_photo_advice_revalidates_without_changing_the_report(job, monkeypatch, mode):
    engine, app, task, attempt = job
    endpoint = f"{PREFIX}/tasks/{task}"
    advice = endpoint + "/draft-photo-advice"
    files = image_bytes(711)
    consumed = []
    monkeypatch.setenv("OLLAMA_VISION_MODEL", "test-vision:local")
    monkeypatch.setenv("OLLAMA_VISION_DIGEST", "sha256:" + "a" * 64)
    from ml_service.app.cv.local_vision import LocalVisionClient, ProviderFailure
    from app.schemas.maintenance import VisualAssessment

    def assess(model, model_request, item, data, phase):
        consumed.append((model_request, item, data, phase))
        if mode == "edited":
            reply = peer.put(endpoint + "/report", json=dict(expected_revision=revision, narrative="Новая правка", answers={}))
            assert reply.status_code == 200, reply.text
        elif mode == "revoked":
            with engine.begin() as conn:
                conn.execute(text("DELETE FROM fixrate_sessions WHERE token_hash=:token"),
                             dict(token=digest(author.cookies[COOKIE])))
        elif mode == "unassigned":
            with engine.begin() as conn:
                conn.execute(text("UPDATE work_assignments SET status='cancelled' WHERE work_order_id=:task"),
                             dict(task=task))
        return VisualAssessment(subject_matches_task="yes", same_subject="uncertain", comparable="uncertain",
                                before_description="Виден корпус", after_description="Не предоставлено",
                                visible_changes=[], concerns=[], recommended_actions=[], cannot_confirm=["Факт выполнения"],
                                conclusion="insufficient_evidence", summary="Виден корпус, маркировка не читается.")

    def check_model(_model):
        if mode == "unavailable":
            raise ProviderFailure("LOCAL_VISION_UNAVAILABLE")

    monkeypatch.setattr(LocalVisionClient, "check_model", check_model)
    monkeypatch.setattr(LocalVisionClient, "assess_single", assess)
    with closing(login(app, "executor")) as author, closing(login(app, "executor")) as peer:
        uploaded = upload(author, task, 1, "draft.png", files, "image/png")
        assert uploaded.status_code == 200, uploaded.text
        bundle = uploaded.json()
        photo = bundle["execution"]["photos"][0]["id"]
        if mode in ("ok", "v4"):
            # The newest stored frame must not replace the requested one.
            extra = upload(author, task, bundle["task"]["revision"], "another.png", image_bytes(712), "image/png")
            assert extra.status_code == 200, extra.text
            bundle = extra.json()
        revision = bundle["task"]["revision"]
        command = dict(expected_revision=revision, execution_id=str(attempt), photo_id=photo)
        before = state(engine, task)

        if mode == "access":
            with closing(TestClient(app)) as anonymous, closing(login(app, "engineer")) as engineer:
                assert anonymous.post(advice, json=command).status_code == 401
                assert engineer.post(advice, json=command).status_code == 403
            assert author.post(advice, json=dict(command, photo_id=str(uuid4()))).status_code == 404
            assert author.post(advice, json=dict(command, execution_id=str(uuid4()))).status_code == 409
            assert author.post(advice, json=dict(command, provider="aitunnel")).status_code == 422
            with engine.connect() as conn:
                key = conn.scalar(text("SELECT storage_key FROM evidence_files WHERE evidence_file_id=:id"), dict(id=photo))
            safe_storage_path(app.state.settings.photo_storage_root, key).unlink()
            assert author.post(advice, json=command).status_code == 422
            with engine.begin() as conn:
                conn.execute(text("UPDATE work_reports SET submitted_by=:other WHERE work_report_id=:report"),
                             dict(other=demo_id("engineer"), report=attempt))
            assert author.post(advice, json=command).status_code == 403
            assert not consumed and state(engine, task) == before
            return

        readiness = f"/api/v1/assistant/workspace/tasks/{task}/acceptance-evidence"
        params = dict(expected_revision=revision, execution_id=str(attempt))
        initial_readiness = author.get(readiness, params=params).json()
        assert not initial_readiness["submission_ready"]
        if mode == "v4":
            from app.assistant.tool_agent_tools import ToolSession

            headers = {"cookie": "; ".join(f"{k}={v}" for k, v in author.cookies.items()),
                       "x-csrf-token": author.headers["X-CSRF-Token"]}
            request = Request(dict(type="http", method="GET", path=advice, headers=Headers(headers).raw))
            with app.state.factory() as session:
                principal = authenticate(request, session)
            tools = ToolSession(app, principal, {"subject_task_id": task}, uuid4(), headers, [],
                                local_date=date.today(), question="Проверь этот кадр в черновике")
            assert "inspect_draft_photo" in tools.definition
            result = asyncio.run(tools.dispatch("inspect_draft_photo", dict(task_id=str(task), **command)))
            assert "Виден корпус, маркировка не читается." in result.final_answer
            assert tools.scope["tasks"] == {str(task)} and tools.proposal is None
        else:
            response = author.post(advice, json=command)
            assert response.status_code == {
                "ok": 200, "edited": 409, "revoked": 401, "unassigned": 404, "unavailable": 200,
            }[mode], response.text
        if mode == "unavailable":
            assert not consumed
            assert response.json()["status"] == "unavailable"
            assert response.json()["errorCode"] == "LOCAL_VISION_UNAVAILABLE"
            assert response.json()["observation"] is None
        else:
            assert len(consumed) == 1
            request, item, analysed_bytes, phase = consumed.pop()
            assert request.report.state == "draft" and request.report.submitted_at is None
            assert [str(row.photo_id) for row in request.photos] == [photo]
            assert str(item.checklist_item_id) == str(demo_id("runtime-checklist"))
            assert analysed_bytes == files and phase == "before"
        if mode == "ok":
            data = response.json()
            assert data["scope"] == "draft_advice" and data["taskRevision"] == revision
            assert data["photoId"] == photo and data["executionId"] == str(attempt)
            assert data["status"] == "uncertain" and data["observation"] == "Виден корпус, маркировка не читается."
            assert "classification" not in data and "decision" not in data
        if mode in ("ok", "v4", "unavailable"):
            assert author.get(readiness, params=params).json() == initial_readiness
            assert author.get(PREFIX + f"/ui/tasks/{task}").json()["photoAnalysisStatus"] == "not_requested"
        elif mode in ("edited", "revoked", "unassigned"):
            assert "маркировка не читается" not in response.text
        current = state(engine, task)
        expected = (("in_progress", revision + 1), before[1], before[2] + 1) if mode == "edited" else before
        assert current == expected
        with engine.connect() as conn:
            report = conn.execute(text("SELECT status,submitted_at FROM work_reports WHERE work_report_id=:report"),
                                  dict(report=attempt)).one()
            assert report == ("draft", None)
            for table in ("ai_quality_checks", "acceptance_reviews", "maintenance_notifications"):
                assert conn.scalar(text(f"SELECT count(*) FROM {table} WHERE work_order_id=:task"), {"task": task}) == 0

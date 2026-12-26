"""Unit tests for Issue #29 previous-order replacement logic (runnable without PG 18)."""
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException

from app.integration.training_order_replacement import (
    cancel_unstarted_training_orders,
    classify_previous_order,
    format_blocking_orders_message,
    format_foreign_conflict_message,
    format_replace_confirmation_message,
    public_previous_orders,
    summarize_previous_orders,
)
from app.integration.training_plans import TrainingCommand, _change
from app.scheduling.training_plan import basis_sha256


def test_classify_previous_order_distinguishes_replaceable_and_blocking():
    base = {
        "work_order_id": uuid4(),
        "status": "assigned",
        "started_at": None,
        "completed_at": None,
        "has_reports": False,
        "non_assigned_assignments": False,
    }
    assert classify_previous_order(base) == (True, None)

    for bad_patch in (
        {"status": "in_progress"},
        {"status": "in_review"},
        {"status": "rework"},
        {"status": "completed"},
        {"started_at": datetime.now(timezone.utc)},
        {"completed_at": datetime.now(timezone.utc)},
        {"has_reports": True},
        {"non_assigned_assignments": True},
    ):
        ok, reason = classify_previous_order({**base, **bad_patch})
        assert ok is False
        assert reason


def test_summarize_and_public_previous_orders_strips_internal_ids():
    a1, a2 = uuid4(), uuid4()
    w1, w2, w3 = uuid4(), uuid4(), uuid4()
    summary = summarize_previous_orders(
        [
            {
                "work_order_id": w1,
                "status": "assigned",
                "started_at": None,
                "completed_at": None,
                "has_reports": False,
                "non_assigned_assignments": False,
                "book_version": 1,
                "source_analysis_id": a1,
                "order_code": "НР-1",
            },
            {
                "work_order_id": w2,
                "status": "in_progress",
                "started_at": datetime.now(timezone.utc),
                "completed_at": None,
                "has_reports": False,
                "non_assigned_assignments": True,
                "book_version": 2,
                "source_analysis_id": a2,
                "order_code": "НР-2",
            },
            {
                "work_order_id": w3,
                "status": "assigned",
                "started_at": None,
                "completed_at": None,
                "has_reports": True,
                "non_assigned_assignments": False,
                "book_version": 2,
                "source_analysis_id": a2,
                "order_code": "НР-3",
            },
        ],
        book_id="book-1",
        current_version=3,
    )
    assert summary["count"] == 3
    assert summary["replaceable"] == 1
    assert summary["blocking"] == 2
    assert summary["replaceable_ids"] == [w1]
    assert summary["version"] == 2
    assert summary["analysis_id"] == str(a2)

    pub = public_previous_orders(summary)
    assert "replaceable_ids" not in pub
    assert set(pub) == {"count", "replaceable", "blocking", "version", "analysis_id", "blocking_orders"}
    assert [b["code"] for b in pub["blocking_orders"]] == ["НР-2", "НР-3"]


def test_messages_avoid_cross_site_leakage_and_include_details():
    zone = ZoneInfo("Europe/Moscow")
    s = datetime(2027, 1, 5, 5, 0, tzinfo=timezone.utc)
    e = datetime(2027, 1, 5, 6, 0, tzinfo=timezone.utc)

    same_site_msg = format_foreign_conflict_message(
        worker_name="Иванов И.И.",
        start_at=s,
        end_at=e,
        same_site=True,
        order_code="MANUAL-001",
        order_title="Внеплановый ремонт",
        zone=zone,
    )
    assert "Иванов И.И." in same_site_msg
    assert "MANUAL-001" in same_site_msg
    assert "05.01.2027 08:00–09:00" in same_site_msg

    other_site_msg = format_foreign_conflict_message(
        worker_name="Иванов И.И.",
        start_at=s,
        end_at=e,
        same_site=False,
        order_code="SECRET-999",
        order_title="Чужой объект",
        zone=zone,
    )
    assert "SECRET-999" not in other_site_msg
    assert "Чужой объект" not in other_site_msg
    assert "05.01.2027 08:00–09:00" in other_site_msg

    confirm_msg = format_replace_confirmation_message(173, 1)
    assert "173" in confirm_msg and "v1" in confirm_msg
    block_msg = format_blocking_orders_message([{"code": "НР-001", "status": "in_progress", "reason": "статус «в работе»"}], 1)
    assert "НР-001" in block_msg and "v1" in block_msg


def test_replace_previous_orders_flag_rejected_with_422_on_non_assign_actions():
    calendar = {
        "sha256": "a" * 64,
        "month": "2027-01",
        "timezone": "Europe/Moscow",
        "capacity": 880,
        "reserve": 440,
        "workers": [{"slot": 1, "name": "Иванов"}],
        "days": [{"day": 1, "date": "2027-01-01"}],
        "tasks": [],
        "excluded": [],
    }
    old_draft = {
        "revision": 1,
        "state": "draft",
        "action": "calculate",
        "jobs": [],
        "loads": [0],
        "order_count": 0,
        "unplaced": [],
        "basis_sha256": basis_sha256(calendar),
    }
    for action in ("calculate", "approve"):
        cmd = TrainingCommand(
            action=action,
            expected_revision=1,
            request_id=uuid4(),
            replace_previous_orders=True,
        )
        with pytest.raises(HTTPException) as exc:
            _change(calendar, old_draft, cmd, uuid4())
        assert exc.value.status_code == 422


def test_cancel_unstarted_training_orders_executes_updates_and_audits(monkeypatch):
    executed = []
    audited = []

    class FakeSession:
        def execute(self, stmt, params=None):
            executed.append((str(stmt), params))

    monkeypatch.setattr(
        "app.integration.training_order_replacement._audit",
        lambda v, entity, eid, action, payload: audited.append((entity, eid, action, payload)),
    )
    fake_v = SimpleNamespace(session=FakeSession(), principal=SimpleNamespace(site_id=uuid4()))

    assert cancel_unstarted_training_orders(
        fake_v, [], audit_action="training_superseded", audit_payload_builder=lambda wid: {}
    ) == 0
    assert not executed and not audited

    ids = [uuid4(), uuid4()]
    count = cancel_unstarted_training_orders(
        fake_v,
        ids,
        audit_action="training_superseded",
        audit_payload_builder=lambda wid: {"wid": str(wid)},
    )
    assert count == 2
    assert len(executed) == 2
    assert "UPDATE work_assignments SET status='cancelled'" in executed[0][0]
    assert "UPDATE work_orders SET status='cancelled'" in executed[1][0]
    assert len(audited) == 2
    assert all(a[0] == "work_orders" and a[2] == "training_superseded" for a in audited)

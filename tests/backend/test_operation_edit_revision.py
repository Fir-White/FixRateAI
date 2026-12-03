"""Operation registry writes must not overwrite a newer version of the metadata."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from tests.backend.test_management import managed
from tests.backend.test_runtime_integration import PREFIX, runtime


@pytest.fixture
def draft_operation(managed):
    _, _, admin, _, ids = managed
    chief = admin.chief
    operation = {
        "code": f"EDIT-{uuid4().hex[:8]}", "title": "Проверка журнала", "maintenance_type": "ТО2",
        "instructions": "Сверить старую запись.", "crew_size": 1, "raw_norm_value": None,
        "source_ref": "test-operation-revision", "data_origin": "synthetic_demo",
        "norm_unit": "unconfirmed", "checklist": [
            {"text": "Записать результат", "answer_kind": "boolean", "visual_verifiability": "not_verifiable"},
        ],
    }
    created = chief.post(f"{PREFIX}/operations", params={"system_id": str(ids["system"])}, json=operation)
    assert created.status_code == 201, created.text
    row = created.json()
    endpoint = f"{PREFIX}/operations/{row['operation_id']}"
    return managed, operation, row, endpoint


@pytest.mark.parametrize("action", ["edit", "retire"])
def test_stale_operation_command_cannot_overwrite_newer_metadata(draft_operation, action):
    (_, _, admin, _, _), operation, row, endpoint = draft_operation
    chief = admin.chief
    baseline_revision = row.get("revision", row["version"])
    changed = chief.patch(endpoint, json=dict(operation, expected_revision=baseline_revision,
                                             instructions="Сверить актуальную запись."))
    assert changed.status_code == 200, changed.text

    if action == "edit":
        stale = chief.patch(endpoint, json=dict(operation, expected_revision=baseline_revision,
                                               instructions="Перезаписать устаревшим текстом."))
    else:
        stale = chief.delete(endpoint, params={"expected_revision": baseline_revision})
    assert stale.status_code == 409, stale.text
    saved = chief.get(endpoint).json()
    assert saved["version"] == row["version"]
    assert saved["revision"] == baseline_revision + 1
    assert saved["instructions"] == "Сверить актуальную запись."
    assert saved["status"] == "draft"


def test_two_concurrent_writers_cannot_both_apply_the_same_operation_revision(draft_operation):
    (_, app, admin, _, _), operation, row, endpoint = draft_operation
    chief = admin.chief
    headers = {"X-CSRF-Token": chief.headers["X-CSRF-Token"]}
    cookies = dict(chief.cookies)
    gate = Barrier(2, timeout=10)

    def edit(description):
        with closing(TestClient(app, cookies=cookies, headers=headers)) as client:
            gate.wait()
            return client.patch(endpoint, json=dict(
                operation, expected_revision=row["revision"], instructions=description,
            ))

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(edit, ["Из первого окна.", "Из второго окна."]))
    assert sorted(r.status_code for r in responses) == [200, 409]
    winner = next(r.json() for r in responses if r.status_code == 200)
    saved = chief.get(endpoint).json()
    assert saved["revision"] == row["revision"] + 1
    assert saved["instructions"] == winner["instructions"]

"""DB representation must be readable by the strict calendar policy DTO."""
import json

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.backend.test_management import managed
from tests.backend.test_runtime_integration import runtime
from tests.backend.test_registry import equipment, install


@pytest.mark.parametrize("field", ["count", "format_version"])
def test_calendar_sql_rejects_float_representation_for_strict_integer_fields(managed, field):
    engine, _, admin, _, ids=managed
    item=install(admin, equipment(admin, ids), resource_limit=None, resource_basis=None)
    policy=dict(format_version=1, unit="month", count=1, anchor_on=None, month_end_rule="clip")
    policy[field]=1.0
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(text("""UPDATE equipment_components SET calendar_resource=CAST(:policy AS jsonb),
                resource_basis='TEST ONLY SQL policy' WHERE site_id=:site AND component_id=:part"""),
                dict(policy=json.dumps(policy), site=ids["site"], part=item["component_id"]))

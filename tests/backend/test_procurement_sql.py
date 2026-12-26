"""Restrictive version FK, unique history and explicit money at the SQL boundary."""
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.backend.test_procurement_api import setup_sheet,put
from tests.backend.test_procurement_estimate import command
from tests.backend.test_management import managed
from tests.backend.test_runtime_integration import runtime


@pytest.mark.parametrize("mutation",[
    "UPDATE procurement_sheets SET plan_revision=2 WHERE sheet_id=:id",
    "UPDATE procurement_sheets SET revision=0 WHERE sheet_id=:id",
    "UPDATE procurement_line_versions SET quantity=0 WHERE sheet_id=:id",
    "UPDATE procurement_line_versions SET quantity='NaN'::numeric WHERE sheet_id=:id",
    "UPDATE procurement_line_versions SET unit_price='NaN'::numeric WHERE sheet_id=:id",
    "UPDATE procurement_line_versions SET unit_price=NULL WHERE sheet_id=:id",
    "UPDATE procurement_line_versions SET price_basis=' ' WHERE sheet_id=:id",
    "UPDATE procurement_line_versions SET purchase_day=NULL WHERE sheet_id=:id",
    "UPDATE procurement_line_versions SET lead_time_months=-1 WHERE sheet_id=:id",
    "UPDATE procurement_line_versions SET source_snapshot='[]'::jsonb WHERE sheet_id=:id",
    "UPDATE procurement_command_receipts SET response_snapshot='[]'::jsonb WHERE sheet_id=:id",
    "DELETE FROM planning_draft_versions WHERE draft_id=:draft AND revision=1",
])
def test_invalid_or_destructive_updates_leave_original_demand_unchanged(managed,mutation):
    engine,_,_,_,_=managed
    admin,_,record,path,source=setup_sheet(managed)
    response=put(admin.chief,path,command(source=source))
    assert response.status_code==200,response.text
    snapshot=admin.chief.get(path).json()
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(text(mutation),dict(id=response.json()["sheet_id"],draft=record["draft_id"]))
    assert admin.chief.get(path).json()==snapshot

"""Independent read-only oracle for the two browser-created physical instances."""
import json
import os
import sys
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import make_url
from app.db.session import make_engine


def main():
    url=os.environ['FIXRATE_REMINDER_TEST_DB']
    parsed=make_url(url)
    if parsed.host!='127.0.0.1' or parsed.database!='fixrate_test_browser' or parsed.port is None:
        raise ValueError('Only the disposable verify_web database is allowed')
    equipment=UUID(sys.argv[1])
    engine=make_engine(url)
    try:
        with engine.connect() as conn:
            rows=conn.execute(text("""SELECT * FROM equipment_components WHERE equipment_id=:equipment
                ORDER BY removed_on NULLS LAST"""),dict(equipment=equipment)).mappings().all()
            assert len(rows)==2
            old,new=rows
            assert old['revision']==3 and new['revision']==1
            assert old['removed_on'] is not None and new['removed_on'] is None
            assert old['replaced_by_component_id']==new['component_id'] and new['replacement_source_component_id']==old['component_id']
            receipts=conn.execute(text("""SELECT * FROM component_lifecycle_commands
                WHERE (operation='install' AND equipment_id=:equipment)
                OR (operation='replace' AND old_component_id=:old) ORDER BY operation"""),
                dict(equipment=equipment,old=old['component_id'])).mappings().all()
            assert len(receipts)==2 and [r['operation'] for r in receipts]==['install','replace']
            assert receipts[0]['response_status']==201 and receipts[1]['response_status']==200
            assert receipts[0]['response_snapshot']['component_id']==str(old['component_id'])
            assert receipts[1]['response_snapshot']['installed']['component_id']==str(new['component_id'])
            assert old['calendar_resource']==receipts[0]['response_snapshot']['calendar_resource']
            assert new['calendar_resource']==receipts[1]['response_snapshot']['installed']['calendar_resource']
            readings=conn.execute(text("""SELECT component_id,photo_key FROM component_usage_readings
                WHERE site_id=:site AND component_id=ANY(:parts)"""),
                dict(site=old['site_id'],parts=[old['component_id'],new['component_id']])).mappings().all()
            assert len(readings)==1 and readings[0]['component_id']==old['component_id'] and readings[0]['photo_key']
            linked=conn.scalar(text("SELECT count(*) FROM work_order_equipment WHERE equipment_id=:equipment"),dict(equipment=equipment))
            print(json.dumps(dict(components=2,active=1,removed=1,receipts=len(receipts),readings=len(readings),photos=1,linked_orders=linked)))
    finally:engine.dispose()


if __name__=='__main__':main()

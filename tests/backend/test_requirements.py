"""A bounded common ledger, real source scope, and no live-schedule writes."""
from contextlib import closing
from calendar import monthrange
from datetime import date,datetime,timezone
from decimal import Decimal
import json
from uuid import uuid4
from zoneinfo import ZoneInfo
import pytest
from sqlalchemy import text,event
from app.scheduling.generator import generate_binding_period
from app.scheduling.schemas import SchedulingBinding
from app.scheduling.recurrence import occurrence_pairs
from app.schemas.maintenance import CalendarPattern
from tests.backend.test_scheduling import payload,event as accepted_event
from tests.backend.test_management import managed,equipment,config,join
from tests.backend.test_runtime_integration import runtime,login,PREFIX
from tests.backend.test_draft_plans import prepare

PATH=PREFIX+'/planning-requirements/preview'
YEAR=dict(starts_on='2027-01-01',ends_on='2027-12-31')

def setup_rule(managed,**changes):
    _,_,admin,_,ids=managed;eq=equipment(admin,ids)
    response=admin.chief.post(PREFIX+f"/equipment/{eq['equipment_id']}/service-configurations",json=config(date(2027,1,10),**changes))
    assert response.status_code==201,response.text
    return admin,eq,response.json()

@pytest.mark.parametrize('frequency',['day','week','month','quarter','year','yearly_count','dates'])
def test_period_keeps_the_seven_calendar_semantics_and_stable_source_dates(frequency):
    data=payload();pattern=dict(frequency=frequency,anchor_date='2027-01-01',interval=1,weekend_policy='none')
    if frequency=='yearly_count':pattern['count_per_year']=5
    if frequency=='dates':pattern['dates']=['2027-01-05','2027-12-17']
    data['bindings'][0]['rule'].update(kind='calendar_pattern',interval=None,calendar_unit=None,anchor_date=None,basis=None,
        yearly_count=None,explicit_dates=[],pattern=pattern)
    binding=SchedulingBinding.model_validate_json(json.dumps(data['bindings'][0]))
    start,end=date(2027,1,1),date(2027,12,31);now=datetime(2026,12,1,tzinfo=timezone.utc)
    result=generate_binding_period(binding,start,end,now,ZoneInfo('UTC'))[0]
    expected=occurrence_pairs(CalendarPattern.model_validate_json(json.dumps(pattern)),start,end)
    assert [(x.occurrence.source_date,x.occurrence.occurrence_date) for x in result.occurrences]==expected
    assert result==generate_binding_period(binding,start,end,now,ZoneInfo('UTC'))[0]

def test_period_completion_basis_keeps_only_one_actual_next_due_and_ignores_future_acceptance():
    data=payload(calendar_unit='month',interval=3,basis='after_accepted_completion')
    data['bindings'][0]['accepted_events']=[accepted_event('2026-10-31T09:00:00+05:00','2026-11-02T09:00:00+05:00'),
        accepted_event('2027-01-30T09:00:00+05:00','2027-02-01T09:00:00+05:00')]
    binding=SchedulingBinding.model_validate_json(json.dumps(data['bindings'][0]))
    result=generate_binding_period(binding,date(2027,1,1),date(2027,12,31),datetime(2026,12,1,tzinfo=timezone.utc),ZoneInfo('Asia/Yekaterinburg'))[0]
    assert [x.occurrence.occurrence_date for x in result.occurrences]==[date(2027,1,31)]
    assert 'HISTORY_AFTER_CUTOFF_IGNORED' in result.warnings

def test_common_ledger_combines_catalog_and_active_rules_without_touching_schedule(managed):
    engine,_,_,_,ids=managed;admin,eq,_,_,_,catalog=prepare(managed)
    rule_asset=equipment(admin,ids|dict(marker=ids['marker']+'-rules'))
    configured=admin.chief.post(PREFIX+f"/equipment/{rule_asset['equipment_id']}/service-configurations",json=config(date(2027,2,15)))
    assert configured.status_code==201,configured.text
    tables=('schedule_plans','schedule_entries','work_orders','work_assignments','planning_draft_versions','draft_publication_proposals')
    with engine.connect() as c:before={t:c.scalar(text(f'SELECT count(*) FROM {t} WHERE site_id=:site'),ids) for t in tables}
    body=YEAR|dict(catalog=catalog);response=admin.post(PATH,json=body)
    assert response.status_code==200,response.text
    data=response.json();assert data['summary']['total']==2 and data['summary']['source_counts']==dict(regulation=1,catalog=1)
    assert Decimal(data['summary']['known_person_hours'])==5 and Decimal(data['summary']['total_person_hours'])==5
    assert data['summary']['selected_catalog_rows']==1 and data['summary']['unselected_catalog_rows']==216
    assert {x['source_kind'] for x in data['items']}=={'regulation','catalog'}
    assert data['source_sha256']==admin.post(PATH,json=body|dict(q='pump',offset=0)).json()['source_sha256']
    assert not data['ready_for_real_plan']
    with engine.connect() as c:assert before=={t:c.scalar(text(f'SELECT count(*) FROM {t} WHERE site_id=:site'),ids) for t in tables}


def test_confirmed_quarterly_requirements_are_identical_in_year_and_month_reads(managed):
    anchor = date(2027, 1, 1)
    admin, _, configured = setup_rule(managed, valid_from=anchor.isoformat(), pattern=dict(
        frequency='quarter', anchor_date=anchor.isoformat(), quarter_policy='calendar_edge',
        period_edge='start', weekend_policy='none', excluded_dates=['2027-04-01'],
    ))
    scope = dict(binding_ids=[configured['binding_id']])

    def preview(period):
        response = admin.post(PATH, json=period | scope)
        assert response.status_code == 200, response.text
        return response.json()['items']

    annual = preview(YEAR)
    monthly = [item for month in range(1, 13) for item in preview(dict(
        starts_on=date(2027, month, 1).isoformat(),
        ends_on=date(2027, month, monthrange(2027, month)[1]).isoformat(),
    ))]
    assert [item['source_date'] for item in annual] == ['2027-01-01', '2027-07-01', '2027-10-01']
    assert monthly == annual


def test_source_month_projection_keeps_transferred_deadline_and_pins_snapshot(managed):
    day='2027-01-31'  # Sunday; explicitly transferred to Monday in this fixture.
    admin,_,configured=setup_rule(managed,valid_from=day,pattern=dict(
        frequency='dates',anchor_date=day,dates=[day],weekend_policy='next_workday',
    ))
    body=YEAR|dict(binding_ids=[configured['binding_id']])
    annual=admin.post(PATH,json=body).json()
    assert annual['items'][0]['source_date']==day and annual['items'][0]['due_date']=='2027-02-01'
    assert [(row['month'],row['requirements']) for row in annual['source_months']]==[('2027-01',1)]
    assert [(row['month'],row['requirements']) for row in annual['months']]==[('2027-02',1)]
    invocation=body|dict(expected_source_sha256=annual['source_sha256'])
    january=admin.post(PATH,json=invocation|dict(source_month='2027-01')).json()
    assert january['items']==annual['items'] and january['source_sha256']==annual['source_sha256']
    february=admin.post(PATH,json=invocation|dict(source_month='2027-02')).json()
    assert february['items']==[] and february['summary']==annual['summary']
    assert admin.post(PATH,json=invocation|dict(source_month='2027-13')).status_code==422
    response=admin.post(PATH,json=invocation|dict(source_month='2027-01',expected_source_sha256='0'*64))
    assert response.status_code==409


def test_year_boundary_transfer_keeps_three_distinct_source_dates(managed):
    dates=['2028-12-30','2028-12-31','2029-01-01']
    admin,_,configured=setup_rule(managed,valid_from=dates[0],pattern=dict(
        frequency='dates',anchor_date=dates[0],dates=dates,weekend_policy='next_workday',
    ))
    scope=dict(starts_on=dates[0],ends_on=dates[-1],binding_ids=[configured['binding_id']])
    response=admin.post(PATH,json=scope)
    assert response.status_code==200,response.text
    data=response.json()
    assert sorted((row['source_date'],row['due_date']) for row in data['items'])==[(day,dates[-1]) for day in dates]
    assert len({row['requirement_id'] for row in data['items']})==3
    assert [(row['month'],row['requirements']) for row in data['source_months']]==[('2028-12',2),('2029-01',1)]
    assert [(row['month'],row['requirements']) for row in data['months']]==[('2029-01',3)]


@pytest.mark.parametrize("year,total,february,hours", [(2027,730,56,1095),(2028,732,58,1098)])
def test_confirmed_daily_slots_are_a_complete_read_only_ledger(managed, year, total, february, hours):
    engine,_,_,_,ids=managed
    start=f'{year}-01-01'
    admin,_,configured=setup_rule(managed,valid_from=start,norm_value="1.50",executions_per_day=2,pattern=dict(
        frequency='day',anchor_date=start,interval=1,weekend_policy='none',
    ))
    assert configured['executions_per_day']==2
    scope=dict(binding_ids=[configured['binding_id']])

    def pages(start, end):
        body=dict(scope,starts_on=start,ends_on=end)
        first=admin.post(PATH,json=body)
        assert first.status_code==200,first.text
        data=first.json()
        items=data['items']
        for offset in range(25,data['total'],25):
            page=admin.post(PATH,json=dict(body,offset=offset)).json()
            assert page['source_sha256']==data['source_sha256']
            items.extend(page['items'])
        return data,items

    result,annual=pages(start,f'{year}-12-31')
    assert result['summary']['complete'] and len(annual)==total
    assert Decimal(result['summary']['total_person_hours'])==hours
    assert {item['execution_slot'] for item in annual}=={1,2}
    assert len({item['requirement_id'] for item in annual})==total
    monthly=[]
    for month in range(1,13):
        _,items=pages(f'{year}-{month:02}-01',f'{year}-{month:02}-{monthrange(year,month)[1]:02}')
        if month==1:assert len(items)==62
        if month==2:assert len(items)==february
        monthly.extend(items)
    assert annual==monthly
    with engine.connect() as conn:
        assert not conn.scalar(text('SELECT count(*) FROM schedule_entries WHERE site_id=:site'),ids)


def test_unconfirmed_daily_count_is_not_read_as_one_or_as_multiple_slots(managed):
    engine,_,_,_,ids=managed
    admin,_,configured=setup_rule(managed,pattern=dict(frequency='day',anchor_date='2027-01-01',weekend_policy='none'))
    with engine.begin() as conn:
        conn.execute(text("""UPDATE maintenance_rules SET occurrences_per_period=2
            WHERE site_id=:site AND maintenance_rule_id=(SELECT maintenance_rule_id FROM rule_equipment
                WHERE site_id=:site AND binding_id=:binding)"""),dict(ids,binding=configured['binding_id']))
    data=admin.post(PATH,json=YEAR|dict(binding_ids=[configured['binding_id']])).json()
    assert data['summary']['total']==0 and not data['summary']['complete']
    assert 'EXECUTION_SLOTS_UNCONFIRMED' in {issue['code'] for issue in data['issues']}


def test_existing_slot_two_does_not_discharge_slot_one(managed):
    engine,_,_,_,ids=managed
    day='2027-01-10'
    admin,_,configured=setup_rule(managed,pattern=dict(frequency='day',anchor_date=day,weekend_policy='none'))
    binding=configured['binding_id']
    body=dict(starts_on=day,ends_on=day,binding_ids=[binding])
    keys=dict(ids,binding=binding,plan=uuid4(),entry=uuid4(),task=uuid4(),day=day)
    with engine.begin() as conn:
        keys['rule']=conn.scalar(text('SELECT maintenance_rule_id FROM rule_equipment WHERE site_id=:site AND binding_id=:binding'),keys)
        conn.execute(text("""UPDATE maintenance_rules SET occurrences_per_period=2,
            schedule_parameters=schedule_parameters || jsonb_build_object('executions_per_day',2)
            WHERE site_id=:site AND maintenance_rule_id=:rule"""),keys)
    first=admin.post(PATH,json=body).json()
    slots={item['execution_slot']:item for item in first['items']}
    assert set(slots)=={1,2}
    keys['occurrence']=slots[2]['requirement_id']
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO schedule_plans(schedule_plan_id,site_id,period_year,period_month,created_by)
            VALUES (:plan,:site,2027,1,:user)"""),keys)
        conn.execute(text("""INSERT INTO schedule_entries(schedule_entry_id,site_id,system_id,schedule_plan_id,
            maintenance_rule_id,binding_id,planned_date,source_date,regulatory_deadline_on,regulatory_deadline_at,source_occurrence_id,execution_slot)
            VALUES (:entry,:site,:system,:plan,:rule,:binding,:day,:day,:day,'2027-01-11T00:00:00Z',:occurrence,2)"""),keys)
        conn.execute(text("""INSERT INTO work_orders(work_order_id,site_id,system_id,maintenance_rule_id,schedule_entry_id,
            status,required_people_snapshot,norm_hours_snapshot) VALUES (:task,:site,:system,:rule,:entry,'draft',2,2)"""),keys)
    replay=admin.post(PATH,json=body).json()
    slots={item['execution_slot']:item for item in replay['items']}
    assert slots[1]['state']=='new' and not slots[1]['task_ids']
    assert slots[2]['state']=='existing' and slots[2]['task_ids']==[str(keys['task'])]
    with engine.begin() as conn:
        conn.execute(text('UPDATE schedule_entries SET execution_slot=1 WHERE site_id=:site AND schedule_entry_id=:entry'),keys)
    corrupt=admin.post(PATH,json=body).json()
    assert {item['state'] for item in corrupt['items']}=={'review'}
    with engine.begin() as conn:
        conn.execute(text('UPDATE schedule_entries SET binding_id=NULL,execution_slot=2 WHERE site_id=:site AND schedule_entry_id=:entry'),keys)
    orphan=admin.post(PATH,json=body).json()
    slots={item['execution_slot']:item for item in orphan['items']}
    assert slots[1]['state']=='new'
    assert slots[2]['state']=='review' and slots[2]['task_ids']==[]


def test_legacy_generation_cannot_issue_partial_month_with_multislot_policy(managed):
    engine,_,admin,login_worker,ids=managed
    _,_,single=setup_rule(managed)
    asset=equipment(admin,ids|dict(marker=ids['marker']+'-multi'))
    day=date(2027,1,10)
    configured=admin.chief.post(f"{PREFIX}/equipment/{asset['equipment_id']}/service-configurations",json=config(day,code='DAILY-SLOTS',pattern=dict(
        frequency='day',anchor_date=day.isoformat(),interval=1,weekend_policy='none',
    )))
    assert configured.status_code==201,configured.text
    with engine.begin() as conn:
        conn.execute(text("""UPDATE maintenance_rules SET occurrences_per_period=2,
            schedule_parameters=schedule_parameters || jsonb_build_object('executions_per_day',2)
            WHERE site_id=:site AND maintenance_rule_id=(SELECT maintenance_rule_id FROM rule_equipment
                 WHERE site_id=:site AND binding_id=:binding)"""),dict(ids,binding=configured.json()['binding_id']))
    _,address=join(managed,'dispatcher')
    with closing(login_worker(address)) as dispatcher:
        preview=dispatcher.get(PREFIX+'/ui/calendar/preview?year=2027&month=1').json()
        assert any(item['bindingId']==single['binding_id'] for item in preview['items'])
        assert any(row['code']=='MULTISLOT_RELEASE_UNSUPPORTED' for row in preview['diagnostics'])
        result=dispatcher.post(PREFIX+'/calendar/generate',json=dict(year=2027,month=1,
            preview_token=preview['generationToken'],idempotency_key=str(uuid4())))
        assert result.status_code==409 and 'MULTISLOT_RELEASE_UNSUPPORTED' in result.json()['detail']
    with engine.connect() as conn:
        for table in ('schedule_plans','schedule_entries','work_orders','work_assignments','planning_runs'):
            assert not conn.scalar(text(f'SELECT count(*) FROM {table} WHERE site_id=:site'),ids)


def test_legacy_plan_approval_rechecks_membership_before_the_catalog_lock(managed):
    engine,_,admin,_,ids=managed
    keys=dict(ids,plan=uuid4())
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO schedule_plans(schedule_plan_id,site_id,period_year,period_month,created_by)
            VALUES (:plan,:site,2027,1,:user)"""),keys)
    revoked=False

    def revoke_before_first_write_lock(conn,cursor,statement,parameters,context,many):
        nonlocal revoked
        if revoked or not ('FROM users' in statement and 'FOR SHARE' in statement
                           or 'FROM schedule_plans' in statement and 'FOR UPDATE' in statement):
            return
        revoked=True
        with engine.begin() as other:
            other.execute(text("UPDATE site_memberships SET is_active=false WHERE site_id=:site AND user_id=:chief"),keys)

    event.listen(engine,'before_cursor_execute',revoke_before_first_write_lock)
    try:
        result=admin.chief.post(PREFIX+f"/plans/{keys['plan']}/approve",json=dict(expected_revision=1,reason="TEST: stale role"))
    finally:
        event.remove(engine,'before_cursor_execute',revoke_before_first_write_lock)
    assert revoked and result.status_code==403,result.text
    with engine.connect() as conn:
        assert conn.scalar(text('SELECT status FROM schedule_plans WHERE site_id=:site AND schedule_plan_id=:plan'),keys)=='draft'
        assert not conn.scalar(text("""SELECT count(*) FROM audit_events WHERE site_id=:site AND entity_id=:plan AND action='approve'"""),keys)

def test_unapproved_or_missing_norm_is_unknown_not_zero_and_changes_the_snapshot(managed):
    engine,_,_,_,ids=managed;admin,_,configured=setup_rule(managed)
    before=admin.post(PATH,json=YEAR).json()
    with engine.begin() as c:c.execute(text('UPDATE maintenance_rules SET norm_hours=NULL WHERE site_id=:site'),ids)
    response=admin.post(PATH,json=YEAR);assert response.status_code==200,response.text
    data=response.json();assert data['summary']['total_person_hours'] is None and data['summary']['unknown_hours_count']==1
    assert any('Managed pump' in x['source_label'] for x in data['issues'])
    assert data['items'][0]['person_hours'] is None and data['source_sha256']!=before['source_sha256']
    with engine.begin() as c:c.execute(text("UPDATE maintenance_rules SET publication_status='draft' WHERE site_id=:site"),ids)
    data=admin.post(PATH,json=YEAR).json()
    assert data['summary']['total']==0 and not data['summary']['complete'] and data['summary']['total_person_hours'] is None
    assert 'RULE_UNCONFIRMED' in {x['code'] for x in data['issues']}

def test_roles_foreign_binding_horizon_and_no_client_history_injection(managed):
    _,app,admin,_,_=managed
    assert admin.post(PATH,json=YEAR).json()['summary']['total_person_hours'] is None
    with closing(login(app,'executor')) as executor:assert executor.post(PATH,json=YEAR).status_code==403
    assert admin.post(PATH,json=YEAR|dict(binding_ids=[str(uuid4())])).status_code==404
    assert admin.post(PATH,json=YEAR|dict(ends_on='2028-01-02')).status_code==422
    assert admin.post(PATH,json=YEAR|dict(as_of='2099-01-01T00:00:00Z')).status_code==422
    assert admin.post(PATH,json=YEAR|dict(include_regulations=False)).status_code==422

def test_paging_search_and_sql_count_do_not_scale_per_binding(managed):
    engine,_,_,_,ids=managed
    admin,_,_=setup_rule(managed,pattern=dict(frequency='day',anchor_date='2027-01-01',interval=1,weekend_policy='none'),
        valid_from='2027-01-01',maintenance_type='ТО1')
    statements=[]
    def count(conn,cursor,statement,parameters,context,many):
        if statement.lstrip().upper().startswith('SELECT'):statements.append(statement)
    event.listen(engine,'before_cursor_execute',count)
    try:response=admin.post(PATH,json=YEAR)
    finally:event.remove(engine,'before_cursor_execute',count)
    assert response.status_code==200,response.text
    data=response.json();assert data['total']==365 and len(data['items'])==25 and len(statements)<=22,len(statements)
    page=admin.post(PATH,json=YEAR|dict(offset=25)).json()
    assert data['items'][0]['requirement_id']!=page['items'][0]['requirement_id']
    assert data['summary']==page['summary'] and data['source_sha256']==page['source_sha256']
    assert admin.post(PATH,json=YEAR|dict(q='definitely missing')).json()['total']==0

def history_task(managed,binding_id,*,performed='2026-10-31T04:00:00+00:00',accepted='2026-11-02T04:00:00+00:00'):
    engine,_,_,_,ids=managed;task,report,plan,entry=uuid4(),uuid4(),uuid4(),uuid4()
    params=ids|dict(binding=binding_id,task=task,report=report,plan=plan,entry=entry,performed=performed,accepted=accepted)
    with engine.begin() as c:
        rule=c.scalar(text('SELECT maintenance_rule_id FROM rule_equipment WHERE binding_id=:binding'),params);params['rule']=rule
        c.execute(text("UPDATE equipment SET commissioned_on='2026-01-01' WHERE site_id=:site"),ids)
        c.execute(text("INSERT INTO schedule_plans(schedule_plan_id,site_id,period_year,period_month,created_by) VALUES (:plan,:site,2026,10,:user)"),params)
        c.execute(text("""INSERT INTO schedule_entries(schedule_entry_id,site_id,system_id,schedule_plan_id,maintenance_rule_id,binding_id,planned_date,source_date,regulatory_deadline_on,regulatory_deadline_at)
            VALUES (:entry,:site,:system,:plan,:rule,:binding,'2026-10-31','2026-10-31','2026-10-31','2026-11-01T00:00:00Z')"""),params)
        c.execute(text("""INSERT INTO work_orders(work_order_id,site_id,system_id,maintenance_rule_id,schedule_entry_id,status,required_people_snapshot,norm_hours_snapshot,completed_at)
            VALUES (:task,:site,:system,:rule,:entry,'completed',2,2,CAST(:performed AS timestamptz))"""),params)
        c.execute(text('''INSERT INTO work_order_equipment(site_id,system_id,work_order_id,equipment_id)
            SELECT site_id,system_id,:task,equipment_id FROM rule_equipment WHERE binding_id=:binding'''),params)
        c.execute(text("INSERT INTO work_reports(work_report_id,site_id,work_order_id,submitted_by,status) VALUES (:report,:site,:task,:user,'reviewed')"),params)
        c.execute(text("""INSERT INTO acceptance_reviews(site_id,work_order_id,work_report_id,reviewer_user_id,decision,reviewed_at,decision_context)
            VALUES (:site,:task,:report,:user,'accepted',CAST(:accepted AS timestamptz),jsonb_build_object('performed_at',CAST(:performed AS text)))"""),params)
    return task

def test_real_accepted_history_drives_only_the_next_rolling_requirement(managed):
    admin,_,configured=setup_rule(managed,pattern=dict(frequency='month',anchor_date='2026-11-30',interval=3,weekend_policy='none'),
        basis='after_accepted_completion',valid_from='2026-01-01')
    history_task(managed,configured['binding_id'])
    response=admin.post(PATH,json=YEAR);assert response.status_code==200,response.text
    data=response.json();assert data['summary']['total']==1 and data['items'][0]['due_date']=='2027-01-31'
    assert data['items'][0]['state']=='new' and '2026-10-31' in data['items'][0]['explanation']
    assert 'ROLLING_NEXT_OCCURRENCE_ONLY' in data['items'][0]['issues']

def test_saved_catalog_tasks_are_not_offered_again_even_when_interpretation_changes(managed):
    from tests.backend.test_publication import prepared,approve,publishing,PATH as PUBLICATIONS
    from tests.backend.test_catalog_decisions import write
    engine,_,_,_,ids=managed;admin,record,proposal,_,_=prepared(managed)
    proposal=approve(admin,proposal)
    assert admin.chief.post(PUBLICATIONS+proposal['proposal_id']+'/publish',json=publishing(proposal)).status_code==200
    with engine.connect() as c:
        input_data=c.scalar(text("SELECT source_snapshot->'input' FROM planning_draft_versions WHERE draft_id=:id AND revision=:rev"),dict(id=record['draft_id'],rev=record['revision']))
    body=YEAR|dict(include_regulations=False,catalog=input_data)
    data=admin.post(PATH,json=body).json()
    assert data['summary']['total']==1 and data['items'][0]['state']=='existing'
    assert Decimal(data['summary']['new_person_hours'])==0
    all_sources=admin.post(PATH,json=body|dict(include_regulations=True)).json()
    assert all_sources['summary']['binding_count']==0 and all_sources['summary']['total']==1
    old_id=data['items'][0]['requirement_id'];import_id=input_data['import_id'];row=input_data['row_numbers'][0]
    path=PREFIX+f'/catalog-imports/{import_id}/operations/{row}/decision'
    decision=admin.get(path).json()
    response=write(admin.chief,import_id,row,dict(decision['decision'],interpretation='EQUIPMENT_BATCH'),decision['revision'],True)
    assert response.status_code==200,response.text
    response=admin.post(PATH,json=body);assert response.status_code==200,response.text
    updated=response.json();assert updated['items'][0]['requirement_id']!=old_id
    assert updated['items'][0]['state']=='existing' and updated['items'][0]['task_ids']==data['items'][0]['task_ids']

def test_accepted_and_cancelled_entries_are_classified_without_reissuing_work(managed):
    engine,_,_,_,ids=managed
    admin,_,configured=setup_rule(managed,pattern=dict(frequency='dates',anchor_date='2026-10-31',dates=['2026-10-31'],weekend_policy='none'),valid_from='2026-01-01')
    task=history_task(managed,configured['binding_id'])
    body=dict(starts_on='2026-10-01',ends_on='2026-10-31')
    response=admin.post(PATH,json=body);assert response.status_code==200,response.text
    data=response.json();assert data['items'][0]['state']=='fulfilled' and data['items'][0]['task_ids']==[str(task)]
    assert Decimal(data['summary']['new_person_hours'])==0
    with engine.begin() as c:c.execute(text('DELETE FROM acceptance_reviews WHERE site_id=:site'),ids)
    data=admin.post(PATH,json=body).json();assert data['items'][0]['state']=='review'
    assert 'COMPLETION_NOT_ACCEPTED' in data['items'][0]['issues']
    with engine.begin() as c:c.execute(text("UPDATE work_orders SET status='cancelled' WHERE work_order_id=:id"),dict(id=task))
    data=admin.post(PATH,json=body).json();assert data['items'][0]['state']=='review' and data['items'][0]['task_ids']==[str(task)]

def test_select_budget_is_constant_for_one_and_thirty_one_bindings(managed):
    engine,_,_,_,ids=managed;admin,eq,configured=setup_rule(managed)
    def read():
        queries=[]
        def count(conn,cursor,statement,parameters,context,many):
            if statement.lstrip().upper().startswith('SELECT'):queries.append(statement)
        event.listen(engine,'before_cursor_execute',count)
        try:response=admin.post(PATH,json=YEAR)
        finally:event.remove(engine,'before_cursor_execute',count)
        assert response.status_code==200,response.text
        return response.json(),len(queries)
    first,small=read()
    with engine.begin() as c:
        for index in range(30):
            asset=uuid4()
            c.execute(text('''INSERT INTO equipment SELECT (jsonb_populate_record(NULL::equipment,to_jsonb(e)||CAST(:overrides AS jsonb))).*
                FROM equipment e WHERE e.equipment_id=:id'''),dict(id=eq['equipment_id'],overrides=json.dumps(dict(equipment_id=str(asset),asset_code=f'TEST-COMMON-{index}'))))
            c.execute(text('''INSERT INTO rule_equipment SELECT (jsonb_populate_record(NULL::rule_equipment,to_jsonb(b)||CAST(:overrides AS jsonb))).*
                FROM rule_equipment b WHERE b.binding_id=:id'''),dict(id=configured['binding_id'],overrides=json.dumps(dict(binding_id=str(uuid4()),equipment_id=str(asset)))))
    large,big=read()
    assert first['summary']['total']==1 and large['summary']['total']==31
    assert big==small and big<=22

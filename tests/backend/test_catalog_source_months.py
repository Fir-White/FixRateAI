"""A catalog window can cross a month without duplicating yearly obligations."""
from datetime import date
from uuid import uuid4,uuid5,UUID

from sqlalchemy import text

from tests.backend.test_draft_plans import BASE,prepare,save,worker
from tests.backend.test_management import managed
from tests.backend.test_monthly_draft_check import _db_state
from tests.backend.test_portfolio_plans import PATH,request_for,save_portfolio
from tests.backend.test_requirements import PATH as REQUIREMENTS
from tests.backend.test_runtime_integration import runtime


def test_source_months_keep_both_catalog_windows_and_assemble_once(managed):
    engine,_,admin,_,ids=managed
    chief=admin.chief
    year=date.today().year+1
    jan,feb=f'{year}-01-31',f'{year}-02-01'
    _,equipment,identity,row,_,request=prepare(managed,interpretation='ALLOWED_WINDOW',frequency_kind='dates',
        frequency_interval=None,allowed_lead_days=1,norm_value='1',crew_size=1,
        calendar_pattern=dict(frequency='dates',anchor_date=jan,dates=[jan,feb],weekend_policy='none'))
    asset=equipment['equipment_id']
    raw=dict(request,starts_on=f'{year}-01-01',ends_on=f'{year}-12-31',expansion='confirmed_rule')
    january=dict(raw,ends_on=jan)
    february=dict(raw,starts_on=feb,ends_on=f'{year}-02-15')
    person=worker(managed,'TEST ONLY work across the month boundary',
        starts_at=f'{jan}T08:00:00+05:00',ends_at=f'{feb}T16:00:00+05:00')
    work_tables=('schedule_plans','schedule_entries','work_orders','work_assignments',
                 'draft_publication_proposals','draft_publications','draft_optimization_runs')

    def working_rows():
        state=_db_state(engine,ids['site'])
        return {key:state[key] for key in work_tables}

    def version(ref):
        with engine.connect() as conn:
            return conn.execute(text("""SELECT occurrences,segments,source_snapshot,input_sha256
                FROM planning_draft_versions WHERE site_id=:site AND draft_id=:draft_id AND revision=:revision"""),
                dict(site=ids['site'],**ref)).one()

    before=working_rows()
    legacy,receipt,preview=save(chief,january)
    assert {root['source_date'] for root in preview['items']} == {jan,feb}
    assert chief.post(BASE+'/preview',json=dict(january,composition_axis='window')).raise_for_status().json()==preview
    explicit_default=dict(receipt,input=dict(receipt['input'],composition_axis='window'))
    before_repeat=_db_state(engine,ids['site'])
    assert chief.post(BASE,json=explicit_default).status_code==200
    assert _db_state(engine,ids['site'])==before_repeat
    assert chief.post(BASE+'/preview',json=dict(request,composition_axis='source')).status_code==422
    old_ref=dict(draft_id=legacy['draft_id'],revision=1)
    old=version(old_ref)
    assert 'composition_axis' not in old.source_snapshot['input']

    source_year=dict(raw,composition_axis='source')
    annual,_,annual_preview=save_portfolio(chief,request_for(dict(starts_on=raw['starts_on'],ends_on=raw['ends_on'],
        include_regulations=False,catalog=source_year),raw['policy']))
    expected={
        jan:(f'{year}-01-30',jan,f'{feb}T00:00:00+05:00'),
        feb:(jan,feb,f'{year}-02-02T00:00:00+05:00'),
    }
    roots={root['source_date']:root for root in annual_preview['items']}
    assert set(roots)==set(expected) and annual_preview['total_occurrences']==2
    for day,(earliest,due,end) in expected.items():
        root=roots[day]
        assert root['occurrence_id']==str(uuid5(UUID(identity),f'{row}:{day}:whole_day:ALLOWED_WINDOW:{asset}'))
        assert (root['earliest_date'],root['latest_date'])==(earliest,due)
        assert root['allowed_intervals']==[dict(start_at=f'{earliest}T00:00:00+05:00',end_at=end)]

    selected=[]
    for day,month in ((jan,january),(feb,february)):
        source_month=dict(month,composition_axis='source')
        ledger=chief.post(REQUIREMENTS,json=dict(starts_on=month['starts_on'],ends_on=month['ends_on'],
            include_regulations=False,catalog=source_month)).raise_for_status().json()
        item,=ledger['items']
        assert (item['requirement_id'],item['source_date'],item['allowed_intervals'])==(
            roots[day]['occurrence_id'],day,roots[day]['allowed_intervals'])
        draft,source_receipt,draft_preview=save(chief,source_month)
        assert draft_preview['items']==[roots[day]]
        before_repeat=_db_state(engine,ids['site'])
        repeat=chief.post(BASE,json=source_receipt)
        assert repeat.status_code==200 and repeat.json()==draft
        assert _db_state(engine,ids['site'])==before_repeat
        assert version(dict(draft_id=draft['draft_id'],revision=1)).source_snapshot['input']['composition_axis']=='source'
        plan=f"{BASE}/{draft['draft_id']}"
        segment,=chief.get(f"{plan}/occurrences/{roots[day]['occurrence_id']}/segments").raise_for_status().json()['items']
        placed=chief.post(plan+'/placements',json=dict(expected_revision=1,segment_id=segment['segment_id'],worker_ids=[person],
            start_local=f'{day}T09:00',end_local=f'{day}T10:00',reason='TEST ONLY confirmed interval')).raise_for_status().json()
        assert placed['revision']==2
        selected.append(dict(draft_id=placed['draft_id'],revision=2))

    assemble=f"{PATH}/{annual['draft_id']}/monthly-assembly"
    stale=chief.get(f"{PATH}/{annual['draft_id']}/monthly-check",params=[
        ('annual_revision',1),('months',legacy['draft_id']+':1'),('months',selected[-1]['draft_id']+':2'),
    ]).raise_for_status().json()
    assert not stale['consistent'] and stale['issue_counts']['OUTSIDE_SOURCE_PERIOD']==1
    before_rejection=_db_state(engine,ids['site'])
    rejected=chief.post(assemble,json=dict(annual_revision=1,months=[old_ref,selected[-1]],idempotency_key=str(uuid4()),
        title='TEST ONLY legacy duplicate',reason='TEST ONLY refuse rather than drop a root'))
    assert rejected.status_code==422
    assert _db_state(engine,ids['site'])==before_rejection
    result=chief.post(assemble,json=dict(annual_revision=1,months=selected,idempotency_key=str(uuid4()),
        title='TEST ONLY year with overlapping allowed windows',reason='TEST ONLY exact January and February'))
    assert result.status_code==201,result.text
    saved=version(dict(draft_id=result.json()['draft_id'],revision=1))
    annual_saved=version(dict(draft_id=annual['draft_id'],revision=1))
    assert saved.occurrences==annual_saved.occurrences
    assert saved.segments==[s for ref in selected for s in version(ref).segments]
    assert len({root['occurrence_id'] for root in saved.occurrences})==2
    assert result.json()['occurrence_count']==result.json()['segment_count']==2
    assert chief.post(BASE,json=receipt).status_code==200
    assert chief.post(BASE+'/preview',json=january).raise_for_status().json()==preview
    assert version(old_ref)==old and working_rows()==before
    print('catalog source months: 31 January + 1 February; two exact windows, two unique roots, calendar unchanged')


def test_source_year_keeps_transferred_root_and_excludes_next_year_root(managed):
    # 31 December 2028 is Sunday; the explicitly confirmed rule transfers it to Monday.
    admin,_,_,_,_,raw=prepare(managed,interpretation='ALLOWED_WINDOW',frequency_kind='dates',
        frequency_interval=None,allowed_lead_days=1,
        calendar_pattern=dict(frequency='dates',anchor_date='2028-12-31',dates=['2028-12-31','2029-01-01'],
                              weekend_policy='next_workday'))
    period=dict(raw,starts_on='2028-01-01',ends_on='2028-12-31',expansion='confirmed_rule')
    def preview(req):
        return admin.chief.post(BASE+'/preview',json=req).raise_for_status().json()
    legacy=preview(period)['items']
    december,=preview(dict(period,composition_axis='source'))['items']
    january,=preview(dict(period,starts_on='2029-01-01',ends_on='2029-01-31',composition_axis='source'))['items']
    assert [r['source_date'] for r in legacy]==['2028-12-31','2029-01-01']
    assert [december,january]==legacy
    assert december['occurrence_id']!=january['occurrence_id']
    assert december['latest_date']==january['latest_date']=='2029-01-01'
    assert december['allowed_intervals']==january['allowed_intervals']==[
        dict(start_at='2028-12-31T00:00:00+05:00',end_at='2029-01-02T00:00:00+05:00')]


def test_empty_source_month_reports_no_occurrences_without_a_row(managed):
    admin,_,_,_,_,raw=prepare(managed,interpretation='ALLOWED_WINDOW',frequency_kind='dates',
        frequency_interval=None,allowed_lead_days=1,
        calendar_pattern=dict(frequency='dates',anchor_date='2028-02-01',dates=['2028-02-01']))
    january=dict(raw,starts_on='2028-01-01',ends_on='2028-01-31',expansion='confirmed_rule')
    chief=admin.chief
    legacy=chief.post(BASE+'/preview',json=january).raise_for_status().json()
    assert [r['source_date'] for r in legacy['items']]==['2028-02-01']
    req=dict(starts_on=january['starts_on'],ends_on=january['ends_on'],include_regulations=False,
        catalog=dict(january,composition_axis='source'))
    ledger=chief.post(REQUIREMENTS,json=req).raise_for_status().json()
    assert ledger['summary']['total']==0 and ledger['items']==[]
    assert any(i['code']=='NO_OCCURRENCES' and i.get('source_row') is None for i in ledger['issues'])
    portfolio=chief.post(PATH+'/preview',json=request_for(req,raw['policy'])).raise_for_status().json()
    assert portfolio['total_occurrences']==0 and not portfolio['can_save']
    assert any(i['code']=='NO_OCCURRENCES' and i.get('row_number') is None for i in portfolio['issues'])

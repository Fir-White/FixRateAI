"""Actual ASGI/PostgreSQL/private-files tests; injected providers are test-only."""
from contextlib import closing
from dataclasses import replace
import hashlib
import io
import json
from pathlib import Path
from threading import Event
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from PIL import Image
import pytest
from sqlalchemy import text

from app.integration.demo import demo_id
from tests.backend.test_runtime_integration import runtime,login,PREFIX,TASK,isolated_order,image_bytes
from tests.backend.test_management import managed

@pytest.fixture
def job(runtime):
    engine,app=runtime
    task,report=isolated_order(engine,'in_progress')
    with engine.begin() as conn:
        conn.execute(text("UPDATE work_orders SET maintenance_rule_id=(SELECT maintenance_rule_id FROM work_orders WHERE work_order_id=:source), norm_hours_basis_snapshot='total_person_hours' WHERE work_order_id=:id"),dict(source=UUID(TASK),id=task))
    try:
        yield engine,app,task,report
    finally:
        with engine.begin() as conn:
            keys=list(conn.scalars(text('SELECT storage_key FROM evidence_files WHERE work_order_id=:id'),dict(id=task)))
            for table in ('maintenance_notifications','evidence_files','checklist_results','acceptance_reviews','ai_quality_checks','work_reports','work_assignments','work_order_equipment'):
                conn.execute(text(f'DELETE FROM {table} WHERE work_order_id=:id'),dict(id=task))
            conn.execute(text('DELETE FROM audit_events WHERE entity_id=:id'),dict(id=task))
            conn.execute(text('DELETE FROM work_orders WHERE work_order_id=:id'),dict(id=task))
        for key in keys:
            path=(app.state.settings.photo_storage_root/key).resolve()
            assert path.is_relative_to(app.state.settings.photo_storage_root)
            path.unlink(missing_ok=True)

def upload(client,task,revision,name,blob,mime,phase='before',view='front'):
    return client.post(PREFIX+f'/tasks/{task}/photos',data=dict(expected_revision=revision,
        checklist_item_id=str(demo_id('runtime-checklist')),phase=phase,view_key=view),files=dict(file=(name,blob,mime)))

def state(engine,task):
    with engine.connect() as c:
        return (c.execute(text('SELECT status,revision FROM work_orders WHERE work_order_id=:id'),dict(id=task)).one(),
            c.scalar(text('SELECT count(*) FROM evidence_files WHERE work_order_id=:id'),dict(id=task)),
            c.scalar(text('SELECT count(*) FROM audit_events WHERE entity_id=:id'),dict(id=task)))


@pytest.mark.parametrize('mode', ['legacy', 'unconfigured', 'none', 'before_only', 'minimums'])
def test_photo_policy_uses_the_same_gate_for_readiness_and_submission(job, mode):
    engine, app, task, report = job
    endpoint = PREFIX + f'/tasks/{task}'
    item = str(demo_id('runtime-checklist'))
    previous = uuid4()
    policy = {
        'none': dict(before=0, after=0),
        'before_only': dict(before=1, after=0, view_key='front'),
        'minimums': dict(before=2, after=1, view_key='front'),
    }.get(mode)
    with engine.begin() as conn:
        if policy is not None:
            conn.execute(text("""UPDATE work_reports SET
                checklist_snapshot=jsonb_set(checklist_snapshot,'{0,photoPolicy}',CAST(:policy AS jsonb))
                WHERE work_report_id=:report"""), dict(report=report, policy=json.dumps(policy)))
        if mode == 'unconfigured':
            conn.execute(text("""UPDATE work_reports SET
                checklist_snapshot=jsonb_set(checklist_snapshot,'{0,photoRequired}','false')
                WHERE work_report_id=:report"""), dict(report=report))
        if mode == 'minimums':
            conn.execute(text("UPDATE work_reports SET revision_no=2 WHERE work_report_id=:report"), dict(report=report))
            conn.execute(text("""INSERT INTO work_reports
                (work_report_id,site_id,work_order_id,submitted_by,status,checklist_snapshot,revision_no,submitted_at)
                SELECT :previous,site_id,work_order_id,submitted_by,'reviewed',checklist_snapshot,1,now()
                FROM work_reports WHERE work_report_id=:report"""), dict(report=report, previous=previous))
    with closing(login(app, 'executor')) as client:
        response = client.put(endpoint+'/report', json=dict(expected_revision=1, narrative='Осмотр', answers={item:'done'}))
        assert response.status_code == 200, response.text
        revision = response.json()['task']['revision']
        if mode == 'legacy':
            with engine.begin() as conn:
                conn.execute(text("""
                    INSERT INTO checklist_results(site_id,work_order_id,work_report_id,question_snapshot,response_value)
                    SELECT site_id,work_order_id,work_report_id,'Историческая запись без ссылки','{}'
                    FROM work_reports WHERE work_report_id=:report
                """), dict(report=report))

        def capture(seed, phase='before', view='front'):
            nonlocal revision
            response = upload(client, task, revision, 'photo.png', image_bytes(seed), 'image/png', phase, view)
            assert response.status_code == 200, response.text
            revision = response.json()['task']['revision']

        def check(*, ready, counts=None):
            preview = client.get(f'/api/v1/assistant/workspace/tasks/{task}/acceptance-evidence',
                                 params=dict(expected_revision=revision, execution_id=report))
            assert preview.status_code == 200, preview.text
            data = preview.json()
            assert data['submission_ready'] is ready, data['missing_materials']
            assert bool(data['photo_issues']) is not ready
            materials = client.get('/api/v1/assistant/workspace/work-order-analytics',
                                   params=dict(group_by='task', metric='missing_materials', limit=100))
            assert materials.status_code == 200, materials.text
            selected = {row['id'] for row in materials.json()['groups']}
            assert (str(task) in selected) == bool(data['missing_materials']), (mode, data['missing_materials'])
            result, = data['photo_requirements']
            assert (result['checklist_item_id'], result['mode'], result['ready']) == (
                item, 'minimums' if mode == 'before_only' else mode, ready)
            if counts is not None:
                assert result['counts'] == dict(zip(('before', 'after'), counts)), result
                assert result['minimums'] == {phase: policy[phase] for phase in ('before', 'after')}
                assert result['view_key'] == 'front'
            before = state(engine, task)
            response = client.post(endpoint+'/submit', json=dict(expected_revision=revision))
            assert response.status_code == (200 if ready else 422), response.text
            if ready:
                assert response.json()['task']['state'] == response.json()['execution']['state'] == 'submitted'
                assert state(engine, task)[0] == ('in_review', revision+1)
            else:
                assert 'фото' in response.json()['detail'].lower()
                assert state(engine, task) == before
            return result

        if mode == 'legacy':
            capture(601)
            check(ready=False)
            capture(601, 'after')  # historical pair behavior remains unchanged
            check(ready=True)
        elif mode in ('none', 'unconfigured'):
            check(ready=True)
        elif mode == 'before_only':
            check(ready=False, counts=(0, 0))
            capture(600)
            check(ready=True, counts=(1, 0))
        else:
            capture(602, 'after')
            with engine.begin() as conn:
                conn.execute(text("UPDATE evidence_files SET work_report_id=:previous WHERE work_report_id=:report"),
                             dict(report=report, previous=previous))
            capture(603)
            capture(603)
            capture(604, view='side')
            dup = check(ready=False, counts=(1, 0))
            assert dup['duplicate_phases'] == ['before']
            capture(603, 'after')
            result = check(ready=False, counts=(0, 0))
            assert result['phase_conflicts'] == ['before', 'after']
            capture(605)
            capture(606)
            check(ready=False, counts=(2, 0))
            capture(609, 'after')
            with engine.begin() as conn:
                foreign = conn.scalar(text("""SELECT equipment_id FROM equipment WHERE site_id=:site
                    AND equipment_id<>:asset ORDER BY equipment_id LIMIT 1"""),
                    dict(site=demo_id('site'), asset=demo_id('equipment-2')))
                assert foreign is not None
                foreign_photo = conn.scalar(text("""UPDATE evidence_files SET equipment_id=:equipment
                    WHERE work_report_id=:report AND sha256=:sha RETURNING evidence_file_id"""),
                    dict(report=report, equipment=foreign, sha=hashlib.sha256(image_bytes(609)).hexdigest()))
            check(ready=False, counts=(2, 0))
            with engine.begin() as conn:
                conn.execute(text("UPDATE evidence_files SET work_report_id=:previous WHERE evidence_file_id=:id"),
                             dict(previous=previous, id=foreign_photo))
            capture(607, 'after')
            with engine.connect() as conn:
                key = conn.scalar(text("SELECT storage_key FROM evidence_files WHERE work_report_id=:report AND sha256=:sha"),
                                  dict(report=report, sha=hashlib.sha256(image_bytes(607)).hexdigest()))
            (app.state.settings.photo_storage_root / key).unlink()
            check(ready=False, counts=(2, 0))
            capture(608, 'after')
            check(ready=True, counts=(2, 1))

@pytest.mark.parametrize('name,mime,kind', [('photo.exe','image/png','png'),('photo.jpg','image/jpeg','png'),
    ('photo.png','application/octet-stream','png'),('../photo.png','image/png','png'),
    ('..\\photo.png','image/png','png'),('photo','image/png','png'),('bad.png','image/png','invalid'),
    ('empty.png','image/png','empty'),('huge.png','image/png','oversize')])
def test_upload_rejects_unsafe_or_mismatched_files_atomically(job,name,mime,kind):
    engine,app,task,_=job
    blob={'invalid':b'not-an-image','empty':b'','oversize':b'x'*10_485_761}.get(kind,image_bytes(410))
    before=state(engine,task)
    with closing(login(app,'executor')) as client:
        response=upload(client,task,1,name,blob,mime)
    assert response.status_code==422,response.text
    assert state(engine,task)==before

@pytest.mark.parametrize('fmt,ext,mime',[('JPEG','jpg','image/jpeg'),('PNG','png','image/png'),('WEBP','webp','image/webp')])
def test_valid_evidence_is_private_and_metadata_matches_bytes(job,fmt,ext,mime):
    engine,app,task,report=job
    stream=io.BytesIO(); Image.new('RGB',(32,32),'green').save(stream,format=fmt); blob=stream.getvalue()
    with closing(login(app,'executor')) as client:
        response=upload(client,task,1,'client-name.'+ext,blob,mime)
        assert response.status_code==200,response.text
        photo=response.json()['execution']['photos'][0]
        content=client.get(photo['url'])
        assert content.status_code==200 and content.content==blob
        assert content.headers['cache-control']=='private, no-store'
        assert content.headers['x-content-type-options']=='nosniff'
        with closing(TestClient(app)) as anonymous:
            assert anonymous.get(photo['url']).status_code==401
    with engine.connect() as c:
        row=c.execute(text('SELECT work_order_id,work_report_id,storage_key,mime_type,file_size,sha256 FROM evidence_files WHERE evidence_file_id=:id'),dict(id=UUID(photo['id']))).mappings().one()
    assert row['work_order_id']==task and row['work_report_id']==report
    assert row['mime_type']==mime and row['file_size']==len(blob) and row['sha256'].strip()==hashlib.sha256(blob).hexdigest()
    assert 'client-name' not in row['storage_key'] and UUID(row['storage_key'].split('/')[-1])==UUID(photo['id'])


def test_storage_failure_is_safe_503_and_does_not_change_database(job,monkeypatch,caplog):
    engine,app,task,_=job
    before=state(engine,task)
    def denied(*args,**kwargs): raise PermissionError('private-storage-token')
    with closing(login(app,'executor')) as client:
        with monkeypatch.context() as patch:
            patch.setattr(Path,'write_bytes',denied)
            response=upload(client,task,1,'photo.png',image_bytes(411),'image/png')
    assert response.status_code==503 and response.json()['error']['code']=='PHOTO_STORAGE_UNAVAILABLE'
    assert state(engine,task)==before
    assert 'private-storage-token' not in response.text+caplog.text


def submit_pair(job):
    engine,app,task,_=job
    with closing(login(app,'executor')) as client:
        response=client.put(PREFIX+f'/tasks/{task}/report',json=dict(expected_revision=1,narrative='Actual evidence',answers={str(demo_id('runtime-checklist')):'done'}))
        assert response.status_code==200,response.text
        bundle=response.json()
        for phase in ('before','after'):
            response=upload(client,task,bundle['task']['revision'],'photo.png',image_bytes(412),'image/png',phase)
            assert response.status_code==200,response.text
            bundle=response.json()
        response=client.post(PREFIX+f'/tasks/{task}/submit',json=dict(expected_revision=bundle['task']['revision']))
        assert response.status_code==200,response.text
        return response.json()


def test_corrupt_persisted_photo_is_rejected_before_calling_ai(job,monkeypatch):
    engine,app,task,_=job
    bundle=submit_pair(job)
    with engine.connect() as c:
        key=c.scalar(text('SELECT storage_key FROM evidence_files WHERE work_order_id=:id LIMIT 1'),dict(id=task))
    with engine.connect() as c:
        prior_checks=c.scalar(text('SELECT count(*) FROM ai_quality_checks WHERE work_order_id=:id'),dict(id=task))
    (app.state.settings.photo_storage_root/key).write_bytes(b'corrupt-stored-image')
    def forbidden(*args,**kwargs): pytest.fail('AI must not receive corrupt evidence')
    monkeypatch.setattr('ml_service.app.cv.aitunnel.review_cloud_photos',forbidden)
    with closing(login(app,'engineer')) as client:
        response=client.post(PREFIX+f'/tasks/{task}/photo-review',json=dict(expected_revision=bundle['task']['revision']))
    assert response.status_code==422 and response.json()['error']['code']=='PHOTO_CONTENT_INVALID'
    with engine.connect() as c:
        assert c.scalar(text('SELECT count(*) FROM ai_quality_checks WHERE work_order_id=:id'),dict(id=task))==prior_checks


@pytest.mark.parametrize('failure,code',[('exception','PROVIDER_ERROR'),('timeout','TIMEOUT'),('invalid','INVALID_RESPONSE')])
def test_photo_provider_failures_are_persisted_without_accepting_work(job,monkeypatch,failure,code,caplog):
    engine,app,task,_=job
    bundle=submit_pair(job)
    release=Event()
    original=app.state.settings
    app.state.settings=replace(original,photo_review_timeout_seconds=.01)
    def broken(*args,**kwargs):
        if failure=='timeout': release.wait(2)
        if failure=='exception': raise RuntimeError('private-provider-token')
        return '{invalid}'
    monkeypatch.setattr('ml_service.app.cv.aitunnel.review_cloud_photos',broken)
    try:
        with closing(login(app,'engineer')) as client:
            response=client.post(PREFIX+f'/tasks/{task}/photo-review',json=dict(expected_revision=bundle['task']['revision']))
        assert response.status_code==200,response.text
        assert response.json()['status']=='failed' and response.json()['errorCode']==code
        assert response.json()['modelRef'] is None
        with engine.connect() as c:
            result=c.execute(text('SELECT status,findings FROM ai_quality_checks WHERE work_order_id=:id AND ai_quality_check_id=:check'),dict(id=task,check=UUID(response.json()['id']))).one()
            assert result.status=='failed' and result.findings['canonical']['error_code']==code
            assert result.findings['canonical']['item_results']==[]
            assert c.execute(text('SELECT status,revision FROM work_orders WHERE work_order_id=:id'),dict(id=task)).one()==('in_review',bundle['task']['revision'])
        assert 'private-provider-token' not in response.text+caplog.text+str(result.findings)
    finally:
        release.set()
        app.state.settings=original


def test_evidence_from_another_site_is_hidden(job,managed):
    _,app,task,_=job
    _,_,other_admin,_,_=managed
    with closing(login(app,'executor')) as client:
        response=upload(client,task,1,'photo.png',image_bytes(413),'image/png')
        assert response.status_code==200,response.text
        url=response.json()['execution']['photos'][0]['url']
    assert other_admin.get(url).status_code==404
